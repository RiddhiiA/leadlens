def nav(request):
    u = getattr(request, "user", None)
    if not (u and u.is_authenticated and u.organization_id):
        return {}
    from .models import Lead
    path = request.path
    items = [
        ("dashboard", "Dashboard", "/", path == "/"),
        ("find", "Find leads", "/find/", path.startswith("/find")),
        ("leads", "Leads", "/leads/", path.startswith("/leads")),
        ("pipeline", "Pipeline", "/pipeline/", path.startswith("/pipeline")),
        ("team", "Team & territories", "/team/", path.startswith("/team")),
    ]
    if not u.is_manager:
        items = [i for i in items if i[0] != "find"]
    if u.is_org_admin:
        items.append(("audit", "Audit log", "/audit/", path.startswith("/audit")))
    return {"nav_items": items, "nav_lead_count": Lead.objects.visible_to(u).open().count()}
