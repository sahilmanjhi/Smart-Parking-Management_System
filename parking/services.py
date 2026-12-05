"""Business operations for smart parking management, reservations, entry/exit, billing, and payments."""
import math
import re
from decimal import Decimal

from django.db import IntegrityError, transaction
from django.utils import timezone

from .face_verification import (
    FaceCaptureError,
    FaceVerificationUnavailable,
    extract_face_embedding,
    face_matches,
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
    Vehicle,
)

PLATE_PATTERN = re.compile(r"^[A-Z]{2}[0-9]{1,2}[A-Z]{0,3}[0-9]{1,4}$")


class ParkingError(Exception):
    """A safe, expected parking workflow error suitable for display to an operator or user."""


def normalize_plate(raw_text):
    return re.sub(r"[^A-Z0-9]", "", (raw_text or "").upper())


def is_supported_plate(plate):
    return bool(PLATE_PATTERN.fullmatch(normalize_plate(plate)))


def get_applicable_tariff(lot, vehicle_type=Vehicle.VehicleType.CAR):
    """Returns the most appropriate active tariff for the lot and vehicle type."""
    if not lot:
        return None
    tariff = ParkingTariff.objects.filter(lot=lot, vehicle_type=vehicle_type, is_active=True).first()
    if not tariff:
        tariff = ParkingTariff.objects.filter(lot=lot, is_active=True).first()
    if not tariff:
        # Fallback default tariff values
        class DefaultTariff:
            base_rate = Decimal("20.00")
            hourly_rate = Decimal("30.00")
            grace_period_minutes = 15
            max_daily_cap = Decimal("300.00")
            overstay_penalty_per_hour = Decimal("50.00")
        return DefaultTariff()
    return tariff


def calculate_parking_charge(lot, vehicle_type, entry_time, exit_time=None, reservation=None):
    """Calculates total charges based on tariff, grace period, duration, daily caps, and overstay."""
    if exit_time is None:
        exit_time = timezone.now()
    if exit_time < entry_time:
        raise ParkingError("Exit time cannot precede entry time.")

    duration_seconds = max(0, (exit_time - entry_time).total_seconds())
    duration_minutes = max(1, math.ceil(duration_seconds / 60))

    tariff = get_applicable_tariff(lot, vehicle_type)
    grace_period = tariff.grace_period_minutes if hasattr(tariff, "grace_period_minutes") else 15
    base_rate = tariff.base_rate if hasattr(tariff, "base_rate") else Decimal("20.00")
    hourly_rate = tariff.hourly_rate if hasattr(tariff, "hourly_rate") else Decimal("30.00")
    max_daily_cap = tariff.max_daily_cap if hasattr(tariff, "max_daily_cap") else Decimal("300.00")
    overstay_rate = tariff.overstay_penalty_per_hour if hasattr(tariff, "overstay_penalty_per_hour") else Decimal("50.00")

    if duration_minutes <= grace_period:
        standard_charge = Decimal("0.00")
    else:
        billable_minutes = duration_minutes - grace_period
        hours = max(1, math.ceil(billable_minutes / 60))
        standard_charge = base_rate + (Decimal(hours - 1) * hourly_rate)
        days = max(1, math.ceil(hours / 24))
        max_possible = max_daily_cap * Decimal(days)
        if standard_charge > max_possible:
            standard_charge = max_possible

    penalty = Decimal("0.00")
    overstay_minutes = 0
    if reservation and reservation.end_time and exit_time > reservation.end_time:
        overstay_seconds = (exit_time - reservation.end_time).total_seconds()
        overstay_minutes = math.ceil(overstay_seconds / 60)
        overstay_hours = max(1, math.ceil(overstay_minutes / 60))
        penalty = Decimal(overstay_hours) * overstay_rate

    total_charge = (standard_charge + penalty).quantize(Decimal("0.01"))
    return {
        "duration_minutes": duration_minutes,
        "standard_charge": standard_charge.quantize(Decimal("0.01")),
        "penalty": penalty.quantize(Decimal("0.01")),
        "total_charge": total_charge,
        "overstay_minutes": overstay_minutes,
    }


def estimate_reservation_charge(lot, vehicle_type, start_time, end_time):
    """Calculates anticipated reservation charges."""
    if end_time <= start_time:
        raise ParkingError("Reservation end time must be after start time.")
    result = calculate_parking_charge(lot, vehicle_type, start_time, end_time)
    return result["total_charge"]


def check_bay_availability(bay, start_time, end_time, exclude_reservation_id=None):
    """Checks whether a bay is completely free from conflicting reservations and sessions."""
    if not bay.is_active or bay.status in [ParkingBay.Status.MAINTENANCE, ParkingBay.Status.BLOCKED]:
        return False, "Bay is currently inactive or blocked for maintenance."

    # Check overlapping confirmed/active reservations
    overlapping = Reservation.objects.filter(
        bay=bay,
        status__in=[Reservation.Status.CONFIRMED, Reservation.Status.ACTIVE],
        start_time__lt=end_time,
        end_time__gt=start_time,
    )
    if exclude_reservation_id:
        overlapping = overlapping.exclude(pk=exclude_reservation_id)
    if overlapping.exists():
        return False, f"Bay {bay.bay_number} is already reserved for an overlapping timeframe."

    # Check if bay currently has an active parking session
    if bay.status == ParkingBay.Status.OCCUPIED and start_time <= timezone.now() <= end_time:
        return False, f"Bay {bay.bay_number} is currently occupied."

    return True, "Bay is available."


def create_reservation(user, vehicle, lot, bay, start_time, end_time):
    """Creates a guaranteed conflict-free reservation."""
    if start_time < timezone.now() - timezone.timedelta(minutes=10):
        raise ParkingError("Reservation start time cannot be in the past.")
    if end_time <= start_time:
        raise ParkingError("Reservation end time must be later than start time.")
    if not lot.is_open_at(start_time, end_time):
        raise ParkingError(f"Selected times fall outside operating hours for {lot.name} ({lot.open_time} - {lot.close_time}).")

    with transaction.atomic():
        # Lock bay record
        bay = ParkingBay.objects.select_for_update().get(pk=bay.pk)
        is_avail, reason = check_bay_availability(bay, start_time, end_time)
        if not is_avail:
            raise ParkingError(reason)

        vehicle_type = vehicle.vehicle_type if hasattr(vehicle, "vehicle_type") else Vehicle.VehicleType.CAR
        estimated = estimate_reservation_charge(lot, vehicle_type, start_time, end_time)

        reservation = Reservation.objects.create(
            user=user,
            vehicle=vehicle,
            lot=lot,
            bay=bay,
            start_time=start_time,
            end_time=end_time,
            status=Reservation.Status.CONFIRMED,
            estimated_charge=estimated,
        )

        AuditLog.log(
            action=AuditLog.Action.RESERVATION,
            entity_type="Reservation",
            entity_id=reservation.id,
            description=f"Reservation {reservation.reservation_code} confirmed for {vehicle.plate_number} at bay {bay.bay_number}.",
            user=user,
        )
        return reservation


def cancel_reservation(reservation, user=None, reason="Cancelled by user"):
    """Cancels a reservation and restores bay availability if needed."""
    if reservation.status not in [Reservation.Status.PENDING, Reservation.Status.CONFIRMED]:
        raise ParkingError(f"Cannot cancel reservation with status '{reservation.get_status_display()}'.")

    with transaction.atomic():
        reservation.status = Reservation.Status.CANCELLED
        reservation.cancelled_at = timezone.now()
        reservation.cancellation_reason = reason
        reservation.save(update_fields=["status", "cancelled_at", "cancellation_reason"])

        # If bay was explicitly marked RESERVED, restore to AVAILABLE
        bay = reservation.bay
        if bay and bay.status == ParkingBay.Status.RESERVED:
            # Check if other active reservations exist for this bay right now
            other = Reservation.objects.filter(
                bay=bay,
                status=Reservation.Status.CONFIRMED,
                start_time__lte=timezone.now(),
                end_time__gte=timezone.now(),
            ).exclude(pk=reservation.pk)
            if not other.exists():
                bay.status = ParkingBay.Status.AVAILABLE
                bay.save(update_fields=["status"])

        AuditLog.log(
            action=AuditLog.Action.RESERVATION,
            entity_type="Reservation",
            entity_id=reservation.id,
            description=f"Reservation {reservation.reservation_code} cancelled. Reason: {reason}",
            user=user,
        )
        return reservation


def check_in(raw_plate, lot=None, bay=None, operator_user=None, gate_name="Main Gate"):
    """Starts an active parking session, assigning a bay and recording entry."""
    plate = normalize_plate(raw_plate)
    if not is_supported_plate(plate):
        raise ParkingError("The plate text is not a supported registration format.")

    vehicle = Vehicle.objects.filter(plate_number__iexact=plate).first()
    if vehicle is None:
        Incident.objects.create(incident_type=Incident.Type.UNKNOWN_VEHICLE, description=f"Unregistered plate: {plate}")
        raise ParkingError("No registered vehicle matches that plate. An incident was recorded.")

    now = timezone.now()

    with transaction.atomic():
        vehicle = Vehicle.objects.select_for_update().get(pk=vehicle.pk)
        if ParkingSession.objects.filter(vehicle=vehicle, status=ParkingSession.Status.IN).exists():
            raise ParkingError("This vehicle already has an active parking session.")

        # Check if vehicle has an active confirmed reservation
        reservation = (
            Reservation.objects.select_for_update()
            .filter(
                vehicle=vehicle,
                status=Reservation.Status.CONFIRMED,
                start_time__lte=now + timezone.timedelta(hours=1),
                end_time__gte=now - timezone.timedelta(minutes=30),
            )
            .first()
        )

        assigned_lot = lot
        assigned_bay = bay
        entry_type = ParkingSession.EntryType.WALK_IN

        if reservation:
            assigned_lot = reservation.lot
            assigned_bay = reservation.bay
            entry_type = ParkingSession.EntryType.RESERVATION
            reservation.status = Reservation.Status.ACTIVE
            reservation.save(update_fields=["status"])
        else:
            # Walk-in allocation
            if not assigned_lot:
                assigned_lot = ParkingLot.objects.filter(is_active=True).first()
            if not assigned_lot:
                # Fallback if no lot configured yet
                assigned_lot = None

            if assigned_lot:
                if not assigned_lot.is_open_at(now):
                    raise ParkingError(f"{assigned_lot.name} is currently closed.")

                if not assigned_bay:
                    # Automatically find an available active bay
                    assigned_bay = (
                        ParkingBay.objects.select_for_update()
                        .filter(lot=assigned_lot, is_active=True, status=ParkingBay.Status.AVAILABLE)
                        .first()
                    )
                else:
                    assigned_bay = ParkingBay.objects.select_for_update().get(pk=assigned_bay.pk)

                if assigned_bay and assigned_bay.status != ParkingBay.Status.AVAILABLE:
                    raise ParkingError(f"Bay {assigned_bay.bay_number} is not available.")
                if not assigned_bay and assigned_lot.bays.filter(is_active=True).exists():
                    raise ParkingError(f"Parking Lot '{assigned_lot.name}' is currently at full capacity.")

        # Update bay status to OCCUPIED
        if assigned_bay:
            assigned_bay.status = ParkingBay.Status.OCCUPIED
            assigned_bay.save(update_fields=["status"])

        session = ParkingSession.objects.create(
            vehicle=vehicle,
            lot=assigned_lot,
            bay=assigned_bay,
            reservation=reservation,
            user=vehicle.user,
            entry_type=entry_type,
            entry_time=now,
            status=ParkingSession.Status.IN,
        )

        EntryExitLog.objects.create(
            vehicle=vehicle,
            lot=assigned_lot,
            bay=assigned_bay,
            session=session,
            action=EntryExitLog.Action.ENTRY,
            gate_name=gate_name,
            recorded_by=operator_user,
            notes=f"Entry recorded via {entry_type}.",
        )

        AuditLog.log(
            action=AuditLog.Action.ENTRY,
            entity_type="ParkingSession",
            entity_id=session.id,
            description=f"Vehicle {vehicle.plate_number} entered lot '{assigned_lot}' at bay '{assigned_bay}'.",
            user=operator_user,
        )

        return session


def check_out(raw_plate, face_verified=False, operator_user=None, gate_name="Main Gate"):
    """Completes an active parking session, computes total charge, releases bay, and logs exit."""
    plate = normalize_plate(raw_plate)
    if not is_supported_plate(plate):
        raise ParkingError("The plate text is not a supported registration format.")

    vehicle = Vehicle.objects.filter(plate_number__iexact=plate).first()
    if vehicle is None:
        Incident.objects.create(incident_type=Incident.Type.UNKNOWN_VEHICLE, description=f"Exit attempt for unregistered plate: {plate}")
        raise ParkingError("No registered vehicle matches that plate. An incident was recorded.")

    session = ParkingSession.objects.filter(vehicle=vehicle, status=ParkingSession.Status.IN).first()
    if session is None:
        raise ParkingError("There is no active parking session for this vehicle.")

    # Driver verification check if driver exists and requires verification
    if not face_verified and vehicle.driver and vehicle.driver.face_embedding:
        Incident.objects.create(
            vehicle=vehicle,
            incident_type=Incident.Type.FACE_MISMATCH,
            description="Exit was not completed because driver verification was not confirmed.",
        )
        raise ParkingError("Driver verification is required before exit can be completed.")

    now = timezone.now()

    with transaction.atomic():
        session = ParkingSession.objects.select_for_update().get(pk=session.pk, status=ParkingSession.Status.IN)
        lot = session.lot
        bay = session.bay
        vehicle_type = vehicle.vehicle_type if hasattr(vehicle, "vehicle_type") else Vehicle.VehicleType.CAR

        # Calculate charges
        billing = calculate_parking_charge(
            lot=lot,
            vehicle_type=vehicle_type,
            entry_time=session.entry_time,
            exit_time=now,
            reservation=session.reservation,
        )

        session.exit_time = now
        session.status = ParkingSession.Status.OUT
        session.total_duration_minutes = billing["duration_minutes"]
        session.total_charge = billing["total_charge"]
        session.save(update_fields=["status", "exit_time", "total_duration_minutes", "total_charge"])

        # Release bay
        if bay:
            bay = ParkingBay.objects.select_for_update().get(pk=bay.pk)
            bay.status = ParkingBay.Status.AVAILABLE
            bay.save(update_fields=["status"])

        # Update reservation status if present
        if session.reservation:
            session.reservation.status = Reservation.Status.COMPLETED
            session.reservation.save(update_fields=["status"])

        # Check if overstay violation should be issued
        if billing["overstay_minutes"] > 15:
            ParkingViolation.objects.create(
                vehicle=vehicle,
                lot=lot,
                bay=bay,
                session=session,
                violation_type=ParkingViolation.ViolationType.OVERSTAY,
                fine_amount=billing["penalty"],
                description=f"Vehicle exceeded reservation window by {billing['overstay_minutes']} minutes.",
            )

        EntryExitLog.objects.create(
            vehicle=vehicle,
            lot=lot,
            bay=bay,
            session=session,
            action=EntryExitLog.Action.EXIT,
            gate_name=gate_name,
            recorded_by=operator_user,
            notes=f"Exit completed. Charge: ₹{billing['total_charge']}.",
        )

        AuditLog.log(
            action=AuditLog.Action.EXIT,
            entity_type="ParkingSession",
            entity_id=session.id,
            description=f"Vehicle {vehicle.plate_number} exited. Duration: {billing['duration_minutes']}m, Total: ₹{billing['total_charge']}.",
            user=operator_user,
        )

        return session


def check_out_with_face(raw_plate, face_capture, operator_user=None, gate_name="Main Gate"):
    """Face-verified check out maintaining backward compatibility."""
    plate = normalize_plate(raw_plate)
    if not is_supported_plate(plate):
        raise ParkingError("The plate text is not a supported registration format.")

    vehicle = Vehicle.objects.select_related("driver").filter(plate_number__iexact=plate).first()
    if vehicle is None:
        Incident.objects.create(
            incident_type=Incident.Type.UNKNOWN_VEHICLE,
            description=f"Exit attempt for unregistered plate: {plate}",
        )
        raise ParkingError("No registered vehicle matches that plate. An incident was recorded.")

    session = ParkingSession.objects.filter(vehicle=vehicle, status=ParkingSession.Status.IN).first()
    if session is None:
        raise ParkingError("There is no active parking session for this vehicle.")

    if not vehicle.driver or not vehicle.driver.face_embedding:
        raise ParkingError("This driver has no enrolled face. Re-register the driver with their consent.")
    if not face_capture:
        raise ParkingError("Capture a face with the camera before verifying exit.")

    try:
        candidate = extract_face_embedding(face_capture)
        matched, _similarity = face_matches(vehicle.driver.face_embedding, candidate)
    except FaceCaptureError as exc:
        Incident.objects.create(
            vehicle=vehicle,
            incident_type=Incident.Type.FACE_MISMATCH,
            description=f"Exit verification failed: {exc}",
        )
        raise ParkingError(str(exc)) from exc
    except FaceVerificationUnavailable as exc:
        raise ParkingError(str(exc)) from exc

    if not matched:
        Incident.objects.create(
            vehicle=vehicle,
            incident_type=Incident.Type.FACE_MISMATCH,
            description="Exit was not completed because the face did not match the enrolled driver.",
        )
        raise ParkingError("The camera face did not match the enrolled driver. An incident was recorded.")

    return check_out(plate, face_verified=True, operator_user=operator_user, gate_name=gate_name)


def process_payment(session=None, reservation=None, user=None, amount=None, payment_method="UPI", payment_reference="", operator_user=None):
    """Processes and records a payment matching the required charge."""
    target_amount = Decimal("0.00")
    if session:
        target_amount = session.total_charge
    elif reservation:
        target_amount = reservation.estimated_charge

    if amount is None:
        amount = target_amount
    else:
        amount = Decimal(str(amount))

    if amount < target_amount:
        raise ParkingError(f"Payment amount ₹{amount} does not match the total due ₹{target_amount}.")

    with transaction.atomic():
        payment = Payment.objects.create(
            session=session,
            reservation=reservation,
            user=user or (session.user if session else (reservation.user if reservation else None)),
            amount=amount,
            payment_method=payment_method,
            payment_reference=payment_reference,
            status=Payment.Status.COMPLETED,
        )

        if session:
            session.is_paid = True
            session.save(update_fields=["is_paid"])

        AuditLog.log(
            action=AuditLog.Action.PAYMENT,
            entity_type="Payment",
            entity_id=payment.id,
            description=f"Payment {payment.receipt_number} of ₹{amount} received via {payment.get_payment_method_display()}.",
            user=user or operator_user,
        )

        return payment


def block_bay(bay, reason="Maintenance", operator_user=None):
    """Blocks a parking bay for maintenance or special use."""
    if bay.status == ParkingBay.Status.OCCUPIED:
        raise ParkingError(f"Cannot block Bay {bay.bay_number} while it is currently occupied.")

    bay.status = ParkingBay.Status.MAINTENANCE
    bay.notes = reason
    bay.save(update_fields=["status", "notes"])

    AuditLog.log(
        action=AuditLog.Action.STATUS_CHANGE,
        entity_type="ParkingBay",
        entity_id=bay.id,
        description=f"Bay {bay.bay_number} marked as Under Maintenance. Reason: {reason}",
        user=operator_user,
    )
    return bay


def unblock_bay(bay, operator_user=None):
    """Re-enables a parking bay to available status."""
    bay.status = ParkingBay.Status.AVAILABLE
    bay.notes = ""
    bay.save(update_fields=["status", "notes"])

    AuditLog.log(
        action=AuditLog.Action.STATUS_CHANGE,
        entity_type="ParkingBay",
        entity_id=bay.id,
        description=f"Bay {bay.bay_number} released and is now Available.",
        user=operator_user,
    )
    return bay
