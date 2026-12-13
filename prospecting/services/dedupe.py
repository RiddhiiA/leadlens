"""Merging the same business found in several grid cells or by several sources."""
import math
import re

STOPWORDS = {"the", "and", "pvt", "ltd", "private", "limited", "llp", "co", "&"}


def norm_name(name):
    words = re.sub(r"[^a-z0-9 ]+", " ", (name or "").lower()).split()
    return " ".join(w for w in words if w not in STOPWORDS)


def norm_phone(phone):
    digits = re.sub(r"\D", "", phone or "")
    return digits[-10:] if len(digits) >= 10 else ""


def norm_site(url):
    u = (url or "").lower().strip()
    u = re.sub(r"^https?://", "", u)
    u = re.sub(r"^www\.", "", u)
    return u.split("/")[0]


def distance_m(a_lat, a_lng, b_lat, b_lng):
    if None in (a_lat, a_lng, b_lat, b_lng):
        return float("inf")
    r = 6371000
    p1, p2 = math.radians(a_lat), math.radians(b_lat)
    dp, dl = p2 - p1, math.radians(b_lng - a_lng)
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(h))


def is_same(a, b):
    """True when two place dicts describe the same business."""
    if a.get("osm_id") and a.get("osm_id") == b.get("osm_id"):
        return True
    if a.get("google_place_id") and a.get("google_place_id") == b.get("google_place_id"):
        return True
    pa, pb = norm_phone(a.get("phone")), norm_phone(b.get("phone"))
    if pa and pa == pb:
        return True
    sa, sb = norm_site(a.get("website")), norm_site(b.get("website"))
    na, nb = norm_name(a.get("name")), norm_name(b.get("name"))
    if na and na == nb:
        if sa and sa == sb:
            return True
        if distance_m(a.get("lat"), a.get("lng"), b.get("lat"), b.get("lng")) < 150:
            return True
    return False


def merge_into(base, other):
    """Fill empty fields of base from other; remember both sources."""
    for k, v in other.items():
        if k == "source":
            continue
        if v not in (None, "") and base.get(k) in (None, ""):
            base[k] = v
    srcs = set(filter(None, (base.get("source", "") + "," + other.get("source", "")).split(",")))
    base["source"] = ",".join(sorted(srcs))
    return base


class Deduper:
    """Finds duplicates via lookup tables instead of comparing every pair.

    Candidates come from shared OSM id, Google id, phone, or normalised name; only those few
    are passed to is_same(). Turns millions of comparisons into a handful per business.
    """

    def __init__(self):
        self.items = []  # [place, cell_index]
        self.index = {}

    def _keys(self, p):
        keys = []
        if p.get("osm_id"):
            keys.append(("osm", p["osm_id"]))
        if p.get("google_place_id"):
            keys.append(("g", p["google_place_id"]))
        ph = norm_phone(p.get("phone"))
        if ph:
            keys.append(("ph", ph))
        nm = norm_name(p.get("name"))
        if nm:
            keys.append(("nm", nm))
        return keys

    def add(self, place, cell_index):
        """Returns True if place was merged into an existing one."""
        keys = self._keys(place)
        seen = set()
        for k in keys:
            for idx in self.index.get(k, ()):
                if idx in seen:
                    continue
                seen.add(idx)
                if is_same(self.items[idx][0], place):
                    merge_into(self.items[idx][0], place)
                    for k2 in self._keys(self.items[idx][0]):  # merged record may have gained a phone etc.
                        self.index.setdefault(k2, set()).add(idx)
                    return True
        idx = len(self.items)
        self.items.append([place, cell_index])
        for k in keys:
            self.index.setdefault(k, set()).add(idx)
        return False
