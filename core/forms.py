from django import forms

from .models import SiteSettings


class SiteSettingsForm(forms.ModelForm):
    class Meta:
        model = SiteSettings
        fields = ["tagline", "linkedin_url", "instagram_url", "x_url", "youtube_url",
                  "facebook_url", "zarait_url", "about_title", "about_short_text", "about_content",
                  "terms_title", "terms_effective_date", "terms_content", "terms_governing_law",
                  "contact_email", "contact_phone"]
        labels = {"linkedin_url": "LinkedIn URL", "instagram_url": "Instagram URL",
                  "youtube_url": "YouTube URL", "facebook_url": "Facebook URL",
                  "about_short_text": "About Short Description", "terms_title": "Terms Page Title",
                  "terms_effective_date": "Effective Date", "terms_content": "Terms Introduction / Additional Business Terms",
                  "contact_email": "Support Email", "contact_phone": "Support Phone"}
        widgets = {"terms_effective_date": forms.DateInput(attrs={"type": "date"}),
                   "about_short_text": forms.Textarea(attrs={"rows": 3}),
                   "about_content": forms.Textarea(attrs={"rows": 14}),
                   "terms_content": forms.Textarea(attrs={"rows": 6}),
                   "terms_governing_law": forms.Textarea(attrs={"rows": 3})}
        help_texts = {"terms_content": "Plain text only. The standard terms sections remain on the public page. Have changes reviewed by a legal professional.",
                      "terms_governing_law": "Leave blank until professionally reviewed wording is available.",
                      "zarait_url": "Optional: use the real ZaraIT website URL, or leave blank."}

    def clean(self):
        data = super().clean()
        # Require an explicitly supplied full URL, rather than URLField's scheme inference.
        for name in ("linkedin_url", "instagram_url", "x_url", "youtube_url", "facebook_url", "zarait_url"):
            raw = self.data.get(name, "").strip()
            if raw and not raw.lower().startswith(("https://", "http://")):
                self.add_error(name, "Enter a full URL beginning with https:// or http://.")
        return data

    @property
    def sections(self):
        return [(title, [self[name] for name in names]) for title, names in (
            ("Website & Support", ("tagline", "contact_email", "contact_phone", "zarait_url")),
            ("Social Media Links", ("linkedin_url", "instagram_url", "x_url", "youtube_url", "facebook_url")),
            ("About", ("about_title", "about_short_text", "about_content")),
            ("Terms & Conditions", ("terms_title", "terms_effective_date", "terms_content", "terms_governing_law")),
        )]
