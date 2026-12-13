"""Creates a demo workspace that matches the prototype: PixelCraft Studio with 6 users and 60 leads with history."""
import math
import random
from datetime import timedelta

from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from accounts.models import AuditLog, Organization, Territory, User
from crm.models import Activity, Assignment, Lead, Stage
from prospecting.categories import CATEGORIES
from prospecting.models import Business, WebsiteCheck
from prospecting.services.providers import DEMO_CITIES, DEMO_WORDS

USERS = [("anjali", "Anjali", "Desai", "admin"), ("rohan", "Rohan", "Mehta", "manager"), ("priya", "Priya", "Nair", "executive"),
         ("rahul", "Rahul", "Patil", "executive"), ("sneha", "Sneha", "Iyer", "executive"), ("imran", "Imran", "Shaikh", "executive")]
NOTES = ["Owner asked for sample sites", "Receptionist took message, call back after 5", "Interested, wants pricing for basic site",
         "Already talking to another agency", "Asked about Google Maps ranking too", "Wants WhatsApp booking button"]


class Command(BaseCommand):
    help = "Create the PixelCraft Studio demo workspace (password for every user: leadlens123)."

    def add_arguments(self, parser):
        parser.add_argument("--reset", action="store_true", help="Delete the existing demo workspace first")

    @transaction.atomic
    def handle(self, *args, **o):
        if o["reset"]:
            Organization.objects.filter(name="PixelCraft Studio").delete()
            User.objects.filter(username__in=[u[0] for u in USERS]).delete()
        if Organization.objects.filter(name="PixelCraft Studio").exists():
            self.stdout.write("Demo workspace already exists. Use --reset to rebuild it.")
            return
        rng = random.Random(2026)
        now = timezone.now()
        org = Organization.objects.create(name="PixelCraft Studio")
        users = {}
        for un, fn, ln, role in USERS:
            u = User(username=un, first_name=fn, last_name=ln, email=f"{un}@pixelcraft.in", role=role, organization=org)
            u.set_password("leadlens123")
            u.save()
            users[un] = u
        execs = [u for u in users.values() if u.role == "executive"]
        locs = DEMO_CITIES["mumbai"][1][:20]
        for i, loc in enumerate(locs):
            Territory.objects.create(organization=org, city="Mumbai", locality=loc, owner=execs[i % len(execs)])

        for i in range(60):
            cat = ["dental", "realestate", "coaching"][i % 3]
            pre, suf = DEMO_WORDS[cat]
            loc = rng.choice(locs)
            name = f"{rng.choice(pre)} {rng.choice(suf)}"
            has_site = rng.random() > 0.38
            status = "none"
            if has_site:
                status = rng.choices(["ok", "insecure", "notmobile", "down"], [45, 25, 20, 10])[0]
            b = Business.objects.create(
                organization=org, name=name, category=cat, city="Mumbai", locality=loc, sources="demo",
                phone="+91 9" + str(rng.randint(1000, 9999)) + " " + str(rng.randint(10000, 99999)) if rng.random() < 0.9 else "",
                website=f"https://www.{name.lower().replace(' ', '').replace('’', '')}.example" if has_site else "",
                rating=round(3.1 + rng.random() * 1.8, 1), review_count=int(rng.random() ** 2 * 480) + 3,
                web_status=status, web_checked_at=now, osm_id=f"seed{i}")
            WebsiteCheck.objects.create(business=b, url=b.website, status=status, reachable=status not in ("none", "down"),
                                        https=status in ("ok", "notmobile"), ssl_valid=status in ("ok", "notmobile"),
                                        mobile_viewport=status == "ok", response_ms=rng.randint(400, 4000) if has_site else None)
            created = now - timedelta(days=4 + rng.random() * 56)
            lo, hi = CATEGORIES[cat]["value"]
            rep = Territory.objects.get(organization=org, locality=loc).owner
            lead = Lead.objects.create(organization=org, business=b, created_at=created, assigned_to=rep,
                                       value=round((lo + rng.random() * (hi - lo)) / 1000) * 1000)
            Activity.objects.create(lead=lead, type="created", user=users["rohan"], text="Added to CRM from search", created_at=created)
            Assignment.objects.create(lead=lead, assigned_to=rep, assigned_by=users["rohan"], method="territory", created_at=created + timedelta(hours=1))
            Activity.objects.create(lead=lead, type="assign", user=users["rohan"], text=f"Assigned to {rep.display_name} (by territory)", created_at=created + timedelta(hours=1))
            if rng.random() < 0.12:
                continue
            r = rng.random()
            delay_h = 0.5 + rng.random() * 3.5 if r < 0.3 else 4 + rng.random() * 20 if r < 0.6 else 24 + rng.random() * 48 if r < 0.85 else 72 + rng.random() * 120
            fc = created + timedelta(hours=delay_h)
            lead.first_contact_at = fc
            Activity.objects.create(lead=lead, type="call", user=rep, text="Introductory call", outcome="connected", created_at=fc)
            Activity.objects.create(lead=lead, type="stage", user=rep, from_stage="new", to_stage="contacted", text="Stage changed from New to Contacted", created_at=fc)
            if rng.random() < 0.7:
                Activity.objects.create(lead=lead, type="note", user=rep, text=rng.choice(NOTES), created_at=fc + timedelta(hours=1))
            z = (-1.4 + (1.2 if status == "none" else 0.7 if status != "ok" else -0.9) + math.log10(b.review_count + 1) * 0.5
                 + (1.1 if delay_h < 4 else 0.5 if delay_h < 24 else -0.3 if delay_h < 72 else -1.0)
                 + {"dental": 0.4, "realestate": 0.5, "coaching": 0.2}[cat] + (rng.random() - 0.5) * 1.4)
            p = 1 / (1 + math.exp(-z))
            if (now - created).days > 20:
                end = Stage.WON if rng.random() < p else Stage.LOST
                if end == Stage.WON:
                    Activity.objects.create(lead=lead, type="email", user=rep, text="Sent proposal", created_at=fc + timedelta(days=2))
                lead.stage, lead.closed_at = end, fc + timedelta(days=5)
                Activity.objects.create(lead=lead, type="stage", user=rep, from_stage="contacted", to_stage=end,
                                        text=f"Stage changed from Contacted to {Stage(end).label}", created_at=lead.closed_at)
            else:
                lead.stage = rng.choice([Stage.CONTACTED, Stage.INTERESTED, Stage.PROPOSAL])
                lead.follow_up_at = now + timedelta(days=rng.random() * 9 - 3)
            lead.save()
        for i, (u, a, d) in enumerate([("rohan", "Search run", "Dental clinics in Mumbai"), ("rohan", "Search run", "Real estate agents in Mumbai"),
                                       ("anjali", "User added", "imran@pixelcraft.in as Executive")]):
            log = AuditLog.objects.create(organization=org, user=users[u], action=a, detail=d)
            AuditLog.objects.filter(pk=log.pk).update(created_at=now - timedelta(days=i + 2))
        self.stdout.write(self.style.SUCCESS("Demo workspace ready. Sign in as rohan / anjali / priya with password leadlens123"))
