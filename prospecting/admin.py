from django.contrib import admin

from .models import Business, SearchJob, WebsiteCheck


@admin.register(Business)
class BusinessAdmin(admin.ModelAdmin):
    list_display = ("name", "category", "city", "locality", "phone", "web_status", "organization")
    list_filter = ("organization", "category", "city", "web_status")
    search_fields = ("name", "phone", "website")


admin.site.register(SearchJob, list_display=("__str__", "organization", "status", "raw_count", "dupes_merged", "created_at"))
admin.site.register(WebsiteCheck, list_display=("business", "status", "http_status", "response_ms", "checked_at"))
