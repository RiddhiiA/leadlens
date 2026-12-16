import json
from unittest import mock

from django.test import TestCase, override_settings
from django.urls import reverse

from accounts.models import AuditLog, Organization, Territory, User
from crm import services
from crm.models import Activity, Assignment, Lead, Stage
from prospecting.models import Business, SearchJob, WebStatus
from prospecting.services.dedupe import is_same, merge_into
from prospecting.services.providers import OSMProvider
from prospecting.services.website_check import classify


def make_user(org, username, role):
    u = User(username=username, organization=org, role=role, first_name=username.title())
    u.set_password("pass12345!")
    u.save()
    return u


def make_biz(org, name="Smile Dental", locality="Andheri", **kw):
    return Business.objects.create(organization=org, name=name, category="dental", city="Mumbai", locality=locality, **kw)


@override_settings(LEADLENS_PHASE=2)  # these tests cover the full (Semester 2) app
class Base(TestCase):
    def setUp(self):
        self.org = Organization.objects.create(name="PixelCraft")
        self.other = Organization.objects.create(name="Rival Agency")
        self.admin = make_user(self.org, "anjali", "admin")
        self.mgr = make_user(self.org, "rohan", "manager")
        self.priya = make_user(self.org, "priya", "executive")
        self.rahul = make_user(self.org, "rahul", "executive")
        self.outsider = make_user(self.other, "spy", "manager")

    def lead(self, rep=None, org=None, **kw):
        org = org or self.org
        b = make_biz(org, **kw)
        return Lead.objects.create(organization=org, business=b, assigned_to=rep)


class IsolationTests(Base):
    def test_other_org_cannot_open_lead(self):
        l = self.lead(self.priya)
        self.client.force_login(self.outsider)
        self.assertEqual(self.client.get(reverse("lead_detail", args=[l.pk])).status_code, 404)
        self.assertEqual(self.client.post(reverse("lead_update", args=[l.pk]), {"stage": "won", "value": 1}).status_code, 404)

    def test_executive_sees_only_own_leads(self):
        mine, theirs = self.lead(self.priya, name="A"), self.lead(self.rahul, name="B")
        self.assertEqual(list(Lead.objects.visible_to(self.priya)), [mine])
        self.client.force_login(self.priya)
        self.assertEqual(self.client.get(reverse("lead_detail", args=[theirs.pk])).status_code, 404)
        self.assertEqual(self.client.get(reverse("lead_detail", args=[mine.pk])).status_code, 200)

    def test_manager_sees_all_in_org_only(self):
        self.lead(self.priya, name="A"); self.lead(self.rahul, name="B"); self.lead(org=self.other, name="C")
        self.assertEqual(Lead.objects.visible_to(self.mgr).count(), 2)

    def test_executive_cannot_search_or_reassign(self):
        self.client.force_login(self.priya)
        self.assertEqual(self.client.get(reverse("search_home")).status_code, 403)
        l = self.lead(self.priya)
        self.assertEqual(self.client.post(reverse("lead_reassign", args=[l.pk]), {"rep": self.rahul.pk}).status_code, 403)

    def test_add_to_crm_ignores_foreign_business_ids(self):
        foreign = make_biz(self.other, name="Not yours")
        job = SearchJob.objects.create(organization=self.org, category="dental", city="Mumbai", status="done")
        self.client.force_login(self.mgr)
        self.client.post(reverse("add_to_crm", args=[job.pk]), {"biz": [foreign.pk], "method": "none"})
        self.assertFalse(Lead.objects.filter(business=foreign).exists())

    def test_cannot_reassign_to_user_in_other_org(self):
        l = self.lead(self.priya)
        self.client.force_login(self.mgr)
        self.assertEqual(self.client.post(reverse("lead_reassign", args=[l.pk]), {"rep": self.outsider.pk}).status_code, 404)


class AssignmentTests(Base):
    def test_round_robin_rotates(self):
        picks = [services.pick_round_robin(self.org).username for _ in range(4)]
        self.assertEqual(picks, ["priya", "rahul", "priya", "rahul"])

    def test_territory_uses_owner_and_creates_new_areas(self):
        Territory.objects.create(organization=self.org, city="Mumbai", locality="Andheri", owner=self.rahul)
        l = self.lead(locality="Andheri")
        self.assertEqual(services.pick_territory(self.org, l), self.rahul)
        l2 = self.lead(locality="Powai", name="X")
        services.pick_territory(self.org, l2)
        self.assertTrue(Territory.objects.filter(organization=self.org, locality="Powai").exists())

    def test_lowest_load(self):
        for i in range(3):
            self.lead(self.priya, name=f"P{i}")
        self.assertEqual(services.pick_lowest_load(self.org), self.rahul)

    def test_assignment_history_recorded(self):
        l = self.lead()
        services.assign(l, self.priya, Assignment.Method.TERRITORY, self.mgr)
        services.assign(l, self.rahul, Assignment.Method.MANUAL, self.mgr)
        self.assertEqual(l.assignments.count(), 2)
        self.assertEqual(l.assignments.first().method, "manual")


class LifecycleTests(Base):
    def test_first_contact_moves_new_to_contacted(self):
        l = self.lead(self.priya)
        services.log_activity(l, Activity.Type.CALL, "Hi", self.priya, "connected")
        l.refresh_from_db()
        self.assertEqual(l.stage, Stage.CONTACTED)
        self.assertIsNotNone(l.first_contact_at)

    def test_note_does_not_count_as_contact(self):
        l = self.lead(self.priya)
        services.log_activity(l, Activity.Type.NOTE, "thinking", self.priya)
        l.refresh_from_db()
        self.assertEqual(l.stage, Stage.NEW)
        self.assertIsNone(l.first_contact_at)

    def test_closing_clears_follow_up_and_sets_closed_at(self):
        from django.utils import timezone
        l = self.lead(self.priya)
        l.follow_up_at = timezone.now()
        l.save()
        services.set_stage(l, Stage.LOST, self.priya, lost_reason="Too expensive")
        l.refresh_from_db()
        self.assertIsNone(l.follow_up_at)
        self.assertIsNotNone(l.closed_at)
        self.assertEqual(l.lost_reason, "Too expensive")

    def test_pipeline_move_endpoint(self):
        l = self.lead(self.priya)
        self.client.force_login(self.priya)
        r = self.client.post(reverse("pipeline_move"), json.dumps({"lead": l.pk, "stage": "interested"}), content_type="application/json")
        self.assertTrue(r.json()["ok"])
        l.refresh_from_db()
        self.assertEqual(l.stage, "interested")
        self.assertTrue(AuditLog.objects.filter(action="Stage changed").exists())


class DedupeAndWebTests(TestCase):
    def test_same_phone_is_duplicate(self):
        self.assertTrue(is_same({"name": "A", "phone": "+91 98200 11111"}, {"name": "B", "phone": "098200-11111"}))

    def test_same_name_nearby_is_duplicate(self):
        a = {"name": "Smile Dental Clinic", "lat": 19.1, "lng": 72.85}
        b = {"name": "smile dental clinic.", "lat": 19.1005, "lng": 72.8502}
        self.assertTrue(is_same(a, b))

    def test_same_name_far_apart_is_not(self):
        self.assertFalse(is_same({"name": "Smile Dental", "lat": 19.0, "lng": 72.8}, {"name": "Smile Dental", "lat": 19.2, "lng": 72.9}))

    def test_merge_keeps_both_sources(self):
        m = merge_into({"name": "A", "phone": "", "source": "osm"}, {"name": "A", "phone": "123", "source": "google"})
        self.assertEqual(m["phone"], "123")
        self.assertEqual(m["source"], "google,osm")

    def test_classify(self):
        base = dict(url="https://x.in", reachable=True, https=True, ssl_valid=True, mobile_viewport=True)
        self.assertEqual(classify({**base, "url": ""}), WebStatus.NONE)
        self.assertEqual(classify({**base, "reachable": False}), WebStatus.DOWN)
        self.assertEqual(classify({**base, "ssl_valid": False}), WebStatus.INSECURE)
        self.assertEqual(classify({**base, "mobile_viewport": False}), WebStatus.NOT_MOBILE)
        self.assertEqual(classify(base), WebStatus.OK)

    def test_osm_parse(self):
        el = {"type": "node", "id": 42, "lat": 19.1, "lon": 72.8,
              "tags": {"name": "Pearl Dental", "phone": "+91 22 1234 5678;+91 98", "website": "pearl.in", "addr:suburb": "Andheri"}}
        p = OSMProvider._parse(el)
        self.assertEqual((p["name"], p["phone"], p["osm_id"], p["locality"]), ("Pearl Dental", "+91 22 1234 5678", "n42", "Andheri"))
        self.assertIsNone(OSMProvider._parse({"type": "node", "id": 1, "tags": {}}))


@override_settings(SEARCH_PROVIDER="demo", SEARCH_RUNNER="sync", GRID_ROWS=2, GRID_COLS=3)
class SearchFlowTests(Base):
    def test_full_search_to_crm(self):
        self.client.force_login(self.mgr)
        r = self.client.post(reverse("search_home"), {"category": "dental", "city": "mumbai"})
        job = SearchJob.objects.get()
        self.assertRedirects(r, reverse("search_job", args=[job.pk]))
        self.assertEqual(job.status, "done", job.error)
        self.assertEqual(len(job.cells), 6)
        self.assertTrue(all(c["state"] == "done" for c in job.cells))
        self.assertGreater(job.businesses.count(), 0)
        self.assertFalse(job.businesses.filter(web_status="pending").exists())
        ids = list(job.businesses.values_list("pk", flat=True))
        self.client.post(reverse("add_to_crm", args=[job.pk]), {"biz": ids, "method": "roundrobin"})
        self.assertEqual(Lead.objects.filter(organization=self.org).count(), len(ids))
        self.assertFalse(Lead.objects.filter(assigned_to=None).exists())
        # Re-running the same search re-uses businesses instead of duplicating them
        self.client.post(reverse("search_home"), {"category": "dental", "city": "mumbai"})
        self.assertEqual(Business.objects.filter(organization=self.org).count(), len(ids))
        self.assertEqual(self.client.get(reverse("export_job", args=[job.pk])).status_code, 200)


class PageTests(Base):
    def test_every_page_renders_for_each_role(self):
        l = self.lead(self.priya)
        services.log_activity(l, "call", "hello", self.priya, "connected")
        job = SearchJob.objects.create(organization=self.org, category="dental", city="Mumbai", status="done")
        for user, pages in [
            (self.admin, ["dashboard", "lead_list", "pipeline", "team", "audit_log", "search_home"]),
            (self.mgr, ["dashboard", "lead_list", "pipeline", "team", "search_home"]),
            (self.priya, ["dashboard", "lead_list", "pipeline", "team"]),
        ]:
            self.client.force_login(user)
            for name in pages:
                self.assertEqual(self.client.get(reverse(name)).status_code, 200, f"{user} {name}")
        self.client.force_login(self.mgr)
        self.assertEqual(self.client.get(reverse("lead_detail", args=[l.pk])).status_code, 200)
        self.assertEqual(self.client.get(reverse("search_job", args=[job.pk])).status_code, 200)
        self.assertEqual(self.client.get(reverse("lead_list") + "?export=csv").status_code, 200)

    def test_signup_creates_admin_workspace(self):
        r = self.client.post(reverse("signup"), {"company": "New Co", "first_name": "Dev", "username": "dev", "email": "d@x.in",
                                                 "password1": "Str0ng-pass-99", "password2": "Str0ng-pass-99"})
        self.assertRedirects(r, reverse("dashboard"))
        u = User.objects.get(username="dev")
        self.assertEqual((u.role, u.organization.name), ("admin", "New Co"))

    def test_anonymous_redirected_to_login(self):
        self.assertEqual(self.client.get(reverse("dashboard")).status_code, 302)


class GeocodeFallbackTests(TestCase):
    """Nominatim returning 403 must not break searches."""

    def _resp(self, status, payload=None):
        from unittest.mock import MagicMock
        import requests
        r = MagicMock(status_code=status)
        r.json.return_value = payload or {}
        if status >= 400:
            r.raise_for_status.side_effect = requests.HTTPError(f"{status} Client Error: Forbidden")
        else:
            r.raise_for_status.return_value = None
        return r

    def test_photon_used_when_nominatim_forbidden(self):
        from unittest.mock import patch
        prov = OSMProvider()
        photon = {"features": [{"properties": {"countrycode": "IN", "extent": [72.77, 19.27, 72.99, 18.89]}}]}
        with patch.object(prov, "_nominatim", side_effect=__import__("requests").HTTPError("403 Forbidden")), \
             patch.object(prov.http, "get", return_value=self._resp(200, photon)):
            self.assertEqual(prov.geocode_city("Mumbai"), [18.89, 72.77, 19.27, 72.99])

    def test_builtin_table_when_both_fail(self):
        from unittest.mock import patch
        import requests
        prov = OSMProvider()
        with patch.object(prov, "_nominatim", side_effect=requests.HTTPError("403")), \
             patch.object(prov.http, "get", side_effect=requests.ConnectionError("down")):
            self.assertEqual(prov.geocode_city("Pune"), [18.43, 73.74, 18.63, 73.98])

    def test_clear_error_for_unknown_city_when_both_fail(self):
        from unittest.mock import patch
        import requests
        from prospecting.services.providers import ProviderError
        prov = OSMProvider()
        with patch.object(prov, "_nominatim", side_effect=requests.HTTPError("403")), \
             patch.object(prov.http, "get", side_effect=requests.ConnectionError("down")):
            with self.assertRaisesRegex(ProviderError, "HTTP_USER_AGENT"):
                prov.geocode_city("Kolhapur")

    def test_locality_comes_from_overpass_without_extra_requests(self):
        from unittest.mock import patch
        prov = OSMProvider()
        overpass = {"elements": [
            {"type": "node", "id": 1, "lat": 19.12, "lon": 72.85, "tags": {"place": "suburb", "name": "Andheri"}},
            {"type": "node", "id": 2, "lat": 19.06, "lon": 72.83, "tags": {"place": "suburb", "name": "Bandra"}},
            {"type": "node", "id": 3, "lat": 19.119, "lon": 72.846, "tags": {"name": "Pearl Dental", "amenity": "dentist"}},
        ]}
        with patch.object(prov.http, "post", return_value=self._resp(200, overpass)):
            places = prov.search_cell("dental", [19.0, 72.8, 19.2, 72.9])
        self.assertEqual([p["name"] for p in places], ["Pearl Dental"])  # suburb nodes aren't businesses
        self.assertEqual(prov.locality_name(19.118, 72.849), "Andheri")


@override_settings(SEARCH_PROVIDER="osm", SEARCH_RUNNER="sync", GRID_ROWS=2, GRID_COLS=2)
class FastSearchTests(Base):
    def test_osm_city_searched_in_one_request_and_bucketed(self):
        from unittest.mock import patch
        from prospecting.services.providers import empty_place
        prov = OSMProvider()
        places = [empty_place(name="South West Dental", lat=19.01, lng=72.81, osm_id="n1", source="osm"),
                  empty_place(name="North East Dental", lat=19.19, lng=72.89, osm_id="n2", source="osm"),
                  empty_place(name="North East Dental", lat=19.19, lng=72.89, osm_id="n2", source="osm")]  # dupe
        prov._last_places = [("Colaba", 19.05, 72.82), ("Powai", 19.15, 72.88)]
        with patch("prospecting.services.runner.get_providers", return_value=(prov, [])), \
             patch.object(prov, "geocode", return_value={"bbox": [19.0, 72.8, 19.2, 72.9], "lat": 19.1, "lng": 72.85, "label": "Mumbai"}), \
             patch.object(prov, "search_area", return_value=places) as area, \
             patch.object(prov, "search_cell") as cell, \
             patch("prospecting.services.runner.check_many"):
            job = SearchJob.objects.create(organization=self.org, category="dental", city="Mumbai")
            from prospecting.services.runner import run_search_job
            run_search_job(job.pk)
        job.refresh_from_db()
        self.assertEqual(area.call_count, 1)
        cell.assert_not_called()
        self.assertEqual(job.status, "done", job.error)
        self.assertEqual([c["n"] for c in job.cells], [1, 0, 0, 2])
        self.assertEqual(job.cells[0]["locality"], "Colaba")
        self.assertEqual(job.cells[3]["locality"], "Powai")
        self.assertEqual((job.businesses.count(), job.dupes_merged), (2, 1))


class DeduperTests(TestCase):
    def test_large_input_is_fast_and_correct(self):
        import time
        from prospecting.services.dedupe import Deduper
        d = Deduper()
        t = time.time()
        for i in range(6000):
            d.add({"name": f"Shop {i % 3000}", "phone": f"98200{i % 3000:05d}", "lat": 19.0, "lng": 72.8, "source": "osm"}, 0)
        self.assertEqual(len(d.items), 3000)
        self.assertLess(time.time() - t, 3)


class WebsiteCheckSpeedTests(Base):
    def test_messy_urls_from_osm_are_cleaned(self):
        from prospecting.services.website_check import normalise_url
        self.assertEqual(normalise_url("http//www.sagarresturant.com"), "http://www.sagarresturant.com")
        self.assertEqual(normalise_url("https:/x.in"), "https://x.in")
        self.assertEqual(normalise_url("www.a.in, www.b.in"), "http://www.a.in")
        self.assertEqual(normalise_url("HTTPS://Burmaburma.in/"), "https://Burmaburma.in/")
        self.assertEqual(normalise_url("  "), "")

    def test_no_website_marked_instantly_and_slow_site_does_not_block(self):
        import time
        from unittest.mock import patch
        from prospecting.services import website_check as wc
        slow = make_biz(self.org, name="Slow", website="https://slow.in")
        fast = make_biz(self.org, name="Fast", website="https://fast.in")
        none = [make_biz(self.org, name=f"None{i}") for i in range(50)]
        saved_order = []
        real_save = wc.save_result

        def fake_check(url):
            if "slow" in url:
                time.sleep(3)
            return dict(url=url, final_url=url, http_status=200, reachable=True, https=True, ssl_valid=True,
                        mobile_viewport=True, response_ms=10, page_bytes=100, error="")

        def spy_save(b, r):
            saved_order.append(b.name)
            return real_save(b, r)

        with patch.object(wc, "check_url", side_effect=fake_check), patch.object(wc, "save_result", side_effect=spy_save):
            wc.check_many([slow, fast] + none)
        self.assertEqual(saved_order, ["Fast", "Slow"])  # fast saved first even though slow was listed first
        self.assertEqual(Business.objects.filter(web_status="none").count(), 50)
        self.assertEqual(Business.objects.filter(web_status="pending").count(), 0)

    def test_live_badge_endpoint(self):
        job = SearchJob.objects.create(organization=self.org, category="dental", city="Mumbai", status="checking")
        b1 = make_biz(self.org, name="A", web_status="ok")
        b2 = make_biz(self.org, name="B")
        from prospecting.models import SearchResult
        SearchResult.objects.create(job=job, business=b1); SearchResult.objects.create(job=job, business=b2)
        self.client.force_login(self.mgr)
        d = self.client.get(reverse("web_statuses", args=[job.pk]) + f"?ids={b1.pk},{b2.pk}").json()
        self.assertEqual(d["statuses"][str(b1.pk)]["label"], "Website OK")
        self.assertEqual(d["pending"], 1)
        self.client.force_login(self.outsider)
        self.assertEqual(self.client.get(reverse("web_statuses", args=[job.pk])).status_code, 404)


class SearchAreaTests(Base):
    def test_small_place_is_widened_to_2km(self):
        from prospecting.services.area import box_size_km, search_box
        tiny = {"bbox": [19.2050, 72.8700, 19.2060, 72.8710], "lat": 19.2055, "lng": 72.8705, "label": "Thakur Complex"}
        w, h = box_size_km(search_box(tiny))
        self.assertAlmostEqual(w, 4.0, delta=0.1)
        self.assertAlmostEqual(h, 4.0, delta=0.1)

    def test_city_keeps_its_boundary_and_options_work(self):
        from prospecting.services.area import box_size_km, search_box
        city = {"bbox": [18.89, 72.77, 19.27, 72.99], "lat": 19.08, "lng": 72.88, "label": "Mumbai"}
        self.assertEqual(search_box(city), city["bbox"])
        self.assertAlmostEqual(box_size_km(search_box(city, 5.0))[1], 10.0, delta=0.1)
        tiny = {"bbox": [19.2, 72.87, 19.2001, 72.8701], "lat": 19.2, "lng": 72.87, "label": "x"}
        self.assertEqual(search_box(tiny, 0), tiny["bbox"])  # exact boundary on request

    def test_photon_point_result_without_extent(self):
        from unittest.mock import MagicMock, patch
        import requests
        prov = OSMProvider()
        resp = MagicMock(status_code=200)
        resp.raise_for_status.return_value = None
        resp.json.return_value = {"features": [{"geometry": {"coordinates": [72.8705, 19.2055]},
            "properties": {"countrycode": "IN", "name": "Thakur Complex", "district": "Kandivali East", "city": "Mumbai"}}]}
        with patch.object(prov, "_nominatim", side_effect=requests.HTTPError("403")), patch.object(prov.http, "get", return_value=resp):
            geo = prov.geocode("Thakur Complex")
        self.assertEqual(geo["label"], "Thakur Complex, Kandivali East, Mumbai")
        self.assertEqual(geo["bbox"], [19.2055, 72.8705, 19.2055, 72.8705])

    @override_settings(SEARCH_PROVIDER="osm", SEARCH_RUNNER="sync", GRID_ROWS=2, GRID_COLS=2)
    def test_job_records_what_was_searched(self):
        from unittest.mock import patch
        prov = OSMProvider()
        prov._last_places = []
        geo = {"bbox": [19.2050, 72.8700, 19.2060, 72.8710], "lat": 19.2055, "lng": 72.8705, "label": "Thakur Complex, Kandivali East"}
        with patch("prospecting.services.runner.get_providers", return_value=(prov, [])), \
             patch.object(prov, "geocode", return_value=geo), patch.object(prov, "search_area", return_value=[]), \
             patch("prospecting.services.runner.check_many"):
            self.client.force_login(self.mgr)
            self.client.post(reverse("search_home"), {"category": "restaurant", "city": "thakur complex", "radius": "auto"})
        job = SearchJob.objects.get()
        self.assertEqual(job.area_label, "Thakur Complex, Kandivali East")
        self.assertIn("4.0 × 4.0 km", job.area_size)
        page = self.client.get(reverse("search_job", args=[job.pk])).content.decode()
        self.assertIn("Searched: <b>Thakur Complex, Kandivali East</b>", page)
        self.assertIn("openstreetmap.org/?minlon=", page)


# ---------------------------------------------------------------- Semester 1 mode
@override_settings(LEADLENS_PHASE=1, GEMINI_API_KEY="")
class Semester1Tests(Base):
    def test_sem2_pages_are_hidden(self):
        self.client.force_login(self.admin)
        for name in ("team", "audit_log", "pipeline"):
            self.assertEqual(self.client.get(reverse(name)).status_code, 404, name)
        lead = self.lead()
        r = self.client.post(reverse("lead_reassign", args=[lead.pk]), {"rep": self.priya.pk})
        self.assertEqual(r.status_code, 404)

    def test_menu_has_no_sem2_items(self):
        self.client.force_login(self.admin)
        html = self.client.get(reverse("dashboard")).content.decode()
        self.assertNotIn("/pipeline/", html)
        self.assertNotIn("/team/", html)
        self.assertIn("/leads/", html)

    def test_lead_page_shows_ai_card_not_reassign(self):
        self.client.force_login(self.admin)
        lead = self.lead(rep=self.admin, phone="98200 12345")
        html = self.client.get(reverse("lead_detail", args=[lead.pk])).content.decode()
        self.assertIn("AI assistant", html)
        self.assertIn("https://wa.me/919820012345", html)
        self.assertNotIn("Reassign", html)
        self.assertNotIn("Assignment history", html)


@override_settings(LEADLENS_PHASE=1, GEMINI_API_KEY="")
class AITests(Base):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.admin)
        self.l = self.lead(rep=self.admin, phone="9820012345", email="dr@smile.in", rating=4.6, review_count=212)

    def test_template_pitch_without_key(self):
        r = self.client.post(reverse("lead_ai_pitch", args=[self.l.pk]), {"channel": "whatsapp", "tone": "friendly"})
        j = r.json()
        self.assertEqual(j["source"], "template")
        self.assertIn("Smile Dental", j["text"])
        self.assertIn("PixelCraft", j["text"])

    def test_email_pitch_has_subject(self):
        r = self.client.post(reverse("lead_ai_pitch", args=[self.l.pk]), {"channel": "email", "tone": "formal"})
        self.assertTrue(r.json()["text"].startswith("Subject:"))

    def test_report_mentions_no_website(self):
        Business.objects.filter(pk=self.l.business_id).update(web_status=WebStatus.NONE)
        r = self.client.post(reverse("lead_ai_report", args=[self.l.pk]))
        self.assertIn("no website", r.json()["text"])

    @override_settings(GEMINI_API_KEY="test-key")
    def test_gemini_used_and_prompt_has_no_contact_details(self):
        fake = mock.Mock(status_code=200)
        fake.json.return_value = {"candidates": [{"content": {"parts": [{"text": "Hi from Gemini"}]}}]}
        fake.raise_for_status.return_value = None
        with mock.patch("crm.ai.requests.post", return_value=fake) as post:
            j = self.client.post(reverse("lead_ai_pitch", args=[self.l.pk]), {"channel": "whatsapp"}).json()
        self.assertEqual(j, {"text": "Hi from Gemini", "source": "gemini"})
        prompt = json.dumps(post.call_args.kwargs["json"])
        self.assertIn("Smile Dental", prompt)
        self.assertNotIn("9820012345", prompt)
        self.assertNotIn("dr@smile.in", prompt)

    @override_settings(GEMINI_API_KEY="test-key")
    def test_gemini_failure_falls_back_to_template(self):
        with mock.patch("crm.ai.requests.post", side_effect=OSError("network down")):
            j = self.client.post(reverse("lead_ai_pitch", args=[self.l.pk])).json()
        self.assertEqual(j["source"], "template")
        self.assertIn("note", j)

    def test_mark_sent_logs_and_moves_to_contacted(self):
        r = self.client.post(reverse("lead_ai_sent", args=[self.l.pk]), {"channel": "whatsapp", "text": "Hello"})
        self.assertEqual(r.json()["ok"], True)
        self.l.refresh_from_db()
        self.assertEqual(self.l.stage, Stage.CONTACTED)
        self.assertIsNotNone(self.l.first_contact_at)
        self.assertTrue(self.l.activities.filter(type="whatsapp").exists())

    def test_other_company_cannot_use_ai_on_lead(self):
        self.client.force_login(self.outsider)
        r = self.client.post(reverse("lead_ai_pitch", args=[self.l.pk]))
        self.assertEqual(r.status_code, 404)

    def test_ai_needs_post(self):
        self.assertEqual(self.client.get(reverse("lead_ai_pitch", args=[self.l.pk])).status_code, 405)


class SSRFGuardTests(TestCase):
    def test_private_and_loopback_addresses_are_refused(self):
        from prospecting.services.website_check import check_url
        for url in ("http://127.0.0.1/", "http://localhost:8000/", "http://169.254.169.254/latest/meta-data/",
                    "http://10.0.0.5/", "http://[::1]/"):
            with mock.patch("prospecting.services.website_check.requests.get") as get:
                res = check_url(url)
            get.assert_not_called()
            self.assertFalse(res["reachable"], url)
            self.assertIn("Blocked", res["error"], url)

    def test_redirect_to_private_address_is_refused(self):
        from prospecting.services import website_check as wc
        hop = mock.Mock(is_redirect=True, headers={"location": "http://127.0.0.1/admin"}, url="http://good.example.com/")
        public = [(2, 1, 6, "", ("93.184.216.34", 80))]
        with mock.patch.object(wc.socket, "getaddrinfo", side_effect=lambda h, *a, **k: public if h == "good.example.com" else [(2, 1, 6, "", ("127.0.0.1", 80))]), \
             mock.patch.object(wc.requests, "get", return_value=hop) as get:
            res = wc.check_url("http://good.example.com/")
        self.assertEqual(get.call_count, 1)
        self.assertIn("Blocked", res["error"])


class OverpassFallbackTests(TestCase):
    def _resp(self, status=200, body=None, text=""):
        r = mock.Mock(status_code=status, text=text)
        if body is None:
            r.json.side_effect = ValueError("Expecting value: line 1 column 1 (char 0)")
        else:
            r.json.return_value = body
        return r

    def test_html_error_page_moves_to_next_server(self):
        p = OSMProvider()
        good = {"elements": [{"type": "node", "id": 1, "lat": 19.1, "lon": 72.9,
                              "tags": {"amenity": "dentist", "name": "Smile Dental"}}]}
        p.http.post = mock.Mock(side_effect=[self._resp(200, None, "<html><p>rate_limited</p></html>"), self._resp(200, good)])
        with mock.patch("prospecting.services.providers.time.sleep"):
            out = p._overpass("dental", (19.0, 72.8, 19.2, 73.0))
        self.assertEqual(p.http.post.call_count, 2)
        self.assertEqual(out[0]["name"] if isinstance(out[0], dict) else out[0].name, "Smile Dental")

    def test_all_servers_failing_gives_clear_message(self):
        from prospecting.services.providers import ProviderError
        p = OSMProvider()
        p.http.post = mock.Mock(return_value=self._resp(200, None, "<html><body>Too many requests</body></html>"))
        with mock.patch("prospecting.services.providers.time.sleep"), self.assertRaises(ProviderError) as cm:
            p._overpass("dental", (19.0, 72.8, 19.2, 73.0))
        msg = str(cm.exception)
        self.assertIn("busy", msg)
        self.assertIn("Too many requests", msg)
        self.assertNotIn("Expecting value", msg)


class NominatimFallbackTests(TestCase):
    def test_falls_back_to_nominatim_when_overpass_fails(self):
        from prospecting.services.providers import ProviderError
        p = OSMProvider()
        p.NOMINATIM_SPLIT = 1
        row = {"osm_type": "node", "osm_id": 42, "lat": "19.11", "lon": "72.91", "category": "amenity", "type": "dentist",
               "name": "Bright Smile Dental", "extratags": {"phone": "+91 98200 11111", "website": "http://brightsmile.in"},
               "address": {"suburb": "Andheri", "city": "Mumbai"}}
        other = {**row, "osm_id": 43, "type": "pharmacy", "name": "Not A Dentist"}
        with mock.patch.object(p, "_overpass", side_effect=ProviderError("all busy")), \
             mock.patch.object(p, "_nominatim", return_value=[row, other]) as nom:
            out = p.search_area("dental", (19.0, 72.8, 19.2, 73.0))
        self.assertEqual(nom.call_count, 1)  # "dentist" searched once even though two OSM tags map to it
        self.assertEqual([x["name"] for x in out], ["Bright Smile Dental"])
        self.assertEqual(out[0]["website"], "http://brightsmile.in")
        self.assertEqual(out[0]["locality"], "Andheri")
        self.assertEqual(out[0]["osm_id"], "n42")


class LongValueTests(Base):
    def test_first_phone_only(self):
        from prospecting.services.providers import first_phone
        self.assertEqual(first_phone("+91 22 2345 6789, +91 98200 12345 / 98200 54321"), "+91 22 2345 6789")
        self.assertEqual(first_phone("", "022-2345 6789;022-2345 0000"), "022-2345 6789")
        self.assertEqual(first_phone(None, None), "")

    def test_over_long_values_are_trimmed_not_rejected(self):
        b = Business.objects.create(organization=self.org, name="N" * 400, category="dental", city="Mumbai",
                                    phone="9" * 150, osm_id="n" + "1" * 80)
        b.refresh_from_db()
        self.assertEqual(len(b.name), 255)
        self.assertEqual(len(b.phone), 80)
        self.assertEqual(len(b.osm_id), 40)
