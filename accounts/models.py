from django.conf import settings
from django.contrib.auth.models import AbstractUser
from django.db import models


class Organization(models.Model):
    """A company workspace. Every piece of business data belongs to exactly one organization."""
    name = models.CharField(max_length=150)
    created_at = models.DateTimeField(auto_now_add=True)
    round_robin_pointer = models.PositiveIntegerField(default=0)

    def __str__(self):
        return self.name


class User(AbstractUser):
    class Role(models.TextChoices):
        ADMIN = "admin", "Admin"
        MANAGER = "manager", "Manager"
        EXECUTIVE = "executive", "Executive"

    organization = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name="members", null=True, blank=True)
    role = models.CharField(max_length=20, choices=Role.choices, default=Role.EXECUTIVE)
    phone = models.CharField(max_length=20, blank=True)

    @property
    def is_manager(self):
        return self.role in (self.Role.ADMIN, self.Role.MANAGER)

    @property
    def is_org_admin(self):
        return self.role == self.Role.ADMIN

    @property
    def display_name(self):
        return self.get_full_name() or self.username

    @property
    def initials(self):
        parts = self.display_name.split()
        return "".join(p[0] for p in parts[:2]).upper() or "?"

    def __str__(self):
        return self.display_name


class Territory(models.Model):
    """A locality (e.g. Andheri) owned by one salesperson, used by 'assign by territory'."""
    organization = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name="territories")
    city = models.CharField(max_length=80)
    locality = models.CharField(max_length=120)
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="territories")

    class Meta:
        unique_together = ("organization", "city", "locality")
        ordering = ["city", "locality"]
        verbose_name_plural = "territories"

    def __str__(self):
        return f"{self.locality}, {self.city}"


class AuditLog(models.Model):
    """Who did what, when. Append-only; useful for security (Sem 2) and research data (Sem 3)."""
    organization = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name="audit_logs")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True)
    action = models.CharField(max_length=80)
    detail = models.TextField(blank=True)
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.created_at:%Y-%m-%d %H:%M} {self.action}"


def audit(request_or_user, action, detail="", org=None):
    """Record an audit event. Accepts a request (captures IP) or a user."""
    request = request_or_user if hasattr(request_or_user, "user") else None
    user = request.user if request else request_or_user
    ip = None
    if request:
        ip = (request.META.get("HTTP_X_FORWARDED_FOR", "").split(",")[0].strip() or request.META.get("REMOTE_ADDR")) or None
    org = org or getattr(user, "organization", None)
    if org:
        AuditLog.objects.create(organization=org, user=user if getattr(user, "pk", None) else None,
                                action=action, detail=detail[:2000], ip_address=ip)
