from django import forms

from .feedback_models import PrintShopFeedback


class PrintShopFeedbackForm(forms.ModelForm):
    rating = forms.TypedChoiceField(
        label="Overall Experience", choices=PrintShopFeedback.RATING_CHOICES,
        coerce=int, widget=forms.RadioSelect,
    )
    features_used = forms.MultipleChoiceField(
        label="Features Used", choices=PrintShopFeedback.Feature.choices,
        required=False, widget=forms.CheckboxSelectMultiple,
    )
    had_issue = forms.TypedChoiceField(
        label="Did you face an issue?", choices=[("yes", "Yes"), ("no", "No")],
        coerce=lambda value: value == "yes", widget=forms.RadioSelect,
    )

    class Meta:
        model = PrintShopFeedback
        fields = ["rating", "features_used", "worked_well", "improvements", "had_issue", "issue_description"]
        labels = {
            "worked_well": "What worked well?",
            "improvements": "What could we improve?",
            "issue_description": "Issue description",
        }
        widgets = {
            name: forms.Textarea(attrs={"rows": 4})
            for name in ("worked_well", "improvements", "issue_description")
        }

    def clean(self):
        cleaned = super().clean()
        if cleaned.get("had_issue") is False:
            cleaned["issue_description"] = ""
        return cleaned
