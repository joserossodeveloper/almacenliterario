from django.conf import settings
from django.http import Http404, HttpResponse


def ads_txt(request):
    if not settings.ADS_TXT:
        raise Http404
    return HttpResponse(settings.ADS_TXT.replace("|", "\n") + "\n", content_type="text/plain")
