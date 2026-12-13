from django.conf import settings
import csv
import json
from datetime import datetime, time

from django.contrib import messages
from django.db.models import Count, Q, Sum
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from accounts.models import User, audit
from accounts.permissions import manager_required, org_required, phase2, phase2_required
from prospecting.categories import CATEGORIES

from . import services
from .forms import ActivityForm, LeadUpdateForm
from .models import CLOSED_STAGES, OPEN_STAGES, Assignment, Lead, Stage


def _leads(request):
    return Lead.objects.visible_to(request.user).select_related("business", "assigned_to")


@org_required
def dashboard(request):
    leads = _leads(request)
    now = timezone.now()
    open_ = leads.filter(stage__in=OPEN_STAGES)
    won, lost = leads.filter(stage=Stage.WON).count(), leads.filter(stage=Stage.LOST).count()
    by_stage = {r["stage"]: r["n"] for r in leads.values("stage").annotate(n=Count("id"))}
    stage_rows = [(s.label, by_stage.get(s.value, 0)) for s in Stage]
    max_stage = max([n for _, n in stage_rows] + [1])
    overdue = open_.filter(follow_up_at__lt=now).order_by("follow_up_at")
    team = []
    if request.user.is_manager and phase2():
        for rep in services.executives(request.user.organization):
            mine = Lead.objects.filter(assigned_to=rep, organization=request.user.organization)
            w, l = mine.filter(stage=Stage.WON).count(), mine.filter(stage=Stage.LOST).count()
            hours = [x.hours_to_first_contact for x in mine.exclude(first_contact_at=None).only("created_at", "first_contact_at")]
            avg = sum(hours) / len(hours) if hours else None
            team.append({"rep": rep, "open": mine.filter(stage__in=OPEN_STAGES).count(), "won": w,
                         "rate": round(w / (w + l) * 100) if w + l else 0, "avg_fc": avg})
    return render(request, "crm/dashboard.html", {
        "open_count": open_.count(), "won": won, "win_rate": round(won / (won + lost) * 100) if won + lost else 0,
        "pipeline_value": open_.aggregate(v=Sum("value"))["v"] or 0, "overdue": overdue[:8], "overdue_count": overdue.count(),
        "stage_rows": [(lbl, n, n / max_stage * 100) for lbl, n in stage_rows], "team": team,
        "due_today": open_.filter(follow_up_at__date=timezone.localdate()).order_by("follow_up_at")[:8],
    })


@org_required
def lead_list(request):
    qs = _leads(request)
    f = {k: request.GET.get(k, "") for k in ("q", "stage", "rep", "web", "sort")}
    if f["q"]:
        qs = qs.filter(Q(business__name__icontains=f["q"]) | Q(business__locality__icontains=f["q"]) | Q(business__phone__icontains=f["q"]))
    if f["stage"]:
        qs = qs.filter(stage=f["stage"])
    if f["web"]:
        qs = qs.filter(business__web_status=f["web"])
    if request.user.is_manager and f["rep"]:
        qs = qs.filter(assigned_to__isnull=True) if f["rep"] == "none" else qs.filter(assigned_to_id=f["rep"])
    order = {"due": ["follow_up_at"], "value": ["-value"], "name": ["business__name"]}.get(f["sort"], ["-created_at"])
    qs = qs.order_by(*order)
    if request.GET.get("export") == "csv":
        return _export_leads(request, qs)
    return render(request, "crm/lead_list.html", {
        "leads": qs[:500], "total": qs.count(), "f": f, "stages": Stage.choices,
        "reps": services.executives(request.user.organization),
        "web_choices": [("none", "No website"), ("down", "Site down"), ("insecure", "Not secure"), ("notmobile", "Not mobile-friendly"), ("ok", "Website OK")],
    })


def _export_leads(request, qs):
    audit(request, "Leads exported", f"{qs.count()} rows")
    resp = HttpResponse(content_type="text/csv")
    resp["Content-Disposition"] = f'attachment; filename="leadlens-leads-{timezone.localdate()}.csv"'
    w = csv.writer(resp)
    w.writerow(["Business", "Category", "City", "Area", "Phone", "Website", "Website status", "Stage", "Salesperson", "Value", "Follow-up", "Created"])
    for l in qs:
        b = l.business
        w.writerow([b.name, CATEGORIES.get(b.category, {}).get("name", b.category), b.city, b.locality, b.phone, b.website,
                    b.get_web_status_display(), l.get_stage_display(), l.assigned_to.display_name if l.assigned_to else "",
                    l.value, l.follow_up_at.date() if l.follow_up_at else "", l.created_at.date()])
    return resp


@org_required
def lead_detail(request, pk):
    lead = get_object_or_404(_leads(request), pk=pk)
    initial = {"stage": lead.stage, "value": lead.value, "lost_reason": lead.lost_reason,
               "follow_up": timezone.localtime(lead.follow_up_at).date() if lead.follow_up_at else None}
    return render(request, "crm/lead_detail.html", {
        "lead": lead, "b": lead.business, "update_form": LeadUpdateForm(initial=initial), "activity_form": ActivityForm(),
        # Semester 1 has one login, so assignment entries would only say "assigned to yourself"
        "activities": (lead.activities if phase2() else lead.activities.exclude(type="assign")).select_related("user")[:100],
        "assignments": lead.assignments.select_related("assigned_to", "assigned_by"),
        "web_checks": lead.business.web_checks.all()[:5], "reps": services.executives(request.user.organization),
        "category_name": CATEGORIES.get(lead.business.category, {}).get("name", ""),
        "wa_number": _wa_number(lead.business.phone), "ai_live": bool(settings.GEMINI_API_KEY),
    })


def _wa_number(phone):
    """Digits for a wa.me link. Indian 10-digit numbers get the 91 country code."""
    digits = "".join(ch for ch in (phone or "") if ch.isdigit()).lstrip("0")
    if len(digits) == 10:
        digits = "91" + digits
    return digits if len(digits) >= 11 else ""


@org_required
@require_POST
def lead_update(request, pk):
    lead = get_object_or_404(_leads(request), pk=pk)
    form = LeadUpdateForm(request.POST)
    if form.is_valid():
        d = form.cleaned_data
        if d["value"] != lead.value:
            lead.value = d["value"]
            lead.save(update_fields=["value", "updated_at"])
        services.set_stage(lead, d["stage"], request.user, request, d.get("lost_reason", ""))
        new_fu = timezone.make_aware(datetime.combine(d["follow_up"], time(10, 0))) if d["follow_up"] else None
        old_fu = timezone.localtime(lead.follow_up_at).date() if lead.follow_up_at else None
        if (d["follow_up"] or None) != old_fu and lead.is_open:
            services.set_follow_up(lead, new_fu, request.user)
        messages.success(request, "Lead updated.")
    else:
        messages.error(request, "Check the values and try again.")
    return redirect("lead_detail", pk=pk)


@org_required
@require_POST
def lead_log(request, pk):
    lead = get_object_or_404(_leads(request), pk=pk)
    form = ActivityForm(request.POST)
    if form.is_valid():
        d = form.cleaned_data
        services.log_activity(lead, d["type"], d["text"], request.user, d["outcome"])
        messages.success(request, "Activity logged.")
    return redirect("lead_detail", pk=pk)


@phase2_required
@manager_required
@require_POST
def lead_reassign(request, pk):
    lead = get_object_or_404(_leads(request), pk=pk)
    rep = get_object_or_404(User, pk=request.POST.get("rep"), organization=request.user.organization)
    services.assign(lead, rep, Assignment.Method.MANUAL, request.user)
    audit(request, "Lead reassigned", f"{lead.business.name} to {rep.display_name}")
    messages.success(request, f"Assigned to {rep.display_name}.")
    return redirect("lead_detail", pk=pk)


@phase2_required
@manager_required
@require_POST
def bulk_reassign(request):
    rep = get_object_or_404(User, pk=request.POST.get("rep"), organization=request.user.organization)
    ids = request.POST.getlist("lead")
    leads = _leads(request).filter(pk__in=ids)
    for lead in leads:
        services.assign(lead, rep, Assignment.Method.MANUAL, request.user)
    audit(request, "Bulk reassign", f"{leads.count()} leads to {rep.display_name}")
    messages.success(request, f"{len(ids)} leads assigned to {rep.display_name}.")
    return redirect(request.POST.get("next") or "lead_list")


@phase2_required
@org_required
def pipeline(request):
    leads = _leads(request)
    cols = []
    for s in Stage:
        ls = leads.filter(stage=s.value).order_by("-updated_at")
        cols.append({"stage": s, "leads": ls[:40], "count": ls.count(), "total": ls.aggregate(v=Sum("value"))["v"] or 0})
    return render(request, "crm/pipeline.html", {"cols": cols})


@phase2_required
@org_required
@require_POST
def pipeline_move(request):
    data = json.loads(request.body or "{}")
    lead = get_object_or_404(_leads(request), pk=data.get("lead"))
    stage = data.get("stage")
    if stage not in Stage.values:
        return JsonResponse({"ok": False, "error": "Unknown stage"}, status=400)
    services.set_stage(lead, stage, request.user, request)
    return JsonResponse({"ok": True, "message": f"{lead.business.name} moved to {Stage(stage).label}"})


# ------------------------------------------------------------------ AI helpers (Semester 1)
@org_required
@require_POST
def lead_ai(request, pk, kind):
    """Generate an AI pitch or plain-language website report for a lead. Returns JSON."""
    from . import ai
    lead = get_object_or_404(_leads(request), pk=pk)
    sender = request.user.get_full_name() or request.user.username
    out = ai.generate(kind, lead, channel=request.POST.get("channel", "whatsapp"),
                      tone=request.POST.get("tone", "friendly"),
                      agency=request.user.organization.name, sender=sender)
    return JsonResponse(out)


@org_required
@require_POST
def lead_ai_sent(request, pk):
    """The salesperson sent the pitch: log it, which moves a New lead to Contacted."""
    lead = get_object_or_404(_leads(request), pk=pk)
    channel = request.POST.get("channel", "whatsapp")
    channel = channel if channel in ("whatsapp", "email") else "whatsapp"
    text = (request.POST.get("text") or "").strip()[:2000]
    if not text:
        return JsonResponse({"ok": False, "error": "The message is empty."}, status=400)
    services.log_activity(lead, channel, f"AI pitch sent:\n{text}", request.user)
    lead.refresh_from_db()
    return JsonResponse({"ok": True, "stage": lead.get_stage_display()})
