import calendar
import re

from django import forms
from django.contrib.auth import get_user_model, password_validation
from django.core.exceptions import ValidationError
from django.forms import BaseInlineFormSet, inlineformset_factory

from accounts.identifiers import contact_number_for_display, normalize_mobile_number, validate_contact_number

from printing.models import Shop, ShopPricingTier, ShopRequestField
from .models import BusinessProfile, ShopOpeningHour

User = get_user_model()


class ReportPeriodForm(forms.Form):
    period = forms.ChoiceField(label="Report period", choices=[
        ("day", "Specific day"), ("range", "Date range"),
        ("month", "Monthly"), ("year", "Yearly"), ("all", "Entire history"),
    ])
    date = forms.DateField(required=False, input_formats=["%Y-%m-%d"], widget=forms.DateInput(attrs={"type": "date"}))
    start_date = forms.DateField(label="From date", required=False, input_formats=["%Y-%m-%d"], widget=forms.DateInput(attrs={"type": "date"}))
    end_date = forms.DateField(label="To date", required=False, input_formats=["%Y-%m-%d"], widget=forms.DateInput(attrs={"type": "date"}))
    month = forms.TypedChoiceField(required=False, coerce=int, choices=[("", "Choose a month"), *[(i, calendar.month_name[i]) for i in range(1, 13)]])
    year = forms.IntegerField(required=False, min_value=2, max_value=9998, widget=forms.NumberInput(attrs={"list": "report-years", "placeholder": "YYYY"}))

    def clean(self):
        cleaned = super().clean()
        if hasattr(self.data, "getlist"):
            for name in (*self.fields, "export"):
                if len(self.data.getlist(name)) > 1:
                    raise ValidationError("Provide only one value for each report filter.")
        required = {
            "day": ("date",), "range": ("start_date", "end_date"),
            "month": ("month", "year"), "year": ("year",),
        }.get(cleaned.get("period"), ())
        for name in required:
            if not cleaned.get(name) and name not in self.errors:
                self.add_error(name, "This field is required.")
        for name in ("date", "start_date", "end_date"):
            value = cleaned.get(name)
            if value and not 2 <= value.year <= 9998:
                self.add_error(name, "Choose a date between years 0002 and 9998.")
            if value and not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", self.data.get(name, "")):
                self.add_error(name, "Enter a date in YYYY-MM-DD format.")
        if cleaned.get("period") == "range" and cleaned.get("start_date") and cleaned.get("end_date"):
            if cleaned["start_date"] > cleaned["end_date"]:
                self.add_error("end_date", "The start date cannot be later than the end date.")
        return cleaned


class PlatformReportForm(ReportPeriodForm):
    """Platform usage filters; no customer or operational fields."""

    period = forms.ChoiceField(label="Period", choices=[
        ("today", "Today"), ("day", "Specific date"),
        ("range", "Date range"), ("month", "Month"), ("year", "Year"),
    ])
    shop = forms.ModelChoiceField(
        label="Scope", queryset=Shop.objects.none(), to_field_name="uuid",
        required=False, empty_label="Entire Platform",
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["shop"].queryset = Shop.objects.order_by("name", "pk")
        self.fields["shop"].label_from_instance = lambda shop: (
            f"{shop.name} (Deleted)" if shop.status == Shop.Status.ARCHIVED else shop.name
        )

    def clean(self):
        cleaned = super().clean()
        if hasattr(self.data, "getlist") and len(self.data.getlist("shop")) > 1:
            raise ValidationError("Select only one report scope.")
        return cleaned


def clean_phone(value):
    return validate_contact_number(value)


CONTACT_WIDGET = {"type": "tel", "inputmode": "numeric", "maxlength": "10", "pattern": "[0-9]{10}", "placeholder": "10-digit phone number"}


class OwnerRegistrationForm(forms.Form):
    full_name = forms.CharField(max_length=150)
    email = forms.EmailField()
    phone = forms.CharField(max_length=10, validators=[validate_contact_number], widget=forms.TextInput(attrs=CONTACT_WIDGET))
    password1 = forms.CharField(label="Password", strip=False, widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}))
    password2 = forms.CharField(label="Confirm password", strip=False, widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}))
    accept_terms = forms.BooleanField(
        label="I agree to the Printeze Terms and Privacy Policy.",
        error_messages={"required": "You must accept the Terms and Privacy Policy to continue."},
        widget=forms.CheckboxInput(attrs={"aria-describedby": "consent-hint consent-errors"}),
    )

    def clean_email(self):
        email = self.cleaned_data["email"].strip().lower()
        if User.objects.filter(email__iexact=email).exists():
            raise ValidationError("An account with this email already exists.")
        return email

    def clean_phone(self):
        mobile = normalize_mobile_number(self.cleaned_data["phone"])
        if BusinessProfile.objects.filter(mobile_number=mobile).exists():
            raise ValidationError("This mobile number is already associated with another account.")
        return mobile

    def clean(self):
        data = super().clean()
        if data.get("password1") and data.get("password2") and data["password1"] != data["password2"]:
            self.add_error("password2", "The passwords do not match.")
        if data.get("password1"):
            candidate = User(username=data.get("email", ""), email=data.get("email", ""), first_name=data.get("full_name", ""))
            try:
                password_validation.validate_password(data["password1"], candidate)
            except ValidationError as exc:
                self.add_error("password1", exc)
        return data


class ShopLocationForm(forms.ModelForm):
    location_names = ("address", "locality", "city", "district", "state", "pin_code", "country", "latitude", "longitude")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name in ("latitude", "longitude"):
            self.fields[name].widget = forms.HiddenInput()
        for name in ("phone", "alternate_contact"):
            if name in self.fields:
                self.fields[name].widget = forms.TextInput(attrs=CONTACT_WIDGET)
                if not self.is_bound:
                    self.initial[name] = contact_number_for_display(self.initial.get(name))
        self.fields["locality"].label = "Area / Locality"
        self.fields["address"].label = "Shop Address"
        self.fields["pin_code"].label = "PIN Code"

    def location_fields(self):
        return [self[name] for name in self.location_names]

    def shop_fields(self):
        return [field for field in self if field.name not in self.location_names]

    def clean(self):
        data = super().clean()
        if (data.get("latitude") is None) != (data.get("longitude") is None):
            raise ValidationError("Provide both location coordinates, or leave both empty.")
        return data


class ShopSetupForm(ShopLocationForm):
    class Meta:
        model = Shop
        fields = ["name", "address", "locality", "city", "district", "state", "pin_code", "country", "latitude", "longitude", "phone", "shop_type", "description",
                  "supports_bw", "supports_color", "supports_a4", "supports_a3", "supports_single_sided", "supports_double_sided"]
        labels = {"phone": "Contact number"}
        widgets = {"description": forms.Textarea(attrs={"rows": 3}), "address": forms.Textarea(attrs={"rows": 3})}

    def clean_phone(self):
        return clean_phone(self.cleaned_data["phone"])

    def clean_pin_code(self):
        value = self.cleaned_data["pin_code"].strip()
        if not re.fullmatch(r"[0-9A-Za-z -]{3,10}", value):
            raise ValidationError("Enter a valid PIN or postal code.")
        return value


class ShopSettingsForm(ShopLocationForm):
    def clean_alternate_contact(self):
        value = self.cleaned_data.get("alternate_contact", "")
        return validate_contact_number(value) if value else ""

    def clean(self):
        data = super().clean()
        if data.get("alternate_contact") and data["alternate_contact"] == data.get("phone"):
            self.add_error("alternate_contact", "Alternate contact must differ from the primary contact.")
        return data

    def general_fields(self):
        return [self[name] for name in ("name", "phone", "alternate_contact", "description", "accepting_jobs")]

    def capability_groups(self):
        return [(title, [self[name] for name in names]) for title, names in (
            ("Print modes", ("supports_bw", "supports_color")),
            ("Paper sizes", ("supports_a4", "supports_a3")),
            ("Sides", ("supports_single_sided", "supports_double_sided")),
            ("Accepted documents", ("supports_pdf", "supports_images")),
        )]

    class Meta:
        model = Shop
        fields = ["name", "address", "locality", "city", "district", "state", "pin_code", "country", "latitude", "longitude", "phone", "alternate_contact", "description", "accepting_jobs",
                  "supports_bw", "supports_color", "supports_a4", "supports_a3", "supports_single_sided", "supports_double_sided", "supports_pdf", "supports_images"]
        widgets = {"description": forms.Textarea(attrs={"rows": 3}), "address": forms.Textarea(attrs={"rows": 3})}
        labels = {
            "name": "Shop name", "phone": "Phone", "alternate_contact": "Alternate contact",
            "accepting_jobs": "Accepting jobs", "supports_bw": "Black & White printing",
            "supports_color": "Colour printing", "supports_a4": "A4 paper", "supports_a3": "A3 paper",
            "supports_single_sided": "Single-sided printing", "supports_double_sided": "Double-sided printing",
            "supports_pdf": "PDF documents", "supports_images": "Images",
        }

    def clean_phone(self):
        return clean_phone(self.cleaned_data["phone"])

    def clean_pin_code(self):
        value = self.cleaned_data["pin_code"].strip()
        if value and not re.fullmatch(r"[0-9A-Za-z -]{3,10}", value):
            raise ValidationError("Enter a valid PIN or postal code.")
        return value


class OpeningHourForm(forms.ModelForm):
    class Meta:
        model = ShopOpeningHour
        fields = ["day_of_week", "is_closed", "opening_time", "closing_time"]
        widgets = {"opening_time": forms.TimeInput(attrs={"type": "time"}), "closing_time": forms.TimeInput(attrs={"type": "time"})}

    def clean(self):
        data = super().clean()
        if not data.get("is_closed") and (not data.get("opening_time") or not data.get("closing_time")):
            raise ValidationError("Enter opening and closing times, or mark this day closed.")
        return data


class OpenTimingForm(OpeningHourForm):
    """Owner-facing schedule contains opening times only."""
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if not self.is_bound:
            self.initial["opening_time"] = self.instance.opening_time or "09:00"
            self.initial["closing_time"] = self.instance.closing_time or "17:00"
            self.initial["is_closed"] = False

    def clean_is_closed(self):
        return False

    def clean(self):
        data = forms.ModelForm.clean(self)
        if not data.get("opening_time") or not data.get("closing_time"):
            raise ValidationError("Enter opening and closing times for this day.")
        return data


OpenTimingFormSet = inlineformset_factory(Shop, ShopOpeningHour, form=OpenTimingForm, extra=0, can_delete=False)


OpeningHourFormSet = inlineformset_factory(Shop, ShopOpeningHour, form=OpeningHourForm, extra=0, can_delete=False)


class RequestFieldForm(forms.ModelForm):
    class Meta:
        model = ShopRequestField
        fields = ["label", "placeholder", "sort_order"]
        labels = {
            "label": "Field name",
            "placeholder": "Example / hint",
            "sort_order": "Order",
        }
        widgets = {
            "label": forms.TextInput(attrs={"placeholder": "e.g. Enrollment number"}),
            "placeholder": forms.TextInput(attrs={"placeholder": "e.g. 2026CS1042"}),
            "sort_order": forms.NumberInput(attrs={"min": 0, "max": 100}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["sort_order"].required = False

    def clean_label(self):
        return " ".join(self.cleaned_data["label"].split())

    def clean_sort_order(self):
        return self.cleaned_data.get("sort_order") or 0


class BaseRequestFieldFormSet(BaseInlineFormSet):
    def clean(self):
        super().clean()
        if any(self.errors):
            return
        labels = []
        for form in self.forms:
            if not form.cleaned_data or form.cleaned_data.get("DELETE"):
                continue
            label = form.cleaned_data.get("label", "").casefold()
            if label:
                labels.append(label)
        if len(labels) > 10:
            raise ValidationError("Configure no more than 10 request fields.")
        if len(labels) != len(set(labels)):
            raise ValidationError("Each request field must have a unique name.")


RequestFieldFormSet = inlineformset_factory(
    Shop,
    ShopRequestField,
    form=RequestFieldForm,
    formset=BaseRequestFieldFormSet,
    extra=3,
    can_delete=True,
    max_num=10,
    validate_max=True,
)


class PricingTierForm(forms.ModelForm):
    color_mode = forms.ChoiceField(required=False, choices=[("", "All print modes"), ("BW", "Black & White"), ("COLOR", "Colour")])
    paper_size = forms.ChoiceField(required=False, choices=[("", "All paper sizes"), ("A4", "A4"), ("A3", "A3")])

    class Meta:
        model = ShopPricingTier
        fields = ["color_mode", "paper_size", "min_pages", "rate_per_page"]
        labels = {"min_pages": "From page count", "rate_per_page": "Rate per page (₹)"}
        widgets = {
            "min_pages": forms.NumberInput(attrs={"min": 1, "step": 1}),
            "rate_per_page": forms.NumberInput(
                attrs={"min": "0.01", "step": "0.01"}
            ),
        }

    def clean(self):
        data = super().clean()
        if bool(data.get("color_mode")) != bool(data.get("paper_size")):
            raise ValidationError("Choose both a print mode and paper size, or leave both as defaults for all prints.")
        return data


class BasePricingTierFormSet(BaseInlineFormSet):
    def clean(self):
        super().clean()
        if any(self.errors):
            return
        schedules = {}
        for form in self.forms:
            data = form.cleaned_data
            if data and not data.get("DELETE") and data.get("min_pages"):
                keys = getattr(form, "pricing_combinations", [(data.get("color_mode", ""), data.get("paper_size", ""))])
                for key in keys:
                    schedules.setdefault(key, []).append(data["min_pages"])
        for thresholds in schedules.values():
            if min(thresholds) != 1:
                raise ValidationError("The first pricing threshold for each print mode and paper size must start at 1 page.")
            if len(thresholds) != len(set(thresholds)):
                raise ValidationError("Each pricing threshold must be unique within its print mode and paper size.")
            if len(thresholds) > 20:
                raise ValidationError("Configure no more than 20 tiers for each print mode and paper size.")


PricingTierFormSet = inlineformset_factory(
    Shop,
    ShopPricingTier,
    form=PricingTierForm,
    formset=BasePricingTierFormSet,
    extra=3,
    can_delete=True,
    max_num=100,
    validate_max=True,
)


class SelectablePricingTierForm(forms.ModelForm):
    color_modes = forms.MultipleChoiceField(label="Print mode", choices=[("BW", "B/W"), ("COLOR", "Colour")], widget=forms.CheckboxSelectMultiple)
    paper_sizes = forms.MultipleChoiceField(label="Paper size", choices=[("A4", "A4"), ("A3", "A3")], widget=forms.CheckboxSelectMultiple)

    class Meta(PricingTierForm.Meta):
        fields = ["color_modes", "paper_sizes", "min_pages", "rate_per_page"]
        labels = {"min_pages": "Minimum pages", "rate_per_page": "Rate per page (₹)"}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance.pk:
            self.initial["color_modes"] = [self.instance.color_mode] if self.instance.color_mode else ["BW", "COLOR"]
            self.initial["paper_sizes"] = [self.instance.paper_size] if self.instance.paper_size else ["A4", "A3"]

    def clean(self):
        data = super().clean()
        modes, sizes = data.get("color_modes", []), data.get("paper_sizes", [])
        self.pricing_combinations = [(mode, size) for mode in modes for size in sizes]
        if len(modes) == 2 and len(sizes) == 2:
            self.pricing_combinations = [("", "")]
        if self.pricing_combinations:
            self.instance.color_mode, self.instance.paper_size = self.pricing_combinations[0]
        return data


class BaseSelectablePricingTierFormSet(BasePricingTierFormSet):
    def clean(self):
        super().clean()
        if any(self.errors):
            return
        count = sum(len(getattr(form, "pricing_combinations", [])) for form in self.forms
                    if form.cleaned_data and not form.cleaned_data.get("DELETE"))
        if count > self.max_num:
            raise ValidationError("Configure no more than 100 individual pricing combinations.")

    def save(self, commit=True):
        if not commit:
            raise ValueError("Selectable pricing must be saved atomically with commit=True.")
        from django.db import transaction
        with transaction.atomic():
            # Django updates/deletes existing rows one at a time, so reusing a
            # (mode, size, min_pages) key freed by another row in the same
            # submit can transiently violate the unique constraint. Vacate the
            # stale rows first; edited rows are re-inserted with the same pk.
            stale = [
                form.instance.pk for form in self.initial_forms
                if form.instance.pk and (form in self.deleted_forms or form.has_changed())
            ]
            if stale:
                ShopPricingTier.objects.filter(shop=self.instance, pk__in=stale).delete()
            saved = super().save(commit=True)
            for form in self.forms:
                if not form.cleaned_data or form.cleaned_data.get("DELETE") or not form.has_changed():
                    continue
                for mode, size in form.pricing_combinations[1:]:
                    saved.append(ShopPricingTier.objects.create(
                        shop=self.instance, color_mode=mode, paper_size=size,
                        min_pages=form.cleaned_data["min_pages"], rate_per_page=form.cleaned_data["rate_per_page"],
                    ))
            return saved


SelectablePricingTierFormSet = inlineformset_factory(
    Shop, ShopPricingTier, form=SelectablePricingTierForm,
    formset=BaseSelectablePricingTierFormSet, extra=0, can_delete=True,
    max_num=100, validate_max=True,
)


class AccountForm(forms.Form):
    full_name = forms.CharField(max_length=150)
    mobile_number = forms.CharField(label="Registered mobile number", max_length=10, required=False, widget=forms.TextInput(attrs=CONTACT_WIDGET))
    upi_id = forms.CharField(
        label="Shop UPI ID", max_length=255, required=False,
        help_text="Customers can open their UPI app from the print OTP page.",
        widget=forms.TextInput(attrs={"placeholder": "shop@bank", "autocomplete": "off"}),
    )
    upi_merchant_code = forms.RegexField(
        regex=r"\A[0-9]{4}\Z", label="UPI merchant category code (MCC)",
        max_length=4, required=False, strip=True,
        help_text="Use the four-digit code issued by your bank or UPI provider for this UPI ID. Leave blank if unknown.",
        error_messages={"invalid": "Enter the four-digit merchant code issued by your UPI provider."},
        widget=forms.TextInput(attrs={"inputmode": "numeric", "autocomplete": "off"}),
    )

    def __init__(self, *args, profile=None, **kwargs):
        self.profile = profile
        super().__init__(*args, **kwargs)
        if not self.is_bound:
            self.initial["mobile_number"] = contact_number_for_display(self.initial.get("mobile_number"))

    def clean_mobile_number(self):
        raw = self.cleaned_data["mobile_number"]
        if not raw:
            return None
        mobile = normalize_mobile_number(validate_contact_number(raw))
        duplicate = BusinessProfile.objects.filter(mobile_number=mobile)
        if self.profile:
            duplicate = duplicate.exclude(pk=self.profile.pk)
        if duplicate.exists():
            raise ValidationError("This mobile number is already associated with another account.")
        return mobile

    def clean_upi_id(self):
        value = self.cleaned_data["upi_id"].strip()
        if value and not re.fullmatch(r"[A-Za-z0-9._-]{2,}@[A-Za-z][A-Za-z0-9.-]+", value):
            raise ValidationError("Enter a valid UPI ID, such as shop@bank.")
        return value


class ChangePasswordForm(forms.Form):
    current_password = forms.CharField(
        label="Current password", strip=False,
        widget=forms.PasswordInput(attrs={"autocomplete": "current-password"}),
    )
    new_password1 = forms.CharField(
        label="New password", strip=False,
        widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}),
    )
    new_password2 = forms.CharField(
        label="Confirm new password", strip=False,
        widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}),
    )

    def __init__(self, user, *args, **kwargs):
        self.user = user
        super().__init__(*args, **kwargs)

    def clean(self):
        cleaned = super().clean()
        current = cleaned.get("current_password")
        new_password = cleaned.get("new_password1")
        confirmation = cleaned.get("new_password2")
        if current and not self.user.check_password(current):
            self.add_error("current_password", "Your current password is incorrect.")
        if new_password and confirmation and new_password != confirmation:
            self.add_error("new_password2", "The new passwords do not match.")
        if new_password and self.user.check_password(new_password):
            self.add_error("new_password1", "Choose a password different from your current password.")
        if new_password:
            try:
                password_validation.validate_password(new_password, self.user)
            except ValidationError as exc:
                self.add_error("new_password1", exc)
        return cleaned
