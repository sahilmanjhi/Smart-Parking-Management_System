import re
import uuid
from decimal import Decimal

from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.core.validators import RegexValidator
from django.db import models
from django.db.models.signals import post_save
from django.dispatch import receiver
from django.utils import timezone


plate_validator = RegexValidator(
    regex=r"^[A-Z]{2}[0-9]{1,2}[A-Z]{0,3}[0-9]{1,4}$",
    message="Enter a supported Indian registration number, for example MP07AB1234.",
)


class UserProfile(models.Model):
    class Role(models.TextChoices):
        ADMIN = "ADMIN", "Administrator"
        OPERATOR = "OPERATOR", "Parking Operator"
        CUSTOMER = "CUSTOMER", "Customer"

    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name="profile")
    role = models.CharField(max_length=20, choices=Role.choices, default=Role.CUSTOMER)
    phone = models.CharField(max_length=20, blank=True)
    address = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.user.username} ({self.get_role_display()})"

    @property
    def is_admin(self):
        return self.role == self.Role.ADMIN or self.user.is_superuser

    @property
    def is_operator_or_admin(self):
        return self.role in [self.Role.ADMIN, self.Role.OPERATOR] or self.user.is_staff or self.user.is_superuser


@receiver(post_save, sender=User)
def create_or_sync_user_profile(sender, instance, created, **kwargs):
    if created:
        role = UserProfile.Role.ADMIN if (instance.is_superuser or instance.is_staff) else UserProfile.Role.OPERATOR
        UserProfile.objects.get_or_create(user=instance, defaults={"role": role})


class ParkingLot(models.Model):
    name = models.CharField(max_length=120, unique=True)
    code = models.CharField(max_length=20, unique=True)
    address = models.CharField(max_length=255)
    total_capacity = models.PositiveIntegerField(default=50)
    open_time = models.TimeField(default="06:00:00")
    close_time = models.TimeField(default="23:00:00")
    is_24_7 = models.BooleanField(default=True)
    is_active = models.BooleanField(default=True)
    latitude = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True)
    longitude = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return f"{self.name} ({self.code})"

    def available_bays_count(self):
        return self.bays.filter(is_active=True, status=ParkingBay.Status.AVAILABLE).count()

    def occupied_bays_count(self):
        return self.bays.filter(is_active=True, status=ParkingBay.Status.OCCUPIED).count()

    def reserved_bays_count(self):
        return self.bays.filter(is_active=True, status=ParkingBay.Status.RESERVED).count()

    def blocked_bays_count(self):
        return self.bays.filter(
            is_active=True,
            status__in=[ParkingBay.Status.MAINTENANCE, ParkingBay.Status.BLOCKED],
        ).count()

    def occupancy_rate(self):
        total = self.bays.filter(is_active=True).count()
        if total == 0:
            return 0.0
        occupied = self.occupied_bays_count()
        return round((occupied / total) * 100, 1)

    def is_open_at(self, dt_start, dt_end=None):
        if self.is_24_7:
            return True
        start_time = dt_start.time() if hasattr(dt_start, "time") else dt_start
        if dt_end:
            end_time = dt_end.time() if hasattr(dt_end, "time") else dt_end
            return self.open_time <= start_time and end_time <= self.close_time
        return self.open_time <= start_time <= self.close_time


class ParkingTariff(models.Model):
    class VehicleType(models.TextChoices):
        CAR = "CAR", "Car / Sedan"
        SUV = "SUV", "SUV / Crossover"
        MOTORCYCLE = "MOTORCYCLE", "Two Wheeler / Motorcycle"
        EV = "EV", "Electric Vehicle"
        TRUCK = "TRUCK", "Van / Commercial"

    lot = models.ForeignKey(ParkingLot, on_delete=models.CASCADE, related_name="tariffs")
    vehicle_type = models.CharField(max_length=20, choices=VehicleType.choices, default=VehicleType.CAR)
    name = models.CharField(max_length=100, default="Standard Tariff")
    base_rate = models.DecimalField(max_digits=8, decimal_places=2, default=Decimal("20.00"), help_text="Initial base fee")
    hourly_rate = models.DecimalField(max_digits=8, decimal_places=2, default=Decimal("30.00"), help_text="Fee per hour")
    grace_period_minutes = models.PositiveIntegerField(default=15, help_text="Minutes free of charge at entry")
    max_daily_cap = models.DecimalField(max_digits=8, decimal_places=2, default=Decimal("300.00"), help_text="Max charge per 24 hours")
    overstay_penalty_per_hour = models.DecimalField(max_digits=8, decimal_places=2, default=Decimal("50.00"))
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["lot", "vehicle_type"]
        unique_together = ("lot", "vehicle_type")

    def __str__(self):
        return f"{self.lot.code} - {self.get_vehicle_type_display()} (₹{self.hourly_rate}/hr)"


class ParkingBay(models.Model):
    class BayType(models.TextChoices):
        STANDARD = "STANDARD", "Standard"
        COMPACT = "COMPACT", "Compact"
        EV_CHARGING = "EV_CHARGING", "EV Charging"
        HANDICAPPED = "HANDICAPPED", "Handicapped Accessible"
        VIP = "VIP", "VIP / Reserved"
        MOTORCYCLE = "MOTORCYCLE", "Motorcycle"

    class Status(models.TextChoices):
        AVAILABLE = "AVAILABLE", "Available"
        RESERVED = "RESERVED", "Reserved"
        OCCUPIED = "OCCUPIED", "Occupied"
        MAINTENANCE = "MAINTENANCE", "Under Maintenance"
        BLOCKED = "BLOCKED", "Blocked"

    lot = models.ForeignKey(ParkingLot, on_delete=models.CASCADE, related_name="bays")
    bay_number = models.CharField(max_length=20)
    bay_type = models.CharField(max_length=20, choices=BayType.choices, default=BayType.STANDARD)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.AVAILABLE)
    is_active = models.BooleanField(default=True)
    floor = models.CharField(max_length=20, default="Ground")
    notes = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["lot", "bay_number"]
        constraints = [
            models.UniqueConstraint(fields=["lot", "bay_number"], name="unique_bay_per_lot")
        ]

    def __str__(self):
        return f"{self.lot.code}-{self.bay_number} ({self.get_bay_type_display()})"

    @property
    def is_usable(self):
        return self.is_active and self.status == self.Status.AVAILABLE


class Driver(models.Model):
    user = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name="driver_profiles")
    name = models.CharField(max_length=120)
    phone = models.CharField(max_length=20, blank=True)
    email = models.EmailField(blank=True)
    photo = models.ImageField(upload_to="drivers/", blank=True)
    face_embedding = models.JSONField(blank=True, null=True, editable=False)
    face_consent_at = models.DateTimeField(blank=True, null=True, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.name


class Vehicle(models.Model):
    class VehicleType(models.TextChoices):
        CAR = "CAR", "Car / Sedan"
        SUV = "SUV", "SUV / Crossover"
        MOTORCYCLE = "MOTORCYCLE", "Two Wheeler / Motorcycle"
        EV = "EV", "Electric Vehicle"
        TRUCK = "TRUCK", "Van / Commercial"

    plate_number = models.CharField(max_length=15, unique=True, validators=[plate_validator])
    make_model = models.CharField(max_length=100, blank=True)
    color = models.CharField(max_length=40, blank=True)
    vehicle_type = models.CharField(max_length=20, choices=VehicleType.choices, default=VehicleType.CAR)
    user = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name="vehicles")
    driver = models.ForeignKey(Driver, on_delete=models.PROTECT, related_name="vehicles", null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def save(self, *args, **kwargs):
        self.plate_number = self.plate_number.upper().replace(" ", "").replace("-", "")
        super().save(*args, **kwargs)

    def __str__(self):
        return self.plate_number


class Reservation(models.Model):
    class Status(models.TextChoices):
        PENDING = "PENDING", "Pending Payment"
        CONFIRMED = "CONFIRMED", "Confirmed"
        ACTIVE = "ACTIVE", "Active (Parked)"
        COMPLETED = "COMPLETED", "Completed"
        CANCELLED = "CANCELLED", "Cancelled"
        EXPIRED = "EXPIRED", "Expired"

    reservation_code = models.CharField(max_length=24, unique=True, editable=False)
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="reservations")
    vehicle = models.ForeignKey(Vehicle, on_delete=models.PROTECT, related_name="reservations")
    lot = models.ForeignKey(ParkingLot, on_delete=models.PROTECT, related_name="reservations")
    bay = models.ForeignKey(ParkingBay, on_delete=models.PROTECT, related_name="reservations")
    start_time = models.DateTimeField()
    end_time = models.DateTimeField()
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.CONFIRMED)
    estimated_charge = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal("0.00"))
    created_at = models.DateTimeField(auto_now_add=True)
    cancelled_at = models.DateTimeField(null=True, blank=True)
    cancellation_reason = models.CharField(max_length=255, blank=True)

    class Meta:
        ordering = ["-start_time"]

    def __str__(self):
        return f"{self.reservation_code} - {self.vehicle.plate_number} ({self.get_status_display()})"

    def save(self, *args, **kwargs):
        if not self.reservation_code:
            self.reservation_code = "RES-" + uuid.uuid4().hex[:8].upper()
        super().save(*args, **kwargs)

    def clean(self):
        if self.start_time and self.end_time:
            if self.start_time >= self.end_time:
                raise ValidationError("Reservation end time must be after start time.")
            if not self.lot.is_open_at(self.start_time, self.end_time):
                raise ValidationError("Reservation times must fall within the lot's operating hours.")
            overlapping = Reservation.objects.filter(
                bay=self.bay,
                status__in=[Reservation.Status.CONFIRMED, Reservation.Status.ACTIVE],
                start_time__lt=self.end_time,
                end_time__gt=self.start_time,
            )
            if self.pk:
                overlapping = overlapping.exclude(pk=self.pk)
            if overlapping.exists():
                raise ValidationError(f"Parking Bay {self.bay.bay_number} is already reserved during this time window.")


class ParkingSession(models.Model):
    class Status(models.TextChoices):
        IN = "IN", "Inside"
        OUT = "OUT", "Exited"
        OVERSTAY = "OVERSTAY", "Overstayed"

    class EntryType(models.TextChoices):
        WALK_IN = "WALK_IN", "Walk-In"
        RESERVATION = "RESERVATION", "Reservation"
        PERMIT = "PERMIT", "Permit"

    vehicle = models.ForeignKey(Vehicle, on_delete=models.PROTECT, related_name="sessions")
    lot = models.ForeignKey(ParkingLot, on_delete=models.PROTECT, related_name="sessions", null=True, blank=True)
    bay = models.ForeignKey(ParkingBay, on_delete=models.SET_NULL, related_name="sessions", null=True, blank=True)
    reservation = models.ForeignKey(Reservation, on_delete=models.SET_NULL, related_name="sessions", null=True, blank=True)
    user = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name="parking_sessions")
    entry_type = models.CharField(max_length=20, choices=EntryType.choices, default=EntryType.WALK_IN)
    entry_time = models.DateTimeField(default=timezone.now)
    exit_time = models.DateTimeField(blank=True, null=True)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.IN)
    total_duration_minutes = models.PositiveIntegerField(default=0)
    total_charge = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal("0.00"))
    is_paid = models.BooleanField(default=False)

    class Meta:
        ordering = ["-entry_time"]
        constraints = [
            models.UniqueConstraint(
                fields=["vehicle"], condition=models.Q(status="IN"), name="one_active_session_per_vehicle"
            ),
            models.UniqueConstraint(
                fields=["bay"],
                condition=models.Q(status="IN") & models.Q(bay__isnull=False),
                name="one_active_session_per_bay",
            ),
        ]

    def __str__(self):
        bay_str = f" @ {self.bay.bay_number}" if self.bay else ""
        return f"{self.vehicle.plate_number}{bay_str} - {self.get_status_display()}"


class Payment(models.Model):
    class PaymentMethod(models.TextChoices):
        UPI = "UPI", "UPI / QR"
        CREDIT_CARD = "CARD", "Credit / Debit Card"
        NET_BANKING = "NET_BANKING", "Net Banking"
        CASH = "CASH", "Cash (Counter)"
        WALLET = "WALLET", "Digital Wallet"

    class Status(models.TextChoices):
        PENDING = "PENDING", "Pending"
        COMPLETED = "COMPLETED", "Completed"
        FAILED = "FAILED", "Failed"
        REFUNDED = "REFUNDED", "Refunded"

    transaction_id = models.CharField(max_length=40, unique=True, editable=False)
    receipt_number = models.CharField(max_length=40, unique=True, editable=False)
    payment_reference = models.CharField(max_length=100, blank=True)
    session = models.ForeignKey(ParkingSession, on_delete=models.SET_NULL, null=True, blank=True, related_name="payments")
    reservation = models.ForeignKey(Reservation, on_delete=models.SET_NULL, null=True, blank=True, related_name="payments")
    user = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name="payments")
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    payment_method = models.CharField(max_length=20, choices=PaymentMethod.choices, default=PaymentMethod.UPI)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.COMPLETED)
    paid_at = models.DateTimeField(default=timezone.now)
    notes = models.TextField(blank=True)

    class Meta:
        ordering = ["-paid_at"]

    def save(self, *args, **kwargs):
        if not self.transaction_id:
            self.transaction_id = f"TXN-{timezone.now():%Y%m%d}-{uuid.uuid4().hex[:8].upper()}"
        if not self.receipt_number:
            self.receipt_number = f"REC-{timezone.now():%Y%m%d}-{uuid.uuid4().hex[:6].upper()}"
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.receipt_number} - ₹{self.amount} ({self.get_status_display()})"


class EntryExitLog(models.Model):
    class Action(models.TextChoices):
        ENTRY = "ENTRY", "Vehicle Entry"
        EXIT = "EXIT", "Vehicle Exit"

    vehicle = models.ForeignKey(Vehicle, on_delete=models.PROTECT, related_name="entry_exit_logs")
    lot = models.ForeignKey(ParkingLot, on_delete=models.PROTECT, related_name="entry_exit_logs", null=True, blank=True)
    bay = models.ForeignKey(ParkingBay, on_delete=models.SET_NULL, related_name="entry_exit_logs", null=True, blank=True)
    session = models.ForeignKey(ParkingSession, on_delete=models.SET_NULL, related_name="logs", null=True, blank=True)
    action = models.CharField(max_length=10, choices=Action.choices)
    timestamp = models.DateTimeField(default=timezone.now)
    verification_method = models.CharField(max_length=40, default="LICENSE_PLATE")
    gate_name = models.CharField(max_length=50, default="Main Gate")
    recorded_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True)
    notes = models.CharField(max_length=255, blank=True)

    class Meta:
        ordering = ["-timestamp"]

    def __str__(self):
        return f"{self.get_action_display()} - {self.vehicle.plate_number} at {self.timestamp:%Y-%m-%d %H:%M}"


class ParkingViolation(models.Model):
    class ViolationType(models.TextChoices):
        OVERSTAY = "OVERSTAY", "Reservation / Parking Overstay"
        UNAUTHORIZED_PARKING = "UNAUTHORIZED_PARKING", "Unauthorized Parking"
        WRONG_BAY = "WRONG_BAY", "Parked in Wrong Bay"
        UNPAID_EXIT = "UNPAID_EXIT", "Attempted Unpaid Exit"
        BLOCKED_ACCESS = "BLOCKED_ACCESS", "Blocked Driveway / Emergency Exit"

    class Status(models.TextChoices):
        ISSUED = "ISSUED", "Violation Issued"
        PAID = "PAID", "Penalty Paid"
        WAIVED = "WAIVED", "Waived by Admin"

    violation_number = models.CharField(max_length=32, unique=True, editable=False)
    vehicle = models.ForeignKey(Vehicle, on_delete=models.PROTECT, related_name="violations")
    lot = models.ForeignKey(ParkingLot, on_delete=models.PROTECT, related_name="violations", null=True, blank=True)
    bay = models.ForeignKey(ParkingBay, on_delete=models.SET_NULL, null=True, blank=True, related_name="violations")
    session = models.ForeignKey(ParkingSession, on_delete=models.SET_NULL, null=True, blank=True, related_name="violations")
    violation_type = models.CharField(max_length=40, choices=ViolationType.choices)
    fine_amount = models.DecimalField(max_digits=8, decimal_places=2, default=Decimal("500.00"))
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.ISSUED)
    description = models.TextField(blank=True)
    issued_at = models.DateTimeField(default=timezone.now)
    resolved_at = models.DateTimeField(null=True, blank=True)
    resolved_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name="resolved_violations")

    class Meta:
        ordering = ["-issued_at"]

    def save(self, *args, **kwargs):
        if not self.violation_number:
            self.violation_number = f"VIO-{timezone.now():%Y%m%d}-{uuid.uuid4().hex[:6].upper()}"
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.violation_number} - {self.vehicle.plate_number} (₹{self.fine_amount})"


class AuditLog(models.Model):
    class Action(models.TextChoices):
        CREATE = "CREATE", "Created"
        UPDATE = "UPDATE", "Updated"
        DELETE = "DELETE", "Deleted"
        STATUS_CHANGE = "STATUS_CHANGE", "Status Change"
        ENTRY = "ENTRY", "Vehicle Entry"
        EXIT = "EXIT", "Vehicle Exit"
        PAYMENT = "PAYMENT", "Payment Processed"
        VIOLATION = "VIOLATION", "Violation Issued"
        RESERVATION = "RESERVATION", "Reservation Action"

    user = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name="audit_logs")
    action = models.CharField(max_length=30, choices=Action.choices)
    entity_type = models.CharField(max_length=50)
    entity_id = models.CharField(max_length=50, blank=True)
    description = models.TextField()
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    timestamp = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-timestamp"]

    def __str__(self):
        user_str = self.user.username if self.user else "System"
        return f"[{self.timestamp:%Y-%m-%d %H:%M:%S}] {user_str} - {self.get_action_display()} {self.entity_type}"

    @classmethod
    def log(cls, action, entity_type, entity_id="", description="", user=None, ip_address=None):
        return cls.objects.create(
            user=user if (user and user.is_authenticated) else None,
            action=action,
            entity_type=entity_type,
            entity_id=str(entity_id),
            description=description,
            ip_address=ip_address,
        )


class Incident(models.Model):
    class Type(models.TextChoices):
        UNKNOWN_VEHICLE = "UNKNOWN_VEHICLE", "Unknown vehicle"
        FACE_MISMATCH = "FACE_MISMATCH", "Face verification failed"
        PLATE_UNREADABLE = "PLATE_UNREADABLE", "Plate could not be read"

    vehicle = models.ForeignKey(Vehicle, on_delete=models.SET_NULL, blank=True, null=True, related_name="incidents")
    incident_type = models.CharField(max_length=32, choices=Type.choices)
    description = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    resolved = models.BooleanField(default=False)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.get_incident_type_display()} at {self.created_at:%Y-%m-%d %H:%M}"
