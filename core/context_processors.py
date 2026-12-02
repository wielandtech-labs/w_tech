from django.conf import settings
from django.core.exceptions import DisallowedHost


def seo(request):
    """Canonical URL and indexability for core/base.html's SEO tags."""
    try:
        host = request.get_host().split(":")[0].lower()
    except DisallowedHost:
        # The branded 400 page for a bad Host header renders through here too;
        # raising again would turn that 400 into a 500 (#90).
        host = ""
    return {
        "site_url": settings.SITE_URL,
        "canonical_url": settings.SITE_URL + request.path,
        "seo_indexable": host in settings.SEO_INDEXED_HOSTS,
    }
