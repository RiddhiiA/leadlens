"""Real website checks: is it reachable, on HTTPS with a valid certificate, and mobile-ready?"""
import hashlib
import re
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

import requests
import urllib3
from django.conf import settings
from django.utils import timezone

from ..models import Business, WebStatus, WebsiteCheck

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
VIEWPORT_RE = re.compile(rb"<meta[^>]+name=[\"']?viewport", re.I)
MAX_BYTES = 1_500_000


def normalise_url(url):
    """Cleans up the messy URLs people type into OpenStreetMap, e.g. 'http//www.x.com' or 'www.x.com, www.y.com'."""
    url = (url or "").strip().split()[0] if (url or "").strip() else ""
    url = url.split(",")[0].strip().strip("<>\"'")
    url = re.sub(r"^(https?)[:/]*", lambda m: m.group(1).lower() + "://", url, flags=re.I)  # http// , https:/ , HTTP:///
    if url and not re.match(r"^https?://", url, re.I):
        url = "http://" + url.lstrip("/")
    return url


def classify(result):
    if not result["url"]:
        return WebStatus.NONE
    if not result["reachable"]:
        return WebStatus.DOWN
    if not (result["https"] and result["ssl_valid"]):
        return WebStatus.INSECURE
    if not result["mobile_viewport"]:
        return WebStatus.NOT_MOBILE
    return WebStatus.OK


def _fetch(url, verify):
    t0 = time.monotonic()
    r = requests.get(url, timeout=settings.WEBSITE_CHECK_TIMEOUT, verify=verify, stream=True, allow_redirects=True,
                     headers={"User-Agent": settings.HTTP_USER_AGENT.replace("LeadLens", "Mozilla/5.0 LeadLens")})
    body = b""
    for chunk in r.iter_content(65536):
        body += chunk
        if len(body) > MAX_BYTES:
            break
    ms = int((time.monotonic() - t0) * 1000)
    return r, body, ms


def _simulated(url):
    """Demo-mode: deterministic results for *.example domains (they don't exist on the internet)."""
    h = int(hashlib.md5(url.encode()).hexdigest(), 16)
    up = h % 10 != 0
    secure = (h >> 4) % 100 > 28
    return dict(url=url, final_url=url if secure else url.replace("https://", "http://"), http_status=200 if up else None,
                reachable=up, https=secure, ssl_valid=secure, mobile_viewport=(h >> 8) % 100 > 40,
                response_ms=300 + (h >> 12) % 2500 if up else None, page_bytes=40000 + (h >> 16) % 900000 if up else None,
                error="" if up else "Connection refused (simulated)")


def check_url(url):
    url = normalise_url(url)
    res = dict(url=url, final_url="", http_status=None, reachable=False, https=False, ssl_valid=False,
               mobile_viewport=False, response_ms=None, page_bytes=None, error="")
    if not url:
        return res
    if settings.SEARCH_PROVIDER == "demo" and re.search(r"\.example(/|$)", url):
        return _simulated(url)
    try:
        try:
            r, body, ms = _fetch(url, verify=True)
            ssl_ok = True
        except requests.exceptions.SSLError as e:
            # Site exists but certificate is broken: fetch again without verification to learn the rest
            res["error"] = f"SSL: {str(e)[:150]}"
            r, body, ms = _fetch(url, verify=False)
            ssl_ok = False
        res.update(final_url=r.url[:500], http_status=r.status_code, reachable=r.status_code < 500,
                   response_ms=ms, page_bytes=len(body), mobile_viewport=bool(VIEWPORT_RE.search(body)))
        res["https"] = r.url.lower().startswith("https://")
        res["ssl_valid"] = res["https"] and ssl_ok
        # If the http:// address works but doesn't redirect, see whether https:// exists at all
    except requests.RequestException as e:
        res["error"] = str(e)[:300]
    return res


def save_result(business, result):
    status = classify(result)
    WebsiteCheck.objects.create(business=business, status=status, **{k: v for k, v in result.items() if v is not None})
    business.web_status = status
    business.web_checked_at = timezone.now()
    business.save(update_fields=["web_status", "web_checked_at"])
    return status


def check_business(business):
    return save_result(business, check_url(business.website))


def check_many(businesses, workers=24):
    """Check many websites quickly.

    1. Businesses with no website are marked instantly in two bulk queries.
    2. Real websites are fetched in parallel threads.
    3. Each result is saved the moment it arrives (not in list order), so one slow site never holds up the rest.
    Database writes stay in this thread, which keeps SQLite and Postgres both happy.
    """
    businesses = list(businesses)
    no_site = [b for b in businesses if not normalise_url(b.website)]
    with_site = [b for b in businesses if normalise_url(b.website)]

    if no_site:
        now = timezone.now()
        WebsiteCheck.objects.bulk_create([WebsiteCheck(business=b, status=WebStatus.NONE) for b in no_site], batch_size=500)
        Business.objects.filter(pk__in=[b.pk for b in no_site]).update(web_status=WebStatus.NONE, web_checked_at=now)
        for b in no_site:
            b.web_status, b.web_checked_at = WebStatus.NONE, now

    if with_site:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = {pool.submit(check_url, b.website): b for b in with_site}
            for f in as_completed(futures):
                b = futures[f]
                try:
                    result = f.result()
                except Exception as e:  # never let one odd site stop the batch
                    result = dict(url=normalise_url(b.website), reachable=False, https=False, ssl_valid=False,
                                  mobile_viewport=False, error=str(e)[:300])
                save_result(b, result)
    return [b.web_status for b in businesses]
