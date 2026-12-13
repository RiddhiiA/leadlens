"""AI helpers for the lead page (Semester 1).

Two features:
  * pitch  - a first WhatsApp or email message to the business
  * report - the website check explained in plain words for a salesperson

With GEMINI_API_KEY set, text comes from the Gemini API. Without a key, or if the API call
fails, the same functions return text from built-in templates, so the app always works.

Privacy: prompts contain only public business details (name, category, area, rating,
website address and the result of our website check). Phone numbers and emails are never sent.
"""
import logging

import requests
from django.conf import settings

from prospecting.categories import CATEGORIES

log = logging.getLogger("crm.ai")

API_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"

PROBLEM = {
    "none": "has no website",
    "down": "has a website that does not open",
    "insecure": "has a website that is not secure (no valid HTTPS)",
    "notmobile": "has a website that is not mobile-friendly",
    "ok": "already has a working, secure, mobile-friendly website",
    "pending": "has a website that has not been checked yet",
}


def business_facts(lead):
    """Public facts about the business, used for prompts and templates. No phone or email."""
    b = lead.business
    check = b.web_checks.first()  # newest first (model ordering)
    return {
        "name": b.name,
        "category": CATEGORIES.get(b.category, {}).get("name", b.category).lower(),
        "area": b.locality or b.city,
        "city": b.city,
        "rating": b.rating,
        "reviews": b.review_count,
        "website": b.website,
        "status": b.web_status,
        "problem": PROBLEM.get(b.web_status, PROBLEM["pending"]),
        "load_ms": check.response_ms if check else None,
        "https": check.https if check else None,
        "mobile": check.mobile_viewport if check else None,
    }


def _facts_text(f):
    lines = [f"Business: {f['name']}", f"Type: {f['category']}", f"Area: {f['area']}, {f['city']}",
             f"Website status: it {f['problem']}"]
    if f["website"]:
        lines.append(f"Website address: {f['website']}")
    if f["load_ms"]:
        lines.append(f"Website load time: {f['load_ms'] / 1000:.1f} seconds")
    if f["rating"]:
        lines.append(f"Google rating: {f['rating']}" + (f" from {f['reviews']} reviews" if f["reviews"] else ""))
    return "\n".join(lines)


def pitch_prompt(f, channel, tone, agency, sender):
    form = "a WhatsApp message under 80 words" if channel == "whatsapp" else "a short email with a subject line, under 120 words"
    return (
        f"You write first-contact sales messages for {agency}, a web design agency in India.\n"
        f"Write {form} in a {tone} tone from {sender} at {agency} to the business below.\n"
        "Mention the specific website problem in a helpful, non-judgemental way, offer a fast, "
        "mobile-friendly website with online booking or enquiries, and end with one simple question "
        "asking if they would like to see examples. Do not invent prices, statistics or facts not given. "
        "Return only the message text.\n\n" + _facts_text(f)
    )


def report_prompt(f):
    return (
        "Explain this business's website situation to a salesperson in 2 or 3 short, plain sentences "
        "they could read out on a phone call. Use only the facts given; do not invent numbers. "
        "End with one sentence on what to offer them.\n\n" + _facts_text(f)
    )


# ------------------------------------------------------------------ templates (no API key)
def template_pitch(f, channel, tone, agency, sender):
    gap = {
        "none": f"I noticed {f['name']} doesn't have a website yet.",
        "down": f"I tried opening {f['website']} today and it didn't load.",
        "insecure": f"I visited {f['website']} and the browser marks it as \"Not secure\".",
        "notmobile": f"I opened {f['website']} on my phone and it's hard to use on mobile.",
        "ok": f"Your website {f['website']} looks good.",
    }.get(f["status"], f"I came across {f['name']} in {f['area']}.")
    if f["rating"] and f["reviews"] and f["status"] != "ok":
        gap += f" Your {f['reviews']} Google reviews are great, but customers who search online can't see more about you."
    offer = ("We help local businesses get more enquiries from Google search and ads."
             if f["status"] == "ok" else
             "We build fast, mobile-friendly websites with online booking and enquiry forms.")
    hi = f"Dear {f['name']} team," if tone == "formal" else f"Hi {f['name']} team,"
    ask = "Would you be open to a short call this week?" if tone == "formal" else "Can I share a few examples?"
    sign = f"{sender}, {agency}"
    if channel == "email":
        return f"Subject: A quick idea for {f['name']}\n\n{hi}\n\n{gap}\n\n{offer}\n\n{ask}\n\nRegards,\n{sign}"
    return f"{hi}\n{gap}\n{offer}\n{ask}\n– {sign}"


def template_report(f):
    if f["status"] == "none":
        return (f"{f['name']} has no website listed, so people searching for a {f['category'].rstrip('s')} in "
                f"{f['area']} only see a map pin. Offer a simple website with services, timings and an enquiry or booking button.")
    if f["status"] == "down":
        return (f"{f['website']} did not open when we checked, so anyone clicking it from Google gets an error. "
                "Offer to fix or rebuild the site.")
    speed = f" It took {f['load_ms'] / 1000:.1f} seconds to load." if f["load_ms"] else ""
    if f["status"] == "insecure":
        return (f"{f['website']} opens but is not secure (no valid HTTPS), so browsers show a \"Not secure\" warning.{speed} "
                "Offer HTTPS and a refresh of the site.")
    if f["status"] == "notmobile":
        return (f"{f['website']} opens but is not set up for phones, so visitors see a tiny desktop page.{speed} "
                "Offer a mobile-friendly redesign.")
    if f["status"] == "ok":
        return (f"{f['website']} is secure, opens on phones and loads normally.{speed} "
                "A new website is not the best pitch here; offer SEO or Google ads instead.")
    return "This website has not been checked yet. Run a search again or wait for the check to finish."


# ------------------------------------------------------------------ Gemini
def call_gemini(prompt):
    """Return generated text, or raise on any problem."""
    r = requests.post(
        API_URL.format(model=settings.GEMINI_MODEL),
        headers={"x-goog-api-key": settings.GEMINI_API_KEY, "Content-Type": "application/json"},
        json={"contents": [{"parts": [{"text": prompt}]}], "generationConfig": {"temperature": 0.7}},
        timeout=settings.AI_TIMEOUT,
    )
    r.raise_for_status()
    data = r.json()
    parts = data["candidates"][0]["content"]["parts"]
    text = "".join(p.get("text", "") for p in parts if not p.get("thought")).strip()
    if not text:
        raise ValueError("Empty response from Gemini")
    return text


def generate(kind, lead, channel="whatsapp", tone="friendly", agency="our agency", sender="the team"):
    """kind: 'pitch' or 'report'. Returns {'text', 'source'} where source is 'gemini' or 'template'."""
    channel = channel if channel in ("whatsapp", "email") else "whatsapp"
    tone = tone if tone in ("friendly", "formal") else "friendly"
    f = business_facts(lead)
    if kind == "pitch":
        prompt, fallback = pitch_prompt(f, channel, tone, agency, sender), template_pitch(f, channel, tone, agency, sender)
    else:
        prompt, fallback = report_prompt(f), template_report(f)
    if settings.GEMINI_API_KEY:
        try:
            return {"text": call_gemini(prompt), "source": "gemini"}
        except Exception as e:  # network error, quota, bad key, model renamed...
            log.warning("Gemini call failed, using template: %s", str(e)[:200])
            return {"text": fallback, "source": "template", "note": "The AI service did not respond, so this text comes from a built-in template."}
    return {"text": fallback, "source": "template"}
