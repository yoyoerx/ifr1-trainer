"""Draw-command-list producers for the Android/Chaquopy render bridge (§3.6,
docs/ANDROID_PORT_PLAN.md). Pure stdlib + math - no pygame, no I/O - so it
imports cleanly under Chaquopy exactly like the other brain modules.

Each `*_commands()` function is a port of the matching `render.py` drawing
function, rewritten to *append encoded command strings* to a list instead of
calling `pygame.draw.*`/`r._t` - same math, same layout constants, same
call shape, so the port is a mechanical substitution against the reference
rather than a redesign. `render.py` itself is never imported here (it pulls
in pygame at module scope in places this module must stay free of); the
handful of color constants it defines are duplicated verbatim below with a
comment pointing back at the source of truth.

Encoding (see android/.../render/DrawCommand.kt's `parseDrawCommands` for
the Kotlin-side decoder): one command per line, pipe-delimited fields,
joined with "\n" by `encode()`. A newline-delimited *string* is used rather
than a Python list handed across the Chaquopy boundary as a `PyObject`/Java
`List` - a real on-device crash (2026-09-24) found that direction of
Chaquopy's collection marshaling produces a Python-side object `tuple()`/
`list()` can't consume, so every cross-boundary value in this codebase
after that point is a primitive or a string, deliberately.

    T|x|y|sizeSp|colorArgb|fontId|align|text   (text last - only variable-length field)
    L|x1|y1|x2|y2|widthPx|colorArgb
    R|x|y|w|h|colorArgb|filled(0/1)
    C|cx|cy|radius|colorArgb|filled(0/1)
    P|colorArgb|filled(0/1)|x0,y0;x1,y1;...
"""

from __future__ import annotations

import math

# -- colors, duplicated from render.py's module-level constants (source of
# truth there - kept in sync by hand since this module must stay pygame-free) --
PANEL = 0xFF12161A   # (18, 22, 26)
EDGE = 0xFF3C444C     # (60, 68, 76)
TEXT = 0xFFD2DCE1     # (210, 220, 225)
DIM = 0xFF78828A      # (120, 130, 138)
GPS_GREEN = 0xFF78E68C  # (120, 230, 140)
CYAN = 0xFF5AD2EB     # (90, 210, 235)
AMBER = 0xFFF0B43C    # (240, 180, 60)
WHITE = 0xFFEBF0F5    # (235, 240, 245)
RED = 0xFFEB5A50      # (235, 90, 80)
DIAL_BG = 0xFF06090B  # (6, 9, 11)
OFF_FLAG_BG = 0xFF422828  # (66, 40, 40)
BLACK = 0xFF000000
AP_KEY_BG = 0xFF181B20     # (24, 27, 32)
AP_KEY_OFF = 0xFF24282E    # (36, 40, 46)
AP_RDY_OFF_BG = 0xFF282C30  # (40, 44, 48)
MAGENTA = 0xFFE66ED2  # (230, 110, 210) - Garmin active-leg color

_FONT_SM = 12.0   # sizeSp for render.py's r.f_sm-equivalent labels (real: 13pt)
_FONT_MD = 15.0   # sizeSp for render.py's r.f_md-equivalent (real: 15pt)
_FONT_LG = 21.0   # sizeSp for render.py's r.f_lg-equivalent, bold (real: 21pt bold)
_FONT_LCD = 20.0  # sizeSp for r.lcd-equivalent digital readouts

# `_Cmds.text`'s `y` is the text's TOP (InstrumentCanvas.kt converts to
# Android's baseline convention) - matching render.py's pygame blit
# convention directly. render.py's `center=True` calls (r._t(..., center=
# True) / r.lcd(..., center=True)) center text on a POINT on both axes;
# Kotlin's `align` only expresses horizontal alignment, so a `center=True`
# call is ported here as `align=1` plus subtracting half the font size from
# the target y - this helper does that subtraction once, at each call site,
# rather than leaving ad hoc offsets that don't correspond to anything (a
# real on-device bug, found 2026-09-24: the AP panel's tightly-packed info
# box overlapped badly under offsets tuned by eyeballing the HSI alone).
def _centered_y(center_y: float, size: float = _FONT_SM) -> float:
    return center_y - size / 2


def _clamp(v: float, lo: float, hi: float) -> float:
    return lo if v < lo else hi if v > hi else v


class _Cmds:
    """Same call shape as render.py's pygame.draw.*/r._t calls - a thin
    builder so the ported functions below read almost line-for-line like
    the reference they're mirroring."""

    def __init__(self) -> None:
        self.lines: list[str] = []

    def text(self, text: str, x: float, y: float, *, size: float = _FONT_SM,
              color: int = TEXT, font: str = "mono", align: int = 0) -> None:
        safe = text.replace("\n", " ").replace("|", "/")
        self.lines.append(f"T|{x:.1f}|{y:.1f}|{size:.1f}|{color}|{font}|{align}|{safe}")

    def line(self, x1: float, y1: float, x2: float, y2: float, *,
              width: float = 1.0, color: int = TEXT) -> None:
        self.lines.append(f"L|{x1:.1f}|{y1:.1f}|{x2:.1f}|{y2:.1f}|{width:.1f}|{color}")

    def rect(self, x: float, y: float, w: float, h: float, *,
              color: int = TEXT, filled: bool = True) -> None:
        self.lines.append(f"R|{x:.1f}|{y:.1f}|{w:.1f}|{h:.1f}|{color}|{1 if filled else 0}")

    def circle(self, cx: float, cy: float, radius: float, *,
                color: int = TEXT, filled: bool = True) -> None:
        self.lines.append(f"C|{cx:.1f}|{cy:.1f}|{radius:.1f}|{color}|{1 if filled else 0}")

    def polygon(self, points: list[tuple[float, float]], *,
                 color: int = TEXT, filled: bool = True) -> None:
        pts = ";".join(f"{x:.1f},{y:.1f}" for x, y in points)
        self.lines.append(f"P|{color}|{1 if filled else 0}|{pts}")


def encode(cmds: _Cmds) -> str:
    return "\n".join(cmds.lines)


# -- panel_box / dial - render.py's _panel_box / _dial ----------------------
def _panel_box(c: _Cmds, x: float, y: float, w: float, h: float, title: str) -> None:
    c.rect(x, y, w, h, color=PANEL, filled=True)
    c.rect(x, y, w, h, color=EDGE, filled=False)
    if title:
        c.text(title, x + 8, y + 4, color=DIM)


def _dial(c: _Cmds, cx: float, cy: float, rad: float, *, ticks: int = 12) -> None:
    c.circle(cx, cy, rad, color=DIAL_BG, filled=True)
    c.circle(cx, cy, rad, color=EDGE, filled=False)
    for i in range(ticks):
        a = math.radians(i * 360 / ticks)
        x1, y1 = cx + (rad - 6) * math.sin(a), cy - (rad - 6) * math.cos(a)
        x2, y2 = cx + rad * math.sin(a), cy - rad * math.cos(a)
        c.line(x1, y1, x2, y2, color=DIM)


# -- card geometry - render.py's _card_geometry ------------------------------
def _card_geometry(x: float, y: float, w: float, h: float,
                     radius: float | None) -> tuple[float, float, float]:
    if radius is None:
        rad = min(w * 0.5, h * 0.5) - 26
        return rad, min(x + w / 2, x + rad + 20), y + h / 2 + 6
    rad = radius
    cx = x + rad + 18
    cy = _clamp(y + 19 + rad, y + rad + 5, y + h - rad - 2)
    return rad, cx, cy


# -- shared VOR/HSI face - render.py's _cdi_card -----------------------------
def _cdi_card(c: _Cmds, cx: float, cy: float, rad: float, card_up_deg: float,
               course_deg: float, deflection: float, valid: bool, color: int,
               *, to_from: str = "OFF") -> None:
    _dial(c, cx, cy, rad)
    for d in range(0, 360, 30):
        a = math.radians(d - card_up_deg)
        lab = ("N" if d == 0 else "E" if d == 90 else "S" if d == 180
               else "W" if d == 270 else str(d // 10))
        lx, ly = cx + (rad - 14) * math.sin(a), cy - (rad - 14) * math.cos(a)
        c.text(lab, lx, _centered_y(ly - 6), align=1)
    ca = math.radians(course_deg - card_up_deg)
    for sgn in (1, -1):
        ex, ey = cx + sgn * (rad - 4) * math.sin(ca), cy - sgn * (rad - 4) * math.cos(ca)
        c.line(cx, cy, ex, ey, width=2 if sgn == 1 else 1, color=color)
    hx, hy = cx + (rad - 4) * math.sin(ca), cy - (rad - 4) * math.cos(ca)
    c.circle(hx, hy, 4, color=color, filled=True)
    for dot in (-2, -1, 1, 2):
        px = cx + math.cos(ca) * dot * rad * 0.28
        py = cy + math.sin(ca) * dot * rad * 0.28
        c.circle(px, py, 2, color=DIM, filled=True)
    if valid:
        off = _clamp(deflection, -1, 1) * rad * 0.56
        bx, by = cx + math.cos(ca) * off, cy + math.sin(ca) * off
        c.line(
            bx - math.sin(ca) * rad * 0.5, by + math.cos(ca) * rad * 0.5,
            bx + math.sin(ca) * rad * 0.5, by - math.cos(ca) * rad * 0.5,
            width=3, color=color,
        )
    if to_from == "TO":
        c.polygon(
            [(cx + math.sin(ca) * 10, cy - math.cos(ca) * 10),
             (cx + math.sin(ca) * 10 - 6, cy - math.cos(ca) * 10 + 8),
             (cx + math.sin(ca) * 10 + 6, cy - math.cos(ca) * 10 + 8)],
            color=color, filled=True,
        )


# -- glideslope scale - render.py's _gs_scale --------------------------------
def _gs_scale(c: _Cmds, cx: float, cy: float, rad: float, gs_deflection: float,
               gs_valid: bool) -> None:
    xl, xr = cx - rad * 0.80, cx + rad * 0.80
    for dot in (-2, -1, 1, 2):
        dy = cy + dot * rad * 0.32
        c.circle(xl, dy, 2, color=WHITE, filled=True)
        c.circle(xr, dy, 2, color=WHITE, filled=True)
    c.circle(xl, cy, 3, color=WHITE, filled=False)
    c.circle(xr, cy, 3, color=WHITE, filled=False)
    if gs_valid:
        gy = cy - _clamp(gs_deflection, -1, 1) * rad * 0.64
        c.line(xl + 8, gy, xr - 8, gy, width=3, color=GPS_GREEN)
    else:
        fx, fy = cx + rad * 0.5, cy + rad * 0.42
        c.rect(fx - 13, fy - 8, 26, 16, color=OFF_FLAG_BG, filled=True)
        c.text("GS", fx, _centered_y(fy - 7), color=RED, align=1)


# -- station-ident blink dot - render.py's _ident_dot ------------------------
def _ident_dot(c: _Cmds, x: float, y: float, ident: str, t: float, color: int) -> None:
    if not ident or ident == "---":
        return
    from radios import morse_is_keyed

    keyed = morse_is_keyed(ident, t)
    c.circle(x, y, 3, color=color if keyed else DIM, filled=True)


# -- the HSI head itself - render.py's draw_hsi_head -------------------------
def hsi_commands(x: float, y: float, w: float, h: float, nav1, panel, t: float,
                   *, radius: float | None = None) -> str:
    """`nav1`/`panel` are exactly `World.tick()`'s returned `Frame.nav1`/
    `Frame.panel` (instruments.NavHead / instruments.Panel) - no new data
    plumbing needed, same objects render.py's draw_hsi_head already
    consumes on desktop."""
    c = _Cmds()
    _panel_box(c, x, y, w, h, "HSI")
    rad, cx, cy = _card_geometry(x, y, w, h, radius)
    hdg = panel.hsi_heading_deg if panel is not None else 0.0
    course = nav1.course_deg if nav1 is not None else hdg
    _cdi_card(
        c, cx, cy, rad, hdg, course,
        nav1.deflection if nav1 is not None else 0.0,
        nav1.valid if nav1 is not None else False,
        AMBER,
        to_from=nav1.to_from if nav1 is not None else "OFF",
    )
    c.polygon(
        [(cx, cy - rad - 1), (cx - 5, cy - rad - 10), (cx + 5, cy - rad - 10)],
        color=WHITE, filled=True,
    )
    c.text(f"{hdg:03.0f}", cx, _centered_y(cy - rad * 0.34, _FONT_LCD), size=_FONT_LCD,
           color=WHITE, font="seven", align=1)
    if nav1 is not None and (nav1.gs_valid or nav1.is_localizer):
        _gs_scale(c, cx, cy, rad, nav1.gs_deflection, nav1.gs_valid)
        ix = cx + rad + 20
        ident = nav1.ident or "---"
        label = f"{'LOC' if nav1.is_localizer else 'VOR'} {ident}"
        c.text(label, ix, cy - rad, color=CYAN)
        # render.py measures r.f_sm.size(label) exactly; no font-metrics call
        # is available here (no pygame), so this is an approximate monospace
        # width - close enough to place the ident-blink dot just past the
        # label, not pixel-exact. Fine to tighten once real fonts are wired.
        _ident_dot(c, ix + len(label) * 7 + 8, cy - rad + 4, ident, t, CYAN)
        c.text(f"CRS {course:03.0f}", ix, cy - rad + 18, color=DIM)
    return encode(c)


# -- the AP programmer panel - render.py's draw_ap_panel --------------------
def ap_panel_commands(x: float, y: float, w: float, h: float, ap, t: float,
                        ias_bug: float | None = None, *, show_info: bool = True) -> str:
    """`ap` is `World.ap` (autopilot.Autopilot) directly - no new data
    plumbing needed. `t` is `World.t` (elapsed session seconds), used for
    the POH's flashing annunciations - render.py uses `pygame.time
    .get_ticks()` for the same 400ms half-period blink; `t` is this
    module's equivalent since there's no pygame clock here."""
    c = _Cmds()
    if show_info:
        info_w = min(190.0, w * 0.24)
        ap_x, ap_w = x, w - info_w - 8
        info_x = ap_x + ap_w + 8
        _panel_box(c, info_x, y, info_w, h, "")
    else:
        ap_x, ap_w = x, w
        info_x = None

    _panel_box(c, ap_x, y, ap_w, h, "")
    if ap is None:
        c.text("no autopilot", ap_x + ap_w / 2, _centered_y(y + h / 2), color=DIM, align=1)
        return encode(c)
    top = y + 8

    ready = ap.ready
    if "RDY" in ap.flashing and int(t / 0.4) % 2 == 1:
        ready = False
    c.text("S-TEC 55X", ap_x + 10, top, color=DIM)
    rl_x, rl_y, rl_w, rl_h = ap_x + 10, top + 16, 42.0, 18.0
    c.rect(rl_x, rl_y, rl_w, rl_h, color=GPS_GREEN if ready else AP_RDY_OFF_BG, filled=True)
    c.text("RDY", rl_x + rl_w / 2, _centered_y(rl_y + rl_h / 2), color=BLACK if ready else DIM, align=1)

    lat = ap.lateral.value
    vert = ap.vertical.value
    alat = ap.armed_lat.value if ap.armed_lat is not None else None
    avert = ap.armed_vert.value if ap.armed_vert is not None else None

    flashing = ap.flashing
    blink_off = int(t / 0.4) % 2 == 1

    def key(text: str, lit: bool, armed: bool, bx: list[float]) -> None:
        if text in flashing and blink_off:
            lit = armed = False
        col = GPS_GREEN if lit else (AMBER if armed else AP_KEY_OFF)
        box_x, box_y, box_w, box_h = bx[0], top + 4, 40.0, 26.0
        c.rect(box_x, box_y, box_w, box_h, color=AP_KEY_BG, filled=True)
        c.rect(box_x, box_y, box_w, box_h, color=col, filled=False)
        c.text(text, box_x + box_w / 2, _centered_y(box_y + box_h / 2),
               color=col if (lit or armed) else DIM, align=1)
        bx[0] = box_x + box_w + 5

    bx = [ap_x + 92]
    key("HDG", lat == "HDG", alat == "HDG", bx)
    key("NAV", lat == "NAV", alat == "NAV", bx)
    key("APR", lat == "APR", alat == "APR", bx)
    key("REV", lat == "REV", alat == "REV", bx)
    key("ALT", vert == "ALT", False, bx)
    key("VS", vert == "VS", False, bx)

    vlab = bx[0] + 14
    vcol = vlab + 16 + 8 + 95
    vy = top
    if vcol > ap_x + ap_w - 4:
        vlab = ap_x + 92
        vcol = vlab + 16 + 8 + 95
        vy = top + 34
    c.text("VS", vlab, vy + 2, color=DIM)
    c.text(f"{ap.vs_target:.0f}", vcol, vy, size=_FONT_LCD, font="seven",
           color=GPS_GREEN if vert in ("VS", "GS") else DIM, align=2)

    ann: list[tuple[str, int]] = []
    if ap.gpss and lat in ("NAV", "APR"):
        ann.append(("GPSS", CYAN))
    gs_blink = "GS" in flashing
    if gs_blink and blink_off:
        pass
    elif vert == "GS":
        ann.append(("GS", GPS_GREEN))
    elif avert == "GS" or gs_blink:
        ann.append(("GS ARM", AMBER))
    tr = ap.trim
    if ap.fail:
        ann.append(("FAIL", RED))
    if tr and not ("TRIM" in flashing and blink_off):
        ann.append((f"TRIM {'UP' if tr > 0 else 'DN'}", AMBER))
    ax = ap_x + 92
    ann_y = (top + 36 if vy == top else vy + 22) + (_FONT_LCD - _FONT_SM)   # clear the VS row's tall digits above
    for text, col in ann:
        c.text(text, ax, ann_y, color=col)
        # approximate monospace width, same caveat as hsi_commands' ident label
        ax += len(text) * 7 + 10

    if info_x is not None:
        # A tight vertical pitch matching render.py's real DSEG7-font info
        # box isn't reproducible without that font's real metrics (no
        # pygame here) - this uses a plainer, generously-spaced layout with
        # a smaller LCD size instead of guessing at pixel-exact overlap
        # tolerances. Same information, less visually compact.
        iy = y + 6
        pitch = 26.0
        info_lcd = 15.0
        icol = info_x + info_w - 10
        c.text("HDG BUG", info_x + 10, iy, color=DIM)
        c.text(f"{ap.heading_bug:03.0f}", icol, iy - 2, size=info_lcd,
               font="seven", color=CYAN, align=2)
        c.text("ALT SEL", info_x + 10, iy + pitch, color=DIM)
        c.text(f"{ap.alt_preselect:.0f}", icol, iy + pitch - 2, size=info_lcd,
               font="seven", color=TEXT, align=2)
        if ias_bug:
            c.text("IAS SET", info_x + 10, iy + pitch * 2, color=DIM)
            c.text(f"{ias_bug:.0f}", icol, iy + pitch * 2 - 2, size=info_lcd,
                   font="seven", color=CYAN, align=2)
    return encode(c)


# -- default NAV page body - render.py's _draw_nav_default ------------------
def _nav_default_body(c: _Cmds, b_x: float, b_y: float, b_w: float, b_h: float,
                        gns, nav, own, magvar: float) -> None:
    b_right = b_x + b_w
    act = nav.valid
    to = nav.to_ident or "----"
    frm = nav.from_ident or "----"
    mode = nav.mode or ""
    sym = {"DTO": "D>", "OBS": "OBS", "SUSP": "SUSP", "HOLD": "HOLD"}.get(mode, "->")
    symcol = AMBER if mode in ("OBS", "SUSP", "HOLD") else (MAGENTA if act else DIM)
    c.text(sym, b_x, b_y, color=symcol)
    c.text(frm, b_x + 36, b_y, color=DIM)
    c.text(to, b_x + 86, b_y - 4, size=_FONT_LG, font="mono",
           color=MAGENTA if act else DIM)
    if getattr(gns, "obs_active", False):
        oc = (getattr(gns, "obs_course", 0.0) - magvar) % 360.0
        c.text(f"OBS {oc:03.0f}", b_right, b_y, color=AMBER, align=2)

    row_y = b_y + 34
    dy = max(15.0, min(20.0, (b_h - 40) / 6))
    room = max(2, int((b_h - 34) // dy))
    dtk = nav.dtk
    dis = nav.dist_nm
    gs = own.gs_kt
    ete = (dis / gs * 60.0) if (dis and gs > 20) else None
    xtk = nav.xtk_nm
    rows: list[tuple[str, str, int]] = [
        ("DTK", f"{(dtk - magvar) % 360.0:03.0f}" if dtk is not None else "---", TEXT),
        ("TRK", f"{(own.track_deg - magvar) % 360.0:03.0f}", TEXT),
        ("DIS", f"{dis:5.1f}nm" if dis is not None else "--.-nm", TEXT),
        ("GS", f"{gs:3.0f}kt", TEXT),
        ("ETE", f"{int(ete):02d}:{int((ete * 60) % 60):02d}" if ete else "--:--", TEXT),
    ]
    if xtk is not None:
        side = "R" if xtk > 0 else "L"
        rows.append(("XTK", f"{abs(xtk):4.2f}nm {side}", AMBER if abs(xtk) > 1.0 else TEXT))
    for i, (lab, val, col) in enumerate(rows[:room]):
        yy = row_y + i * dy
        c.text(lab, b_x, yy, color=DIM)
        c.text(val, b_right, yy - 2, size=_FONT_MD, color=col, align=2)


# -- Flight Plan page body - render.py's _draw_fpl / _fpl_tag /
# visible_fpl_rows. Read-only: the in-place ident-edit buffer
# (gns._fpl_edit's "buf"/underline cursor, shown while typing a new
# waypoint) is not rendered - real bezel input still edits the plan
# server-side, this just doesn't have a body for that transient edit state
# yet (same "server state moves, screen doesn't show it" carve-out as
# gns_commands's own docstring - see there for why that's an accepted gap,
# not silently broken).
def _fpl_tag(wp) -> str:
    if getattr(wp, "is_map", False):
        return "MAP"
    if getattr(wp, "hold", False):
        return "HOLD"
    if getattr(wp, "is_faf", False):
        return "FAF"
    if getattr(wp, "is_iaf", False):
        return "IAF"
    if getattr(wp, "manual", False):
        return "MAN"
    if getattr(wp, "synthetic", False):
        return "~"
    return ""


def _visible_fpl_rows(n_waypoints: int, screen_rows: int, *, space_rows: int | None = None) -> int:
    cap = screen_rows if space_rows is None else min(screen_rows, max(1, space_rows))
    return max(0, min(n_waypoints, cap))


def _fpl_body(c: _Cmds, b_x: float, b_y: float, b_w: float, b_h: float,
               gns, own, magvar: float) -> None:
    from navmath import great_circle_nm, initial_bearing

    wps = gns.fpl.waypoints
    active = gns.fpl.active
    b_right = b_x + b_w
    y = b_y
    dto = gns.dto
    if dto is not None:
        brg = (initial_bearing(own.pos, dto.target.pos) - magvar) % 360.0
        dis = great_circle_nm(own.pos, dto.target.pos)
        c.text(f"D> {dto.target.ident:<6}", b_x, y, color=MAGENTA)
        c.text(f"{brg:03.0f} {dis:6.1f}", b_right, y, color=MAGENTA, align=2)
        y += 17

    rows_avail = int(b_h // 17) or 12
    cap = _visible_fpl_rows(len(wps), rows_avail, space_rows=rows_avail)
    top = max(0, min(max(0, len(wps) - cap), active - cap // 2)) if active >= 0 else 0
    prev_kind = ""
    for i in range(top, min(top + cap, len(wps))):
        wp = wps[i]
        if wp.proc_kind and wp.proc_kind != prev_kind:
            label = {"approach": "APR", "star": "STAR", "sid": "SID"}.get(
                wp.proc_kind, wp.proc_kind.upper())
            c.text(f"{label} {wp.proc_ident}", b_x, y, color=CYAN)
            y += 15
        prev_kind = wp.proc_kind
        leg_to_here = i == active and dto is None
        col = MAGENTA if leg_to_here else (DIM if dto is not None else TEXT)
        marker = "->" if leg_to_here else "  "
        c.text(f"{marker} {wp.ident:<7}", b_x, y, color=col)
        tag = _fpl_tag(wp)
        if tag:
            c.text(tag, b_x + 78, y, color=AMBER if tag in ("MAP", "HOLD") else DIM)
        if i >= 1:
            p0 = wps[i - 1].pos
            dtk = (initial_bearing(p0, wp.pos) - magvar) % 360.0
            dis = great_circle_nm(p0, wp.pos)
            c.text(f"{dtk:03.0f} {dis:6.1f}", b_right, y, color=DIM, align=2)
        y += 17
    if not wps:
        c.text("no flight plan", b_x, y, color=DIM)


# -- VNAV page body - render.py's _draw_vnav_page ---------------------------
def _vnav_body(c: _Cmds, b_x: float, b_y: float, b_w: float, b_h: float,
                gns, own) -> None:
    prof = gns.vnav
    on = getattr(gns.cursor, "cursor_on", False)
    field = getattr(gns, "vnav_field", 0)
    alt = getattr(own, "altitude_ft", None)
    gs = getattr(own, "gs_kt", None)
    st = gns.vnav_status(alt, gs) if hasattr(gns, "vnav_status") else None
    y = b_y
    rows = [
        ("TARGET", prof.target_ident or "----"),
        ("TGT ALT", f"{prof.target_alt_ft:.0f} ft"),
        ("VS PROFILE", f"{prof.vs_fpm:+.0f} fpm"),
    ]
    for i, (label, val) in enumerate(rows):
        col = AMBER if (on and i == field) else TEXT
        mk = ">" if (on and i == field) else " "
        c.text(f"{mk} {label:<11}{val}", b_x, y, color=col)
        y += 17
    c.text(f"VNV {'ARMED' if prof.armed else 'OFF  '}", b_x, y,
           color=GPS_GREEN if prof.armed else DIM)
    y += 20
    if st is None or not st.valid:
        if not prof.armed:
            msg = "no active VNAV target"
        elif gs is not None and gs <= 35.0:
            msg = "GS too low (need > 35 kt)"
        else:
            msg = "target not ahead"
        c.text(msg, b_x, y, color=DIM)
        return
    c.text(f"DIS {st.distance_to_target_nm:5.1f} nm", b_x, y, color=TEXT)
    y += 15
    if st.distance_to_tod_nm is not None:
        label = "TOD IN" if st.distance_to_tod_nm >= 0 else "PAST TOD"
        col = AMBER if st.alert else TEXT
        c.text(f"{label} {abs(st.distance_to_tod_nm):5.1f} nm", b_x, y, color=col)
        y += 15
        if st.time_to_tod_min is not None and st.distance_to_tod_nm >= 0:
            c.text(f"TIME TO TOD {st.time_to_tod_min:4.1f} min", b_x, y, color=col)
            y += 15
    if st.required_vs_fpm is not None:
        c.text(f"REQ VS {st.required_vs_fpm:+.0f} fpm", b_x, y, color=TEXT)
        y += 15
    if st.deviation_ft is not None:
        sign = "+" if st.deviation_ft >= 0 else ""
        c.text(f"DEV {sign}{st.deviation_ft:.0f} ft", b_x, y,
               color=AMBER if abs(st.deviation_ft) > 100 else GPS_GREEN)


# -- shared tunable-frequency list - render.py's _draw_freq_rows ------------
def _freq_rows(c: _Cmds, rows, sel: int, x: float, y: float, bottom: float, right: float) -> None:
    if not rows:
        c.text("no frequencies", x, y, color=DIM)
        return
    room = max(1, int((bottom - y) // 15))
    top = max(0, min(max(0, len(rows) - room), sel - room // 2)) if sel >= 0 else 0
    for i, fr in enumerate(rows[top:top + room], start=top):
        hot = i == sel
        col = AMBER if hot else (CYAN if fr.radio == "VLOC" else TEXT)
        note = f" {fr.note}" if fr.note else ""
        c.text(f"{'>' if hot else ' '} {fr.label:<10} {fr.mhz:7.3f}{note}", x, y, color=col)
        y += 15
    if len(rows) > room:
        more = ("^" if top > 0 else " ") + ("v" if top + room < len(rows) else " ")
        c.text(more, right, bottom - 15, color=AMBER, align=2)


# -- NAV/COM page body - render.py's _draw_navcom_page -----------------------
def _navcom_body(c: _Cmds, b_x: float, b_y: float, b_w: float, b_h: float, gns) -> None:
    b_right = b_x + b_w
    b_bottom = b_y + b_h
    on = getattr(gns.cursor, "cursor_on", False)
    apt = gns.navcom_airport()
    if apt is None:
        c.text("no airport in flight plan", b_x, b_y + 20, color=DIM)
        return
    f_on = on and gns.navcom_sel >= 0
    c.text(f"{gns.navcom_role()}  {apt.ident}", b_x, b_y + 20, size=_FONT_MD,
           color=AMBER if (on and not f_on) else GPS_GREEN)
    _freq_rows(c, gns.navcom_frequencies(), gns.navcom_sel if on else -1,
               b_x, b_y + 46, b_bottom, b_right)


# -- Flight Plan Catalog page - render.py's _draw_fpl_catalog ---------------
def _fpl_catalog_body(c: _Cmds, b_x: float, b_y: float, b_w: float, b_h: float, gns) -> None:
    b_right = b_x + b_w
    cat = getattr(gns, "fpl_catalog", [])
    on = getattr(gns.cursor, "cursor_on", False)
    sel = getattr(gns, "cat_sel", 0)
    if on:
        c.text("ENT=recall  CLR=delete", b_right, b_y, color=DIM, align=2)
    y = b_y + 18
    room = max(1, int((b_h - 18) // 15))
    for i, plan in enumerate(cat[:room]):
        mk = ">" if (on and i == sel) else " "
        col = AMBER if (on and i == sel) else (TEXT if plan else DIM)
        if plan and plan.waypoints:
            comment = plan.comment or f"{plan.waypoints[0].ident}/{plan.waypoints[-1].ident}"
            label = f"{comment:<12} {len(plan.waypoints)} wpts"
        else:
            label = "-- empty --"
        c.text(f"{mk} {i + 1:02d}  {label}", b_x, y, color=col)
        y += 15


# -- WPT (Airport/Intersection/NDB/VOR) search page - render.py's
# _draw_wpt_page --------------------------------------------------------
def _wpt_body(c: _Cmds, b_x: float, b_y: float, b_w: float, b_h: float,
               gns, own, magvar: float, sub: str) -> None:
    from navmath import great_circle_nm, initial_bearing

    b_right = b_x + b_w
    b_bottom = b_y + b_h
    buf = getattr(gns, "wpt_entry", None)
    chars = "".join(buf.chars) if buf is not None else ""
    on = getattr(gns.cursor, "cursor_on", False)
    c.text(sub.upper(), b_x, b_y, color=DIM)
    cw = 16.0
    cy = b_y + 22
    for i, ch in enumerate(buf.chars if buf is not None else "______"):
        cx = b_x + i * cw
        c.text(ch if ch.strip() else "_", cx + cw / 2, _centered_y(cy, _FONT_MD),
               size=_FONT_MD, color=AMBER if on else TEXT, align=1)
        if on and buf is not None and i == buf.cursor:
            c.line(cx + 2, cy + 20, cx + cw - 2, cy + 20, width=2, color=AMBER)
    ent = gns.lookup(chars, sub) if buf is not None else None
    y = cy + 30
    if ent is None:
        c.text("no match" if chars.strip() else "knob: enter identifier", b_x, y, color=DIM)
        return
    brg = (initial_bearing(own.pos, ent.pos) - magvar) % 360.0
    dis = great_circle_nm(own.pos, ent.pos)
    kind = type(ent).__name__
    c.text(getattr(ent, "name", "") or kind, b_x, y, color=GPS_GREEN)
    y += 16
    if sub == "Airport Runway":
        rows = gns.wpt_runways()
        r_on = on and getattr(gns, "wpt_field", 0) == 1
        if not rows:
            c.text("no runway data", b_x, y, color=DIM)
            return
        rw = rows[getattr(gns, "wpt_sel", 0) % len(rows)]
        surf, lgt = ent.runway_info(rw.ident)
        c.text(f"{'>' if r_on else ' '}RWY {rw.number:<4} {getattr(gns, 'wpt_sel', 0) % len(rows) + 1}/{len(rows)}",
               b_x, y, color=AMBER if r_on else TEXT)
        y += 15
        dims = f"{rw.length_ft or '---'} x {rw.width_ft or '---'} ft"
        lines = [f"  {dims}", f"  HDG {rw.bearing_deg:03.0f} mag", f"  SFC {surf}", f"  LGT {lgt}"]
        if rw.elev_ft is not None:
            lines.append(f"  ELEV {rw.elev_ft} ft")
        ils = next(iter(gns.db.vhf.get(rw.ils_ident, [])), None) if rw.ils_ident else None
        if ils is not None:
            lines.append(f"  {'ILS' if rw.ils_category else 'LOC'} {ils.freq_mhz:.2f}")
        for ln in lines:
            c.text(ln, b_x, y, color=TEXT)
            y += 15
        return
    if sub == "Airport Freq":
        rows = gns.wpt_frequencies(sub)
        f_on = on and getattr(gns, "wpt_field", 0) == 1
        _freq_rows(c, rows, getattr(gns, "wpt_sel", 0) if f_on else -1, b_x, y, b_bottom, b_right)
        return
    if kind == "Airport":
        info = [f"ELEV {getattr(ent, 'elev_ft', 0) or 0} ft",
                f"RWY  {getattr(ent, 'longest_runway_ft', 0) or 0} ft",
                f"TWR  {ent.comm('TWR') or '---'}",
                f"ATIS {ent.comm('ATIS', 'ASOS', 'AWOS') or '---'}"]
    elif kind == "VhfNavaid":
        f_on = on and getattr(gns, "wpt_field", 0) == 1
        info = [f"{'>' if f_on else ' '}FREQ {ent.freq_mhz:07.3f}", f"VAR  {ent.magvar_deg:+.0f}"]
    elif kind == "NdbNavaid":
        info = [f"FREQ {ent.freq_khz:.0f} kHz"]
    else:
        info = [f"RGN  {getattr(ent, 'region', '') or '--'}"]
    for line in info:
        c.text(line, b_x, y, color=TEXT)
        y += 15
    c.text(f"BRG {brg:03.0f}   {dis:6.1f} nm", b_x, y + 2, color=CYAN)


# -- NRST pages - render.py's _draw_nrst_page / _draw_nrst_airports /
# _draw_nrst_facility / _draw_nrst_airspace ----------------------------
_AIRSPACE_STATUS_LABEL = {
    "inside": "Inside of airspace",
    "near_ahead": "Ahead < 2nm",
    "near": "Within 2nm of airspace",
    "ahead": "Ahead",
}


def _nrst_airports_body(c: _Cmds, b_x: float, b_right: float, b_bottom: float,
                          gns, own, magvar: float, hits, on: bool, sel: int, y: float) -> None:
    from navmath import great_circle_nm, initial_bearing

    room = max(1, int((b_bottom - y) // 30))
    top = max(0, min(max(0, len(hits) - room), sel - room // 2))
    for i, e in enumerate(hits[top:top + room], start=top):
        brg = (initial_bearing(own.pos, e.pos) - magvar) % 360.0
        dis = great_circle_nm(own.pos, e.pos)
        row_on = on and i == sel
        id_on = row_on and getattr(gns, "nrst_col", 0) == 0
        c.text(f"{'>' if id_on else ' '} {e.ident:<5} {brg:03.0f} {dis:5.1f}nm {gns.best_approach(e.ident):>3}",
               b_x, y, color=AMBER if id_on else TEXT)
        fr = gns.nearest_frequency("Nearest APT", e)
        fon = row_on and not id_on
        rwy = f"{e.longest_runway_ft}ft" if e.longest_runway_ft else "---"
        c.text(f"{'>' if fon else ' '}   {f'{fr.mhz:7.3f}' if fr else '  ---  '}", b_x, y + 15,
               color=AMBER if fon else (TEXT if fr else DIM))
        c.text(rwy, b_right - 18, y + 15, color=CYAN, align=2)
        y += 30
    if len(hits) > room:
        more = ("^" if top > 0 else " ") + ("v" if top + room < len(hits) else " ")
        c.text(more, b_right - 2, y, color=AMBER, align=2)


def _nrst_facility_body(c: _Cmds, b_x: float, b_y: float, b_right: float, b_bottom: float,
                          gns, own, magvar: float, hits, on: bool) -> None:
    from navmath import great_circle_nm, initial_bearing

    i = max(0, min(len(hits) - 1, getattr(gns, "nrst_facility", 0)))
    fac = hits[i]
    brg = (initial_bearing(own.pos, fac.pos) - magvar) % 360.0
    dis = great_circle_nm(own.pos, fac.pos)
    name = f"{fac.voice_call} RADIO" if hasattr(fac, "voice_call") else f"{fac.artcc} CENTER"
    c.text(f"{name}  ({i + 1}/{len(hits)})", b_x, b_y + 20, size=_FONT_MD, color=GPS_GREEN)
    c.text(f"{fac.ident}  {brg:03.0f}  {dis:5.1f}nm", b_x, b_y + 40, color=TEXT)
    rows = gns.facility_frequencies(fac)
    _freq_rows(c, rows, getattr(gns, "nrst_freq_sel", 0) if on else -1, b_x, b_y + 60, b_bottom, b_right)


def _nrst_airspace_body(c: _Cmds, b_x: float, b_right: float, b_bottom: float,
                          gns, own, hits, on: bool, sel: int, y: float) -> None:
    track = getattr(own, "track_deg", 0.0)
    gs = getattr(own, "gs_kt", 0.0) or 0.0
    row_h = 45.0
    room = max(1, int((b_bottom - y) // row_h))
    top = max(0, min(max(0, len(hits) - room), sel - room // 2))
    for i, aw in enumerate(hits[top:top + room], start=top):
        d = aw.distance_nm(own.pos)
        cat = aw.alert_category(own.pos, track, gs)
        status = _AIRSPACE_STATUS_LABEL.get(cat) or f"{d:4.1f}nm"
        row_on = on and i == sel
        mk = ">" if row_on else " "
        c.text(f"{mk} {aw.ident:<5} CLASS {aw.cls}  {status}", b_x, y,
               color=AMBER if row_on else TEXT)
        floor = "SFC" if (aw.floor_ft or 0) == 0 else f"{aw.floor_ft}ft"
        ceil = f"{aw.ceiling_ft}ft" if aw.ceiling_ft is not None else "---"
        c.text(f"   {floor} - {ceil}", b_x, y + 15, color=DIM)
        agency = gns.airspace_controlling(aw)
        if agency is not None and agency[1]:
            name, freqs = agency
            more = f" +{len(freqs) - 1}" if len(freqs) > 1 else ""
            c.text(f"   {name[:14]:<14} {freqs[0]:7.3f}{more}", b_x, y + 30,
                   color=AMBER if row_on else CYAN)
        y += row_h
    if len(hits) > room:
        more = ("^" if top > 0 else " ") + ("v" if top + room < len(hits) else " ")
        c.text(more, b_right - 2, b_bottom - room * row_h + 16, color=AMBER, align=2)


def _nrst_body(c: _Cmds, b_x: float, b_y: float, b_w: float, b_h: float,
                gns, own, magvar: float, sub: str) -> None:
    from navmath import great_circle_nm, initial_bearing

    b_right = b_x + b_w
    b_bottom = b_y + b_h
    hits = gns.nearest_for_page(sub)
    on = getattr(gns.cursor, "cursor_on", False)
    sel = getattr(gns, "nrst_sel", 0)
    c.text(sub.upper(), b_x, b_y, color=DIM)
    if on:
        if sub in ("Nearest ARTCC", "Nearest FSS"):
            hint = "sm=site lg=freq"
        elif sub == "Nearest Airspace":
            hint = "ENT = standby"
        else:
            hint = "ENT = standby" if getattr(gns, "nrst_col", 0) == 1 else "ENT = info  D-> = DCT"
        if hint:
            c.text(hint, b_right - 16, b_y, color=DIM, align=2)
    y = b_y + 20
    room = max(1, int((b_h - 20) // 15))
    if not hits:
        msg = "no user waypoints stored" if sub == "Nearest User" else "none within range"
        c.text(msg, b_x, y, color=DIM)
        return
    if sub == "Nearest APT":
        _nrst_airports_body(c, b_x, b_right, b_bottom, gns, own, magvar, hits, on, sel, y)
        return
    if sub in ("Nearest ARTCC", "Nearest FSS"):
        _nrst_facility_body(c, b_x, b_y, b_right, b_bottom, gns, own, magvar, hits, on)
        return
    if sub == "Nearest Airspace":
        _nrst_airspace_body(c, b_x, b_right, b_bottom, gns, own, hits, on, sel, y)
        return
    top = max(0, min(max(0, len(hits) - room), sel - room // 2))
    for i, e in enumerate(hits[top:top + room], start=top):
        brg = (initial_bearing(own.pos, e.pos) - magvar) % 360.0
        dis = great_circle_nm(own.pos, e.pos)
        row_on = on and i == sel
        id_on = row_on and getattr(gns, "nrst_col", 0) == 0
        mk = ">" if id_on else " "
        c.text(f"{mk} {e.ident:<6} {brg:03.0f} {dis:6.1f}nm", b_x, y,
               color=AMBER if id_on else TEXT)
        fr = gns.nearest_frequency(sub, e)
        if fr is not None:
            fx = b_right - 64
            fon = row_on and not id_on
            c.text(f"{'>' if fon else ' '}{fr.mhz:7.3f}", fx, y,
                   color=AMBER if fon else (CYAN if fr.radio == "VLOC" else TEXT))
        elif sub == "Nearest NDB" and getattr(e, "freq_khz", None):
            c.text(f" {e.freq_khz:.0f}", b_right - 64, y, color=TEXT)
        y += 15
    if len(hits) > room:
        more = ("^" if top > 0 else " ") + ("v" if top + room < len(hits) else " ")
        c.text(more, b_right - 2, b_y, color=AMBER, align=2)


# -- AUX group (Nav Data / Trip Planning / Utility / Setup only - Weather
# and Charts need live datasrc.wx cache reads / PDF rendering, out of
# scope for this pass, same "deliberately not ported yet" carve-out as
# Map/WPT catalogue-of-modal-dialogs) - render.py's _draw_aux_navdata /
# _draw_aux_trip / _draw_aux_utility / _draw_aux_setup ------------------
def _aux_navdata_body(c: _Cmds, b_x: float, b_y: float, gns) -> None:
    db = gns.db
    y = b_y
    if db is None:
        c.text("no nav database", b_x, y, color=DIM)
        return
    c.text(f"SOURCE  {db.source or '---'}", b_x, y, color=TEXT); y += 17
    c.text(f"CYCLE   {db.cycle or '---'}", b_x, y, color=TEXT); y += 17
    eff = db.effective.isoformat() if db.effective else "---"
    c.text(f"EFF     {eff}", b_x, y, color=TEXT); y += 17
    expired = False
    if db.expires is not None:
        from datetime import date
        expired = date.today() > db.expires
    exp = db.expires.isoformat() if db.expires else "---"
    c.text(f"EXP     {exp}", b_x, y, color=AMBER if expired else TEXT)
    y += 20
    for label, n in (("APT", len(db.airports)), ("VOR", len(db.vhf)),
                      ("NDB", len(db.ndb)), ("WPT", len(db.waypoints)),
                      ("AWY", len(db.airways))):
        c.text(f"{label}  {n}", b_x, y, color=DIM)
        y += 15


def _aux_trip_body(c: _Cmds, b_x: float, b_y: float, gns, nav, own) -> None:
    from navmath import great_circle_nm

    wps = getattr(gns.fpl, "waypoints", [])
    if len(wps) < 2:
        c.text("no flight plan", b_x, b_y, color=DIM)
        return
    leg_nm = [great_circle_nm(wps[i].pos, wps[i + 1].pos) for i in range(len(wps) - 1)]
    total = sum(leg_nm)
    active = getattr(gns.fpl, "active", 1)
    dtg = getattr(nav, "dtg_nm", None)
    if dtg is not None and getattr(gns.fpl, "has_active_leg", False):
        remaining = dtg + sum(leg_nm[active:])
    else:
        remaining = total
    gs = getattr(own, "gs_kt", 0.0)
    ete = remaining / gs * 60.0 if gs > 20 else None
    y = b_y
    c.text(f"{wps[0].ident} -> {wps[-1].ident}", b_x, y, color=GPS_GREEN)
    y += 18
    c.text(f"TOTAL DIS   {total:6.1f} nm", b_x, y, color=TEXT); y += 17
    c.text(f"DIS REMAIN  {remaining:6.1f} nm", b_x, y, color=TEXT); y += 17
    c.text(f"GS          {gs:6.0f} kt", b_x, y, color=TEXT); y += 17
    ete_txt = f"{int(ete):02d}:{int((ete * 60) % 60):02d}" if ete else "--:--"
    c.text(f"ETE         {ete_txt}", b_x, y, color=TEXT)


def _aux_utility_body(c: _Cmds, b_x: float, b_y: float, own, t: float) -> None:
    hh, rem = divmod(int(t), 3600)
    mm, ss = divmod(rem, 60)
    y = b_y
    c.text("FLIGHT TIMER", b_x, y, color=DIM)
    y += 17
    c.text(f"{hh:02d}:{mm:02d}:{ss:02d}", b_x, y, size=_FONT_LCD, font="seven", color=GPS_GREEN)
    y += 24
    c.text(f"GS   {getattr(own, 'gs_kt', 0.0):5.0f} kt", b_x, y, color=TEXT)
    y += 15
    c.text(f"TAS  {getattr(own, 'tas_kt', 0.0):5.0f} kt", b_x, y, color=TEXT)
    y += 15
    c.text(f"ALT  {getattr(own, 'altitude_ft', 0.0):6.0f} ft", b_x, y, color=TEXT)


def _aux_setup_body(c: _Cmds, b_x: float, b_y: float, gns, baro_inhg: float) -> None:
    variant = getattr(gns, "variant", None)
    on = getattr(gns.cursor, "cursor_on", False)
    y = b_y
    c.text(f"UNIT     {getattr(variant, 'name', '---')}", b_x, y, color=TEXT)
    y += 17
    c.text(f"CDI SRC  {getattr(gns, 'cdi_source', 'GPS')}", b_x, y, color=TEXT)
    y += 17
    c.text(f"BARO     {baro_inhg:.2f} in", b_x, y, color=TEXT)
    y += 20
    alarm = getattr(gns, "cdi_alarm_max_nm", None)
    val = "AUTO" if alarm is None else (f"{alarm:.2f}" if alarm < 1.0 else f"{alarm:.1f}")
    mk = ">" if on else " "
    c.text(f"{mk} CDI/ALARMS  {val}", b_x, y, color=AMBER if on else TEXT)
    y += 20
    c.text("NAV UNITS  nm / kt / ft", b_x, y, color=DIM)


def _dtpp_charts_for(gns, ident: str, charts_root: str | None):
    """Charts for one airport from the cached d-TPP index
    (`androidbridge/charts.py` fetches it; nothing here touches the
    network) - render.py's `Renderer._dtpp_charts_for` memoizes this on
    the (desktop-only, one-per-process) `Renderer` instance; there's no
    render_commands.py equivalent of that object, so this memoizes on
    `gns` instead (already a stateful, one-per-session object every other
    piece of cursor/selection state already lives on)."""
    from pathlib import Path

    from datasrc import dtpp
    from datasrc.airac import current_cycle

    cache = getattr(gns, "_android_dtpp_index", None)
    if cache is None:
        try:
            root = Path(charts_root) if charts_root else dtpp.default_data_root()
            cache = dtpp.load_index(root, current_cycle()) or []
        except Exception:                        # noqa: BLE001 - display is best-effort
            cache = []
        gns._android_dtpp_index = cache
    if not cache:
        return []
    return dtpp.charts_for_airport(cache, ident)


# -- AUX Charts page body - render.py's _draw_aux_charts --------------------
def _aux_charts_body(c: _Cmds, b_x: float, b_y: float, b_w: float, b_h: float,
                       gns, charts_root: str | None) -> None:
    b_right = b_x + b_w
    b_bottom = b_y + b_h
    idents = gns.wx_station_idents()
    on = getattr(gns.cursor, "cursor_on", False)
    y = b_y
    if not idents:
        c.text("CHARTS", b_x, y, color=DIM)
        y += 18
        c.text("no flight-plan airports", b_x, y, color=DIM)
        return

    ai = max(0, min(len(idents) - 1, getattr(gns, "chart_airport_sel", 0)))
    x = b_x
    for i, ident in enumerate(idents):
        picked = on and i == ai
        col = AMBER if picked else (GPS_GREEN if i == ai else DIM)
        label = f">{ident}<" if picked else f" {ident} "
        c.text(label, x, y, color=col)
        x += len(label) * 7 + 2   # approximate monospace width, same caveat as hsi_commands' ident label
    y += 18

    ident = idents[ai]
    charts = _dtpp_charts_for(gns, ident, charts_root)
    if not charts:
        c.text(f"no charts cached for {ident}", b_x, y, color=DIM)
        y += 14
        c.text("fetch the chart index first", b_x, y, color=DIM)
        return

    ci = max(0, min(len(charts) - 1, getattr(gns, "chart_sel", 0)))
    room = max(1, int((b_bottom - y) // 14))
    start = max(0, min(ci - room // 2, max(0, len(charts) - room)))
    for row, chart in enumerate(charts[start:start + room], start=start):
        picked = on and row == ci
        col = AMBER if picked else TEXT
        mk = ">" if picked else " "
        flag = f" [{chart.useraction}]" if chart.useraction and chart.useraction.upper() != "N" else ""
        c.text(f"{mk}{chart.chart_code:<4} {chart.chart_name}{flag}", b_x, y, color=col)
        y += 14
    if on:
        c.text("ENT=open", b_right - 4, b_bottom - 14, color=DIM, align=2)


def _aux_body(c: _Cmds, b_x: float, b_y: float, b_w: float, b_h: float,
               gns, nav, own, t: float, baro_inhg: float, sub: str,
               charts_root: str | None = None) -> None:
    if sub == "Nav Data":
        _aux_navdata_body(c, b_x, b_y, gns)
    elif sub == "Trip Planning":
        _aux_trip_body(c, b_x, b_y, gns, nav, own)
    elif sub == "Utility":
        _aux_utility_body(c, b_x, b_y, own, t)
    elif sub == "Setup":
        _aux_setup_body(c, b_x, b_y, gns, baro_inhg)
    elif sub == "Charts":
        _aux_charts_body(c, b_x, b_y, b_w, b_h, gns, charts_root)
    else:
        c.text(f"{sub} not available on Android yet", b_x, b_y, color=DIM)


# -- modal dialog overlays - render.py's _proc_page / _activate_leg_page /
# _remove_confirm_page / _restart_confirm_page / _dto_menu_page /
# _direct_to_page / _message_page / _fpl_menu_page / _airspace_info_page.
# Each draws OVER whatever page body already rendered, same z-order as
# desktop's `_gns_unit` (page body -> turn advisory -> CDI strip -> bezel
# labels -> at most one dialog, checked in this exact priority order -
# only one of these is ever active at a time). `_dialog_box` is the shared
# boxed-overlay chrome (`pygame.draw.rect` fill + colored 1px border) every
# one of them opens with. -------------------------------------------------
def _dialog_box(c: _Cmds, x: float, y: float, w: float, h: float, *, color: int) -> None:
    c.rect(x, y, w, h, color=0xFF0A0E12, filled=True)   # (10, 14, 18) - render.py's dialog fill
    c.rect(x, y, w, h, color=color, filled=False)


def _activate_leg_dialog(c: _Cmds, scr_x: float, scr_y: float, scr_w: float, scr_h: float, gns) -> None:
    wps = gns.fpl.waypoints
    row = gns._leg_confirm["row"]
    bx, by, bw, bh = scr_x + 8, scr_y + 24, scr_w - 16, min(110.0, scr_h - 34)
    _dialog_box(c, bx, by, bw, bh, color=MAGENTA)
    c.text("ACTIVATE LEG", bx + 8, by + 6, color=MAGENTA)
    if 1 <= row < len(wps):
        c.text(f"{wps[row - 1].ident} -> {wps[row].ident}", bx + 14, by + 30, size=_FONT_MD, color=WHITE)
    c.text("Activate?", bx + bw - 10, by + bh - 34, color=AMBER, align=2)
    c.text("ENT=activate  CLR=cancel", bx + 14, by + bh - 18, color=DIM)


def _remove_confirm_dialog(c: _Cmds, scr_x: float, scr_y: float, scr_w: float, scr_h: float, gns) -> None:
    rc = gns._remove_confirm
    bx, by, bw, bh = scr_x + 8, scr_y + 24, scr_w - 16, min(110.0, scr_h - 34)
    _dialog_box(c, bx, by, bw, bh, color=AMBER)
    wps = gns.fpl.waypoints
    if rc["kind"] == "waypoint":
        row = rc["row"]
        wp = wps[row] if 0 <= row < len(wps) else None
        if wp is not None and wp.proc_kind:
            label = {"approach": "APPROACH", "star": "ARRIVAL", "sid": "DEPARTURE"}.get(
                wp.proc_kind, wp.proc_kind.upper())
            c.text(f"REMOVE {label}", bx + 8, by + 6, color=AMBER)
            c.text(wp.proc_ident, bx + 14, by + 30, size=_FONT_MD, color=WHITE)
        else:
            c.text("REMOVE WAYPOINT", bx + 8, by + 6, color=AMBER)
            if wp is not None:
                c.text(wp.ident, bx + 14, by + 30, size=_FONT_MD, color=WHITE)
    else:
        label = {"approach": "APPROACH", "star": "ARRIVAL", "sid": "DEPARTURE"}.get(
            rc["kind"], rc["kind"].upper())
        ident = next((w.proc_ident for w in wps if w.proc_kind == rc["kind"]), "")
        c.text(f"REMOVE {label}", bx + 8, by + 6, color=AMBER)
        c.text(ident, bx + 14, by + 30, size=_FONT_MD, color=WHITE)
    c.text("Yes?", bx + bw - 10, by + bh - 34, color=AMBER, align=2)
    c.text("ENT=remove  CLR=cancel", bx + 14, by + bh - 18, color=DIM)


def _restart_confirm_dialog(c: _Cmds, scr_x: float, scr_y: float, scr_w: float, scr_h: float, gns) -> None:
    bx, by, bw, bh = scr_x + 8, scr_y + 24, scr_w - 16, min(90.0, scr_h - 34)
    _dialog_box(c, bx, by, bw, bh, color=AMBER)
    ident = next((w.proc_ident for w in gns.fpl.waypoints if w.proc_kind == "approach"), "")
    c.text("RESTART APPROACH", bx + 8, by + 6, color=AMBER)
    c.text(ident, bx + 14, by + 28, size=_FONT_MD, color=WHITE)
    c.text("Yes?", bx + bw - 10, by + bh - 34, color=AMBER, align=2)
    c.text("ENT=restart  CLR=cancel", bx + 14, by + bh - 18, color=DIM)


def _direct_to_dialog(c: _Cmds, scr_x: float, scr_y: float, scr_w: float, scr_h: float, gns, own, magvar: float) -> None:
    from navmath import great_circle_nm, initial_bearing

    dlg = gns._dto_dialog
    bx, by, bw, bh = scr_x + 8, scr_y + 24, scr_w - 16, min(150.0, scr_h - 34)
    _dialog_box(c, bx, by, bw, bh, color=MAGENTA)
    c.text("DIRECT TO  ->", bx + 8, by + 6, color=MAGENTA)
    cw = 16.0
    x0 = bx + 14
    cy = by + 30
    for i, ch in enumerate(dlg.chars):
        cx = x0 + i * cw
        col = DIM if dlg.confirming else WHITE
        c.text(ch if ch.strip() else "_", cx + cw / 2, _centered_y(cy, _FONT_MD),
               size=_FONT_MD, color=col, align=1)
        if i == dlg.cursor and not dlg.confirming:
            c.line(cx + 2, cy + 20, cx + cw - 2, cy + 20, width=2, color=AMBER)
    ent = None
    try:
        ent = gns.lookup(dlg.ident())
    except Exception:                      # noqa: BLE001 - preview only, same as render.py
        ent = None
    if ent is not None:
        kind = type(ent).__name__.replace("Navaid", "").replace("Vhf", "VOR")
        c.text(f"{ent.ident}  {kind}", bx + 14, cy + 34, color=GPS_GREEN)
        brg = (initial_bearing(own.pos, ent.pos) - magvar) % 360.0
        dis = great_circle_nm(own.pos, ent.pos)
        c.text(f"{brg:03.0f}deg  {dis:5.1f}nm", bx + 14, cy + 50, color=TEXT)
    elif dlg.ident():
        c.text("no match", bx + 14, cy + 34, color=DIM)
    if dlg.confirming:
        c.text("Activate?", bx + bw - 10, by + bh - 34, color=AMBER, align=2)
        c.text("ENT=activate  CLR=back", bx + 14, by + bh - 18, color=DIM)
    else:
        c.text("knob=char/cursor  ENT=confirm  CLR=x", bx + 14, by + bh - 18, color=DIM)


def _proc_dialog(c: _Cmds, scr_x: float, scr_y: float, scr_w: float, scr_h: float, gns) -> None:
    dlg = gns._proc_dialog
    bx, by, bw, bh = scr_x + 8, scr_y + 24, scr_w - 16, min(168.0, scr_h - 34)
    _dialog_box(c, bx, by, bw, bh, color=CYAN)
    c.text(dlg.title, bx + 8, by + 6, color=CYAN)
    opts = list(dlg.options)
    if not opts:
        c.text("none available", bx + 12, by + 28, color=DIM)
    rows = max(1, int((bh - 44) // 15))
    top = max(0, min(dlg.sel - rows // 2, max(0, len(opts) - rows)))
    y = by + 26
    for i in range(top, min(len(opts), top + rows)):
        cur = i == dlg.sel
        c.text(("> " if cur else "  ") + opts[i], bx + 10, y, color=WHITE if cur else TEXT)
        y += 15
    c.text("knob=sel  ENT=ok  CLR=back", bx + 10, by + bh - 16, color=DIM)


def _message_dialog(c: _Cmds, scr_x: float, scr_y: float, scr_w: float, scr_h: float, messages: list[str]) -> None:
    bx, by, bw, bh = scr_x + 12, scr_y + 20, scr_w - 24, scr_h - 40
    _dialog_box(c, bx, by, bw, bh, color=AMBER)
    c.text("MESSAGES", bx + 8, by + 6, color=AMBER)
    if not messages:
        c.text("no messages", bx + 10, by + 26, color=DIM)
    y = by + 26
    room = max(1, int((bh - 34) // 16))
    for m in messages[:room]:
        c.text(m, bx + 10, y, color=TEXT)
        y += 16


def _fpl_menu_dialog(c: _Cmds, scr_x: float, scr_y: float, scr_w: float, gns) -> None:
    menu = gns._fpl_menu
    bx, by, bw = scr_x + 24, scr_y + 30, scr_w - 48
    bh = 20 + 16 * len(menu.options)
    _dialog_box(c, bx, by, bw, bh, color=AMBER)
    y = by + 8
    for i, opt in enumerate(menu.options):
        col = AMBER if i == menu.sel else TEXT
        mk = ">" if i == menu.sel else " "
        c.text(f"{mk} {opt}", bx + 8, y, color=col)
        y += 16


def _dto_menu_dialog(c: _Cmds, scr_x: float, scr_y: float, scr_w: float, gns) -> None:
    menu = gns._dto_menu
    bx, by, bw = scr_x + 24, scr_y + 30, scr_w - 48
    bh = 20 + 16 * len(menu.options)
    _dialog_box(c, bx, by, bw, bh, color=AMBER)
    y = by + 8
    for i, opt in enumerate(menu.options):
        col = AMBER if i == menu.sel else TEXT
        mk = ">" if i == menu.sel else " "
        c.text(f"{mk} {opt}", bx + 8, y, color=col)
        y += 16


_AIRSPACE_INFO_STATUS_LABEL = {
    "inside": "Inside of airspace",
    "near_ahead": "Ahead < 2nm",
    "near": "Within 2nm of airspace",
    "ahead": "Ahead",
}


def _airspace_info_dialog(c: _Cmds, scr_x: float, scr_y: float, scr_w: float, scr_h: float, gns, own) -> None:
    info = gns._airspace_info
    aw = info.airspace
    bx, by, bw, bh = scr_x + 8, scr_y + 24, scr_w - 16, scr_h - 34
    _dialog_box(c, bx, by, bw, bh, color=AMBER)
    if info.freqs_open:
        c.text("FREQUENCIES", bx + 8, by + 6, color=AMBER)
        agency = gns.airspace_controlling(aw)
        name, freqs = agency if agency is not None else ("", ())
        c.text(name, bx + 8, by + 24, color=GPS_GREEN)
        y = by + 44
        for i, mhz in enumerate(freqs):
            hot = i == info.freq_sel
            c.text(f"{'>' if hot else ' '} {mhz:7.3f}", bx + 8, y, color=AMBER if hot else TEXT)
            y += 16
        done_on = info.freq_sel == len(freqs)
        c.text("Done?", bx + 8, y, color=AMBER if done_on else TEXT)
        c.text("ENT=standby  CLR=back", bx + bw - 10, by + bh - 14, color=DIM, align=2)
        return
    c.text("AIRSPACE INFORMATION", bx + 8, by + 6, color=AMBER)
    c.text(f"{aw.ident}  CLASS {aw.cls}", bx + 8, by + 26, size=_FONT_MD, color=GPS_GREEN)
    track = getattr(own, "track_deg", 0.0)
    gs = getattr(own, "gs_kt", 0.0) or 0.0
    cat = aw.alert_category(own.pos, track, gs)
    status = _AIRSPACE_INFO_STATUS_LABEL.get(cat) or f"{aw.distance_nm(own.pos):4.1f}nm"
    c.text(status, bx + 8, by + 44, color=TEXT)
    floor = "SFC" if (aw.floor_ft or 0) == 0 else f"{aw.floor_ft}ft"
    ceil = f"{aw.ceiling_ft}ft" if aw.ceiling_ft is not None else "---"
    c.text(f"{floor} - {ceil}", bx + 8, by + 60, color=TEXT)
    y = by + 82
    for i, label in enumerate(("View Frequencies?", "Done?")):
        hot = i == info.sel
        c.text(f"{'>' if hot else ' '} {label}", bx + 8, y, color=AMBER if hot else TEXT)
        y += 16
    c.text("ENT=select  CLR=back", bx + bw - 10, by + bh - 14, color=DIM, align=2)


def _gns_dialog(c: _Cmds, scr_x: float, scr_y: float, scr_w: float, scr_h: float,
                  gns, own, magvar: float, messages: list[str], show_messages: bool) -> None:
    """Dispatches to whichever modal dialog is currently open, in the exact
    priority order render.py's `_gns_unit` checks them in (only one is ever
    active). `messages`/`show_messages` are `World.gns.peek_messages()`/
    `World.show_msg` - the desktop MSG key toggle, already routed correctly
    by `route_event` since it lives on the same `World`."""
    if getattr(gns, "_proc_dialog", None) is not None:
        _proc_dialog(c, scr_x, scr_y, scr_w, scr_h, gns)
    elif getattr(gns, "_leg_confirm", None) is not None:
        _activate_leg_dialog(c, scr_x, scr_y, scr_w, scr_h, gns)
    elif getattr(gns, "_remove_confirm", None) is not None:
        _remove_confirm_dialog(c, scr_x, scr_y, scr_w, scr_h, gns)
    elif getattr(gns, "_restart_confirm", None) is not None:
        _restart_confirm_dialog(c, scr_x, scr_y, scr_w, scr_h, gns)
    elif getattr(gns, "_dto_menu", None) is not None:
        _dto_menu_dialog(c, scr_x, scr_y, scr_w, gns)
    elif getattr(gns, "_dto_dialog", None) is not None:
        _direct_to_dialog(c, scr_x, scr_y, scr_w, scr_h, gns, own, magvar)
    elif show_messages:
        _message_dialog(c, scr_x, scr_y, scr_w, scr_h, messages)
    elif getattr(gns, "_fpl_menu", None) is not None:
        _fpl_menu_dialog(c, scr_x, scr_y, scr_w, gns)
    elif getattr(gns, "_airspace_info", None) is not None:
        _airspace_info_dialog(c, scr_x, scr_y, scr_w, scr_h, gns, own)


# -- the GNS unit screen - render.py's _gns_unit / _turn_advisory /
# _cdi_strip / _bezel_labels ----------
def gns_commands(x: float, y: float, w: float, h: float, gns, nav, own, panel,
                   magvar: float, *, t: float = 0.0, baro_inhg: float = 29.92,
                   messages: list[str] | None = None, show_messages: bool = False,
                   charts_root: str | None = None) -> str:
    """`gns` is `World.gns` (a `Gns530`/`Gns430` Variant); `nav`/`own`/
    `panel` are exactly `World.tick()`'s returned `Frame.nav`/`.own`/
    `.panel` - no new data plumbing needed, same objects render.py's
    `_gns_unit` already consumes on desktop. `t`/`baro_inhg` are
    `World.t`/`World.baro_inhg` - only the AUX Utility/Setup pages need
    them. `messages`/`show_messages` are `World.gns.peek_messages()`/
    `World.show_msg` - only the Message dialog needs them (the MSG key
    toggle is desktop-identical: `route_event` already flips `show_msg` on
    the same `World` this session wraps). `charts_root` is the same root
    `androidbridge.charts.fetch_chart_path` was given (Android's
    `BrainBridge.chartsRoot`) - only the AUX Charts page needs it, to read
    the same on-disk chart index/cache that fetch wrote; `None` falls back
    to `datasrc.dtpp.default_data_root()`, matching desktop's own
    behavior.

    **Ported pages**: default NAV, Flight Plan, VNAV, NAV/COM, Flight Plan
    Catalog, the WPT search pages (Airport/Airport Runway/Airport Freq/
    Intersection/NDB/VOR), every NRST page (APT/INT/NDB/VOR/User/ARTCC/
    FSS/Airspace), AUX's Nav Data/Trip Planning/Utility/Setup/Charts tabs,
    and every modal dialog (PROC, Activate Leg?, Remove/Restart confirm,
    DTO menu, Direct-To, Message page, FPL menu, Airspace info).
    **Not ported**: Map (a moving-map canvas, not a text page - its own,
    later slice) and AUX Weather (needs a live `datasrc.wx` cache read -
    out of scope, same carve-out as the six-pack decision) - see
    docs/ANDROID_PORT_PLAN.md §3.6 / §7. `route_event` already dispatches
    real FMS bezel-key input into `GpsNav.handle_event` correctly (proven
    by the Phase 1 core-loop milestone), so turning the FMS knob does move
    `gns.cursor.page_name`/`group_name` server-side - a page without a
    body here just falls back to the default NAV page's content rather
    than showing nothing.
    """
    key_area = 78.0   # reserved below the screen box for the two bezel key rows + hint text
    screen_h = h - key_area

    c = _Cmds()
    _panel_box(c, x, y, w, screen_h, "")

    cursor = gns.cursor
    group = getattr(cursor, "group_name", "NAV")
    page = getattr(cursor, "page_name", "")
    c.text(f"{group}  {page}", x + 8, y + 6, color=CYAN)
    if getattr(cursor, "cursor_on", False):
        c.text("CRSR", x + w - 8, y + 6, color=AMBER, align=2)

    cdi_h = 40.0
    b_x, b_y = x + 8, y + 28
    b_w, b_h = w - 16, screen_h - 28 - cdi_h - 8

    if page == "Flight Plan":
        _fpl_body(c, b_x, b_y, b_w, b_h, gns, own, magvar)
    elif page == "VNAV":
        _vnav_body(c, b_x, b_y, b_w, b_h, gns, own)
    elif page == "NAV/COM":
        _navcom_body(c, b_x, b_y, b_w, b_h, gns)
    elif page == "Flight Plan Catalog":
        _fpl_catalog_body(c, b_x, b_y, b_w, b_h, gns)
    elif group == "WPT":
        _wpt_body(c, b_x, b_y, b_w, b_h, gns, own, magvar, page)
    elif group == "NRST":
        _nrst_body(c, b_x, b_y, b_w, b_h, gns, own, magvar, page)
    elif group == "AUX":
        _aux_body(c, b_x, b_y, b_w, b_h, gns, nav, own, t, baro_inhg, page, charts_root)
    else:
        _nav_default_body(c, b_x, b_y, b_w, b_h, gns, nav, own, magvar)

    # -- _turn_advisory -------------------------------------------------
    nxt = nav.next_dtk
    if nxt is not None and (nav.wpt_alert or nav.turn_now):
        mag = (nxt - magvar) % 360.0
        turning = nav.turn_now
        text = f"{'TURN TO' if turning else 'NEXT DTK'} {mag:03.0f}"
        c.text(text, x + w - 8, y + screen_h - cdi_h - 58, color=AMBER if turning else CYAN, align=2)

    # -- _cdi_strip -------------------------------------------------------
    cdi_y = y + screen_h - cdi_h
    cdi = panel.cdi
    cx, cy = x + w / 2, cdi_y + cdi_h / 2
    c.line(x + 30, cy, x + w - 30, cy, color=EDGE)
    for k in (-2, -1, 1, 2):
        dxk = k * (w / 2 - 34) / 2
        c.circle(cx + dxk, cy, 2, color=DIM, filled=True)
    src = cdi.source
    c.text(src, x + 2, cy - 14, color=GPS_GREEN if src == "GPS" else CYAN)
    svc = cdi.service
    if src == "GPS" and svc:
        c.text(svc, x + 2 + len(src) * 7 + 8, cy - 14, color=GPS_GREEN)
    fs = cdi.full_scale_nm
    if src == "GPS" and fs:
        lbl = f"{fs:.2f}" if fs < 1.0 else f"{fs:.1f}"
        c.text(lbl, x + 26, y + screen_h - 20, color=DIM)
        c.text(lbl, x + w - 26, y + screen_h - 20, color=DIM, align=2)
    if cdi.valid:
        dfl = _clamp(cdi.deflection, -1, 1)
        nx = cx + dfl * (w / 2 - 34)
        col = GPS_GREEN if src == "GPS" else CYAN
        c.line(nx, cdi_y + 6, nx, cdi_y + cdi_h - 6, width=3, color=col)
        tf = cdi.to_from
        if tf in ("TO", "FROM"):
            pts = ([(cx, cy - 9), (cx - 7, cy + 4), (cx + 7, cy + 4)] if tf == "TO"
                   else [(cx, cy + 9), (cx - 7, cy - 4), (cx + 7, cy - 4)])
            c.polygon(pts, color=col, filled=True)
            c.text("TO" if tf == "TO" else "FR", x + w - 2, cy - 14, color=col, align=2)
    else:
        c.text("--FLAG--", cx, _centered_y(cy), color=RED, align=1)

    # -- _bezel_labels (flat/no-bezel style key rows) - the real GNS 530's
    # own two button groups (Pilot's Guide keypad diagram): a 6-key softkey
    # row (CDI/OBS/MSG/FPL/VNAV/PROC) and a 5-key group (RNG/D>/MENU/CLR/
    # ENT) that sits in a side column next to the real bezel's screen
    # (`_bezel_key_labels`'s real-hardware-SVG version measures both groups
    # off the actual faceplate art). The flat/no-bezel style has no side
    # margin to put a real column in, so this stacks them as two full-width
    # rows instead - same real key set/names/order, not a shorthand
    # invented for this style (a prior version of this row mixed both
    # groups into one 8-key row including a "CRSR" label that doesn't
    # correspond to any real button - CRSR is the right (inner) knob's push,
    # not a labeled key - a real bug found once §3.2 touch controls needed
    # to dispatch the *actual* button each drawn key represents). RNG isn't
    # a `route_event`-routed button at all (`main.py`'s `ui["map_range"]`
    # is desktop-UI-loop-only state) - Android's touch layer calls
    # `TrainerSession.adjust_map_range` for it instead of dispatching a
    # button press, but it's still drawn here since it's a real physical
    # key on the unit.
    row1_y = y + screen_h + 4
    row1 = ["CDI", "OBS", "MSG", "FPL", "VNAV", "PROC"]
    kw1 = w / len(row1)
    for i, k in enumerate(row1):
        kx = x + i * kw1
        c.rect(kx + 4, row1_y, kw1 - 8, 22, color=AP_KEY_BG, filled=True)
        c.text(k, kx + kw1 / 2, _centered_y(row1_y + 11), color=DIM, align=1)
    row2_y = row1_y + 26
    row2 = ["RNG", "D>", "MENU", "CLR", "ENT"]
    kw2 = w / len(row2)
    for i, k in enumerate(row2):
        kx = x + i * kw2
        if k == "RNG":
            # a real rocker (IN/OUT), not a single push key - drawn as two
            # half-width "-"/"+" boxes so the touch overlay's own even
            # split (android/.../input/TouchControls.kt's GnsBezelOverlay)
            # has something to visually line up with (a real bug found on
            # real-device feedback, 2026-09-25: a single RNG key with
            # tap=zoom-out/long-press=zoom-in wasn't discoverable or
            # reliable as a touch gesture).
            half = (kw2 - 8) / 2
            c.rect(kx + 4, row2_y, half - 2, 22, color=AP_KEY_BG, filled=True)
            c.text("-", kx + 4 + half / 2, _centered_y(row2_y + 11), color=DIM, align=1)
            c.rect(kx + 4 + half + 2, row2_y, half - 2, 22, color=AP_KEY_BG, filled=True)
            c.text("+", kx + 4 + half + 2 + half / 2, _centered_y(row2_y + 11), color=DIM, align=1)
            continue
        c.rect(kx + 4, row2_y, kw2 - 8, 22, color=AP_KEY_BG, filled=True)
        c.text(k, kx + kw2 / 2, _centered_y(row2_y + 11), color=DIM, align=1)
    hint_y = row2_y + 26
    c.text("right knob: turn = page/field  press = CRSR", x + 6, hint_y, color=DIM)
    if getattr(gns, "obs_active", False):
        # obs_course is TRUE; shown magnetic like the screen's own OBS readout
        obs_txt = f"OBS {(getattr(gns, 'obs_course', 0.0) - magvar) % 360.0:03.0f}"
        c.text(obs_txt, x + w - 6, hint_y, color=AMBER, align=2)

    # -- modal dialog overlay, if one is open - drawn last, same z-order as
    # render.py's `_gns_unit` (over the page body/turn-advisory/CDI/bezel) --
    _gns_dialog(c, x, y, w, screen_h, gns, own, magvar, messages or [], show_messages)
    return encode(c)


# -- the moving map - render.py's _map / _ownship_symbol / _hold_track_points
# / _pt_symbol_points / _draw_vor_symbol / _draw_ndb_symbol /
# _draw_airport_symbol, plus main.py's `_nearby` helper (folded in here
# since it's the map's own data-prep step, not shared with anything else
# desktop's loop does). Track-up, own-ship-centered (offset toward the
# bottom third, same as desktop), range rings, flight-plan legs +
# waypoint symbols, the DTO course line, nearby airport/VOR/NDB symbols,
# and the ownship triangle. **Not ported**: Class B/C/D airspace polygon
# overlays (`_map`'s own airspace block) and label-overlap declutter
# (`_map`'s `place()` - needs real font-metrics text-width measurement
# this module doesn't have without pygame) - every label is drawn
# unconditionally instead, so a busy screen may show overlapping text
# rather than the desktop version's decluttered subset. Both are
# deliberately deferred, same "later pass" framing as every other
# §3.6 carve-out. ---------------------------------------------------------
def _hold_track_points_pt(fix, inbound_true: float, turn: str, leg_nm: float, arc_steps: int = 8) -> list:
    from navmath import destination

    outbound = (inbound_true + 180.0) % 360.0
    side = 90.0 if turn == "R" else -90.0
    across = (inbound_true + side) % 360.0
    sign = -1.0 if turn == "R" else 1.0
    r = 1.0   # _HOLD_TURN_RADIUS_NM - render.py's stylized (not true-scale) hold radius

    def off(along_nm: float, across_nm: float):
        p = destination(fix, outbound, along_nm) if along_nm else fix
        return destination(p, across, across_nm) if across_nm else p

    far = off(leg_nm, 0.0)
    far_off = off(leg_nm, 2.0 * r)
    near_off = off(0.0, 2.0 * r)
    center_far = off(leg_nm, r)
    center_near = off(0.0, r)

    def arc(center, start_bearing: float) -> list:
        return [destination(center, (start_bearing + sign * 180.0 * i / arc_steps) % 360.0, r)
                for i in range(1, arc_steps)]

    pts = [fix, far]
    pts += arc(center_far, (across + 180.0) % 360.0)
    pts.append(far_off)
    pts.append(near_off)
    pts += arc(center_near, across)
    pts.append(fix)
    return pts


def _pt_symbol_points_pt(tip, inbound_true: float, half_nm: float = 0.35) -> list:
    from navmath import destination

    back = (inbound_true + 180.0) % 360.0
    left = destination(tip, (back + 35.0) % 360.0, half_nm)
    right = destination(tip, (back - 35.0) % 360.0, half_nm)
    return [left, tip, right]


def _vor_symbol(c: _Cmds, x: float, y: float, color: int, *, dme: bool = False, r: float = 5.0) -> None:
    pts = [(x + r * math.cos(math.radians(60 * i - 90)), y + r * math.sin(math.radians(60 * i - 90)))
           for i in range(6)]
    c.polygon(pts, color=color, filled=False)
    if dme:
        s = max(2.0, round(r * 0.5))
        c.rect(x - s, y - s, s * 2, s * 2, color=color, filled=False)


def _ndb_symbol(c: _Cmds, x: float, y: float, color: int, *, r: float = 4.0) -> None:
    c.circle(x, y, r, color=color, filled=False)
    c.circle(x, y, 1, color=color, filled=True)


def _airport_symbol(c: _Cmds, x: float, y: float, color: int, size_class: str) -> None:
    r = {"large": 6.0, "medium": 4.0}.get(size_class, 2.0)
    c.circle(x, y, r, color=color, filled=False)
    if size_class in ("large", "medium"):
        c.circle(x, y, 1, color=color, filled=True)


# main.py's `_MAP_APT_RANGE_NM` / `_nearby` - enroute declutter for the map's
# nearby-fixes layer (Large airports always shown, Medium/Small capped to
# their own range so a route between two majors doesn't fill with dinky
# private strips at any reasonable map scale).
_MAP_APT_RANGE_NM = {"Large": None, "Medium": 60.0, "Small": 15.0}


def _map_nearby(db, pos, rng: float) -> list:
    from navmath import great_circle_nm

    out = []
    if db is None:
        return out
    for a in db.nearest_airports(pos, 20, max_nm=rng * 1.4):
        cap = _MAP_APT_RANGE_NM[a.size_class]
        if cap is not None and great_circle_nm(a.pos, pos) > cap:
            continue
        out.append((a.ident, a.pos, f"apt_{a.size_class.lower()}"))
        if len(out) >= 6:
            break
    for n in db.nearest_navaids(pos, 8, max_nm=rng * 1.4, ndb=True):
        kind = "ndb" if hasattr(n, "freq_khz") else ("vordme" if getattr(n, "has_dme", False) else "vor")
        out.append((n.ident, n.pos, kind))
    return out


def map_commands(x: float, y: float, w: float, h: float, gns, own, db,
                   *, map_range_nm: float = 10.0, t: float = 0.0) -> str:
    """Draw-command-list string for the track-up moving map. `gns` is
    `World.gns`, `own` is `Frame.own` (same objects `render_hsi`/
    `render_gns` already consume), `db` is `World.gns.db` (or pass `None`
    for no nearby-fixes layer - matches desktop's own `sc.db is None`
    guard). `map_range_nm` is the pilot-set map range (desktop's
    `Scene.map_range_nm`, a UI setting `main.py` owns - not yet exposed on
    Android, so callers pass a fixed default until §3.2 touch controls add
    a range control)."""
    from navmath import arc_points, great_circle_nm, initial_bearing

    c = _Cmds()
    c.rect(x, y, w, h, color=0xFF04060A, filled=True)   # (4, 6, 8) - render.py's map background
    c.rect(x, y, w, h, color=EDGE, filled=False)

    cx, cy = x + w / 2, y + h - h * 0.32
    rng = max(2.0, map_range_nm)
    px_per_nm = (h * 0.62) / rng
    track_up = getattr(own, "track_deg", 0.0)

    for frac in (0.5, 1.0):
        c.circle(cx, cy, rng * frac * px_per_nm, color=0xFF1A2026, filled=False)   # (26, 32, 38)
    c.text(f"{rng:.0f}nm", x + w - 6, y + 4, color=DIM, align=2)
    c.text("TRK UP", x + 6, y + 4, color=DIM)

    def project(p):
        d = great_circle_nm(own.pos, p)
        rel = math.radians((initial_bearing(own.pos, p) - track_up) % 360.0)
        return (cx + d * px_per_nm * math.sin(rel), cy - d * px_per_nm * math.cos(rel))

    def on_screen(sx: float, sy: float) -> bool:
        return x <= sx <= x + w and y <= sy <= y + h

    # -- flight-plan legs + waypoint symbols -----------------------------
    wps = getattr(gns.fpl, "waypoints", [])
    active = getattr(gns.fpl, "active", 1)
    dto_on = getattr(gns, "dto", None) is not None
    pts = [project(w.pos) for w in wps]
    for i in range(1, len(pts)):
        is_active = i == active and not dto_on
        col = MAGENTA if is_active else 0xFF96989C   # (150, 155, 160)
        wpi = wps[i]
        if getattr(wpi, "arc_centre", None) is not None:
            curve = [project(p) for p in arc_points(wpi.arc_centre, wps[i - 1].pos, wpi.pos, wpi.arc_turn)]
            for j in range(len(curve) - 1):
                c.line(curve[j][0], curve[j][1], curve[j + 1][0], curve[j + 1][1],
                       width=2.0 if is_active else 1.0, color=col)
        else:
            c.line(pts[i - 1][0], pts[i - 1][1], pts[i][0], pts[i][1],
                   width=2.0 if is_active else 1.0, color=col)

    gs_kt = getattr(own, "gs_kt", 0.0) or 0.0
    for wp, sp in zip(wps, pts):
        sx, sy = sp
        if getattr(wp, "is_map", False):
            c.line(sx - 4, sy - 4, sx + 4, sy + 4, width=2.0, color=AMBER)
            c.line(sx - 4, sy + 4, sx + 4, sy - 4, width=2.0, color=AMBER)
        elif getattr(wp, "hold", False):
            inbound = wp.hold_inbound_true if wp.hold_inbound_true is not None else 0.0
            leg_nm = wp.hold_leg_nm or max(
                0.5, (gs_kt if gs_kt > 20.0 else 90.0) / 60.0 * (wp.hold_leg_min if wp.hold_leg_min is not None else 1.0))
            track = [project(p) for p in _hold_track_points_pt(wp.pos, inbound, wp.hold_turn or "R", leg_nm)]
            for j in range(len(track) - 1):
                c.line(track[j][0], track[j][1], track[j + 1][0], track[j + 1][1], width=1.0, color=AMBER)
            c.circle(sx, sy, 2, color=AMBER, filled=True)
        elif wp.ident == "PT" and getattr(wp, "synthetic", False) and wp.hold_inbound_true is not None:
            chevron = [project(p) for p in _pt_symbol_points_pt(wp.pos, wp.hold_inbound_true)]
            for j in range(len(chevron) - 1):
                c.line(chevron[j][0], chevron[j][1], chevron[j + 1][0], chevron[j + 1][1], width=2.0, color=AMBER)
        elif getattr(wp, "is_faf", False):
            c.circle(sx, sy, 3, color=WHITE, filled=True)
        else:
            c.circle(sx, sy, 3, color=WHITE, filled=False)
        if on_screen(sx, sy):
            c.text(wp.ident, sx + 5, sy - 10, color=DIM)

    # -- DTO course -------------------------------------------------------
    dto = getattr(gns, "dto", None)
    if dto is not None:
        dsx, dsy = project(dto.target.pos)
        c.line(cx, cy, dsx, dsy, width=2.0, color=MAGENTA)

    # -- nearby fixes (airports/VOR/NDB) ----------------------------------
    for ident, p, kind in _map_nearby(db, own.pos, rng):
        sx, sy = project(p)
        if not on_screen(sx, sy):
            continue
        if kind.startswith("apt_"):
            col = GPS_GREEN
            _airport_symbol(c, sx, sy, col, kind[4:])
        elif kind in ("vor", "vordme"):
            col = CYAN
            _vor_symbol(c, sx, sy, col, dme=kind == "vordme")
        elif kind == "ndb":
            col = CYAN
            _ndb_symbol(c, sx, sy, col)
        else:
            col = DIM
            c.circle(sx, sy, 2, color=col, filled=True)
        c.text(ident, sx + 4, sy - 10, color=col)

    # -- ownship ------------------------------------------------------------
    c.polygon([(cx, cy - 9), (cx - 7, cy + 7), (cx, cy + 3), (cx + 7, cy + 7)], color=WHITE, filled=True)
    return encode(c)
