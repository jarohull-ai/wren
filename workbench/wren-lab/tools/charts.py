"""Charts for Wren PC (V15, #24) — bar / line / pie + save as SVG.

Pure deterministic SVG drawing in Python, no library. The
geometry follows the Androids' Charts.kt exactly (same parse
rules, same bar/line/pie geometry, same palette, same SVG
shape), ported natively: bars sit on the zero line, line points
are joined left to right, pie slices start at the top and go
clockwise. A pie needs values of zero or above and a total
above zero, and says so in plain words when it cannot draw.

Input is one value per line as `label: value` or plain
comma-separated numbers. At most 24 values, so the bars stay
readable. Stdlib only. Never raises — bad input is an error
string, not a crash.
"""

import math

MAX_POINTS = 24
PALETTE = ("#4fc3f7", "#81c784", "#ffb74d", "#ba68c8",
           "#fff176", "#4db6ac", "#f06292", "#a1887f")


def _fmt(v):
    return "%.4g" % v


def parse(text, title="Chart"):
    """Parse typed numbers into {"points": [(label, value)], "title",
    "error"}. Error is a plain-words string, or None."""
    trimmed = (text or "").strip()
    if not trimmed:
        return {"points": [], "title": title,
                "error": "nothing to chart — type some numbers first"}
    lines = [ln.strip() for ln in trimmed.splitlines() if ln.strip()]
    points = []
    if len(lines) == 1 and "," in lines[0]:
        for i, part in enumerate(lines[0].split(",")):
            part = part.strip()
            try:
                v = float(part)
            except ValueError:
                return {"points": [], "title": title,
                        "error": '"%s" is not a number — use plain numbers, separated by commas' % part}
            points.append((str(i + 1), v))
    else:
        for line in lines:
            if ":" in line:
                label, num = line.split(":", 1)
                label = label.strip()
                num = num.strip()
                if not label:
                    return {"points": [], "title": title,
                            "error": 'a line has a value but no label — write it as "label: value"'}
                try:
                    v = float(num)
                except ValueError:
                    return {"points": [], "title": title,
                            "error": '"%s" has no number after the colon — write it as "label: value"' % line}
                points.append((label, v))
            else:
                try:
                    v = float(line)
                except ValueError:
                    return {"points": [], "title": title,
                            "error": '"%s" is not a number — write one number per line, or "label: value"' % line}
                points.append((str(len(points) + 1), v))
    if not points:
        return {"points": [], "title": title,
                "error": "nothing to chart — type some numbers first"}
    if len(points) > MAX_POINTS:
        return {"points": [], "title": title,
                "error": "that is %d values — charts take at most %d, so the bars stay readable"
                         % (len(points), MAX_POINTS)}
    for _label, v in points:
        if math.isnan(v) or math.isinf(v):
            return {"points": [], "title": title,
                    "error": "one of those numbers is too big to draw"}
    return {"points": points, "title": title, "error": None}


def describe(data):
    """One plain line about the data: count, total, largest."""
    if data.get("error"):
        return data["error"]
    points = data.get("points") or []
    if not points:
        return "nothing to chart"
    total = sum(v for _l, v in points)
    label, value = max(points, key=lambda p: p[1])
    if len(points) == 1:
        return "1 value: %s %s." % (label, _fmt(value))
    return "%d values, total %s, largest %s %s." % (
        len(points), _fmt(total), label, _fmt(value))


def bar_geometry(data, width, height):
    """One rect per point: (x, y, w, h, label, value). Bars sit
    on the zero line; a negative value hangs below it."""
    if data.get("error") or not data.get("points") or width <= 0 or height <= 0:
        return []
    values = [v for _l, v in data["points"]]
    top = max(max(values), 0.0)
    bottom = min(min(values), 0.0)
    span = (top - bottom) or 1.0
    slot = width / len(data["points"])
    bar_w = slot * 0.7
    zero_y = height - (0.0 - bottom) / span * height
    out = []
    for i, (label, value) in enumerate(data["points"]):
        h = abs(value) / span * height
        y = zero_y - h if value >= 0 else zero_y
        out.append((slot * i + (slot - bar_w) / 2.0, y, bar_w, h,
                    label, value))
    return out


def line_geometry(data, width, height):
    """One point per value: (x, y, label, value)."""
    if data.get("error") or not data.get("points") or width <= 0 or height <= 0:
        return []
    values = [v for _l, v in data["points"]]
    top, bottom = max(values), min(values)
    span = (top - bottom) or 1.0
    pad = 8.0
    inner_w, inner_h = width - pad * 2, height - pad * 2
    step = 0.0 if len(data["points"]) == 1 else inner_w / (len(data["points"]) - 1)
    return [(pad + step * i, pad + (top - v) / span * inner_h, label, v)
            for i, (label, v) in enumerate(data["points"])]


def pie_geometry(data):
    """One slice per point: (label, value, percent, start, sweep).
    Starts at the top (-90 degrees), clockwise."""
    if data.get("error") or not data.get("points"):
        return []
    if any(v < 0 for _l, v in data["points"]):
        return []
    total = sum(v for _l, v in data["points"])
    if total <= 0:
        return []
    out = []
    start = -90.0
    for label, value in data["points"]:
        sweep = value / total * 360.0
        out.append((label, value, value / total * 100.0, start, sweep))
        start += sweep
    return out


def pie_error(data):
    """The pie input check in plain words, or None when it draws."""
    if data.get("error"):
        return data["error"]
    points = data.get("points") or []
    if not points:
        return "nothing to chart — type some numbers first"
    if any(v < 0 for _l, v in points):
        return "a pie chart needs values of zero or above — negative slices cannot be drawn"
    if sum(v for _l, v in points) <= 0:
        return "a pie chart needs a total above zero — all the values are zero"
    return None


def _escape(s):
    return (str(s).replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;").replace('"', "&quot;"))


def to_svg(data, kind, width=640, height=360):
    """The chart as an SVG string (hand-generated XML, no
    library), or "" when it cannot be drawn."""
    if data.get("error") or not data.get("points"):
        return ""
    kind = (kind or "").lower()
    parts = ['<?xml version="1.0" encoding="UTF-8"?>',
             '<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" viewBox="0 0 %d %d">'
             % (width, height, width, height),
             '<rect width="%d" height="%d" fill="#ffffff"/>' % (width, height),
             '<text x="16" y="28" font-family="sans-serif" font-size="20" fill="#222222">%s</text>'
             % _escape(data.get("title") or "Chart")]
    if kind == "bar":
        for i, (x, y, w, h, label, value) in enumerate(
                bar_geometry(data, width - 32, height - 80)):
            color = PALETTE[i % len(PALETTE)]
            parts.append('<rect x="%.2f" y="%.2f" width="%.2f" height="%.2f" fill="%s"/>'
                         % (x + 16, y + 40, w, h, color))
            parts.append('<text x="%.2f" y="%d" font-family="sans-serif" font-size="12" fill="#222222">%s</text>'
                         % (x + 16 + w / 2, height - 16, _escape(label)))
    elif kind == "line":
        pts = line_geometry(data, width - 32, height - 80)
        if not pts:
            return ""
        coords = " ".join("%.2f,%.2f" % (x + 16, y + 40) for x, y, _l, _v in pts)
        parts.append('<polyline points="%s" fill="none" stroke="#4fc3f7" stroke-width="3"/>' % coords)
        for x, y, label, _v in pts:
            parts.append('<circle cx="%.2f" cy="%.2f" r="4" fill="#4fc3f7"/>' % (x + 16, y + 40))
            parts.append('<text x="%.2f" y="%d" font-family="sans-serif" font-size="12" fill="#222222">%s</text>'
                         % (x + 16, y + 40, _escape(label)))
    elif kind == "pie":
        slices = pie_geometry(data)
        if not slices:
            return ""
        cx, cy = width / 2.0, height / 2.0 + 10
        r = min(width, height) / 2.0 - 30
        for i, (label, value, _pct, start, sweep) in enumerate(slices):
            color = PALETTE[i % len(PALETTE)]
            a0 = math.radians(start)
            a1 = math.radians(start + sweep)
            x0, y0 = cx + r * math.cos(a0), cy + r * math.sin(a0)
            x1, y1 = cx + r * math.cos(a1), cy + r * math.sin(a1)
            large = 1 if sweep > 180 else 0
            if sweep >= 360.0:
                parts.append('<circle cx="%.2f" cy="%.2f" r="%.2f" fill="%s"/>' % (cx, cy, r, color))
            else:
                parts.append('<path d="M %.2f %.2f L %.2f %.2f A %.2f %.2f 0 %d 1 %.2f %.2f Z" fill="%s"/>'
                             % (cx, cy, x0, y0, r, r, large, x1, y1, color))
            parts.append('<text x="%.2f" y="%.2f" font-family="sans-serif" font-size="12" fill="#222222">%s</text>'
                         % (cx + r * 0.6 * math.cos((a0 + a1) / 2),
                            cy + r * 0.6 * math.sin((a0 + a1) / 2), _escape(label)))
    else:
        return ""
    parts.append("</svg>")
    return "\n".join(parts)


def save_svg(data, kind, path):
    """Write the SVG to path. Returns (ok, error)."""
    svg = to_svg(data, kind)
    if not svg:
        return False, "that chart cannot be drawn — %s" % (
            pie_error(data) if kind == "pie" else (data.get("error") or "nothing to draw"))
    try:
        from pathlib import Path as _P
        _P(path).write_text(svg, encoding="utf-8")
    except OSError as e:
        return False, "I could not save the chart (%s)." % e
    return True, ""
