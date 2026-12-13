from django import template
from django.utils import timezone
from django.utils.html import format_html

register = template.Library()


@register.filter
def inr(v):
    """₹ in Indian digit grouping: 1,50,000."""
    try:
        n = int(round(float(v or 0)))
    except (TypeError, ValueError):
        return v
    s = str(abs(n))
    if len(s) > 3:
        head, tail = s[:-3], s[-3:]
        parts = []
        while len(head) > 2:
            parts.insert(0, head[-2:])
            head = head[:-2]
        if head:
            parts.insert(0, head)
        s = ",".join(parts) + "," + tail
    return ("-" if n < 0 else "") + "₹" + s


@register.filter
def hours(h):
    if h is None:
        return "–"
    return f"{round(h)} h" if h < 24 else f"{h / 24:.1f} days"


@register.simple_tag
def web_badge(b):
    return format_html('<span class="badge {}">{}</span>', b.web_css, b.get_web_status_display())


@register.simple_tag
def stage_badge(lead):
    cls = {"won": "won", "lost": "lost"}.get(lead.stage, "stage")
    return format_html('<span class="badge {}">{}</span>', cls, lead.get_stage_display())


@register.filter
def followup(lead):
    if not lead.follow_up_at:
        return format_html('<span class="sub">None</span>')
    d = timezone.localtime(lead.follow_up_at)
    if lead.is_overdue:
        return format_html('<span class="overdue">Overdue, {}</span>', d.strftime("%d %b"))
    return d.strftime("%d %b")


@register.filter
def ago(dt):
    if not dt:
        return ""
    secs = (timezone.now() - dt).total_seconds()
    for size, unit in ((86400, "day"), (3600, "hour"), (60, "min")):
        if abs(secs) >= size:
            n = int(abs(secs) // size)
            label = f"{n} {unit}{'s' if n != 1 and unit != 'min' else ''}"
            return f"{label} ago" if secs > 0 else f"in {label}"
    return "just now"
