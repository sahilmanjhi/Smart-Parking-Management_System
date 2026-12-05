# Generated for the initial local prototype.
import django.core.validators
import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    initial = True
    dependencies = []

    operations = [
        migrations.CreateModel(
            name="Driver",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("name", models.CharField(max_length=120)),
                ("phone", models.CharField(blank=True, max_length=20)),
                ("email", models.EmailField(blank=True, max_length=254)),
                ("photo", models.ImageField(blank=True, upload_to="drivers/")),
                ("face_embedding", models.JSONField(blank=True, editable=False, null=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
            ],
        ),
        migrations.CreateModel(
            name="Vehicle",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("plate_number", models.CharField(max_length=15, unique=True, validators=[django.core.validators.RegexValidator(message="Enter a supported Indian registration number, for example MP07AB1234.", regex="^[A-Z]{2}[0-9]{1,2}[A-Z]{0,3}[0-9]{1,4}$")])),
                ("make_model", models.CharField(blank=True, max_length=100)),
                ("color", models.CharField(blank=True, max_length=40)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("driver", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="vehicles", to="parking.driver")),
            ],
        ),
        migrations.CreateModel(
            name="Incident",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("incident_type", models.CharField(choices=[("UNKNOWN_VEHICLE", "Unknown vehicle"), ("FACE_MISMATCH", "Face verification failed"), ("PLATE_UNREADABLE", "Plate could not be read")], max_length=32)),
                ("description", models.TextField(blank=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("resolved", models.BooleanField(default=False)),
                ("vehicle", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="incidents", to="parking.vehicle")),
            ],
            options={"ordering": ["-created_at"]},
        ),
        migrations.CreateModel(
            name="ParkingSession",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("entry_time", models.DateTimeField(auto_now_add=True)),
                ("exit_time", models.DateTimeField(blank=True, null=True)),
                ("status", models.CharField(choices=[("IN", "Inside"), ("OUT", "Exited")], default="IN", max_length=3)),
                ("vehicle", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="sessions", to="parking.vehicle")),
            ],
            options={"ordering": ["-entry_time"]},
        ),
        migrations.AddConstraint(
            model_name="parkingsession",
            constraint=models.UniqueConstraint(condition=models.Q(("status", "IN")), fields=("vehicle",), name="one_active_session_per_vehicle"),
        ),
    ]
