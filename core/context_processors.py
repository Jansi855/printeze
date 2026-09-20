from django.conf import settings
from .models import SiteSettings


def public_site(request):
    """Non-secret public configuration shared by marketing and legal pages."""
    current = getattr(request, "_site_settings", None)
    if current is None:
        current = request._site_settings = SiteSettings.current()
    return {
        "site_settings": current,
        "site_url": settings.SITE_URL,
        "support_email": current.contact_email if not current._state.adding else settings.SUPPORT_EMAIL,
        "support_phone": current.contact_phone,
        "legal_effective_date": settings.LEGAL_EFFECTIVE_DATE,
        "governing_law": current.terms_governing_law if not current._state.adding else settings.GOVERNING_LAW,
    }
