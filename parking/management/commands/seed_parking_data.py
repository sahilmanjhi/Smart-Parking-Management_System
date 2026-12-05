from decimal import Decimal

from django.contrib.auth.models import User
from django.core.management.base import BaseCommand
from django.utils import timezone

from parking.models import (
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


class Command(BaseCommand):
    help = "Seeds initial realistic relational data for the Smart Parking Management System."

    def handle(self, *args, **options):
        self.stdout.write("Seeding Smart Parking data...")

        # 1. Users
        admin_user, _ = User.objects.get_or_create(username="admin", defaults={"email": "admin@parkwise.local", "is_staff": True, "is_superuser": True})
        admin_user.set_password("admin123")
        admin_user.save()
        admin_prof, _ = UserProfile.objects.get_or_create(user=admin_user)
        admin_prof.role = UserProfile.Role.ADMIN
        admin_prof.save()

        operator_user, _ = User.objects.get_or_create(username="operator", defaults={"email": "operator@parkwise.local", "is_staff": True})
        operator_user.set_password("operator123")
        operator_user.save()
        op_prof, _ = UserProfile.objects.get_or_create(user=operator_user)
        op_prof.role = UserProfile.Role.OPERATOR
        op_prof.save()

        customer1, _ = User.objects.get_or_create(username="rahul_sharma", defaults={"email": "rahul@example.com", "first_name": "Rahul", "last_name": "Sharma"})
        customer1.set_password("customer123")
        customer1.save()
        c1_prof, _ = UserProfile.objects.get_or_create(user=customer1)
        c1_prof.role = UserProfile.Role.CUSTOMER
        c1_prof.phone = "+91 98765 43210"
        c1_prof.save()

        customer2, _ = User.objects.get_or_create(username="priya_patel", defaults={"email": "priya@example.com", "first_name": "Priya", "last_name": "Patel"})
        customer2.set_password("customer123")
        customer2.save()
        c2_prof, _ = UserProfile.objects.get_or_create(user=customer2)
        c2_prof.role = UserProfile.Role.CUSTOMER
        c2_prof.phone = "+91 91234 56789"
        c2_prof.save()

        # 2. Parking Lots
        metro_lot, _ = ParkingLot.objects.get_or_create(
            code="LOT-METRO",
            defaults={
                "name": "Metro Central Parking Complex",
                "address": "104 MG Road, Metro Central District",
                "total_capacity": 20,
                "is_24_7": True,
                "is_active": True,
            },
        )

        airport_lot, _ = ParkingLot.objects.get_or_create(
            code="LOT-AIRPORT",
            defaults={
                "name": "Airport Terminal P1 Facility",
                "address": "Terminal 1 Departure Gate, International Airport",
                "total_capacity": 15,
                "is_24_7": True,
                "is_active": True,
            },
        )

        # 3. Tariffs
        tariffs_data = [
            (metro_lot, ParkingTariff.VehicleType.CAR, "Metro Standard Car", Decimal("20.00"), Decimal("30.00"), 15, Decimal("300.00"), Decimal("50.00")),
            (metro_lot, ParkingTariff.VehicleType.SUV, "Metro SUV Special", Decimal("30.00"), Decimal("40.00"), 15, Decimal("400.00"), Decimal("60.00")),
            (metro_lot, ParkingTariff.VehicleType.EV, "Metro EV & Fast Charging", Decimal("25.00"), Decimal("35.00"), 15, Decimal("350.00"), Decimal("50.00")),
            (metro_lot, ParkingTariff.VehicleType.MOTORCYCLE, "Metro Two-Wheeler", Decimal("10.00"), Decimal("15.00"), 15, Decimal("150.00"), Decimal("25.00")),
            (airport_lot, ParkingTariff.VehicleType.CAR, "Airport Premium Car", Decimal("40.00"), Decimal("50.00"), 15, Decimal("500.00"), Decimal("80.00")),
            (airport_lot, ParkingTariff.VehicleType.SUV, "Airport SUV Premium", Decimal("50.00"), Decimal("60.00"), 15, Decimal("600.00"), Decimal("100.00")),
        ]

        for lot, v_type, name, base, hourly, grace, cap, penalty in tariffs_data:
            ParkingTariff.objects.update_or_create(
                lot=lot,
                vehicle_type=v_type,
                defaults={
                    "name": name,
                    "base_rate": base,
                    "hourly_rate": hourly,
                    "grace_period_minutes": grace,
                    "max_daily_cap": cap,
                    "overstay_penalty_per_hour": penalty,
                    "is_active": True,
                },
            )

        # 4. Parking Bays for Metro Central
        metro_bays = [
            ("A-01", ParkingBay.BayType.STANDARD, "Ground Floor", ParkingBay.Status.OCCUPIED),
            ("A-02", ParkingBay.BayType.STANDARD, "Ground Floor", ParkingBay.Status.AVAILABLE),
            ("A-03", ParkingBay.BayType.STANDARD, "Ground Floor", ParkingBay.Status.AVAILABLE),
            ("A-04", ParkingBay.BayType.STANDARD, "Ground Floor", ParkingBay.Status.AVAILABLE),
            ("A-05", ParkingBay.BayType.STANDARD, "Ground Floor", ParkingBay.Status.RESERVED),
            ("A-06", ParkingBay.BayType.STANDARD, "Ground Floor", ParkingBay.Status.AVAILABLE),
            ("EV-01", ParkingBay.BayType.EV_CHARGING, "Level 1", ParkingBay.Status.AVAILABLE),
            ("EV-02", ParkingBay.BayType.EV_CHARGING, "Level 1", ParkingBay.Status.RESERVED),
            ("H-01", ParkingBay.BayType.HANDICAPPED, "Ground Floor", ParkingBay.Status.AVAILABLE),
            ("H-02", ParkingBay.BayType.HANDICAPPED, "Ground Floor", ParkingBay.Status.MAINTENANCE),
            ("VIP-01", ParkingBay.BayType.VIP, "Level 1", ParkingBay.Status.AVAILABLE),
            ("VIP-02", ParkingBay.BayType.VIP, "Level 1", ParkingBay.Status.AVAILABLE),
        ]
        for b_num, b_type, floor, status in metro_bays:
            ParkingBay.objects.update_or_create(
                lot=metro_lot,
                bay_number=b_num,
                defaults={
                    "bay_type": b_type,
                    "floor": floor,
                    "status": status,
                    "is_active": True,
                    "notes": "Sensor calibration" if status == ParkingBay.Status.MAINTENANCE else "",
                },
            )

        # Airport Bays
        airport_bays = [
            ("T1-01", ParkingBay.BayType.STANDARD, "P1 Arrival", ParkingBay.Status.AVAILABLE),
            ("T1-02", ParkingBay.BayType.STANDARD, "P1 Arrival", ParkingBay.Status.AVAILABLE),
            ("T1-03", ParkingBay.BayType.STANDARD, "P1 Arrival", ParkingBay.Status.OCCUPIED),
            ("T1-04", ParkingBay.BayType.STANDARD, "P1 Arrival", ParkingBay.Status.AVAILABLE),
            ("T1-EV1", ParkingBay.BayType.EV_CHARGING, "P1 Fast Charge", ParkingBay.Status.AVAILABLE),
            ("T1-H1", ParkingBay.BayType.HANDICAPPED, "P1 Ground", ParkingBay.Status.AVAILABLE),
        ]
        for b_num, b_type, floor, status in airport_bays:
            ParkingBay.objects.update_or_create(
                lot=airport_lot,
                bay_number=b_num,
                defaults={
                    "bay_type": b_type,
                    "floor": floor,
                    "status": status,
                    "is_active": True,
                },
            )

        # 5. Drivers & Vehicles
        driver_rahul, _ = Driver.objects.get_or_create(
            name="Rahul Sharma",
            defaults={"phone": "+91 98765 43210", "email": "rahul@example.com", "user": customer1},
        )
        driver_priya, _ = Driver.objects.get_or_create(
            name="Priya Patel",
            defaults={"phone": "+91 91234 56789", "email": "priya@example.com", "user": customer2},
        )

        v1, _ = Vehicle.objects.get_or_create(
            plate_number="MP07AB1234",
            defaults={
                "vehicle_type": Vehicle.VehicleType.CAR,
                "make_model": "Honda City ZX",
                "color": "Silver",
                "user": customer1,
                "driver": driver_rahul,
            },
        )
        v2, _ = Vehicle.objects.get_or_create(
            plate_number="MH12CD5678",
            defaults={
                "vehicle_type": Vehicle.VehicleType.SUV,
                "make_model": "Hyundai Creta SX",
                "color": "Polar White",
                "user": customer1,
                "driver": driver_rahul,
            },
        )
        v3, _ = Vehicle.objects.get_or_create(
            plate_number="DL01EF9012",
            defaults={
                "vehicle_type": Vehicle.VehicleType.EV,
                "make_model": "Tata Nexon EV Max",
                "color": "Teal Blue",
                "user": customer2,
                "driver": driver_priya,
            },
        )
        v4, _ = Vehicle.objects.get_or_create(
            plate_number="KA05GH3456",
            defaults={
                "vehicle_type": Vehicle.VehicleType.CAR,
                "make_model": "Maruti Swift ZXi",
                "color": "Fiery Red",
                "user": customer2,
                "driver": driver_priya,
            },
        )

        # 6. Active & Past Parking Sessions
        now = timezone.now()
        bay_a01 = ParkingBay.objects.get(lot=metro_lot, bay_number="A-01")
        active_sess1, _ = ParkingSession.objects.update_or_create(
            vehicle=v1,
            status=ParkingSession.Status.IN,
            defaults={
                "lot": metro_lot,
                "bay": bay_a01,
                "user": customer1,
                "entry_type": ParkingSession.EntryType.WALK_IN,
                "entry_time": now - timezone.timedelta(hours=1, minutes=25),
                "total_duration_minutes": 85,
                "total_charge": Decimal("60.00"),
                "is_paid": False,
            },
        )

        bay_t103 = ParkingBay.objects.get(lot=airport_lot, bay_number="T1-03")
        active_sess2, _ = ParkingSession.objects.update_or_create(
            vehicle=v4,
            status=ParkingSession.Status.IN,
            defaults={
                "lot": airport_lot,
                "bay": bay_t103,
                "user": customer2,
                "entry_type": ParkingSession.EntryType.WALK_IN,
                "entry_time": now - timezone.timedelta(minutes=45),
                "total_duration_minutes": 45,
                "total_charge": Decimal("50.00"),
                "is_paid": False,
            },
        )

        # Completed Past Session with Payment
        bay_a02 = ParkingBay.objects.get(lot=metro_lot, bay_number="A-02")
        past_sess, created = ParkingSession.objects.get_or_create(
            vehicle=v2,
            entry_time=now - timezone.timedelta(days=1, hours=4),
            defaults={
                "lot": metro_lot,
                "bay": bay_a02,
                "user": customer1,
                "entry_type": ParkingSession.EntryType.WALK_IN,
                "exit_time": now - timezone.timedelta(days=1, hours=1),
                "status": ParkingSession.Status.OUT,
                "total_duration_minutes": 180,
                "total_charge": Decimal("110.00"),
                "is_paid": True,
            },
        )
        if created:
            Payment.objects.create(
                session=past_sess,
                user=customer1,
                amount=Decimal("110.00"),
                payment_method=Payment.PaymentMethod.UPI,
                payment_reference="UPI-REF-2938475",
                status=Payment.Status.COMPLETED,
                paid_at=now - timezone.timedelta(days=1, hours=1),
            )

        # 7. Reservations
        bay_a05 = ParkingBay.objects.get(lot=metro_lot, bay_number="A-05")
        res1, _ = Reservation.objects.update_or_create(
            reservation_code="RES-METRO-01",
            defaults={
                "user": customer1,
                "vehicle": v2,
                "lot": metro_lot,
                "bay": bay_a05,
                "start_time": now + timezone.timedelta(hours=2),
                "end_time": now + timezone.timedelta(hours=5),
                "status": Reservation.Status.CONFIRMED,
                "estimated_charge": Decimal("110.00"),
            },
        )

        bay_ev02 = ParkingBay.objects.get(lot=metro_lot, bay_number="EV-02")
        res2, _ = Reservation.objects.update_or_create(
            reservation_code="RES-METRO-02",
            defaults={
                "user": customer2,
                "vehicle": v3,
                "lot": metro_lot,
                "bay": bay_ev02,
                "start_time": now + timezone.timedelta(hours=3),
                "end_time": now + timezone.timedelta(hours=6),
                "status": Reservation.Status.CONFIRMED,
                "estimated_charge": Decimal("95.00"),
            },
        )

        # 8. Violations
        ParkingViolation.objects.get_or_create(
            violation_number="VIO-20261129-001",
            defaults={
                "vehicle": v4,
                "lot": airport_lot,
                "bay": bay_t103,
                "violation_type": ParkingViolation.ViolationType.OVERSTAY,
                "fine_amount": Decimal("500.00"),
                "status": ParkingViolation.Status.ISSUED,
                "description": "Vehicle exceeded maximum continuous grace limit without authorized extension.",
                "issued_at": now - timezone.timedelta(hours=12),
            },
        )

        # 9. Audit Logs
        AuditLog.log(action=AuditLog.Action.CREATE, entity_type="ParkingLot", entity_id=metro_lot.id, description="Initialized Metro Central Parking Complex with 20 bays", user=admin_user)
        AuditLog.log(action=AuditLog.Action.CREATE, entity_type="ParkingLot", entity_id=airport_lot.id, description="Initialized Airport Terminal P1 Facility with 15 bays", user=admin_user)
        AuditLog.log(action=AuditLog.Action.RESERVATION, entity_type="Reservation", entity_id=res1.id, description=f"Reservation RES-METRO-01 confirmed for {v2.plate_number}", user=customer1)
        AuditLog.log(action=AuditLog.Action.ENTRY, entity_type="ParkingSession", entity_id=active_sess1.id, description=f"Vehicle {v1.plate_number} checked into bay A-01", user=operator_user)

        self.stdout.write(self.style.SUCCESS("Database seeded successfully with realistic Smart Parking data!"))
