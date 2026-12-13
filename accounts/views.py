from django.contrib import messages
from django.contrib.auth import login
from django.contrib.auth.views import LoginView
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from .forms import AddMemberForm, SignupForm
from .models import AuditLog, Territory, User, audit
from .permissions import admin_required, manager_required, org_required, phase2_required


class AuditedLoginView(LoginView):
    template_name = "accounts/login.html"

    def form_valid(self, form):
        resp = super().form_valid(form)
        audit(self.request, "Signed in")
        return resp


def signup(request):
    if request.user.is_authenticated:
        return redirect("dashboard")
    form = SignupForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        user = form.save()
        login(request, user)
        audit(request, "Workspace created", user.organization.name)
        messages.success(request, f"Welcome to LeadLens. {user.organization.name} is ready.")
        return redirect("dashboard")
    return render(request, "accounts/signup.html", {"form": form})


@phase2_required
@org_required
def team(request):
    org = request.user.organization
    members = org.members.filter(is_active=True).order_by("role", "first_name")
    executives = members.filter(role=User.Role.EXECUTIVE)
    territories = Territory.objects.filter(organization=org).select_related("owner")
    cities = sorted({t.city for t in territories})
    city = request.GET.get("city") or (cities[0] if cities else "")
    form = AddMemberForm() if request.user.is_org_admin else None
    return render(request, "accounts/team.html", {
        "members": members, "executives": executives, "cities": cities, "city": city,
        "territories": territories.filter(city=city) if city else territories, "form": form,
    })


@phase2_required
@admin_required
@require_POST
def add_member(request):
    form = AddMemberForm(request.POST)
    if form.is_valid():
        d = form.cleaned_data
        user = User(username=d["username"], email=d["email"], first_name=d["first_name"], last_name=d["last_name"],
                    role=d["role"], organization=request.user.organization)
        user.set_password(d["password"])
        user.save()
        audit(request, "User added", f"{user.email} as {user.get_role_display()}")
        messages.success(request, f"{user.display_name} can now sign in as {user.get_role_display()}.")
    else:
        for field, errs in form.errors.items():
            messages.error(request, f"{field}: {' '.join(errs)}")
    return redirect("team")


@phase2_required
@manager_required
@require_POST
def set_territory_owner(request, pk):
    t = get_object_or_404(Territory, pk=pk, organization=request.user.organization)
    owner_id = request.POST.get("owner") or None
    owner = None
    if owner_id:
        owner = get_object_or_404(User, pk=owner_id, organization=request.user.organization)
    t.owner = owner
    t.save(update_fields=["owner"])
    audit(request, "Territory changed", f"{t} to {owner.display_name if owner else 'nobody'}")
    messages.success(request, f"{t.locality} now belongs to {owner.display_name if owner else 'nobody'}.")
    return redirect(f"/team/?city={t.city}")


@phase2_required
@admin_required
def audit_log(request):
    logs = AuditLog.objects.filter(organization=request.user.organization).select_related("user")[:300]
    return render(request, "accounts/audit_log.html", {"logs": logs})
