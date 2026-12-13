"""Real website checks: is it reachable, on HTTPS with a valid certificate, and mobile-ready?"""
import hashlib
import ipaddress
import re
import socket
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


class BlockedAddress(Exception):
    """The URL points at a private or internal address, so we refuse to fetch it."""


def assert_public(url):
    """Stop the server from being used to reach its own network (SSRF protection).

    Website addresses come from OpenStreetMap, which anyone can edit, so a listing could point at
    http://127.0.0.1 or a cloud metadata address. Every address the host name resolves to must be public.
    """
    from urllib.parse import urlsplit
    parts = urlsplit(url)
    host = parts.hostname
    if parts.scheme not in ("http", "https") or not host:
        raise BlockedAddress("Only http and https web addresses are checked")
    try:
        infos = socket.getaddrinfo(host, parts.port or (443 if parts.scheme == "https" else 80), proto=socket.IPPROTO_TCP)
    except socket.gaierror:
        raise requests.exceptions.ConnectionError(f"Domain not found: {host}")
    for info in infos:
        ip = ipaddress.ip_address(info[4][0].split("%")[0])
        if not ip.is_global or ip.is_multicast:
            raise BlockedAddress(f"Blocked private or internal address for {host}")


MAX_REDIRECTS = 5


def _fetch(url, verify):
    """GET a page, following redirects by hand so every hop is checked by assert_public."""
    t0 = time.monotonic()
    headers = {"User-Agent": settings.HTTP_USER_AGENT.replace("LeadLens", "Mozilla/5.0 LeadLens")}
    for _ in range(MAX_REDIRECTS + 1):
        assert_public(url)
        r = requests.get(url, timeout=settings.WEBSITE_CHECK_TIMEOUT, verify=verify, stream=True,
                         allow_redirects=False, headers=headers)
        if r.is_redirect and r.headers.get("location"):
            url = requests.compat.urljoin(r.url, r.headers["location"])
            r.close()
            continue
        break
    else:
        raise requests.exceptions.TooManyRedirects("Too many redirects")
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
    except (requests.RequestException, BlockedAddress) as e:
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
