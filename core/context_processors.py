from django.conf import settings


def public_site(request):
    """Non-secret public configuration shared by marketing and legal pages."""
    return {
        "site_url": settings.SITE_URL,
        "support_email": settings.SUPPORT_EMAIL,
        "legal_effective_date": settings.LEGAL_EFFECTIVE_DATE,
        "governing_law": settings.GOVERNING_LAW,
    }
