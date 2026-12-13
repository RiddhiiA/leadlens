"""Turning a geocoder match into the box we actually search."""
import math

AUTO_SMALL_KM = 3.0   # matches smaller than this across are treated as a neighbourhood/landmark
AUTO_RADIUS_KM = 2.0  # ...and searched within this radius instead


def box_size_km(bbox):
    s, w, n, e = bbox
    mid = math.radians((s + n) / 2)
    return (e - w) * 111.32 * math.cos(mid), (n - s) * 110.57  # width, height


def around(lat, lng, radius_km):
    dlat = radius_km / 110.57
    dlng = radius_km / (111.32 * max(math.cos(math.radians(lat)), 0.01))
    return [lat - dlat, lng - dlng, lat + dlat, lng + dlng]


def search_box(geo, radius_km=None):
    """radius_km: None = auto, 0 = exact boundary, >0 = that many km around the matched point."""
    if radius_km:
        return around(geo["lat"], geo["lng"], radius_km)
    if radius_km is None:
        w, h = box_size_km(geo["bbox"])
        if max(w, h) < AUTO_SMALL_KM:
            return around(geo["lat"], geo["lng"], AUTO_RADIUS_KM)
    return geo["bbox"]
