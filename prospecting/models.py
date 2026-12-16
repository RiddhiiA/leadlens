from django.conf import settings
from django.db import models

from accounts.models import Organization
from .categories import CATEGORY_CHOICES


class WebStatus(models.TextChoices):
    PENDING = "pending", "Checking…"
    NONE = "none", "No website"
    DOWN = "down", "Site down"
    INSECURE = "insecure", "Not secure"
    NOT_MOBILE = "notmobile", "Not mobile-friendly"
    OK = "ok", "Website OK"


WEB_STATUS_CSS = {"pending": "pending", "none": "opp", "down": "opp", "insecure": "warn", "notmobile": "warn", "ok": "ok"}


class Business(models.Model):
    """A real business found by a search. Scoped to the organization that found it."""
    organization = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name="businesses")
    name = models.CharField(max_length=255)
    category = models.CharField(max_length=30, choices=CATEGORY_CHOICES)
    city = models.CharField(max_length=80)
    locality = models.CharField(max_length=120, blank=True)
    address = models.CharField(max_length=500, blank=True)
    phone = models.CharField(max_length=80, blank=True)
    email = models.EmailField(blank=True)
    website = models.URLField(max_length=500, blank=True)
    lat = models.FloatField(null=True, blank=True)
    lng = models.FloatField(null=True, blank=True)
    rating = models.FloatField(null=True, blank=True)
    review_count = models.PositiveIntegerField(null=True, blank=True)
    # Source identifiers make re-running a search idempotent
    osm_id = models.CharField(max_length=40, blank=True, db_index=True)
    google_place_id = models.CharField(max_length=200, blank=True, db_index=True)
    sources = models.CharField(max_length=60, blank=True, help_text="Comma-separated: osm, google, demo")
    # Latest website check, denormalised for fast filtering (full history in WebsiteCheck)
    web_status = models.CharField(max_length=20, choices=WebStatus.choices, default=WebStatus.PENDING, db_index=True)
    web_checked_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["name"]
        indexes = [models.Index(fields=["organization", "category", "city"])]

    def __str__(self):
        return self.name

    @property
    def web_css(self):
        return WEB_STATUS_CSS.get(self.web_status, "pending")

    @property
    def has_gap(self):
        return self.web_status in (WebStatus.NONE, WebStatus.DOWN, WebStatus.INSECURE, WebStatus.NOT_MOBILE)

    @property
    def source_label(self):
        names = {"osm": "OpenStreetMap", "google": "Google Places", "demo": "Demo data"}
        return " + ".join(names.get(s, s) for s in self.sources.split(",") if s)


class WebsiteCheck(models.Model):
    """Every website check ever run. Keeping history lets you study site quality over time (Sem 3)."""
    business = models.ForeignKey(Business, on_delete=models.CASCADE, related_name="web_checks")
    checked_at = models.DateTimeField(auto_now_add=True)
    url = models.URLField(max_length=500, blank=True)
    final_url = models.URLField(max_length=500, blank=True)
    status = models.CharField(max_length=20, choices=WebStatus.choices)
    http_status = models.PositiveIntegerField(null=True, blank=True)
    reachable = models.BooleanField(default=False)
    https = models.BooleanField(default=False)
    ssl_valid = models.BooleanField(default=False)
    mobile_viewport = models.BooleanField(default=False)
    response_ms = models.PositiveIntegerField(null=True, blank=True)
    page_bytes = models.PositiveIntegerField(null=True, blank=True)
    error = models.CharField(max_length=300, blank=True)

    class Meta:
        ordering = ["-checked_at"]


class SearchJob(models.Model):
    class Status(models.TextChoices):
        QUEUED = "queued", "Queued"
        RUNNING = "running", "Running"
        CHECKING = "checking", "Checking websites"
        DONE = "done", "Done"
        FAILED = "failed", "Failed"

    organization = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name="search_jobs")
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True)
    category = models.CharField(max_length=30, choices=CATEGORY_CHOICES)
    city = models.CharField(max_length=80)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.QUEUED, db_index=True)
    provider = models.CharField(max_length=20, blank=True)
    bbox = models.JSONField(null=True, blank=True)  # [south, west, north, east] actually searched
    area_label = models.CharField(max_length=300, blank=True, help_text="What the map matched for the typed place")
    radius_km = models.FloatField(null=True, blank=True, help_text="Empty = automatic, 0 = exact boundary")
    cells = models.JSONField(default=list)          # [{row, col, locality, state, n}]
    raw_count = models.PositiveIntegerField(default=0)
    dupes_merged = models.PositiveIntegerField(default=0)
    error = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    businesses = models.ManyToManyField(Business, through="SearchResult", related_name="search_jobs")

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.get_category_display()} in {self.city}"

    @property
    def area_size(self):
        if not self.bbox:
            return ""
        from .services.area import box_size_km
        w, h = box_size_km(self.bbox)
        return f"about {w:.1f} × {h:.1f} km" if max(w, h) < 10 else f"about {w:.0f} × {h:.0f} km"

    @property
    def map_url(self):
        if not self.bbox:
            return ""
        s, w, n, e = self.bbox
        return f"https://www.openstreetmap.org/?minlon={w:.5f}&minlat={s:.5f}&maxlon={e:.5f}&maxlat={n:.5f}&box=yes"

    @property
    def results_ready(self):
        return self.status in (self.Status.CHECKING, self.Status.DONE, self.Status.FAILED)

    @property
    def is_active(self):
        return self.status in (self.Status.QUEUED, self.Status.RUNNING, self.Status.CHECKING)


class SearchResult(models.Model):
    job = models.ForeignKey(SearchJob, on_delete=models.CASCADE)
    business = models.ForeignKey(Business, on_delete=models.CASCADE)
    cell_index = models.PositiveSmallIntegerField(default=0)

    class Meta:
        unique_together = ("job", "business")


# ------------------------------------------------------------------ length safety net
from django.db.models.signals import pre_save  # noqa: E402
from django.dispatch import receiver  # noqa: E402


@receiver(pre_save)
def trim_long_text(sender, instance, **kwargs):
    """Trim text that is longer than its column before saving.

    OpenStreetMap is edited by volunteers, so a name, address or phone field can be unusually long.
    PostgreSQL rejects such a value and the whole search would stop; SQLite (used on a laptop)
    silently accepts it, which is why this only showed up online. Trimming keeps the search going.
    """
    if sender._meta.app_label not in ("prospecting", "crm", "accounts"):
        return
    for f in sender._meta.concrete_fields:
        if isinstance(f, models.CharField) and f.max_length and not f.choices:
            v = getattr(instance, f.attname)
            if isinstance(v, str) and len(v) > f.max_length:
                setattr(instance, f.attname, v[: f.max_length])
