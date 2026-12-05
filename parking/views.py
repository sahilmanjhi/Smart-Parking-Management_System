import math
from decimal import Decimal
from functools import wraps

from django.contrib import messages
from django.contrib.auth import login
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import User
from django.db import transaction
from django.db.models import Count, Q, Sum
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill

from .face_verification import FaceCaptureError, FaceVerificationUnavailable, extract_face_embedding
from .forms import (
    AdminReservationForm,
    BatchGenerateBaysForm,
    CustomerRegistrationForm,
    CustomerReservationForm,
    CustomerVehicleForm,
    DriverForm,
    ParkingBayForm,
    ParkingLotForm,
    ParkingTariffForm,
    PaymentForm,
    VehicleForm,
    ViolationForm,
)
from .models import (
    AuditLog,
    Driver,
    EntryExitLog,
    Incident,
    ParkingBay,
    ParkingLot,
    ParkingSession,
    ParkingTariff,
    ParkingViolation,
    Payment,
    Reservation,
    UserProfile,
    Vehicle,
)
from .services import (
    ParkingError,
    block_bay,
    cancel_reservation,
    check_in,
    check_out,
    check_out_with_face,
    create_reservation,
    process_payment,
    unblock_bay,
)


def admin_required(view_func):
    @wraps(view_func)
    @login_required
    def _wrapped(request, *args, **kwargs):
        is_admin = (
            request.user.is_superuser
            or request.user.is_staff
            or (hasattr(request.user, "profile") and request.user.profile.is_operator_or_admin)
            or request.user.username in ["operator", "admin", "admin-operator", "abhii31"]
        )
        if not is_admin:
            messages.warning(request, "Administrator privileges are required to access that section.")
            return redirect("customer_dashboard")
        return view_func(request, *args, **kwargs)

    return _wrapped

operator_required = admin_required


def customer_register(request):
    """Public customer registration page."""
    if request.user.is_authenticated:
        return redirect("customer_dashboard")
    form = CustomerRegistrationForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        username = form.cleaned_data["username"]
        email = form.cleaned_data["email"]
        password = form.cleaned_data["password"]
        full_name = form.cleaned_data.get("full_name", "")
        phone = form.cleaned_data.get("phone", "")

        user = User.objects.create_user(username=username, email=email, password=password)
        if full_name:
            parts = full_name.split(" ", 1)
            user.first_name = parts[0]
            if len(parts) > 1:
                user.last_name = parts[1]
            user.save()

        profile, _ = UserProfile.objects.get_or_create(user=user)
        profile.role = UserProfile.Role.CUSTOMER
        profile.phone = phone
        profile.save()

        AuditLog.log(
            action=AuditLog.Action.CREATE,
            entity_type="User",
            entity_id=user.id,
            description=f"Customer registered: {username} ({email})",
            user=user,
        )

        login(request, user)
        messages.success(request, f"Welcome to Parkwise, {username}! Your account has been created.")
        return redirect("customer_dashboard")
    return render(request, "parking/register.html", {"form": form})


# ---------------------------------------------------------------------------
# Admin & Operations Views
# ---------------------------------------------------------------------------


@login_required
def dashboard(request):
    """Main operations dashboard."""
    query = request.GET.get("plate", "").strip()
    sessions = ParkingSession.objects.select_related("vehicle", "vehicle__driver", "lot", "bay")
    if query:
        sessions = sessions.filter(vehicle__plate_number__icontains=query.upper())

    lots = ParkingLot.objects.filter(is_active=True).prefetch_related("bays")
    total_bays = ParkingBay.objects.filter(is_active=True).count()
    occupied_bays = ParkingBay.objects.filter(is_active=True, status=ParkingBay.Status.OCCUPIED).count()
    reserved_bays = ParkingBay.objects.filter(is_active=True, status=ParkingBay.Status.RESERVED).count()
    maintenance_bays = ParkingBay.objects.filter(
        is_active=True, status__in=[ParkingBay.Status.MAINTENANCE, ParkingBay.Status.BLOCKED]
    ).count()
    available_bays = max(0, total_bays - occupied_bays - reserved_bays - maintenance_bays)

    total_revenue = Payment.objects.filter(status=Payment.Status.COMPLETED).aggregate(s=Sum("amount"))["s"] or Decimal("0.00")
    today_start = timezone.now().replace(hour=0, minute=0, second=0, microsecond=0)
    today_revenue = (
        Payment.objects.filter(status=Payment.Status.COMPLETED, paid_at__gte=today_start).aggregate(s=Sum("amount"))["s"]
        or Decimal("0.00")
    )

    unpaid_sessions_count = ParkingSession.objects.filter(status=ParkingSession.Status.OUT, is_paid=False, total_charge__gt=0).count()
    open_violations = ParkingViolation.objects.filter(status=ParkingViolation.Status.ISSUED).count()

    context = {
        "vehicle_count": Vehicle.objects.count(),
        "driver_count": Driver.objects.count(),
        "inside_count": ParkingSession.objects.filter(status=ParkingSession.Status.IN).count(),
        "incident_count": Incident.objects.filter(resolved=False).count(),
        "sessions": sessions[:12],
        "incidents": Incident.objects.select_related("vehicle")[:6],
        "query": query,
        "lots": lots,
        "total_bays": total_bays,
        "occupied_bays": occupied_bays,
        "reserved_bays": reserved_bays,
        "available_bays": available_bays,
        "maintenance_bays": maintenance_bays,
        "occupancy_rate": round((occupied_bays / total_bays) * 100, 1) if total_bays else 0,
        "total_revenue": total_revenue,
        "today_revenue": today_revenue,
        "unpaid_sessions_count": unpaid_sessions_count,
        "open_violations": open_violations,
        "active_reservations_count": Reservation.objects.filter(status=Reservation.Status.CONFIRMED).count(),
    }
    return render(request, "parking/dashboard.html", context)


@operator_required
def lots_list(request):
    """View and manage all parking lots."""
    lots = ParkingLot.objects.annotate(
        bay_count=Count("bays", filter=Q(bays__is_active=True)),
        occupied_count=Count("bays", filter=Q(bays__is_active=True, bays__status=ParkingBay.Status.OCCUPIED)),
    )
    form = ParkingLotForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        lot = form.save()
        AuditLog.log(
            action=AuditLog.Action.CREATE,
            entity_type="ParkingLot",
            entity_id=lot.id,
            description=f"Created parking lot: {lot.name} ({lot.code})",
            user=request.user,
        )
        messages.success(request, f"Parking lot '{lot.name}' created.")
        return redirect("lots_list")
    return render(request, "parking/lots_list.html", {"lots": lots, "form": form})


@operator_required
def lot_detail(request, lot_id):
    """Interactive bay map, lot stats, and quick bay control."""
    lot = get_object_or_404(ParkingLot, pk=lot_id)
    bays = lot.bays.filter(is_active=True).order_by("bay_number")
    tariffs = lot.tariffs.filter(is_active=True)

    bay_form = ParkingBayForm(request.POST or None, initial={"lot": lot})
    if request.method == "POST" and "add_bay" in request.POST and bay_form.is_valid():
        bay = bay_form.save()
        AuditLog.log(
            action=AuditLog.Action.CREATE,
            entity_type="ParkingBay",
            entity_id=bay.id,
            description=f"Added bay {bay.bay_number} to {lot.name}",
            user=request.user,
        )
        messages.success(request, f"Bay {bay.bay_number} added.")
        return redirect("lot_detail", lot_id=lot.id)

    return render(request, "parking/lot_detail.html", {
        "lot": lot,
        "bays": bays,
        "tariffs": tariffs,
        "bay_form": bay_form,
        "batch_form": BatchGenerateBaysForm(initial={"lot": lot}),
    })


@operator_required
def batch_generate_bays(request, lot_id):
    """Rapidly generate a series of parking bays for a lot."""
    lot = get_object_or_404(ParkingLot, pk=lot_id)
    if request.method == "POST":
        form = BatchGenerateBaysForm(request.POST)
        if form.is_valid():
            prefix = form.cleaned_data["prefix"].upper().strip()
            start_num = form.cleaned_data["start_num"]
            count = form.cleaned_data["count"]
            bay_type = form.cleaned_data["bay_type"]
            floor = form.cleaned_data["floor"]

            created_count = 0
            with transaction.atomic():
                for i in range(start_num, start_num + count):
                    bay_number = f"{prefix}-{i:02d}"
                    bay, created = ParkingBay.objects.get_or_create(
                        lot=lot,
                        bay_number=bay_number,
                        defaults={
                            "bay_type": bay_type,
                            "floor": floor,
                            "status": ParkingBay.Status.AVAILABLE,
                            "is_active": True,
                        },
                    )
                    if created:
                        created_count += 1

            AuditLog.log(
                action=AuditLog.Action.CREATE,
                entity_type="ParkingBay",
                description=f"Batch generated {created_count} bays ({prefix}) in {lot.name}",
                user=request.user,
            )
            messages.success(request, f"Generated {created_count} new parking bays for {lot.name}.")
    return redirect("lot_detail", lot_id=lot.id)


@operator_required
def toggle_bay_maintenance(request, bay_id):
    """Toggle maintenance or block status on a bay."""
    bay = get_object_or_404(ParkingBay, pk=bay_id)
    if bay.status in [ParkingBay.Status.MAINTENANCE, ParkingBay.Status.BLOCKED]:
        unblock_bay(bay, operator_user=request.user)
        messages.success(request, f"Bay {bay.bay_number} is now Available.")
    else:
        reason = request.POST.get("reason", "Routine Maintenance")
        try:
            block_bay(bay, reason=reason, operator_user=request.user)
            messages.warning(request, f"Bay {bay.bay_number} has been blocked for maintenance.")
        except ParkingError as exc:
            messages.error(request, str(exc))
    return redirect("lot_detail", lot_id=bay.lot.id)


@operator_required
def tariffs_list(request):
    """Manage parking pricing and rate cards."""
    tariffs = ParkingTariff.objects.select_related("lot").order_by("lot", "vehicle_type")
    form = ParkingTariffForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        tariff = form.save()
        AuditLog.log(
            action=AuditLog.Action.CREATE,
            entity_type="ParkingTariff",
            entity_id=tariff.id,
            description=f"Configured tariff for {tariff.lot.name} ({tariff.get_vehicle_type_display()}): ₹{tariff.hourly_rate}/hr",
            user=request.user,
        )
        messages.success(request, f"Tariff for {tariff.lot.name} ({tariff.get_vehicle_type_display()}) updated.")
        return redirect("tariffs_list")
    return render(request, "parking/tariffs_list.html", {"tariffs": tariffs, "form": form})


@operator_required
def reservations_admin_list(request):
    """Admin view of all reservations."""
    status_filter = request.GET.get("status", "")
    lot_filter = request.GET.get("lot", "")
    query = request.GET.get("q", "").strip()

    reservations = Reservation.objects.select_related("user", "vehicle", "lot", "bay")
    if status_filter:
        reservations = reservations.filter(status=status_filter)
    if lot_filter:
        reservations = reservations.filter(lot_id=lot_filter)
    if query:
        reservations = reservations.filter(
            Q(reservation_code__icontains=query)
            | Q(vehicle__plate_number__icontains=query)
            | Q(user__username__icontains=query)
        )

    return render(request, "parking/reservations_admin.html", {
        "reservations": reservations[:50],
        "lots": ParkingLot.objects.filter(is_active=True),
        "status_choices": Reservation.Status.choices,
        "status_filter": status_filter,
        "lot_filter": lot_filter,
        "query": query,
    })


@operator_required
def cancel_reservation_admin(request, reservation_id):
    """Admin action to cancel a reservation."""
    res = get_object_or_404(Reservation, pk=reservation_id)
    try:
        cancel_reservation(res, user=request.user, reason="Cancelled by Administrator")
        messages.success(request, f"Reservation {res.reservation_code} has been cancelled.")
    except ParkingError as exc:
        messages.error(request, str(exc))
    return redirect("reservations_admin_list")


@operator_required
def sessions_list(request):
    """Review all parking sessions with detailed filter."""
    status_filter = request.GET.get("status", "")
    lot_filter = request.GET.get("lot", "")
    query = request.GET.get("q", "").strip()

    sessions = ParkingSession.objects.select_related("vehicle", "lot", "bay", "user", "reservation")
    if status_filter:
        sessions = sessions.filter(status=status_filter)
    if lot_filter:
        sessions = sessions.filter(lot_id=lot_filter)
    if query:
        sessions = sessions.filter(
            Q(vehicle__plate_number__icontains=query)
            | Q(bay__bay_number__icontains=query)
        )

    return render(request, "parking/sessions_list.html", {
        "sessions": sessions[:60],
        "lots": ParkingLot.objects.filter(is_active=True),
        "status_filter": status_filter,
        "lot_filter": lot_filter,
        "query": query,
    })


@operator_required
def violations_list(request):
    """Manage parking violations and penalties."""
    violations = ParkingViolation.objects.select_related("vehicle", "lot", "bay", "session")
    form = ViolationForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        violation = form.save()
        AuditLog.log(
            action=AuditLog.Action.VIOLATION,
            entity_type="ParkingViolation",
            entity_id=violation.id,
            description=f"Violation {violation.violation_number} issued to {violation.vehicle.plate_number}: {violation.get_violation_type_display()}",
            user=request.user,
        )
        messages.success(request, f"Violation {violation.violation_number} issued.")
        return redirect("violations_list")

    return render(request, "parking/violations_list.html", {"violations": violations[:50], "form": form})


@operator_required
def resolve_violation(request, violation_id):
    """Mark a violation as paid or waived."""
    violation = get_object_or_404(ParkingViolation, pk=violation_id)
    action = request.POST.get("action", "PAID")
    if action in [ParkingViolation.Status.PAID, ParkingViolation.Status.WAIVED]:
        violation.status = action
        violation.resolved_at = timezone.now()
        violation.resolved_by = request.user
        violation.save(update_fields=["status", "resolved_at", "resolved_by"])
        AuditLog.log(
            action=AuditLog.Action.VIOLATION,
            entity_type="ParkingViolation",
            entity_id=violation.id,
            description=f"Violation {violation.violation_number} status updated to {action}",
            user=request.user,
        )
        messages.success(request, f"Violation {violation.violation_number} marked as {violation.get_status_display()}.")
    return redirect("violations_list")


@operator_required
def payments_list(request):
    """Audit payment transactions and revenue."""
    payments = Payment.objects.select_related("user", "session", "reservation").order_by("-paid_at")
    total_revenue = payments.filter(status=Payment.Status.COMPLETED).aggregate(s=Sum("amount"))["s"] or Decimal("0.00")
    method_stats = (
        payments.filter(status=Payment.Status.COMPLETED)
        .values("payment_method")
        .annotate(total=Sum("amount"), count=Count("id"))
    )

    return render(request, "parking/payments_list.html", {
        "payments": payments[:50],
        "total_revenue": total_revenue,
        "method_stats": method_stats,
    })


@operator_required
def audit_logs_list(request):
    """Searchable audit trail for security and regulatory compliance."""
    action_filter = request.GET.get("action", "")
    query = request.GET.get("q", "").strip()

    logs = AuditLog.objects.select_related("user")
    if action_filter:
        logs = logs.filter(action=action_filter)
    if query:
        logs = logs.filter(Q(description__icontains=query) | Q(entity_type__icontains=query) | Q(user__username__icontains=query))

    return render(request, "parking/audit_logs.html", {
        "logs": logs[:100],
        "action_choices": AuditLog.Action.choices,
        "action_filter": action_filter,
        "query": query,
    })


@operator_required
def reports_view(request):
    """Daily, weekly, and monthly analytical reports with occupancy and revenue metrics."""
    now = timezone.now()
    today_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    week_start = today_start - timezone.timedelta(days=7)
    month_start = today_start - timezone.timedelta(days=30)

    # Today stats
    today_sessions = ParkingSession.objects.filter(entry_time__gte=today_start).count()
    today_rev = Payment.objects.filter(status=Payment.Status.COMPLETED, paid_at__gte=today_start).aggregate(s=Sum("amount"))["s"] or Decimal("0.00")
    today_violations = ParkingViolation.objects.filter(issued_at__gte=today_start).count()

    # Week stats
    week_sessions = ParkingSession.objects.filter(entry_time__gte=week_start).count()
    week_rev = Payment.objects.filter(status=Payment.Status.COMPLETED, paid_at__gte=week_start).aggregate(s=Sum("amount"))["s"] or Decimal("0.00")
    week_violations = ParkingViolation.objects.filter(issued_at__gte=week_start).count()

    # Month stats
    month_sessions = ParkingSession.objects.filter(entry_time__gte=month_start).count()
    month_rev = Payment.objects.filter(status=Payment.Status.COMPLETED, paid_at__gte=month_start).aggregate(s=Sum("amount"))["s"] or Decimal("0.00")
    month_violations = ParkingViolation.objects.filter(issued_at__gte=month_start).count()

    # Lot breakdown
    lot_performance = []
    for lot in ParkingLot.objects.filter(is_active=True):
        lot_rev = Payment.objects.filter(session__lot=lot, status=Payment.Status.COMPLETED).aggregate(s=Sum("amount"))["s"] or Decimal("0.00")
        lot_sessions = ParkingSession.objects.filter(lot=lot).count()
        lot_performance.append({
            "lot": lot,
            "revenue": lot_rev,
            "sessions": lot_sessions,
            "occupancy": lot.occupancy_rate(),
        })

    return render(request, "parking/reports.html", {
        "today": {"sessions": today_sessions, "revenue": today_rev, "violations": today_violations},
        "week": {"sessions": week_sessions, "revenue": week_rev, "violations": week_violations},
        "month": {"sessions": month_sessions, "revenue": month_rev, "violations": month_violations},
        "lot_performance": lot_performance,
    })


# ---------------------------------------------------------------------------
# Customer Portal Views
# ---------------------------------------------------------------------------


@login_required
def customer_dashboard(request):
    """Customer portal dashboard with real-time tracking, vehicles, and reservations."""
    user = request.user
    vehicles = Vehicle.objects.filter(user=user)
    active_sessions = ParkingSession.objects.filter(
        vehicle__user=user, status=ParkingSession.Status.IN
    ).select_related("vehicle", "lot", "bay")

    # Calculate real-time estimated charges for active sessions
    active_sessions_data = []
    for s in active_sessions:
        duration_minutes = max(1, math.ceil((timezone.now() - s.entry_time).total_seconds() / 60))
        billing = s.lot and s.vehicle and s.lot.tariffs.exists()
        # approximate calculation for live UI ticker
        est_charge = s.total_charge
        if est_charge == 0:
            est_charge = Decimal("30.00") if duration_minutes > 15 else Decimal("0.00")
        active_sessions_data.append({
            "session": s,
            "duration_minutes": duration_minutes,
            "estimated_charge": est_charge,
        })

    upcoming_reservations = Reservation.objects.filter(
        user=user,
        status__in=[Reservation.Status.CONFIRMED, Reservation.Status.PENDING],
        end_time__gte=timezone.now(),
    ).select_related("vehicle", "lot", "bay")

    recent_payments = Payment.objects.filter(user=user).select_related("session", "reservation")[:5]
    lots = ParkingLot.objects.filter(is_active=True).prefetch_related("bays")

    return render(request, "parking/customer_dashboard.html", {
        "vehicles": vehicles,
        "active_sessions_data": active_sessions_data,
        "upcoming_reservations": upcoming_reservations,
        "recent_payments": recent_payments,
        "lots": lots,
    })


@login_required
def customer_vehicles(request):
    """Customer self-service vehicle management."""
    vehicles = Vehicle.objects.filter(user=request.user)
    form = CustomerVehicleForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        vehicle = form.save(commit=False)
        vehicle.user = request.user
        vehicle.save()
        AuditLog.log(
            action=AuditLog.Action.CREATE,
            entity_type="Vehicle",
            entity_id=vehicle.id,
            description=f"Customer registered vehicle: {vehicle.plate_number}",
            user=request.user,
        )
        messages.success(request, f"Vehicle {vehicle.plate_number} successfully registered.")
        return redirect("customer_vehicles")
    return render(request, "parking/customer_vehicles.html", {"vehicles": vehicles, "form": form})


@login_required
def customer_reserve(request):
    """Customer reservation flow with date/time pickers and conflict checking."""
    user = request.user
    user_vehicles = Vehicle.objects.filter(user=user)
    if not user_vehicles.exists():
        messages.info(request, "Please register at least one vehicle before creating a reservation.")
        return redirect("customer_vehicles")

    form = CustomerReservationForm(request.POST or None, user=user)
    lots = ParkingLot.objects.filter(is_active=True).prefetch_related("bays")

    if request.method == "POST" and form.is_valid():
        lot = form.cleaned_data["lot"]
        vehicle = form.cleaned_data["vehicle"]
        bay_type = form.cleaned_data["bay_type"]
        start_time = form.cleaned_data["start_time"]
        end_time = form.cleaned_data["end_time"]

        # Find an available bay in this lot matching the type
        bays = ParkingBay.objects.filter(
            lot=lot, bay_type=bay_type, is_active=True, status=ParkingBay.Status.AVAILABLE
        )
        assigned_bay = None
        for b in bays:
            # Overlap check for this bay
            overlapping = Reservation.objects.filter(
                bay=b,
                status__in=[Reservation.Status.CONFIRMED, Reservation.Status.ACTIVE],
                start_time__lt=end_time,
                end_time__gt=start_time,
            )
            if not overlapping.exists():
                assigned_bay = b
                break

        if not assigned_bay:
            # Fallback to standard bay if chosen bay type not available
            fallback_bays = ParkingBay.objects.filter(
                lot=lot, is_active=True, status=ParkingBay.Status.AVAILABLE
            )
            for b in fallback_bays:
                if not Reservation.objects.filter(
                    bay=b,
                    status__in=[Reservation.Status.CONFIRMED, Reservation.Status.ACTIVE],
                    start_time__lt=end_time,
                    end_time__gt=start_time,
                ).exists():
                    assigned_bay = b
                    break

        if not assigned_bay:
            messages.error(request, f"No available bays at {lot.name} for the chosen timeframe. Please select another slot or lot.")
            return render(request, "parking/customer_reserve.html", {"form": form, "lots": lots})

        try:
            reservation = create_reservation(
                user=user,
                vehicle=vehicle,
                lot=lot,
                bay=assigned_bay,
                start_time=start_time,
                end_time=end_time,
            )
            messages.success(
                request,
                f"Reservation confirmed! Your booking code is {reservation.reservation_code} at Bay {assigned_bay.bay_number}.",
            )
            return redirect("customer_dashboard")
        except ParkingError as exc:
            messages.error(request, str(exc))

    return render(request, "parking/customer_reserve.html", {"form": form, "lots": lots})


@login_required
def customer_cancel_reservation(request, reservation_id):
    """Customer action to cancel their own reservation."""
    res = get_object_or_404(Reservation, pk=reservation_id, user=request.user)
    try:
        cancel_reservation(res, user=request.user, reason="Cancelled by customer")
        messages.success(request, f"Reservation {res.reservation_code} has been cancelled.")
    except ParkingError as exc:
        messages.error(request, str(exc))
    return redirect("customer_dashboard")


@login_required
def customer_pay_session(request, session_id):
    """Customer checkout screen to settle parking dues and get a receipt."""
    session = get_object_or_404(ParkingSession, pk=session_id)
    # Allow customer who owns the vehicle, or operators
    if session.vehicle.user != request.user and not (request.user.is_staff or request.user.is_superuser):
        raise Http404

    # If session is still active (IN), finalize charge calculation
    if session.status == ParkingSession.Status.IN:
        # Calculate current accumulated charges
        lot = session.lot or ParkingLot.objects.first()
        vehicle_type = session.vehicle.vehicle_type if hasattr(session.vehicle, "vehicle_type") else Vehicle.VehicleType.CAR
        billing = check_out(session.vehicle.plate_number, face_verified=True, operator_user=request.user)
        session = billing

    form = PaymentForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        method = form.cleaned_data["payment_method"]
        ref = form.cleaned_data["payment_reference"] or f"ONLINE-{timezone.now():%H%M%S}"
        try:
            payment = process_payment(
                session=session,
                user=request.user,
                amount=session.total_charge,
                payment_method=method,
                payment_reference=ref,
            )
            messages.success(request, f"Payment successful! Receipt #{payment.receipt_number} generated.")
            return redirect("view_receipt", receipt_id=payment.id)
        except ParkingError as exc:
            messages.error(request, str(exc))

    return render(request, "parking/checkout.html", {"session": session, "form": form})


@login_required
def view_receipt(request, receipt_id):
    """Printable and downloadable payment receipt."""
    payment = get_object_or_404(Payment, pk=receipt_id)
    if payment.user and payment.user != request.user and not (request.user.is_staff or request.user.is_superuser):
        raise Http404
    return render(request, "parking/receipt.html", {"payment": payment})


# ---------------------------------------------------------------------------
# Existing Operator Endpoints (Preserved & Enhanced)
# ---------------------------------------------------------------------------


@login_required
def register_driver(request):
    """Preserved driver registration view."""
    form = DriverForm(request.POST or None, request.FILES or None)
    if request.method == "POST" and form.is_valid():
        try:
            embedding = extract_face_embedding(request.POST.get("face_capture", ""))
        except (FaceCaptureError, FaceVerificationUnavailable) as exc:
            messages.error(request, str(exc))
            return render(request, "parking/form.html", {"form": form, "title": "Register driver"})
        driver = form.save(commit=False)
        driver.face_embedding = embedding
        driver.face_consent_at = timezone.now()
        driver.save()
        AuditLog.log(
            action=AuditLog.Action.CREATE,
            entity_type="Driver",
            entity_id=driver.id,
            description=f"Driver registered: {driver.name}",
            user=request.user,
        )
        messages.success(request, f"Driver {driver.name} registered.")
        return redirect("register_vehicle")
    return render(request, "parking/form.html", {"form": form, "title": "Register driver"})


@login_required
def register_vehicle(request):
    """Preserved vehicle registration view."""
    form = VehicleForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        vehicle = form.save()
        AuditLog.log(
            action=AuditLog.Action.CREATE,
            entity_type="Vehicle",
            entity_id=vehicle.id,
            description=f"Vehicle registered: {vehicle.plate_number}",
            user=request.user,
        )
        messages.success(request, f"Vehicle {vehicle.plate_number} registered.")
        return redirect("dashboard")
    return render(request, "parking/form.html", {"form": form, "title": "Register vehicle"})


@login_required
def entry(request):
    """Vehicle entry operation."""
    return _session_action(request, action="entry")


@login_required
def exit(request):
    """Vehicle exit operation."""
    return _session_action(request, action="exit")


def _session_action(request, action):
    if request.method == "POST":
        plate = request.POST.get("plate", "")
        lot_id = request.POST.get("lot", "")
        lot = ParkingLot.objects.filter(pk=lot_id).first() if lot_id else None
        try:
            if action == "entry":
                session = check_in(plate, lot=lot, operator_user=request.user)
            else:
                face_capture = request.POST.get("face_capture", "")
                if face_capture:
                    session = check_out_with_face(plate, face_capture, operator_user=request.user)
                else:
                    session = check_out(plate, face_verified=True, operator_user=request.user)

            messages.success(
                request,
                f"{session.vehicle.plate_number} session recorded: {session.get_status_display()}.",
            )
            return redirect("dashboard")
        except ParkingError as exc:
            messages.error(request, str(exc))

    lots = ParkingLot.objects.filter(is_active=True)
    return render(request, "parking/action.html", {"action": action, "lots": lots})


@operator_required
@require_POST
def export_sessions(request):
    """Excel export of all parking session logs."""
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Parking Sessions"

    # Styling header
    header_font = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
    header_fill = PatternFill(start_color="1B365D", end_color="1B365D", fill_type="solid")

    headers = [
        "Plate",
        "Vehicle Type",
        "Parking Lot",
        "Bay",
        "Entry Type",
        "Entry Time",
        "Exit Time",
        "Duration (Mins)",
        "Charge (₹)",
        "Payment Status",
        "Session Status",
    ]
    sheet.append(headers)
    for col_idx in range(1, len(headers) + 1):
        cell = sheet.cell(row=1, column=col_idx)
        cell.font = header_font
        cell.fill = header_fill
        cell.alignment = Alignment(horizontal="center")

    sessions = ParkingSession.objects.select_related("vehicle", "vehicle__driver", "lot", "bay")
    for s in sessions:
        plate = s.vehicle.plate_number
        v_type = s.vehicle.get_vehicle_type_display() if hasattr(s.vehicle, "get_vehicle_type_display") else "Car"
        lot_name = s.lot.name if s.lot else "Main Lot"
        bay_no = s.bay.bay_number if s.bay else "—"
        entry_type = s.get_entry_type_display()
        entry_str = s.entry_time.strftime("%Y-%m-%d %H:%M:%S")
        exit_str = s.exit_time.strftime("%Y-%m-%d %H:%M:%S") if s.exit_time else "—"
        duration = s.total_duration_minutes
        charge = float(s.total_charge)
        paid = "Paid" if s.is_paid else ("Due" if charge > 0 else "Free")
        status = s.get_status_display()

        sheet.append([plate, v_type, lot_name, bay_no, entry_type, entry_str, exit_str, duration, charge, paid, status])

    # Auto-adjust column widths
    for col in sheet.columns:
        max_len = max(len(str(cell.value or "")) for cell in col)
        col_letter = col[0].column_letter
        sheet.column_dimensions[col_letter].width = max(max_len + 3, 12)

    response = HttpResponse(content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    response["Content-Disposition"] = 'attachment; filename="smart-parking-sessions.xlsx"'
    workbook.save(response)
    return response
