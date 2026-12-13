from django.contrib import admin

from .models import Activity, Assignment, Lead


class ActivityInline(admin.TabularInline):
    model = Activity
    extra = 0


@admin.register(Lead)
class LeadAdmin(admin.ModelAdmin):
    list_display = ("business", "organization", "stage", "assigned_to", "value", "follow_up_at", "created_at")
    list_filter = ("organization", "stage")
    search_fields = ("business__name",)
    inlines = [ActivityInline]


admin.site.register(Assignment, list_display=("lead", "assigned_to", "method", "assigned_by", "created_at"))
