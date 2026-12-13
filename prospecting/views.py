import csv

from django.conf import settings
from django.contrib import messages
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from accounts.models import audit
from accounts.permissions import phase2, manager_required
from crm import services as crm
from crm.models import Lead

from .categories import CATEGORIES, CATEGORY_CHOICES, osm_tag_label
from .models import Business, SearchJob, WebStatus
from .services.runner import start_job

POPULAR_CITIES = ["Mumbai", "Pune", "Thane", "Navi Mumbai", "Nashik", "Nagpur", "Ahmedabad", "Bengaluru", "Hyderabad", "Delhi"]


def _jobs(request):
    return SearchJob.objects.filter(organization=request.user.organization)


@manager_required
def search_home(request):
    org = request.user.organization
    if request.method == "POST":
        cat = request.POST.get("category")
        city = (request.POST.get("city") or "").strip()[:80]
        if cat not in CATEGORIES or not city:
            messages.error(request, "Pick a business type and type a city.")
            return redirect("search_home")
        if _jobs(request).filter(status__in=["queued", "running", "checking"]).count() >= 2:
            messages.error(request, "Two searches are already running. Wait for one to finish.")
            return redirect("search_home")
        radius = {"auto": None, "exact": 0, "1": 1.0, "2": 2.0, "5": 5.0}.get(request.POST.get("radius", "auto"))
        job = SearchJob.objects.create(organization=org, created_by=request.user, category=cat, city=city.title(), radius_km=radius)
        audit(request, "Search run", f"{job}")
        start_job(job)
        return redirect("search_job", pk=job.pk)
    return render(request, "prospecting/search_home.html", {
        "categories": CATEGORY_CHOICES, "cities": POPULAR_CITIES, "jobs": _jobs(request)[:15],
        "provider": settings.SEARCH_PROVIDER, "google": bool(settings.GOOGLE_PLACES_API_KEY),
        "grid": settings.GRID_ROWS * settings.GRID_COLS,
    })


def _job_results(request, job):
    qs = job.businesses.all()
    if request.GET.get("gap", "1") == "1":
        qs = qs.exclude(web_status=WebStatus.OK)
    if request.GET.get("phone") == "1":
        qs = qs.exclude(phone="")
    return qs.order_by("locality", "name")


def _job_stats(job):
    bs = job.businesses.all()
    return {
        "found": bs.count() or max(job.raw_count - job.dupes_merged, 0), "dupes": job.dupes_merged,
        "noweb": bs.filter(web_status=WebStatus.NONE).count(),
        "gaps": bs.filter(web_status__in=[WebStatus.NONE, WebStatus.DOWN, WebStatus.INSECURE, WebStatus.NOT_MOBILE]).count(),
        "pending": bs.filter(web_status=WebStatus.PENDING).count(),
    }


@manager_required
def search_job(request, pk):
    job = get_object_or_404(_jobs(request), pk=pk)
    rows = _job_results(request, job)
    in_crm = set(Lead.objects.filter(organization=job.organization, business__in=rows).values_list("business_id", flat=True))
    return render(request, "prospecting/search_job.html", {
        "job": job, "rows": rows[:300], "row_total": rows.count(), "in_crm": in_crm, "stats": _job_stats(job),
        "gap": request.GET.get("gap", "1"), "phone": request.GET.get("phone", ""),
        "reps": crm.executives(job.organization), "osm_tag": osm_tag_label(job.category),
        "cols": settings.GRID_COLS, "cells_total": len(job.cells) or settings.GRID_ROWS * settings.GRID_COLS,
        "cells_done": sum(1 for c in job.cells if c.get("state") == "done"),
    })


@manager_required
def search_job_status(request, pk):
    """Polled by the live grid every 1.5 s while a search runs."""
    job = get_object_or_404(_jobs(request), pk=pk)
    return JsonResponse({"status": job.status, "status_label": job.get_status_display(), "cells": job.cells,
                         "error": job.error, "stats": _job_stats(job), "active": job.is_active})


@manager_required
def web_statuses(request, pk):
    """Latest website badge for the given businesses on this search page (used for live updates)."""
    job = get_object_or_404(_jobs(request), pk=pk)
    ids = [int(i) for i in request.GET.get("ids", "").split(",") if i.isdigit()][:400]
    rows = job.businesses.filter(pk__in=ids).values_list("pk", "web_status")
    labels = dict(WebStatus.choices)
    from .models import WEB_STATUS_CSS
    return JsonResponse({"statuses": {pk: {"status": st, "label": labels[st], "css": WEB_STATUS_CSS[st]} for pk, st in rows},
                         "pending": job.businesses.filter(web_status=WebStatus.PENDING).count(),
                         "active": job.is_active})


@manager_required
@require_POST
def add_to_crm(request, pk):
    job = get_object_or_404(_jobs(request), pk=pk)
    ids = request.POST.getlist("biz")
    businesses = Business.objects.filter(organization=request.user.organization, pk__in=ids)
    if phase2():
        method = request.POST.get("method", "territory")
    else:  # Semester 1: one login per company, so every lead belongs to the person adding it
        method = f"rep:{request.user.pk}"
    n = crm.create_leads(request, businesses, method, search=job)
    if n:
        messages.success(request, f"{n} businesses added to the CRM.")
    else:
        messages.info(request, "Those businesses were already in the CRM.")
    return redirect(f"/find/{job.pk}/?gap={request.POST.get('gap', '1')}&phone={request.POST.get('phone', '')}")


@manager_required
def export_job(request, pk):
    job = get_object_or_404(_jobs(request), pk=pk)
    audit(request, "Search exported", str(job))
    resp = HttpResponse(content_type="text/csv")
    resp["Content-Disposition"] = f'attachment; filename="leadlens-{job.category}-{job.city.lower()}-{timezone.localdate()}.csv"'
    w = csv.writer(resp)
    w.writerow(["Name", "Area", "Address", "Phone", "Email", "Website", "Website status", "Rating", "Reviews", "Source", "Latitude", "Longitude"])
    for b in job.businesses.all().order_by("locality", "name"):
        w.writerow([b.name, b.locality, b.address, b.phone, b.email, b.website, b.get_web_status_display(),
                    b.rating or "", b.review_count or "", b.source_label, b.lat, b.lng])
    return resp
