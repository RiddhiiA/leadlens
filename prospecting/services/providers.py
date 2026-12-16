"""Data sources for business search.

OSMProvider    - OpenStreetMap via Nominatim (geocoding) and Overpass (POI search). Free, no key.
GooglePlaces   - Google Places API (New) Text Search, used as a second source when a key is set.
DemoProvider   - Generated businesses for offline development and classroom demos.

Every provider returns plain dicts with the same keys so the merge step doesn't care where data came from.
"""
import logging
import random
import re
import time

import requests
from django.conf import settings

from ..categories import CATEGORIES

log = logging.getLogger("prospecting")

NOMINATIM = "https://nominatim.openstreetmap.org"
PHOTON = "https://photon.komoot.io/api/"

# Offline fallback so common cities work even if both geocoders refuse: [south, west, north, east]
KNOWN_CITIES = {
    "mumbai": [18.89, 72.77, 19.27, 72.99], "thane": [19.15, 72.93, 19.30, 73.05],
    "navi mumbai": [18.98, 72.98, 19.17, 73.10], "pune": [18.43, 73.74, 18.63, 73.98],
    "nashik": [19.93, 73.72, 20.06, 73.87], "nagpur": [21.05, 78.98, 21.22, 79.16],
    "ahmedabad": [22.93, 72.48, 23.12, 72.67], "surat": [21.10, 72.75, 21.25, 72.90],
    "bengaluru": [12.83, 77.46, 13.14, 77.75], "bangalore": [12.83, 77.46, 13.14, 77.75],
    "hyderabad": [17.30, 78.33, 17.53, 78.60], "chennai": [12.92, 80.15, 13.15, 80.31],
    "delhi": [28.50, 77.05, 28.75, 77.35], "new delhi": [28.50, 77.05, 28.75, 77.35],
    "kolkata": [22.45, 88.25, 22.65, 88.45], "jaipur": [26.80, 75.70, 27.00, 75.90],
    "indore": [22.65, 75.78, 22.80, 75.95], "lucknow": [26.75, 80.85, 26.95, 81.05],
}
# Public Overpass servers, tried in order. Each one is free and run by volunteers or companies;
# any of them can be busy or block cloud servers for a while, so we move on quickly.
OVERPASS_ENDPOINTS = [
    "https://overpass-api.de/api/interpreter",
    "https://overpass.private.coffee/api/interpreter",
    "https://maps.mail.ru/osm/tools/overpass/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
]


def _reason(r):
    """A short, readable reason from an Overpass error page (they send HTML or plain text)."""
    import html
    text = re.sub(r"<[^>]+>", " ", r.text or "")
    text = re.sub(r"\s+", " ", html.unescape(text)).strip()
    return f"HTTP {r.status_code}: {text[:160] or 'empty reply'}"


def first_phone(*values):
    """The first phone number from OSM tags, which often hold several: "022 2345 6789, 98200 12345 / ..."."""
    for v in values:
        if v:
            first = re.split(r"[;,/]|\bor\b", v)[0].strip()
            if first:
                return first
    return ""


class ProviderError(Exception):
    pass


def _session():
    s = requests.Session()
    s.headers["User-Agent"] = settings.HTTP_USER_AGENT
    return s


def empty_place(**kw):
    base = dict(name="", lat=None, lng=None, phone="", website="", email="", address="", locality="",
                rating=None, review_count=None, osm_id="", google_place_id="", source="")
    base.update(kw)
    return base


class OSMProvider:
    name = "osm"

    def __init__(self):
        self.http = _session()
        self._last_nominatim = 0.0

    def _nominatim(self, path, params):
        # Nominatim usage policy: max 1 request per second, identify yourself with a User-Agent
        wait = 1.1 - (time.time() - self._last_nominatim)
        if wait > 0:
            time.sleep(wait)
        params = {**params, "format": "jsonv2"}
        r = self.http.get(f"{NOMINATIM}/{path}", params=params, timeout=20)
        self._last_nominatim = time.time()
        r.raise_for_status()
        return r.json()

    def geocode(self, query):
        """Find a city, area or landmark. Nominatim first, then Photon, then the built-in city table.

        Returns {"bbox": [south, west, north, east], "lat", "lng", "label"} where label is what was matched,
        so the user can see if the map picked the wrong place.
        """
        errors = []
        country = getattr(settings, "SEARCH_COUNTRY", "in")
        try:
            params = {"q": query, "limit": 1, "addressdetails": 1}
            if country:
                params["countrycodes"] = country
            data = self._nominatim("search", params)
            if data:
                d = data[0]
                south, north, west, east = map(float, d["boundingbox"])
                label = ", ".join(x.strip() for x in d.get("display_name", query).split(",")[:4])
                return {"bbox": [south, west, north, east], "lat": float(d["lat"]), "lng": float(d["lon"]), "label": label}
        except requests.RequestException as e:
            errors.append(f"Nominatim: {e}")
            log.warning("Nominatim geocode failed (%s). Check HTTP_USER_AGENT has your real email.", e)
        try:
            r = self.http.get(PHOTON, params={"q": query, "limit": 5}, timeout=20)
            r.raise_for_status()
            for f in r.json().get("features", []):
                props = f.get("properties", {})
                if country and props.get("countrycode", "").upper() != country.upper():
                    continue
                coords = (f.get("geometry") or {}).get("coordinates") or []
                if props.get("extent"):  # [west, north, east, south]
                    w, n, e, s_ = props["extent"]
                    bbox = [s_, w, n, e]
                    lng, lat = coords[:2] if len(coords) >= 2 else ((w + e) / 2, (n + s_) / 2)
                elif len(coords) >= 2:
                    lng, lat = coords[:2]
                    bbox = [lat, lng, lat, lng]  # a point; the runner widens it to a radius
                else:
                    continue
                parts = [props.get(k) for k in ("name", "district", "locality", "city", "state")]
                label = ", ".join(dict.fromkeys(p for p in parts if p)) or query
                return {"bbox": bbox, "lat": lat, "lng": lng, "label": label}
        except requests.RequestException as e:
            errors.append(f"Photon: {e}")
            log.warning("Photon geocode failed: %s", e)
        known = KNOWN_CITIES.get(query.strip().lower())
        if known:
            log.info("Using built-in boundary for %s", query)
            return {"bbox": known, "lat": (known[0] + known[2]) / 2, "lng": (known[1] + known[3]) / 2, "label": query.title()}
        if errors:
            raise ProviderError(
                f"The map services refused to look up “{query}”. Put your real email in HTTP_USER_AGENT in .env, "
                f"restart the server, and try again in a few minutes. ({'; '.join(errors)[:200]})")
        raise ProviderError(f"Couldn't find “{query}” on the map. Check the spelling, or add the area or city, "
                            f"for example “Thakur Complex, Kandivali”.")

    def geocode_city(self, city):
        return self.geocode(city)["bbox"]

    def locality_name(self, lat, lng):
        """Nearest named suburb/neighbourhood from the last Overpass query (no extra request needed)."""
        best, best_d = "", float("inf")
        for name, plat, plng in getattr(self, "_last_places", []):
            d = (plat - lat) ** 2 + (plng - lng) ** 2
            if d < best_d:
                best, best_d = name, d
        return best

    def _overpass(self, category, bbox, timeout=60):
        s, w, n, e = bbox
        parts = "".join(f'nwr["{k}"="{v}"]({s},{w},{n},{e});' for k, v in CATEGORIES[category]["osm"])
        parts += f'node["place"~"^(suburb|neighbourhood|quarter|town|village)$"]["name"]({s},{w},{n},{e});'
        query = f"[out:json][timeout:{timeout}];({parts});out center tags;"
        errors = []
        for url in OVERPASS_ENDPOINTS:
            for attempt in range(2):
                try:
                    r = self.http.post(url, data={"data": query}, timeout=timeout + 30,
                                       headers={"Accept": "application/json"})
                except requests.RequestException as ex:
                    err = f"{type(ex).__name__}: {str(ex)[:120]}"
                    time.sleep(2)
                    continue
                if r.status_code in (429, 503, 504) and attempt == 0:
                    err = _reason(r)
                    time.sleep(5)
                    continue  # busy: wait once, then retry this server
                try:
                    data = r.json() if r.status_code == 200 else None
                except ValueError:
                    data = None  # an HTML error page with status 200
                if data is None:
                    err = _reason(r)
                    break  # this server is refusing us; try the next one
                remark = data.get("remark", "")
                if "runtime error" in remark or "Query timed out" in remark:
                    err = f"server said: {remark[:160]}"
                    break
                elements = data.get("elements", [])
                self._last_places = [(el["tags"]["name"], el["lat"], el["lon"]) for el in elements
                                     if el.get("type") == "node" and "place" in el.get("tags", {}) and el.get("lat")]
                return [p for p in (self._parse(el) for el in elements if "place" not in el.get("tags", {})) if p]
            host = url.split("/")[2]
            errors.append(f"{host} ({err})")
            log.warning("Overpass server %s failed, trying next: %s", host, err)
        last_err = "; ".join(errors)
        raise ProviderError("All OpenStreetMap search servers are busy or refused the request. "
                            f"Try again in a few minutes, or switch to demo data. Details: {last_err}")

    def search_area(self, category, bbox):
        """Whole city in ONE request. Also remembers suburb names for naming grid cells.

        If every Overpass server fails (busy, broken, or blocking cloud servers), fall back to
        Nominatim, OpenStreetMap's place search, which searches the city area by area.
        """
        try:
            return self._overpass(category, bbox, timeout=120)
        except ProviderError as overpass_err:
            log.warning("Overpass unavailable, using Nominatim fallback: %s", overpass_err)
            try:
                places = self._nominatim_search(category, bbox)
            except requests.RequestException as e:
                raise ProviderError(f"{overpass_err} Nominatim fallback also failed: {str(e)[:120]}")
            self.used_fallback = True
            return places

    NOMINATIM_SPLIT = 4  # 4 x 4 = 16 boxes, about 20 seconds per category tag at 1 request per second

    def _nominatim_search(self, category, bbox):
        """Search POIs of this category inside the city, box by box (Nominatim returns at most 40 per request)."""
        s, w, n, e = bbox
        k = self.NOMINATIM_SPLIT
        dlat, dlng = (n - s) / k, (e - w) / k
        wanted = set(CATEGORIES[category]["osm"])
        found = {}
        phrases = dict.fromkeys(v.replace("_", " ") for _, v in CATEGORIES[category]["osm"])  # e.g. "dentist" once
        for phrase in phrases:
            for i in range(k):
                for j in range(k):
                    bs, bw = s + i * dlat, w + j * dlng
                    rows = self._nominatim("search", {
                        "q": phrase, "viewbox": f"{bw},{bs + dlat},{bw + dlng},{bs}", "bounded": 1,
                        "limit": 40, "extratags": 1, "addressdetails": 1,
                        **({"countrycodes": settings.SEARCH_COUNTRY} if settings.SEARCH_COUNTRY else {}),
                    })
                    for row in rows:
                        if (row.get("category"), row.get("type")) not in wanted:
                            continue
                        p = self._parse_nominatim(row)
                        if p:
                            found[p["osm_id"]] = p
        self._last_places = []
        return list(found.values())

    @staticmethod
    def _parse_nominatim(row):
        t = row.get("extratags") or {}
        a = row.get("address") or {}
        name = row.get("name") or t.get("name")
        if not name or not row.get("osm_type"):
            return None
        addr = ", ".join(x for x in [a.get("house_number"), a.get("road"), a.get("suburb") or a.get("neighbourhood"),
                                     a.get("city") or a.get("town"), a.get("postcode")] if x)
        return empty_place(
            name=name.strip(), lat=float(row["lat"]), lng=float(row["lon"]),
            phone=first_phone(t.get("phone"), t.get("contact:phone"), t.get("mobile"), t.get("contact:mobile")),
            website=(t.get("website") or t.get("contact:website") or t.get("url") or "").split(";")[0].strip(),
            email=(t.get("email") or t.get("contact:email") or "").split(";")[0].strip(),
            address=addr, locality=a.get("suburb") or a.get("neighbourhood") or "",
            osm_id=f"{row['osm_type'][0]}{row['osm_id']}", source="osm",
        )

    def search_cell(self, category, bbox):
        return self._overpass(category, bbox)

    @staticmethod
    def _parse(el):
        t = el.get("tags", {})
        name = t.get("name") or t.get("name:en")
        if not name:
            return None
        lat = el.get("lat") or el.get("center", {}).get("lat")
        lng = el.get("lon") or el.get("center", {}).get("lon")
        addr = ", ".join(x for x in [t.get("addr:housenumber"), t.get("addr:street"), t.get("addr:suburb"),
                                     t.get("addr:city"), t.get("addr:postcode")] if x)
        return empty_place(
            name=name.strip(), lat=lat, lng=lng,
            phone=first_phone(t.get("phone"), t.get("contact:phone"), t.get("mobile"), t.get("contact:mobile")),
            website=(t.get("website") or t.get("contact:website") or t.get("url") or "").split(";")[0].strip(),
            email=(t.get("email") or t.get("contact:email") or "").split(";")[0].strip(),
            address=addr, locality=t.get("addr:suburb", ""),
            osm_id=f"{el['type'][0]}{el['id']}", source="osm",
        )


class GooglePlacesProvider:
    """Optional. Costs money beyond the free monthly credit, so it only runs when GOOGLE_PLACES_API_KEY is set."""
    name = "google"
    URL = "https://places.googleapis.com/v1/places:searchText"
    FIELDS = ("places.id,places.displayName,places.formattedAddress,places.location,places.nationalPhoneNumber,"
              "places.internationalPhoneNumber,places.websiteUri,places.rating,places.userRatingCount,nextPageToken")

    def __init__(self, key):
        self.key = key
        self.http = _session()

    def search_cell(self, category, bbox):
        s, w, n, e = bbox
        cat = CATEGORIES[category]
        body = {"textQuery": cat["name"], "includedType": cat["google_type"], "pageSize": 20,
                "locationRestriction": {"rectangle": {"low": {"latitude": s, "longitude": w},
                                                      "high": {"latitude": n, "longitude": e}}}}
        headers = {"X-Goog-Api-Key": self.key, "X-Goog-FieldMask": self.FIELDS}
        out = []
        for _ in range(3):  # max 60 results per cell
            r = self.http.post(self.URL, json=body, headers=headers, timeout=30)
            if r.status_code >= 400:
                raise ProviderError(f"Google Places error {r.status_code}: {r.text[:200]}")
            data = r.json()
            for p in data.get("places", []):
                out.append(empty_place(
                    name=p.get("displayName", {}).get("text", ""),
                    lat=p.get("location", {}).get("latitude"), lng=p.get("location", {}).get("longitude"),
                    phone=p.get("internationalPhoneNumber") or p.get("nationalPhoneNumber") or "",
                    website=p.get("websiteUri", ""), address=p.get("formattedAddress", ""),
                    rating=p.get("rating"), review_count=p.get("userRatingCount"),
                    google_place_id=p.get("id", ""), source="google",
                ))
            token = data.get("nextPageToken")
            if not token:
                break
            body["pageToken"] = token
            time.sleep(1)
        return out


# ------------------------------------------------------------------ demo
DEMO_CITIES = {
    "mumbai": ([18.89, 72.77, 19.27, 72.99], ["Colaba", "Lower Parel", "Worli", "Dadar", "Bandra", "Santacruz", "Vile Parle",
               "Juhu", "Andheri", "Powai", "Kurla", "Ghatkopar", "Chembur", "Goregaon", "Malad", "Kandivali", "Borivali",
               "Mulund", "Thane", "Vashi", "BKC", "Sion", "Matunga", "Parel", "Byculla", "Marine Lines", "Versova",
               "Jogeshwari", "Vikhroli", "Bhandup"]),
    "pune": ([18.43, 73.74, 18.63, 73.98], ["Kothrud", "Baner", "Hinjewadi", "Viman Nagar", "Koregaon Park", "Aundh",
             "Wakad", "Hadapsar", "Shivajinagar", "Kharadi", "Camp", "Deccan", "Pimple Saudagar", "Magarpatta",
             "Bavdhan", "Kondhwa", "Wagholi", "Sinhagad Road", "Katraj", "Yerwada"]),
}
DEMO_WORDS = {
    "realestate": (["Sai", "Shree", "Om", "Mehta", "Royal", "Skyline", "Harbour", "Kohinoor", "Gokul", "Sunrise"], ["Realty", "Properties", "Estate Agency", "Realtors"]),
    "dental": (["Smile", "Pearl", "Dr Shah’s", "Bright", "Apex", "32 Pearls", "Dentique", "Gentle"], ["Dental Clinic", "Dental Care", "Dentistry"]),
    "coaching": (["Vidya", "Gurukul", "Excel", "Pinnacle", "Disha", "Prime", "Success"], ["Classes", "Academy", "Tutorials"]),
    "restaurant": (["Konkan", "Spice", "Bombay", "Swad", "Annapurna", "Malvani", "Udupi"], ["Kitchen", "Restaurant", "Bhavan"]),
    "salon": (["Glow", "Looks", "Style", "Mirror", "Glam", "Aura"], ["Salon", "Studio", "Beauty Lounge"]),
    "gym": (["Iron", "Fit", "Power", "Pulse", "Core", "Titan"], ["Gym", "Fitness", "Health Club"]),
    "clinic": (["Dr Joshi’s", "Care", "Lifeline", "Shanti", "Arogya"], ["Clinic", "Polyclinic", "Medical Centre"]),
    "ca": (["Shah", "Kapadia", "Agarwal", "Desai", "Bansal"], ["& Associates", "& Co.", "Consultants"]),
}


class DemoProvider:
    """Deterministic fake businesses. Websites point at example domains so checks resolve predictably offline."""
    name = "demo"

    def __init__(self):
        self.rng = random.Random()

    def geocode(self, query):
        bbox = DEMO_CITIES.get(query.strip().lower(), DEMO_CITIES["mumbai"])[0]
        return {"bbox": bbox, "lat": (bbox[0] + bbox[2]) / 2, "lng": (bbox[1] + bbox[3]) / 2, "label": query.title() + " (demo)"}

    def geocode_city(self, city):
        return self.geocode(city)["bbox"]

    def locality_name(self, lat, lng, _cache={}):
        return ""  # filled per-cell by the runner using DEMO_CITIES

    def localities(self, city):
        return DEMO_CITIES.get(city.strip().lower(), DEMO_CITIES["mumbai"])[1]

    def search_cell(self, category, bbox):
        seed = hash((category, round(bbox[0], 4), round(bbox[1], 4))) & 0xFFFFFFFF
        rng = random.Random(seed)
        pre, suf = DEMO_WORDS[category]
        out = []
        for _ in range(int(rng.random() ** 1.5 * 11)):
            name = f"{rng.choice(pre)} {rng.choice(suf)}"
            slug = re.sub(r"[^a-z0-9]+", "", name.lower())
            r = rng.random()
            website = "" if r < 0.38 else f"https://www.{slug}.example"
            phone = "" if rng.random() > 0.88 else "+91 9" + "".join(str(rng.randint(0, 9)) for _ in range(4)) + " " + "".join(str(rng.randint(0, 9)) for _ in range(5))
            out.append(empty_place(
                name=name, lat=rng.uniform(bbox[0], bbox[2]), lng=rng.uniform(bbox[1], bbox[3]),
                phone=phone, website=website, rating=round(3.1 + rng.random() * 1.8, 1),
                review_count=int(rng.random() ** 2 * 480) + 3, osm_id=f"demo{seed % 100000}-{len(out)}",
                source="demo",
            ))
        time.sleep(0.15)  # lets the live grid animate in demos
        return out


def get_providers():
    """Primary provider (does geocoding) + optional extra sources."""
    if settings.SEARCH_PROVIDER == "demo":
        return DemoProvider(), []
    extras = [GooglePlacesProvider(settings.GOOGLE_PLACES_API_KEY)] if settings.GOOGLE_PLACES_API_KEY else []
    return OSMProvider(), extras
