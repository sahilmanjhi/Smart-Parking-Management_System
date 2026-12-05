from django.urls import path

from . import views

urlpatterns = [
    # Dashboard & Customer portal
    path("", views.dashboard, name="dashboard"),
    path("register/", views.customer_register, name="register"),
    path("customer/", views.customer_dashboard, name="customer_dashboard"),
    path("customer/vehicles/", views.customer_vehicles, name="customer_vehicles"),
    path("customer/reserve/", views.customer_reserve, name="customer_reserve"),
    path("customer/reservations/<int:reservation_id>/cancel/", views.customer_cancel_reservation, name="customer_cancel_reservation"),
    path("customer/sessions/<int:session_id>/pay/", views.customer_pay_session, name="customer_pay_session"),
    path("receipts/<int:receipt_id>/", views.view_receipt, name="view_receipt"),

    # Lots, Bays & Tariffs management
    path("lots/", views.lots_list, name="lots_list"),
    path("lots/<int:lot_id>/", views.lot_detail, name="lot_detail"),
    path("lots/<int:lot_id>/batch-bays/", views.batch_generate_bays, name="batch_generate_bays"),
    path("bays/<int:bay_id>/toggle-maintenance/", views.toggle_bay_maintenance, name="toggle_bay_maintenance"),
    path("tariffs/", views.tariffs_list, name="tariffs_list"),

    # Reservations & Sessions
    path("reservations/", views.reservations_admin_list, name="reservations_admin_list"),
    path("reservations/<int:reservation_id>/cancel-admin/", views.cancel_reservation_admin, name="cancel_reservation_admin"),
    path("sessions/", views.sessions_list, name="sessions_list"),

    # Violations, Payments, Auditing & Reports
    path("violations/", views.violations_list, name="violations_list"),
    path("violations/<int:violation_id>/resolve/", views.resolve_violation, name="resolve_violation"),
    path("payments/", views.payments_list, name="payments_list"),
    path("audit-logs/", views.audit_logs_list, name="audit_logs_list"),
    path("reports/", views.reports_view, name="reports_view"),

    # Existing Registry, Entry, Exit & Export (Preserved)
    path("register/driver/", views.register_driver, name="register_driver"),
    path("register/vehicle/", views.register_vehicle, name="register_vehicle"),
    path("entry/", views.entry, name="entry"),
    path("exit/", views.exit, name="exit"),
    path("export/sessions.xlsx", views.export_sessions, name="export_sessions"),
]
