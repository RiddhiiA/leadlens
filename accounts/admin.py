from django.contrib import admin
from django.contrib.auth.admin import UserAdmin

from .models import AuditLog, Organization, Territory, User


@admin.register(User)
class LeadLensUserAdmin(UserAdmin):
    list_display = ("username", "email", "first_name", "organization", "role", "is_active")
    list_filter = ("organization", "role", "is_active")
    fieldsets = UserAdmin.fieldsets + (("LeadLens", {"fields": ("organization", "role", "phone")}),)


admin.site.register(Organization)
admin.site.register(Territory, list_display=("locality", "city", "owner", "organization"), list_filter=("organization", "city"))
admin.site.register(AuditLog, list_display=("created_at", "organization", "user", "action", "detail"), list_filter=("organization", "action"))
