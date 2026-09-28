from django import forms


class JobPriceForm(forms.Form):
    billable_pages = forms.IntegerField(
        label="Chargeable pages",
        min_value=1,
        max_value=200000,
        widget=forms.NumberInput(attrs={"min": 1, "step": 1}),
    )


class ActualCopiesForm(forms.Form):
    actual_copies = forms.IntegerField(label="Actual copies", min_value=1, max_value=32767,
                                      widget=forms.NumberInput(attrs={"min": 1, "step": 1, "inputmode": "numeric"}))
    reason = forms.CharField(label="Reason for adjustment", required=False, max_length=500)
    pages_per_copy = forms.IntegerField(label="Pages per copy", required=False,
                                       min_value=1, max_value=200000,
                                       widget=forms.NumberInput(attrs={"min": 1, "step": 1, "inputmode": "numeric"}))

    def clean_actual_copies(self):
        raw = str(self.data.get("actual_copies", "")).strip()
        if not raw.isascii() or not raw.isdigit():
            raise forms.ValidationError("Enter a positive whole number of copies.")
        return self.cleaned_data["actual_copies"]

    def clean_pages_per_copy(self):
        raw = str(self.data.get("pages_per_copy", "")).strip()
        if not raw:
            return None
        if not raw.isascii() or not raw.isdigit():
            raise forms.ValidationError("Enter a positive whole number of pages per copy.")
        return self.cleaned_data["pages_per_copy"]
