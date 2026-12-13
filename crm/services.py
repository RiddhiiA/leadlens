"""Business rules for leads. Views call these; they never change leads directly."""
from django.db import transaction
from django.db.models import Count, Q
from django.utils import timezone

from accounts.models import Organization, Territory, User, audit
from prospecting.categories import default_value

from .models import OPEN_STAGES, Activity, Assignment, Lead, Stage


def executives(org):
    return User.objects.filter(organization=org, role=User.Role.EXECUTIVE, is_active=True).order_by("id")


# ------------------------------------------------------------ assignment methods
def pick_round_robin(org, lead=None):
    reps = list(executives(org))
    if not reps:
        return None
    with transaction.atomic():
        o = Organization.objects.select_for_update().get(pk=org.pk)
        rep = reps[o.round_robin_pointer % len(reps)]
        o.round_robin_pointer += 1
        o.save(update_fields=["round_robin_pointer"])
    return rep


def pick_territory(org, lead):
    b = lead.business
    t = Territory.objects.filter(organization=org, city__iexact=b.city, locality__iexact=b.locality).select_related("owner").first()
    if t is None and b.locality:
        # New locality seen for the first time: create it and give it to the next person in rotation
        owner = pick_round_robin(org)
        t = Territory.objects.create(organization=org, city=b.city, locality=b.locality, owner=owner)
    if t and t.owner and t.owner.is_active:
        return t.owner
    return pick_round_robin(org)


def pick_lowest_load(org, lead=None):
    return (executives(org).annotate(n=Count("leads", filter=Q(leads__stage__in=OPEN_STAGES)))
            .order_by("n", "id").first())


PICKERS = {
    Assignment.Method.ROUND_ROBIN: pick_round_robin,
    Assignment.Method.TERRITORY: pick_territory,
    Assignment.Method.LOAD: pick_lowest_load,
}


def assign(lead, rep, method, by):
    if rep is None or lead.assigned_to_id == rep.pk:
        return
    lead.assigned_to = rep
    lead.save(update_fields=["assigned_to", "updated_at"])
    Assignment.objects.create(lead=lead, assigned_to=rep, assigned_by=by, method=method)
    Activity.objects.create(lead=lead, type=Activity.Type.ASSIGN, user=by,
                            text=f"Assigned to {rep.display_name} ({Assignment.Method(method).label.lower()})")


# ------------------------------------------------------------ lifecycle
def create_leads(request, businesses, method_key, search=None):
    """Add businesses to the CRM. method_key: 'none', a picker key, or 'rep:<user id>'."""
    org, user = request.user.organization, request.user
    created = 0
    fixed_rep = None
    if method_key.startswith("rep:"):
        fixed_rep = User.objects.filter(organization=org, pk=method_key[4:]).first()
    for b in businesses:
        if b.organization_id != org.pk:
            continue  # never trust ids from the browser
        lead, is_new = Lead.objects.get_or_create(organization=org, business=b,
                                                  defaults={"value": default_value(b.category), "source_search": search})
        if not is_new:
            continue
        created += 1
        Activity.objects.create(lead=lead, type=Activity.Type.CREATED, user=user, text="Added to CRM from search")
        if fixed_rep:
            assign(lead, fixed_rep, Assignment.Method.MANUAL, user)
        elif method_key in PICKERS:
            assign(lead, PICKERS[method_key](org, lead), method_key, user)
    if created:
        audit(request, "Leads added", f"{created} leads, assignment: {method_key}")
    return created


def set_stage(lead, stage, user, request=None, lost_reason=""):
    if lead.stage == stage:
        return
    old = lead.stage
    lead.stage = stage
    fields = ["stage", "updated_at"]
    if stage in (Stage.WON, Stage.LOST):
        lead.closed_at = timezone.now()
        lead.follow_up_at = None
        fields += ["closed_at", "follow_up_at"]
        if stage == Stage.LOST:
            lead.lost_reason = lost_reason[:200]
            fields.append("lost_reason")
    elif lead.closed_at:
        lead.closed_at = None
        fields.append("closed_at")
    lead.save(update_fields=fields)
    Activity.objects.create(lead=lead, type=Activity.Type.STAGE, user=user, from_stage=old, to_stage=stage,
                            text=f"Stage changed from {Stage(old).label} to {Stage(stage).label}"
                                 + (f". Reason: {lost_reason}" if lost_reason else ""))
    if request:
        audit(request, "Stage changed", f"{lead.business.name}: {Stage(old).label} to {Stage(stage).label}")


def log_activity(lead, type_, text, user, outcome=""):
    act = Activity.objects.create(lead=lead, type=type_, text=text, user=user, outcome=outcome)
    if type_ in Activity.CONTACT_TYPES:
        if not lead.first_contact_at:
            lead.first_contact_at = act.created_at
            lead.save(update_fields=["first_contact_at", "updated_at"])
        if lead.stage == Stage.NEW:
            set_stage(lead, Stage.CONTACTED, user)
    return act


def set_follow_up(lead, when, user):
    lead.follow_up_at = when
    lead.save(update_fields=["follow_up_at", "updated_at"])
    Activity.objects.create(lead=lead, type=Activity.Type.FOLLOWUP, user=user,
                            text=f"Follow-up set for {timezone.localtime(when):%d %b %Y}" if when else "Follow-up cleared")
