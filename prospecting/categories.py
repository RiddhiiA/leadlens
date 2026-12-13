"""Business categories LeadLens can search. Add a new one here and it appears everywhere."""

CATEGORIES = {
    "realestate": {
        "name": "Real estate agents", "osm": [("office", "estate_agent")],
        "google_type": "real_estate_agency", "value": (40000, 150000),
    },
    "dental": {
        "name": "Dental clinics", "osm": [("amenity", "dentist"), ("healthcare", "dentist")],
        "google_type": "dentist", "value": (30000, 90000),
    },
    "coaching": {
        "name": "Coaching classes", "osm": [("amenity", "prep_school"), ("amenity", "training")],
        "google_type": "school", "value": (25000, 80000),
    },
    "restaurant": {
        "name": "Restaurants", "osm": [("amenity", "restaurant")],
        "google_type": "restaurant", "value": (20000, 60000),
    },
    "salon": {
        "name": "Salons", "osm": [("shop", "hairdresser"), ("shop", "beauty")],
        "google_type": "beauty_salon", "value": (15000, 50000),
    },
    "gym": {
        "name": "Gyms", "osm": [("leisure", "fitness_centre")],
        "google_type": "gym", "value": (20000, 70000),
    },
    "clinic": {
        "name": "Doctors and clinics", "osm": [("amenity", "clinic"), ("amenity", "doctors")],
        "google_type": "doctor", "value": (30000, 90000),
    },
    "ca": {
        "name": "Accountants (CA firms)", "osm": [("office", "accountant")],
        "google_type": "accounting", "value": (30000, 100000),
    },
}

CATEGORY_CHOICES = [(k, v["name"]) for k, v in CATEGORIES.items()]


def osm_tag_label(cat):
    return ", ".join(f"{k}={v}" for k, v in CATEGORIES[cat]["osm"])


def default_value(cat):
    lo, hi = CATEGORIES.get(cat, {"value": (20000, 60000)})["value"]
    return round((lo + hi) / 2 / 1000) * 1000
