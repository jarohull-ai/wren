"""Small SVG reader that draws on a tkinter Canvas.

Why this exists: tkinter's PhotoImage shows PNG/GIF (and JPG with
Pillow) but NOT SVG, and this project's own generators write SVG
(schematics, blueprints, wiring diagrams, spectrum plots). The
options were: (a) shell out to an external converter (needs a
program that may not be installed, and is a new dependency),
(b) open every SVG in the system viewer (works, but leaves the
app), or (c) render the small subset of SVG this project's own
generators actually emit, straight onto a Canvas.

This module is (c). The subset is bounded and known: the
generators in tools/schematics.py and tools/signals.py emit only
``line``, ``rect``, ``circle``, ``polyline``, ``polygon``, ``path``
(``M``/``L``/``A`` arc segments for coil glyphs), ``text`` and
``title``, inside ``<g>`` groups with ``translate`` / ``scale`` /
``rotate`` transforms. Anything outside that subset is NOT drawn
silently — it is listed in the result's ``unsupported`` list, and
the caller shows that list and offers to open the file in the
system viewer instead. A drawing that cannot be parsed at all
returns an ``error`` and draws nothing.

No third-party package is needed here: only the standard library.
Raster images (PNG/JPG/GIF) are a different path — the app shows
those with PhotoImage/Pillow, not this module.
"""

import math
import re
import xml.etree.ElementTree as ET

# Elements this renderer knows how to draw. Everything else is
# reported as unsupported, never silently skipped.
_SUPPORTED_TAGS = {"line", "rect", "circle", "ellipse", "polyline",
                   "polygon", "path", "text", "title", "g", "svg",
                   "defs"}
# <defs> is "supported" only in the sense that it holds definitions
# this renderer does not use; its children are not drawn. It is
# listed separately so a file full of definitions is not called
# unsupported for the wrong reason — see _walk().
_DRAWABLE_TAGS = {"line", "rect", "circle", "ellipse", "polyline",
                  "polygon", "path", "text"}

# Path commands this renderer flattens. Anything else is
# unsupported, reported with the command letter.
_PATH_COMMANDS = set("MmLlHhVvZzAaCcSsQqTt")

_NUMBER_RE = re.compile(r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?")
_TOKEN_RE = re.compile(
    r"[A-Za-z]|[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?")


def _local(tag):
    """Strip an XML namespace: '{ns}line' -> 'line'."""
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def _length(value, reference):
    """Parse an SVG length: plain number, 'px', or a percentage of
    ``reference``. Returns a float, or None when unparsable."""
    if value is None:
        return None
    value = str(value).strip()
    if value.endswith("%"):
        try:
            return float(value[:-1]) / 100.0 * reference
        except ValueError:
            return None
    if value.endswith("px"):
        value = value[:-2]
    try:
        return float(value)
    except ValueError:
        return None


def _colour(value, default="#000000"):
    """A fill/stroke value the Canvas can use, or the default.
    ``url(...)`` (a gradient/pattern reference) is not a colour
    this renderer can draw — the caller reports it."""
    if value is None:
        return default
    value = str(value).strip()
    if not value or value == "none":
        return None
    if value.startswith("url("):
        return "UNSUPPORTED_URL"
    return value


# --- 2D affine transforms: (a, b, c, d, e, f) meaning
# x' = a*x + c*y + e ; y' = b*x + d*y + f. -----------------------

_IDENTITY = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)


def _compose(m1, m2):
    """m1 after m2: apply m2 first, then m1."""
    a1, b1, c1, d1, e1, f1 = m1
    a2, b2, c2, d2, e2, f2 = m2
    return (a1 * a2 + c1 * b2,
            b1 * a2 + d1 * b2,
            a1 * c2 + c1 * d2,
            b1 * c2 + d1 * d2,
            a1 * e2 + c1 * f2 + e1,
            b1 * e2 + d1 * f2 + f1)


def _apply(m, x, y):
    a, b, c, d, e, f = m
    return (a * x + c * y + e, b * x + d * y + f)


def _parse_transform(text):
    """Parse an SVG transform attribute into one affine matrix.
    Supports translate, scale, rotate (with optional centre) and
    matrix. An unparsable transform returns the identity and the
    caller records it as unsupported."""
    if not text:
        return _IDENTITY, None
    result = _IDENTITY
    ok = True
    for name, args in re.findall(r"(\w+)\s*\(([^)]*)\)", text):
        try:
            nums = [float(v) for v in _NUMBER_RE.findall(args)]
        except ValueError:
            return _IDENTITY, "transform %r" % text
        if name == "translate":
            tx = nums[0] if nums else 0.0
            ty = nums[1] if len(nums) > 1 else 0.0
            step = (1.0, 0.0, 0.0, 1.0, tx, ty)
        elif name == "scale":
            sx = nums[0] if nums else 1.0
            sy = nums[1] if len(nums) > 1 else sx
            step = (sx, 0.0, 0.0, sy, 0.0, 0.0)
        elif name == "rotate":
            angle = math.radians(nums[0]) if nums else 0.0
            cos_a, sin_a = math.cos(angle), math.sin(angle)
            rot = (cos_a, sin_a, -sin_a, cos_a, 0.0, 0.0)
            if len(nums) >= 3:
                cx, cy = nums[1], nums[2]
                step = _compose(
                    (1.0, 0.0, 0.0, 1.0, cx, cy),
                    _compose(rot, (1.0, 0.0, 0.0, 1.0, -cx, -cy)))
            else:
                step = rot
        elif name == "matrix" and len(nums) == 6:
            step = tuple(nums)
        else:
            ok = False
            continue
        result = _compose(step, result)
    if not ok:
        return result, "transform %r" % text
    return result, None


# --- Path flattening: every path becomes a polyline of points. --

def _arc_points(x1, y1, rx, ry, rot_deg, large_arc, sweep, x2, y2):
    """Sample an SVG elliptical arc (endpoint parametrisation,
    per the SVG spec). Returns a list of (x, y) points from the
    start to the end, not including the start point itself."""
    if rx == 0 or ry == 0 or (x1 == x2 and y1 == y2):
        return [(x2, y2)]
    rx, ry = abs(rx), abs(ry)
    phi = math.radians(rot_deg % 360.0)
    cos_p, sin_p = math.cos(phi), math.sin(phi)
    dx = (x1 - x2) / 2.0
    dy = (y1 - y2) / 2.0
    x1p = cos_p * dx + sin_p * dy
    y1p = -sin_p * dx + cos_p * dy
    lam = (x1p ** 2) / (rx ** 2) + (y1p ** 2) / (ry ** 2)
    if lam > 1:
        s = math.sqrt(lam)
        rx, ry = rx * s, ry * s
    num = rx ** 2 * ry ** 2 - rx ** 2 * y1p ** 2 - ry ** 2 * x1p ** 2
    den = rx ** 2 * y1p ** 2 + ry ** 2 * x1p ** 2
    coef = math.sqrt(max(0.0, num / den)) if den else 0.0
    if large_arc == sweep:
        coef = -coef
    cxp = coef * rx * y1p / ry
    cyp = -coef * ry * x1p / rx
    cx = cos_p * cxp - sin_p * cyp + (x1 + x2) / 2.0
    cy = sin_p * cxp + cos_p * cyp + (y1 + y2) / 2.0

    def _angle(ux, uy, vx, vy):
        dot = ux * vx + uy * vy
        det = ux * vy - uy * vx
        return math.atan2(det, dot)

    ux, uy = (x1p - cxp) / rx, (y1p - cyp) / ry
    vx, vy = (-x1p - cxp) / rx, (-y1p - cyp) / ry
    start = _angle(1, 0, ux, uy)
    sweep_angle = _angle(ux, uy, vx, vy)
    if not sweep and sweep_angle > 0:
        sweep_angle -= 2 * math.pi
    if sweep and sweep_angle < 0:
        sweep_angle += 2 * math.pi
    steps = max(4, int(abs(sweep_angle) / (math.pi / 12)) + 1)
    points = []
    for i in range(1, steps + 1):
        t = start + sweep_angle * i / steps
        cos_t, sin_t = math.cos(t), math.sin(t)
        x = cx + rx * cos_t * cos_p - ry * sin_t * sin_p
        y = cy + rx * cos_t * sin_p + ry * sin_t * cos_p
        points.append((x, y))
    return points


def _flatten_path(d):
    """Flatten an SVG path ``d`` into a list of polylines (each a
    list of (x, y) points). Returns (polylines, unsupported) where
    ``unsupported`` names any command letter this renderer does
    not know. Curves are sampled; arcs are sampled exactly."""
    tokens = _TOKEN_RE.findall(d or "")
    polylines = []
    unsupported = []
    current = []
    x = y = 0.0
    start_x = start_y = 0.0
    cmd = None
    i = 0

    def _num():
        nonlocal i
        if i < len(tokens) and _NUMBER_RE.fullmatch(tokens[i] or ""):
            v = float(tokens[i])
            i += 1
            return v
        return None

    def _flush():
        nonlocal current
        if len(current) >= 2:
            polylines.append(current)
        elif len(current) == 1:
            polylines.append(current + [current[0]])
        current = []

    while i < len(tokens):
        tok = tokens[i]
        if tok.isalpha():
            if tok not in _PATH_COMMANDS:
                unsupported.append("path command %r" % tok)
                return polylines, unsupported
            cmd = tok
            i += 1
            if cmd in "Zz":
                if current:
                    current.append((start_x, start_y))
                    _flush()
                cmd = None
            continue
        if cmd is None:
            unsupported.append("path data without a command")
            return polylines, unsupported
        if cmd in "Mm":
            nx, ny = _num(), _num()
            if nx is None or ny is None:
                break
            if cmd == "m":
                nx, ny = x + nx, y + ny
            _flush()
            x, y = nx, ny
            start_x, start_y = x, y
            current = [(x, y)]
            cmd = "L" if cmd == "M" else "l"
        elif cmd in "Ll":
            nx, ny = _num(), _num()
            if nx is None or ny is None:
                break
            if cmd == "l":
                nx, ny = x + nx, y + ny
            x, y = nx, ny
            current.append((x, y))
        elif cmd in "Hh":
            nx = _num()
            if nx is None:
                break
            x = x + nx if cmd == "h" else nx
            current.append((x, y))
        elif cmd in "Vv":
            ny = _num()
            if ny is None:
                break
            y = y + ny if cmd == "v" else ny
            current.append((x, y))
        elif cmd in "Cc":
            vals = [_num() for _ in range(6)]
            if any(v is None for v in vals):
                break
            x1, y1, x2, y2, nx, ny = vals
            if cmd == "c":
                x1, y1 = x + x1, y + y1
                x2, y2 = x + x2, y + y2
                nx, ny = x + nx, y + ny
            for step in range(1, 13):
                t = step / 12.0
                mt = 1 - t
                px = (mt ** 3 * x + 3 * mt * mt * t * x1
                      + 3 * mt * t * t * x2 + t ** 3 * nx)
                py = (mt ** 3 * y + 3 * mt * mt * t * y1
                      + 3 * mt * t * t * y2 + t ** 3 * ny)
                current.append((px, py))
            x, y = nx, ny
        elif cmd in "Qq":
            vals = [_num() for _ in range(4)]
            if any(v is None for v in vals):
                break
            x1, y1, nx, ny = vals
            if cmd == "q":
                x1, y1 = x + x1, y + y1
                nx, ny = x + nx, y + ny
            for step in range(1, 13):
                t = step / 12.0
                mt = 1 - t
                px = mt * mt * x + 2 * mt * t * x1 + t * t * nx
                py = mt * mt * y + 2 * mt * t * y1 + t * t * ny
                current.append((px, py))
            x, y = nx, ny
        elif cmd in "SsTt":
            # Smooth curves need the previous control point; this
            # renderer does not track it, so it draws the straight
            # line to the endpoint and says so plainly.
            n = 4 if cmd in "Ss" else 2
            vals = [_num() for _ in range(n)]
            if any(v is None for v in vals):
                break
            nx, ny = vals[-2], vals[-1]
            if cmd.islower():
                nx, ny = x + nx, y + ny
            unsupported.append(
                "path command %r (smooth curve drawn as a straight "
                "line to its endpoint)" % cmd)
            current.append((nx, ny))
            x, y = nx, ny
        elif cmd in "Aa":
            vals = [_num() for _ in range(7)]
            if any(v is None for v in vals):
                break
            rx, ry, rot, large, sweep, nx, ny = vals
            if cmd == "a":
                nx, ny = x + nx, y + ny
            current.extend(_arc_points(x, y, rx, ry, rot,
                                       int(large), int(sweep), nx, ny))
            x, y = nx, ny
        else:
            unsupported.append("path command %r" % cmd)
            return polylines, unsupported
    _flush()
    return polylines, unsupported


def _points_attr(value):
    """Parse a 'points' attribute into [(x, y), ...]."""
    nums = [float(v) for v in _NUMBER_RE.findall(value or "")]
    return [(nums[i], nums[i + 1])
            for i in range(0, len(nums) - 1, 2)]


def parse_svg(text):
    """Parse SVG text into drawing commands in document coordinates.

    Returns a dict: ``width``, ``height``, ``viewBox`` (x, y, w, h
    or None), ``commands`` (a list of tuples — see _walk), and
    ``unsupported`` (a list of plain-word notes about anything
    that was not drawn). ``error`` is set instead of commands
    when the file is not parseable XML at all."""
    try:
        root = ET.fromstring(text)
    except ET.ParseError as e:
        return {"width": 0, "height": 0, "viewBox": None,
                "commands": [], "unsupported": [],
                "error": "That file is not readable SVG (%s)." % e}
    if _local(root.tag) != "svg":
        return {"width": 0, "height": 0, "viewBox": None,
                "commands": [], "unsupported": [],
                "error": "That file is not an SVG drawing (its top "
                         "element is %r, not <svg>)."
                         % _local(root.tag)}
    vb = None
    if root.get("viewBox"):
        nums = [float(v) for v in _NUMBER_RE.findall(root.get("viewBox"))]
        if len(nums) == 4:
            vb = tuple(nums)
    ref_w = vb[2] if vb else 800.0
    ref_h = vb[3] if vb else 600.0
    width = _length(root.get("width"), ref_w) or ref_w
    height = _length(root.get("height"), ref_h) or ref_h
    commands = []
    unsupported = []
    _walk(root, _IDENTITY, ref_w, ref_h, commands, unsupported)
    return {"width": width, "height": height, "viewBox": vb,
            "commands": commands, "unsupported": unsupported,
            "error": None}


def parse_svg_file(path):
    """Parse an SVG file from disk. An unreadable file returns an
    ``error`` dict, never an exception."""
    from pathlib import Path
    try:
        text = Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError as e:
        return {"width": 0, "height": 0, "viewBox": None,
                "commands": [], "unsupported": [],
                "error": "I could not read that file (%s)." % e}
    return parse_svg(text)


def _walk(el, transform, ref_w, ref_h, commands, unsupported):
    """Walk one element (and its children) into ``commands``."""
    tag = _local(el.tag)
    if tag == "defs":
        return  # definitions are not drawn; their use is unsupported
    if tag not in _SUPPORTED_TAGS:
        unsupported.append("<%s> is not drawn by this viewer" % tag)
        return
    own, bad = _parse_transform(el.get("transform"))
    if bad:
        unsupported.append(bad)
    transform = _compose(own, transform)
    if tag in ("svg", "g"):
        for child in el:
            _walk(child, transform, ref_w, ref_h, commands, unsupported)
        return
    if tag == "title":
        return
    stroke = _colour(el.get("stroke"), "#000000")
    fill = _colour(el.get("fill"), "#000000")
    if stroke == "UNSUPPORTED_URL" or fill == "UNSUPPORTED_URL":
        unsupported.append("a gradient or pattern fill/stroke "
                           "is not drawn by this viewer")
        return
    try:
        width = float(el.get("stroke-width", "1"))
    except ValueError:
        width = 1.0
    if width <= 0:
        width = 1.0

    def _pt(x, y):
        return _apply(transform, x, y)

    if tag == "line":
        x1 = _length(el.get("x1"), ref_w) or 0.0
        y1 = _length(el.get("y1"), ref_h) or 0.0
        x2 = _length(el.get("x2"), ref_w) or 0.0
        y2 = _length(el.get("y2"), ref_h) or 0.0
        commands.append(("line", _pt(x1, y1), _pt(x2, y2),
                         stroke or "#000000", width))
    elif tag == "rect":
        x = _length(el.get("x"), ref_w) or 0.0
        y = _length(el.get("y"), ref_h) or 0.0
        w = _length(el.get("width"), ref_w) or 0.0
        h = _length(el.get("height"), ref_h) or 0.0
        # A rect under a rotation is drawn as its outline polygon;
        # axis-aligned rects take the fast path.
        a, b, c, d, _e, _f = transform
        if b == 0.0 and c == 0.0:
            x1, y1 = _pt(x, y)
            x2, y2 = _pt(x + w, y + h)
            commands.append(("rect", (x1, y1), (x2, y2), fill,
                             stroke, width))
        else:
            pts = [_pt(x, y), _pt(x + w, y), _pt(x + w, y + h),
                   _pt(x, y + h)]
            commands.append(("polygon", pts, fill, stroke, width))
    elif tag == "circle":
        cx = _length(el.get("cx"), ref_w) or 0.0
        cy = _length(el.get("cy"), ref_h) or 0.0
        r = _length(el.get("r"), ref_w) or 0.0
        # Uniform scale only: take the x-scale for the radius.
        scale = math.hypot(transform[0], transform[1])
        ccx, ccy = _pt(cx, cy)
        commands.append(("circle", (ccx, ccy), r * scale, fill,
                         stroke, width))
    elif tag == "ellipse":
        cx = _length(el.get("cx"), ref_w) or 0.0
        cy = _length(el.get("cy"), ref_h) or 0.0
        rx = _length(el.get("rx"), ref_w) or 0.0
        ry = _length(el.get("ry"), ref_h) or 0.0
        ccx, ccy = _pt(cx, cy)
        sx = math.hypot(transform[0], transform[1])
        sy = math.hypot(transform[2], transform[3])
        commands.append(("ellipse", (ccx, ccy), rx * sx, ry * sy,
                         fill, stroke, width))
    elif tag in ("polyline", "polygon"):
        pts = [_pt(x, y) for x, y in _points_attr(el.get("points"))]
        if len(pts) >= 2:
            commands.append((tag, pts, fill, stroke, width))
    elif tag == "path":
        polylines, bad = _flatten_path(el.get("d"))
        unsupported.extend(bad)
        for pts in polylines:
            tpts = [_pt(x, y) for x, y in pts]
            commands.append(("polyline", tpts, fill, stroke, width))
    elif tag == "text":
        x = _length(el.get("x"), ref_w) or 0.0
        y = _length(el.get("y"), ref_h) or 0.0
        try:
            size = float(el.get("font-size", "13"))
        except ValueError:
            size = 13.0
        scale = math.hypot(transform[0], transform[1])
        tx, ty = _pt(x, y)
        commands.append(("text", (tx, ty), (el.text or ""),
                         size * scale,
                         el.get("text-anchor", "start"),
                         el.get("font-weight", "") == "bold",
                         fill or "#000000"))


def fit_scale(parsed, canvas_w, canvas_h, margin=8):
    """Scale + offset that fits the drawing in a canvas of the
    given size, keeping its proportions. Returns (scale, ox, oy)
    so a document point (x, y) lands at (x*scale+ox, y*scale+oy)."""
    vb = parsed.get("viewBox")
    if vb:
        vx, vy, vw, vh = vb
    else:
        vx, vy = 0.0, 0.0
        vw = parsed.get("width") or 800.0
        vh = parsed.get("height") or 600.0
    if vw <= 0 or vh <= 0:
        return 1.0, 0.0, 0.0
    scale = min((canvas_w - 2 * margin) / vw,
                (canvas_h - 2 * margin) / vh)
    if scale <= 0:
        scale = 1.0
    ox = margin - vx * scale + (canvas_w - 2 * margin - vw * scale) / 2
    oy = margin - vy * scale + (canvas_h - 2 * margin - vh * scale) / 2
    return scale, ox, oy


def draw_on_canvas(canvas, parsed, canvas_w, canvas_h):
    """Draw a parsed SVG on a tkinter Canvas, fitted to the
    canvas size. Returns {"drawn": n, "unsupported": [...]}.
    A drawing item that the Canvas refuses (for example a colour
    name it does not know) is skipped and reported, never a
    crash — the rest of the drawing still shows."""
    canvas.delete("all")
    scale, ox, oy = fit_scale(parsed, canvas_w, canvas_h)
    drawn = 0
    problems = list(parsed.get("unsupported") or [])

    def _x(p):
        return p[0] * scale + ox

    def _y(p):
        return p[1] * scale + oy

    for cmd in parsed.get("commands") or []:
        try:
            kind = cmd[0]
            if kind == "line":
                _, p1, p2, stroke, width = cmd
                canvas.create_line(_x(p1), _y(p1), _x(p2), _y(p2),
                                   fill=stroke, width=max(1, width * scale))
            elif kind == "rect":
                _, p1, p2, fill, stroke, width = cmd
                canvas.create_rectangle(_x(p1), _y(p1), _x(p2), _y(p2),
                                        fill=fill or "",
                                        outline=stroke or "",
                                        width=max(1, width * scale))
            elif kind == "circle":
                _, (cx, cy), r, fill, stroke, width = cmd
                r *= scale
                px, py = cx * scale + ox, cy * scale + oy
                canvas.create_oval(px - r, py - r, px + r, py + r,
                                   fill=fill or "", outline=stroke or "",
                                   width=max(1, width * scale))
            elif kind == "ellipse":
                _, (cx, cy), rx, ry, fill, stroke, width = cmd
                canvas.create_oval(cx * scale + ox - rx * scale,
                                   cy * scale + oy - ry * scale,
                                   cx * scale + ox + rx * scale,
                                   cy * scale + oy + ry * scale,
                                   fill=fill or "", outline=stroke or "",
                                   width=max(1, width * scale))
            elif kind in ("polyline", "polygon"):
                _, pts, fill, stroke, width = cmd
                flat = []
                for p in pts:
                    flat.extend((_x(p), _y(p)))
                if kind == "polyline":
                    canvas.create_line(*flat, fill=stroke or "#000000",
                                       width=max(1, width * scale))
                else:
                    canvas.create_polygon(*flat, fill=fill or "",
                                          outline=stroke or "",
                                          width=max(1, width * scale))
            elif kind == "text":
                _, (tx, ty), text, size, anchor, bold, fill = cmd
                if not text:
                    continue
                tk_anchor = {"start": "w", "middle": "center",
                             "end": "e"}.get(anchor, "w")
                font = ("Helvetica", max(6, int(round(size * scale))),
                        "bold" if bold else "normal")
                canvas.create_text(_x((tx, ty)), _y((tx, ty)),
                                   text=text, anchor=tk_anchor,
                                   font=font, fill=fill or "#000000")
            drawn += 1
        except Exception as e:  # a bad colour or bad coords: skip it
            problems.append("one drawing item could not be shown "
                            "(%s)" % e.__class__.__name__)
    return {"drawn": drawn, "unsupported": problems, "scale": scale}
