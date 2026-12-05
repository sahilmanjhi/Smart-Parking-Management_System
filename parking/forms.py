from django import forms
from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.utils import timezone

from .models import (
    Driver,
    ParkingBay,
    ParkingLot,
    ParkingTariff,
    ParkingViolation,
    Payment,
    Reservation,
    UserProfile,
    Vehicle,
)


class DriverForm(forms.ModelForm):
    face_consent = forms.BooleanField(
        required=True,
        label="The driver has consented to local face verification",
    )

    class Meta:
        model = Driver
        fields = ["name", "phone", "email", "photo"]


class VehicleForm(forms.ModelForm):
    class Meta:
        model = Vehicle
        fields = ["plate_number", "vehicle_type", "make_model", "color", "driver"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["driver"].required = False


class CustomerVehicleForm(forms.ModelForm):
    class Meta:
        model = Vehicle
        fields = ["plate_number", "vehicle_type", "make_model", "color"]

    def clean_plate_number(self):
        plate = self.cleaned_data.get("plate_number", "").upper().replace(" ", "").replace("-", "")
        return plate


class ParkingLotForm(forms.ModelForm):
    class Meta:
        model = ParkingLot
        fields = [
            "name",
            "code",
            "address",
            "total_capacity",
            "open_time",
            "close_time",
            "is_24_7",
            "is_active",
        ]
        widgets = {
            "open_time": forms.TimeInput(attrs={"type": "time"}),
            "close_time": forms.TimeInput(attrs={"type": "time"}),
        }


class ParkingBayForm(forms.ModelForm):
    class Meta:
        model = ParkingBay
        fields = ["lot", "bay_number", "bay_type", "status", "floor", "notes", "is_active"]


class BatchGenerateBaysForm(forms.Form):
    lot = forms.ModelChoiceField(queryset=ParkingLot.objects.filter(is_active=True))
    prefix = forms.CharField(max_length=5, initial="A", help_text="Prefix for bay identifier, e.g. 'A' creates A-01, A-02...")
    start_num = forms.IntegerField(min_value=1, initial=1)
    count = forms.IntegerField(min_value=1, max_value=100, initial=20)
    bay_type = forms.ChoiceField(choices=ParkingBay.BayType.choices, initial=ParkingBay.BayType.STANDARD)
    floor = forms.CharField(max_length=20, initial="Ground Floor")


class ParkingTariffForm(forms.ModelForm):
    class Meta:
        model = ParkingTariff
        fields = [
            "lot",
            "vehicle_type",
            "name",
            "base_rate",
            "hourly_rate",
            "grace_period_minutes",
            "max_daily_cap",
            "overstay_penalty_per_hour",
            "is_active",
        ]


class CustomerReservationForm(forms.Form):
    lot = forms.ModelChoiceField(queryset=ParkingLot.objects.filter(is_active=True), empty_label="Select a parking lot")
    vehicle = forms.ModelChoiceField(queryset=Vehicle.objects.none(), empty_label="Select your vehicle")
    bay_type = forms.ChoiceField(choices=ParkingBay.BayType.choices, initial=ParkingBay.BayType.STANDARD)
    start_time = forms.DateTimeField(
        widget=forms.DateTimeInput(attrs={"type": "datetime-local", "class": "input-datetime"}),
        help_text="Expected arrival date & time",
    )
    end_time = forms.DateTimeField(
        widget=forms.DateTimeInput(attrs={"type": "datetime-local", "class": "input-datetime"}),
        help_text="Expected departure date & time",
    )

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        if user and user.is_authenticated:
            self.fields["vehicle"].queryset = Vehicle.objects.filter(user=user)

    def clean(self):
        cleaned_data = super().clean()
        start = cleaned_data.get("start_time")
        end = cleaned_data.get("end_time")
        lot = cleaned_data.get("lot")

        if start and end:
            if start >= end:
                raise ValidationError("Departure time must be later than arrival time.")
            if start < timezone.now() - timezone.timedelta(minutes=15):
                raise ValidationError("Reservation start time cannot be in the past.")
            if lot and not lot.is_open_at(start, end):
                raise ValidationError(f"Reservation times fall outside operating hours for {lot.name} ({lot.open_time} - {lot.close_time}).")
        return cleaned_data


class AdminReservationForm(forms.ModelForm):
    class Meta:
        model = Reservation
        fields = ["user", "vehicle", "lot", "bay", "start_time", "end_time", "status"]
        widgets = {
            "start_time": forms.DateTimeInput(attrs={"type": "datetime-local"}),
            "end_time": forms.DateTimeInput(attrs={"type": "datetime-local"}),
        }


class PaymentForm(forms.Form):
    payment_method = forms.ChoiceField(choices=Payment.PaymentMethod.choices, initial=Payment.PaymentMethod.UPI)
    payment_reference = forms.CharField(max_length=100, required=False, help_text="Transaction reference / UTR / Auth Code")


class ViolationForm(forms.ModelForm):
    class Meta:
        model = ParkingViolation
        fields = ["vehicle", "lot", "bay", "violation_type", "fine_amount", "description"]


class CustomerRegistrationForm(forms.Form):
    username = forms.CharField(max_length=150, help_text="Choose a unique username")
    email = forms.EmailField(required=True)
    full_name = forms.CharField(max_length=150, required=False)
    phone = forms.CharField(max_length=20, required=False)
    password = forms.CharField(widget=forms.PasswordInput)
    confirm_password = forms.CharField(widget=forms.PasswordInput)

    def clean_username(self):
        username = self.cleaned_data.get("username")
        if User.objects.filter(username__iexact=username).exists():
            raise ValidationError("A user with that username already exists.")
        return username

    def clean(self):
        cleaned_data = super().clean()
        p1 = cleaned_data.get("password")
        p2 = cleaned_data.get("confirm_password")
        if p1 and p2 and p1 != p2:
            raise ValidationError("Passwords do not match.")
        return cleaned_data
