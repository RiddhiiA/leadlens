from django.conf import settings
from django.db import models
from django.utils import timezone

from accounts.models import Organization
from prospecting.models import Business


class Stage(models.TextChoices):
    NEW = "new", "New"
    CONTACTED = "contacted", "Contacted"
    INTERESTED = "interested", "Interested"
    PROPOSAL = "proposal", "Proposal sent"
    WON = "won", "Won"
    LOST = "lost", "Lost"


OPEN_STAGES = [Stage.NEW, Stage.CONTACTED, Stage.INTERESTED, Stage.PROPOSAL]
CLOSED_STAGES = [Stage.WON, Stage.LOST]


class LeadQuerySet(models.QuerySet):
    def for_org(self, org):
        return self.filter(organization=org)

    def visible_to(self, user):
        """The one place that decides who sees which leads. Executives see only their own."""
        qs = self.filter(organization_id=user.organization_id)
        if not user.is_manager:
            qs = qs.filter(assigned_to=user)
        return qs

    def open(self):
        return self.filter(stage__in=OPEN_STAGES)


class Lead(models.Model):
    organization = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name="leads")
    business = models.ForeignKey(Business, on_delete=models.CASCADE, related_name="leads")
    stage = models.CharField(max_length=20, choices=Stage.choices, default=Stage.NEW, db_index=True)
    assigned_to = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="leads")
    value = models.PositiveIntegerField(default=0, help_text="Estimated deal value in ₹")
    follow_up_at = models.DateTimeField(null=True, blank=True, db_index=True)
    lost_reason = models.CharField(max_length=200, blank=True)
    # Timestamps for research: time-to-first-contact and time-to-close
    created_at = models.DateTimeField(default=timezone.now, db_index=True)
    first_contact_at = models.DateTimeField(null=True, blank=True)
    closed_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)
    source_search = models.ForeignKey("prospecting.SearchJob", on_delete=models.SET_NULL, null=True, blank=True)

    objects = LeadQuerySet.as_manager()

    class Meta:
        ordering = ["-created_at"]
        constraints = [models.UniqueConstraint(fields=["organization", "business"], name="one_lead_per_business")]

    def __str__(self):
        return self.business.name

    @property
    def is_open(self):
        return self.stage in OPEN_STAGES

    @property
    def is_overdue(self):
        return bool(self.follow_up_at and self.is_open and self.follow_up_at < timezone.now())

    @property
    def hours_to_first_contact(self):
        if self.first_contact_at:
            return (self.first_contact_at - self.created_at).total_seconds() / 3600
        return None


class Activity(models.Model):
    class Type(models.TextChoices):
        CALL = "call", "Call"
        WHATSAPP = "whatsapp", "WhatsApp"
        EMAIL = "email", "Email"
        MEETING = "meeting", "Meeting"
        NOTE = "note", "Note"
        STAGE = "stage", "Stage change"
        ASSIGN = "assign", "Assignment"
        FOLLOWUP = "followup", "Follow-up set"
        CREATED = "created", "Created"

    CONTACT_TYPES = {Type.CALL, Type.WHATSAPP, Type.EMAIL, Type.MEETING}

    lead = models.ForeignKey(Lead, on_delete=models.CASCADE, related_name="activities")
    type = models.CharField(max_length=20, choices=Type.choices)
    text = models.TextField(blank=True)
    OUTCOMES = [("connected", "Connected"), ("no_answer", "No answer"), ("call_back", "Asked to call back"),
                ("wrong_number", "Wrong number"), ("not_interested", "Not interested")]
    outcome = models.CharField(max_length=40, blank=True, choices=OUTCOMES)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True)
    from_stage = models.CharField(max_length=20, blank=True)
    to_stage = models.CharField(max_length=20, blank=True)
    created_at = models.DateTimeField(default=timezone.now, db_index=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name_plural = "activities"


class Assignment(models.Model):
    """Full assignment history, including the method used (lets Sem 2 compare methods)."""
    class Method(models.TextChoices):
        ROUND_ROBIN = "roundrobin", "Round-robin"
        TERRITORY = "territory", "By territory"
        LOAD = "load", "Lowest workload"
        MANUAL = "manual", "Chosen by manager"

    lead = models.ForeignKey(Lead, on_delete=models.CASCADE, related_name="assignments")
    assigned_to = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name="+")
    assigned_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name="+")
    method = models.CharField(max_length=20, choices=Method.choices)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["-created_at"]
