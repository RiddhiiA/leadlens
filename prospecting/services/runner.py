"""Runs a SearchJob: geocode city -> split into grid -> search each cell -> merge duplicates -> save -> check websites."""
import logging
import threading
import traceback

from django.conf import settings
from django.db import close_old_connections as _close_old_connections, connection, transaction
from django.utils import timezone

from ..models import Business, SearchJob, SearchResult
from .area import search_box
from .dedupe import Deduper
from .providers import DemoProvider, ProviderError, get_providers
from .website_check import check_many

log = logging.getLogger("prospecting")



def close_old_connections():
    """Tidy stale database connections in a background thread.

    Skipped inside a transaction (as in tests that run the search synchronously): there Django
    would close the open test connection, which PostgreSQL then reports as "connection is closed".
    """
    if not connection.in_atomic_block:
        _close_old_connections()


def make_grid(bbox, rows, cols):
    s, w, n, e = bbox
    dlat, dlng = (n - s) / rows, (e - w) / cols
    cells = []
    for r in range(rows):
        for c in range(cols):
            cells.append({"row": r, "col": c, "bbox": [s + r * dlat, w + c * dlng, s + (r + 1) * dlat, w + (c + 1) * dlng],
                          "locality": "", "state": "wait", "n": 0})
    return cells


def _save_cells(job):
    job.save(update_fields=["cells", "raw_count", "dupes_merged", "status"])


def find_existing(org, place):
    qs = Business.objects.filter(organization=org)
    if place.get("osm_id"):
        b = qs.filter(osm_id=place["osm_id"]).first()
        if b:
            return b
    if place.get("google_place_id"):
        b = qs.filter(google_place_id=place["google_place_id"]).first()
        if b:
            return b
    return None


def run_search_job(job_id):
    close_old_connections()
    job = SearchJob.objects.select_related("organization").get(pk=job_id)
    primary, extras = get_providers()
    job.provider = "+".join([primary.name] + [p.name for p in extras])
    job.status = SearchJob.Status.RUNNING
    job.started_at = timezone.now()
    job.save(update_fields=["provider", "status", "started_at"])
    try:
        geo = primary.geocode(job.city)
        bbox = search_box(geo, job.radius_km)
        job.bbox = bbox
        job.area_label = geo["label"][:300]
        cells = make_grid(bbox, settings.GRID_ROWS, settings.GRID_COLS)
        demo_locs = primary.localities(job.city) if isinstance(primary, DemoProvider) else None
        job.cells = [{k: v for k, v in c.items() if k != "bbox"} for c in cells]
        job.save(update_fields=["bbox", "area_label", "cells"])

        dedupe = Deduper()

        def cell_of(lat, lng):
            if lat is None or lng is None:
                return 0
            s_, w_, n_, e_ = bbox
            r = min(max(int((lat - s_) / ((n_ - s_) / settings.GRID_ROWS)), 0), settings.GRID_ROWS - 1)
            c = min(max(int((lng - w_) / ((e_ - w_) / settings.GRID_COLS)), 0), settings.GRID_COLS - 1)
            return r * settings.GRID_COLS + c

        if hasattr(primary, "search_area"):
            # Fast path: whole city in one request, then sort results into grid cells
            for c in job.cells:
                c["state"] = "scan"
            _save_cells(job)
            places = primary.search_area(job.category, bbox)
            per_cell = [[] for _ in cells]
            for p in places:
                per_cell[cell_of(p.get("lat"), p.get("lng"))].append(p)
            for i, cell in enumerate(cells):
                lat_c = (cell["bbox"][0] + cell["bbox"][2]) / 2
                lng_c = (cell["bbox"][1] + cell["bbox"][3]) / 2
                job.cells[i]["locality"] = primary.locality_name(lat_c, lng_c) or f"Area {i + 1}"
            for i, cell in enumerate(cells):
                cell_places = per_cell[i]
                for extra in extras:  # Google caps results per query, so it still needs the grid
                    try:
                        cell_places = cell_places + extra.search_cell(job.category, cell["bbox"])
                    except ProviderError as e:
                        log.warning("extra provider failed: %s", e)
                for p in cell_places:
                    p["locality"] = p.get("locality") or job.cells[i]["locality"]
                    job.raw_count += 1
                    if dedupe.add(p, i):
                        job.dupes_merged += 1
                job.cells[i].update(state="done", n=len(cell_places))
                if extras or i % 6 == 5:
                    _save_cells(job)
            _save_cells(job)
        else:
            # Cell-by-cell path (demo provider)
            for i, cell in enumerate(cells):
                job.cells[i].update(state="scan", locality=demo_locs[i % len(demo_locs)] if demo_locs else "")
                _save_cells(job)
                cell_places = primary.search_cell(job.category, cell["bbox"])
                for extra in extras:
                    try:
                        cell_places += extra.search_cell(job.category, cell["bbox"])
                    except ProviderError as e:
                        log.warning("extra provider failed: %s", e)
                for p in cell_places:
                    p["locality"] = p.get("locality") or job.cells[i]["locality"] or f"Area {i + 1}"
                    job.raw_count += 1
                    if dedupe.add(p, i):
                        job.dupes_merged += 1
                job.cells[i].update(state="done", n=len(cell_places))
                _save_cells(job)
        merged = dedupe.items

        # Save businesses (re-using any the org already has from earlier searches)
        org = job.organization
        to_check = []
        with transaction.atomic():
            for place, cell_index in merged:  # noqa
                b = find_existing(org, place)
                if b is None:
                    b = Business(organization=org, category=job.category, city=job.city)
                for f in ("name", "phone", "website", "email", "address", "locality", "lat", "lng",
                          "rating", "review_count", "osm_id", "google_place_id"):
                    val = place.get(f)
                    if val not in (None, "") and not getattr(b, f):
                        setattr(b, f, val[:500] if isinstance(val, str) else val)
                b.sources = ",".join(sorted(set(filter(None, (b.sources + "," + place["source"]).split(",")))))
                b.save()
                SearchResult.objects.get_or_create(job=job, business=b, defaults={"cell_index": cell_index})
                if b.web_checked_at is None:
                    to_check.append(b)

        job.status = SearchJob.Status.CHECKING
        job.save(update_fields=["status"])
        check_many(to_check)

        job.status = SearchJob.Status.DONE
        job.finished_at = timezone.now()
        job.save(update_fields=["status", "finished_at"])
        log.info("search %s done: %s businesses, %s dupes", job.pk, len(merged), job.dupes_merged)
    except ProviderError as e:
        _fail(job, str(e))
    except Exception as e:  # keep the job record honest about what went wrong
        log.error("search %s crashed\n%s", job.pk, traceback.format_exc())
        _fail(job, f"Something went wrong while searching: {e}")
    finally:
        close_old_connections()


def _fail(job, msg):
    job.status = SearchJob.Status.FAILED
    job.error = msg
    job.finished_at = timezone.now()
    job.save(update_fields=["status", "error", "finished_at"])


def start_job(job):
    """Kick off a job according to SEARCH_RUNNER."""
    if settings.SEARCH_RUNNER == "worker":
        return  # the worker process picks up queued jobs
    if settings.SEARCH_RUNNER == "sync":  # used by tests
        run_search_job(job.pk)
        return
    threading.Thread(target=run_search_job, args=(job.pk,), daemon=True).start()
