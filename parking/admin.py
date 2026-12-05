from django.contrib import admin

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


admin.site.site_header = "Parkwise Operations"
admin.site.site_title = "Parkwise Admin"
admin.site.index_title = "Operations console"


@admin.register(UserProfile)
class UserProfileAdmin(admin.ModelAdmin):
    list_display = ("user", "role", "phone", "created_at")
    list_filter = ("role",)
    search_fields = ("user__username", "user__email", "phone")


class ParkingBayInline(admin.TabularInline):
    model = ParkingBay
    extra = 0
    fields = ("bay_number", "bay_type", "status", "floor", "is_active")


class ParkingTariffInline(admin.TabularInline):
    model = ParkingTariff
    extra = 0


@admin.register(ParkingLot)
class ParkingLotAdmin(admin.ModelAdmin):
    list_display = ("name", "code", "total_capacity", "open_time", "close_time", "is_24_7", "is_active")
    list_filter = ("is_24_7", "is_active")
    search_fields = ("name", "code", "address")
    inlines = [ParkingBayInline, ParkingTariffInline]


@admin.register(ParkingTariff)
class ParkingTariffAdmin(admin.ModelAdmin):
    list_display = ("lot", "vehicle_type", "base_rate", "hourly_rate", "grace_period_minutes", "max_daily_cap", "is_active")
    list_filter = ("lot", "vehicle_type", "is_active")


@admin.register(ParkingBay)
class ParkingBayAdmin(admin.ModelAdmin):
    list_display = ("lot", "bay_number", "bay_type", "status", "floor", "is_active")
    list_filter = ("lot", "bay_type", "status", "is_active")
    search_fields = ("bay_number", "lot__name", "lot__code")


@admin.register(Driver)
class DriverAdmin(admin.ModelAdmin):
    list_display = ("name", "phone", "email", "face_consent_at", "created_at")
    search_fields = ("name", "phone", "email")


@admin.register(Vehicle)
class VehicleAdmin(admin.ModelAdmin):
    list_display = ("plate_number", "vehicle_type", "make_model", "color", "user", "driver")
    list_filter = ("vehicle_type",)
    search_fields = ("plate_number", "make_model", "user__username", "driver__name")


@admin.register(Reservation)
class ReservationAdmin(admin.ModelAdmin):
    list_display = ("reservation_code", "user", "vehicle", "lot", "bay", "start_time", "end_time", "status", "estimated_charge")
    list_filter = ("status", "lot")
    search_fields = ("reservation_code", "vehicle__plate_number", "user__username")


@admin.register(ParkingSession)
class ParkingSessionAdmin(admin.ModelAdmin):
    list_display = ("vehicle", "lot", "bay", "entry_type", "entry_time", "exit_time", "status", "total_charge", "is_paid")
    list_filter = ("status", "entry_type", "lot", "is_paid")
    search_fields = ("vehicle__plate_number", "bay__bay_number")


@admin.register(Payment)
class PaymentAdmin(admin.ModelAdmin):
    list_display = ("receipt_number", "transaction_id", "user", "amount", "payment_method", "status", "paid_at")
    list_filter = ("status", "payment_method")
    search_fields = ("receipt_number", "transaction_id", "user__username", "payment_reference")


@admin.register(EntryExitLog)
class EntryExitLogAdmin(admin.ModelAdmin):
    list_display = ("action", "vehicle", "lot", "bay", "timestamp", "gate_name", "verification_method")
    list_filter = ("action", "lot", "verification_method")
    search_fields = ("vehicle__plate_number", "gate_name")


@admin.register(ParkingViolation)
class ParkingViolationAdmin(admin.ModelAdmin):
    list_display = ("violation_number", "vehicle", "violation_type", "fine_amount", "status", "issued_at")
    list_filter = ("violation_type", "status")
    search_fields = ("violation_number", "vehicle__plate_number")


@admin.register(AuditLog)
class AuditLogAdmin(admin.ModelAdmin):
    list_display = ("timestamp", "action", "entity_type", "entity_id", "user", "ip_address")
    list_filter = ("action", "entity_type")
    search_fields = ("entity_type", "entity_id", "description", "user__username")


@admin.register(Incident)
class IncidentAdmin(admin.ModelAdmin):
    list_display = ("incident_type", "vehicle", "created_at", "resolved")
    list_filter = ("incident_type", "resolved")
    search_fields = ("description", "vehicle__plate_number")
