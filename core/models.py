from django.core.validators import URLValidator
from django.db import models


ABOUT_CONTENT = """What is Printeze?
Printeze is a QR-based printing platform designed to make document printing easier and more private. Customers scan a participating shop's QR, upload a document, choose print settings, and receive a short request code. No customer account is required, and each upload goes to the selected shop.

Why we built it
Personal messaging apps can leave print shops with WhatsApp clutter, unclear print instructions, poorly organized queues, and accidental wrong-document printing. Printeze brings documents and preferences together in a shop-specific request without asking customers to share their phone numbers.

How it works
Scan → Upload → Choose settings → Submit → Receive code → Print
Give your request code to the shop operator, who checks your preferences and completes the print request.

Simple, organized, and privacy-conscious
Printeze aims for a fast customer experience and an organized shop queue. Documents are held temporarily to fulfil requests and are intended to be removed after completion, cancellation, or expiry through the service's retention workflow. Visible or printed information can still be copied or retained by devices and printers; no absolute deletion guarantee is made."""


class SiteSettings(models.Model):
    # A fixed primary key plus a database constraint permits at most one record.
    id = models.PositiveSmallIntegerField(primary_key=True, default=1, editable=False)
    site_name = models.CharField(max_length=80, default="Printeze", editable=False)
    tagline = models.CharField(max_length=180, default="Scan. Upload. Print. Deleted.")
    linkedin_url = models.URLField(blank=True, validators=[URLValidator(schemes=["https", "http"])])
    instagram_url = models.URLField(blank=True, validators=[URLValidator(schemes=["https", "http"])])
    x_url = models.URLField("X / Twitter URL", blank=True, validators=[URLValidator(schemes=["https", "http"])])
    youtube_url = models.URLField(blank=True, validators=[URLValidator(schemes=["https", "http"])])
    facebook_url = models.URLField(blank=True, validators=[URLValidator(schemes=["https", "http"])])
    zarait_url = models.URLField("ZaraIT URL", blank=True, validators=[URLValidator(schemes=["https", "http"])])
    about_title = models.CharField(max_length=180, default="About Printeze")
    about_short_text = models.TextField(default="Printeze helps print shops receive customer documents through a simple QR-based workflow—without requiring customers to create an account or send files through personal messaging apps.")
    about_content = models.TextField(default=ABOUT_CONTENT)
    terms_title = models.CharField(max_length=180, default="Terms & Conditions")
    terms_content = models.TextField(default="These terms describe the Printeze service. By using Printeze, you agree to the applicable terms.")
    terms_effective_date = models.DateField(blank=True, null=True)
    terms_governing_law = models.TextField(blank=True)
    contact_email = models.EmailField(blank=True)
    contact_phone = models.CharField(max_length=40, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name_plural = "site settings"
        constraints = [models.CheckConstraint(condition=models.Q(id=1), name="site_settings_singleton")]

    @classmethod
    def current(cls):
        """Read once per render; public reads never need to create a record."""
        return cls.objects.filter(pk=1).first() or cls()

    @property
    def social_links(self):
        # Defense in depth for values inserted outside the validated form.
        from django.core.exceptions import ValidationError
        validate = URLValidator(schemes=["https", "http"])
        links = []
        for label, field in (("LinkedIn", "linkedin_url"), ("Instagram", "instagram_url"),
                             ("X / Twitter", "x_url"), ("YouTube", "youtube_url"), ("Facebook", "facebook_url")):
            url = getattr(self, field)
            try:
                validate(url)
            except ValidationError:
                continue
            links.append((label, url))
        return links

    @property
    def valid_zarait_url(self):
        from django.core.exceptions import ValidationError
        try:
            URLValidator(schemes=["https", "http"])(self.zarait_url)
        except ValidationError:
            return ""
        return self.zarait_url
