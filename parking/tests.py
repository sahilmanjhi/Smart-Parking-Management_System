from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone

from .forms import DriverForm
from .models import (
    AuditLog,
    Driver,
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
from .services import ParkingError, check_out_with_face


class DriverEnrollmentFormTests(TestCase):
    def test_driver_enrollment_requires_consent(self):
        form = DriverForm(data={"name": "Test Driver"})

        self.assertFalse(form.is_valid())
        self.assertIn("face_consent", form.errors)


class FaceCameraPageTests(TestCase):
    def setUp(self):
        user = get_user_model().objects.create_user(username="operator", password="test-password")
        self.client.force_login(user)

    def test_exit_page_renders_camera_capture_control(self):
        response = self.client.get("/exit/")

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'name="face_capture"')
        self.assertContains(response, "Enable camera")

    def test_driver_registration_page_renders_consent_and_camera(self):
        response = self.client.get("/register/driver/")

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "The driver has consented to local face verification")
        self.assertContains(response, 'name="face_capture"')

    def test_vehicle_registration_page_renders(self):
        response = self.client.get("/register/vehicle/")

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Vehicle details")
        self.assertContains(response, 'name="plate_number"')

    def test_vehicle_entry_page_renders(self):
        response = self.client.get("/entry/")

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Start a parking session")
        self.assertContains(response, 'name="plate"')


class OperatorLoginPageTests(TestCase):
    def test_operator_login_page_is_branded(self):
        response = self.client.get("/accounts/login/")

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Welcome back")
        self.assertContains(response, 'name="username"')

    def test_operator_pages_redirect_to_operator_login(self):
        response = self.client.get("/")

        self.assertRedirects(response, "/accounts/login/?next=/")


class AdminFrontendTests(TestCase):
    def setUp(self):
        user = get_user_model().objects.create_superuser(username="admin-operator", password="test-password")
        self.client.force_login(user)

    def test_admin_console_uses_parkwise_dashboard(self):
        response = self.client.get("/admin/")

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Operations console")
        self.assertContains(response, "Parking sessions")
        self.assertContains(response, "/static/admin.css?v=2")

    def test_parking_and_incident_admin_pages_are_styled(self):
        for path in ("/admin/parking/parkingsession/", "/admin/parking/incident/"):
            with self.subTest(path=path):
                response = self.client.get(path)

                self.assertEqual(response.status_code, 200)
                self.assertContains(response, "OPERATIONS CONSOLE")
                self.assertContains(response, "/static/admin.css?v=2")


class DashboardIncidentTests(TestCase):
    def setUp(self):
        user = get_user_model().objects.create_user(username="operator", password="test-password")
        self.client.force_login(user)

    def test_dashboard_handles_unlinked_incidents(self):
        Incident.objects.create(
            incident_type=Incident.Type.FACE_MISMATCH,
            description="Verification failed",
        )
        Incident.objects.create(incident_type=Incident.Type.UNKNOWN_VEHICLE)

        response = self.client.get("/")

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Verification failed")
        self.assertContains(response, "No vehicle linked")


class FaceVerifiedExitTests(TestCase):
    def setUp(self):
        self.driver = Driver.objects.create(name="Test Driver", face_embedding=[0.1, 0.2])
        self.vehicle = Vehicle.objects.create(plate_number="MP07AB1234", driver=self.driver)
        self.session = ParkingSession.objects.create(vehicle=self.vehicle)

    @patch("parking.services.face_matches", return_value=(True, 0.9))
    @patch("parking.services.extract_face_embedding", return_value=[0.1, 0.2])
    def test_matching_face_completes_exit(self, _extract_embedding, _face_matches):
        session = check_out_with_face("MP07AB1234", "camera-capture")

        self.assertEqual(session.status, ParkingSession.Status.OUT)
        self.assertIsNotNone(session.exit_time)
        self.assertFalse(Incident.objects.exists())

    @patch("parking.services.face_matches", return_value=(False, 0.2))
    @patch("parking.services.extract_face_embedding", return_value=[0.9, 0.8])
    def test_nonmatching_face_does_not_complete_exit(self, _extract_embedding, _face_matches):
        with self.assertRaisesMessage(ParkingError, "did not match"):
            check_out_with_face("MP07AB1234", "camera-capture")

        self.session.refresh_from_db()
        self.assertEqual(self.session.status, ParkingSession.Status.IN)
        self.assertEqual(Incident.objects.get().incident_type, Incident.Type.FACE_MISMATCH)

    @patch("parking.services.extract_face_embedding")
    def test_driver_without_enrollment_cannot_exit(self, extract_embedding):
        self.driver.face_embedding = None
        self.driver.save(update_fields=["face_embedding"])

        with self.assertRaisesMessage(ParkingError, "no enrolled face"):
            check_out_with_face("MP07AB1234", "camera-capture")

        extract_embedding.assert_not_called()
        self.session.refresh_from_db()
        self.assertEqual(self.session.status, ParkingSession.Status.IN)



class SmartParkingBusinessRulesTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(username="test_customer", password="password123")
        self.lot = ParkingLot.objects.create(
            name="Test City Lot",
            code="LOT-TEST",
            address="123 Test Street",
            total_capacity=10,
            open_time="06:00:00",
            close_time="23:00:00",
            is_24_7=True,
        )
        self.bay1 = ParkingBay.objects.create(lot=self.lot, bay_number="B-01", bay_type=ParkingBay.BayType.STANDARD)
        self.bay2 = ParkingBay.objects.create(lot=self.lot, bay_number="B-02", bay_type=ParkingBay.BayType.STANDARD)
        self.tariff = ParkingTariff.objects.create(
            lot=self.lot,
            vehicle_type=Vehicle.VehicleType.CAR,
            base_rate=Decimal("20.00"),
            hourly_rate=Decimal("30.00"),
            grace_period_minutes=15,
            max_daily_cap=Decimal("300.00"),
            overstay_penalty_per_hour=Decimal("50.00"),
        )
        self.driver = Driver.objects.create(name="Customer Driver", user=self.user)
        self.vehicle1 = Vehicle.objects.create(plate_number="KA01AB1111", user=self.user, driver=self.driver)
        self.vehicle2 = Vehicle.objects.create(plate_number="DL02CD2222", user=self.user, driver=self.driver)

    def test_unique_bay_number_per_lot_constraint(self):
        """Rule 1: Bay identifier must be unique within that lot."""
        from django.db import IntegrityError
        with self.assertRaises(IntegrityError):
            ParkingBay.objects.create(lot=self.lot, bay_number="B-01")

    def test_reservation_overlap_prevention(self):
        """Rule 4: Two active reservations must never overlap for the same parking bay."""
        from parking.services import create_reservation, ParkingError

        now = timezone.now()
        start1 = now + timezone.timedelta(hours=2)
        end1 = now + timezone.timedelta(hours=5)

        # First reservation succeeds
        res1 = create_reservation(self.user, self.vehicle1, self.lot, self.bay1, start1, end1)
        self.assertIsNotNone(res1.pk)

        # Overlapping reservation for the same bay must be rejected
        start2 = now + timezone.timedelta(hours=3)
        end2 = now + timezone.timedelta(hours=6)
        with self.assertRaises(ParkingError) as ctx:
            create_reservation(self.user, self.vehicle2, self.lot, self.bay1, start2, end2)
        self.assertIn("already reserved", str(ctx.exception).lower())

        # Non-overlapping reservation for same bay succeeds
        start3 = now + timezone.timedelta(hours=6)
        end3 = now + timezone.timedelta(hours=8)
        res3 = create_reservation(self.user, self.vehicle2, self.lot, self.bay1, start3, end3)
        self.assertIsNotNone(res3.pk)

    def test_reservation_start_end_time_validation(self):
        """Rule 5: Start time must be earlier than end time."""
        from parking.services import create_reservation, ParkingError

        now = timezone.now()
        start = now + timezone.timedelta(hours=5)
        end = now + timezone.timedelta(hours=2) # invalid!

        with self.assertRaises(ParkingError):
            create_reservation(self.user, self.vehicle1, self.lot, self.bay1, start, end)

    def test_single_active_session_per_bay_and_vehicle(self):
        """Rule 8: A parking bay cannot be assigned to multiple active sessions simultaneously."""
        from django.db import IntegrityError

        session1 = ParkingSession.objects.create(vehicle=self.vehicle1, lot=self.lot, bay=self.bay1, status=ParkingSession.Status.IN)
        self.assertIsNotNone(session1.pk)

        # Second vehicle trying to occupy the same bay simultaneously
        with self.assertRaises(IntegrityError):
            ParkingSession.objects.create(vehicle=self.vehicle2, lot=self.lot, bay=self.bay1, status=ParkingSession.Status.IN)

    def test_parking_charge_calculation_and_grace_period(self):
        """Rule 9: Charges calculated automatically via tariff with grace period."""
        from parking.services import calculate_parking_charge

        entry = timezone.now()

        # Under grace period (15 mins) -> free
        exit_within_grace = entry + timezone.timedelta(minutes=10)
        billing1 = calculate_parking_charge(self.lot, Vehicle.VehicleType.CAR, entry, exit_within_grace)
        self.assertEqual(billing1["standard_charge"], Decimal("0.00"))

        # 1 hour 30 mins: grace period 15 mins -> billable 75 mins -> 2 hours -> base 20 + (2-1)*30 = 50
        exit_after_grace = entry + timezone.timedelta(minutes=90)
        billing2 = calculate_parking_charge(self.lot, Vehicle.VehicleType.CAR, entry, exit_after_grace)
        self.assertEqual(billing2["total_charge"], Decimal("50.00"))

    def test_payment_processing_and_receipt(self):
        """Rule 10: Successful payment matches total charge and generates unique transaction/receipt."""
        from parking.services import process_payment, ParkingError

        session = ParkingSession.objects.create(
            vehicle=self.vehicle1,
            lot=self.lot,
            bay=self.bay1,
            status=ParkingSession.Status.OUT,
            total_charge=Decimal("75.00"),
            is_paid=False,
        )

        # Partial payment rejected
        with self.assertRaises(ParkingError):
            process_payment(session=session, user=self.user, amount=Decimal("50.00"))

        # Exact payment succeeds
        payment = process_payment(session=session, user=self.user, amount=Decimal("75.00"), payment_method=Payment.PaymentMethod.UPI)
        session.refresh_from_db()
        self.assertTrue(session.is_paid)
        self.assertTrue(payment.receipt_number.startswith("REC-"))
        self.assertTrue(payment.transaction_id.startswith("TXN-"))
        self.assertEqual(payment.status, Payment.Status.COMPLETED)

    def test_bay_status_transition_on_entry_and_exit(self):
        """Rule 13: Real-time bay availability updated on entry and exit."""
        from parking.services import check_in, check_out

        self.bay1.status = ParkingBay.Status.AVAILABLE
        self.bay1.save()

        # Entry marks bay OCCUPIED
        session = check_in(self.vehicle1.plate_number, lot=self.lot, bay=self.bay1)
        self.bay1.refresh_from_db()
        self.assertEqual(self.bay1.status, ParkingBay.Status.OCCUPIED)

        # Exit marks bay AVAILABLE
        check_out(self.vehicle1.plate_number, face_verified=True)
        self.bay1.refresh_from_db()
        self.assertEqual(self.bay1.status, ParkingBay.Status.AVAILABLE)

    def test_audit_log_retention(self):
        """Rule 11: System operations permanently recorded in AuditLog."""
        initial_count = AuditLog.objects.count()
        AuditLog.log(
            action=AuditLog.Action.CREATE,
            entity_type="TestEntity",
            entity_id="123",
            description="Test audit entry",
            user=self.user,
        )
        self.assertEqual(AuditLog.objects.count(), initial_count + 1)
        last_log = AuditLog.objects.first()
        self.assertEqual(last_log.entity_type, "TestEntity")
        self.assertEqual(last_log.user, self.user)
