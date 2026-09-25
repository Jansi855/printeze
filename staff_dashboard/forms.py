from django import forms


class JobPriceForm(forms.Form):
    billable_pages = forms.IntegerField(
        label="Chargeable pages",
        min_value=1,
        max_value=200000,
        widget=forms.NumberInput(attrs={"min": 1, "step": 1}),
    )
