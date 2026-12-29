"""ForeFlight plan -> planner form, plus the small Wi-Fi receiver the iPad sends to.

Takes what ForeFlight can hand over: its shared ``.fpl`` file (Garmin's
FlightPlan v1 XML) or the route text copied from it. The file lists plain fixes,
so a SID, STAR or airway is recognised again by matching those fixes against the
nav data. ``notes`` says what was recognised or left out.
"""

from __future__ import annotations

import datetime as dt
import ipaddress
import re
import socket
import threading
import xml.etree.ElementTree as ET
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from navmath import Point, great_circle_nm

from . import route
from .route import PlanError

MAX_BYTES = 1_000_000
SAME_PLACE_NM = 3.0
_ANY_AIRCRAFT = {"tas": 120, "burn": 1, "climb": 500, "descent": 500}


class _Calm:
    @staticmethod
    def at(pos, alt_ft):
        return 0.0, 0.0, None


def decode(raw: bytes) -> str:
    """ForeFlight files turn up as UTF-8 or UTF-16, whatever their XML header claims."""
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        enc = "utf-16"
    elif raw[:2] == b"<\0":
        enc = "utf-16-le"
    else:
        enc = "utf-8-sig"
    return raw.decode(enc, errors="replace")


def import_plan(db, raw: bytes, now: dt.datetime | None = None) -> dict:
    """``{"form": fields to fill in, "notes": [...], "label": "KFDK to KLNS"}``. Raises :class:`PlanError`."""
    text = decode(raw).strip()
    if not text:
        raise PlanError("There is no flight plan in that.")
    out = _from_file(db, text, now) if text.startswith("<") else _from_text(db, text)
    out["label"] = f"{out['form']['orig']} to {out['form']['dest']}"
    return out


def _form(dep, arr, **kw) -> dict:
    blank = dict.fromkeys(("altn", "orig_rwy", "dest_rwy", "sid", "sid_trans", "star", "star_trans", "route"), "")
    return blank | {"orig": dep.ident, "dest": arr.ident} | kw


def _from_text(db, text: str) -> dict:
    toks = text.upper().split()
    dep, arr = (route.find_airport(db, t.split("/")[0]) for t in (toks[0], toks[-1]))
    if len(toks) < 2 or dep is None or arr is None:
        raise PlanError("Route text must start and end with a US airport, e.g. KFDK EMI V457 LRP KLNS.")
    return {"form": _form(dep, arr, route=" ".join(toks[1:-1])), "notes": []}


# -- .fpl file ---------------------------------------------------------------
def _number(text: str) -> float | None:
    try:
        return float(text)
    except ValueError:
        return None


def _from_file(db, text: str, now: dt.datetime | None) -> dict:
    if "<!DOCTYPE" in text or "<!ENTITY" in text:
        raise PlanError("That is not a ForeFlight .fpl file.")
    try:
        root = ET.fromstring(re.sub(r"^<\?xml.*?\?>", "", text, flags=re.S))
    except ET.ParseError:
        raise PlanError("That .fpl file is damaged and could not be read.") from None
    for e in root.iter():
        e.tag = e.tag.rsplit("}", 1)[-1]
    if root.tag != "flight-plan":
        raise PlanError("That is not a ForeFlight .fpl file.")

    def get(node, tag: str) -> str:
        return (node.findtext(tag) or "").strip()

    table = {}
    for w in root.iterfind("waypoint-table/waypoint"):
        ident = get(w, "identifier").upper()
        table[ident, get(w, "type")] = w
        table.setdefault(ident, w)
    found = []                                       # (ident, position or None, altitude)
    for rp in root.iterfind("route/route-point"):
        ident = get(rp, "waypoint-identifier").upper()
        w = table.get((ident, get(rp, "waypoint-type")), table.get(ident))
        lat, lon = (None, None) if w is None else (_number(get(w, "lat")), _number(get(w, "lon")))
        found.append((ident, None if lat is None or lon is None else Point(lat, lon),
                      None if w is None else _number(get(w, "altitude-ft"))))
    if len(found) < 2:
        raise PlanError("That .fpl file has no route in it.")
    dep, arr = route.find_airport(db, found[0][0]), route.find_airport(db, found[-1][0])
    for apt, (ident, _, _) in ((dep, found[0]), (arr, found[-1])):
        if apt is None:
            raise PlanError(f"The plan must start and end at a US airport; {ident or 'a point'} is not one in the FAA data.")

    notes, fixes, prev = [], [], dep.pos
    for ident, pos, _ in found[1:-1]:
        entry = route.resolve(db, ident, prev) or db.airport(ident)
        if entry is None or (pos and great_circle_nm(entry.pos, pos) > SAME_PLACE_NM):
            notes.append(f"{ident or 'An unnamed point'} was left out: it is a user waypoint or not in cycle {db.cycle}.")
            continue
        if not fixes or fixes[-1] != entry.ident:
            fixes.append(entry.ident)
        prev = entry.pos

    form = _form(dep, arr, route=" ".join(fixes))
    form = _recognise(db, dep, arr, fixes, form, notes)
    alt = _number(get(root, "flight-data/altitude-ft")) or max((a for _, _, a in found[1:-1] if a), default=0)
    if alt:
        form["altitude"] = str(int(alt))
    else:
        notes.append("The file has no cruise altitude. Check the one in the form.")
    form["dep_time"] = _departure(get(root, "flight-data/etd-zulu"), now)
    tail = get(root, "aircraft/aircraft-tailnumber").replace("-", "").upper()
    return {"form": form, "notes": notes, "tail": tail}


def _departure(etd: str, now: dt.datetime | None) -> str:
    """HH:MM, or blank when the planner's next-24-hours clock cannot mean that time."""
    now = now or dt.datetime.now(dt.timezone.utc)
    try:
        t = dt.datetime.strptime(re.sub(r"\D", "", etd)[:12], "%Y%m%d%H%M").replace(tzinfo=dt.timezone.utc)
    except ValueError:
        return ""
    return f"{t:%H:%M}" if dt.timedelta(0) <= t - now < dt.timedelta(hours=23) else ""


def _match_procedure(db, apt, kind: str, fixes: list[str]):
    """The one SID / STAR whose fixes begin / end the list: (ident, transition, runway, fix count)."""
    best: dict[str, tuple] = {}
    rwys = sorted(apt.runways.values(), key=lambda r: -(r.length_ft or 0))
    for proc in db.procs(apt.ident, kind):
        by_rwy, by_enr, _ = route.split_transitions(proc)
        for trans in ("", *sorted(by_enr)):
            hits = {}
            for rwy in ("", *(r.number for r in rwys)):
                ids = [p.ident for p in route._procedure(db, apt, kind, proc.ident, trans, rwy, [])]
                if len(ids) >= 2 and ids == (fixes[:len(ids)] if kind == "sid" else fixes[-len(ids):]):
                    hits[rwy] = len(ids)
            if not hits:
                continue
            n = max(hits.values())
            fit = [r for r in hits if r and hits[r] == n]
            # Name a runway only when the fixes point to some runways and not others.
            rwy = fit[0] if by_rwy and fit and len(fit) < len(rwys) else ""
            if n > best.get(proc.ident, (0, 0, 0, 0))[3]:
                best[proc.ident] = (proc.ident, trans, rwy, n)
    top = max((b[3] for b in best.values()), default=0)
    winners = [b for b in best.values() if b[3] == top]
    return winners[0] if len(winners) == 1 else None


def _airways(db, fixes: list[str], first: bool) -> list[str]:
    """Fixes -> route text, with airways where at least three fixes in a row follow one."""
    out, i = fixes[:1] if first else [], 0
    names = {}
    for name, awy in db.airways.items():
        ids = awy.fix_idents()
        for pair in zip(ids, ids[1:]):
            names.setdefault(frozenset(pair), []).append(name)
    while i < len(fixes) - 1:
        end, via = i + 1, ""
        for name in names.get(frozenset(fixes[i:i + 2]), ()):
            j = i + 1
            while j + 1 < len(fixes) and name in names.get(frozenset(fixes[j:j + 2]), ()):
                j += 1
            start = route.PlanPoint(fixes[i], "wpt", Point(0, 0))
            while j > max(end, i + 1):
                try:
                    pts, _ = route._airway(db, name, start, fixes[j])
                except PlanError:
                    pts = []
                if [p.fix_ident for p in pts] == fixes[i + 1:j + 1]:
                    end, via = j, name
                j -= 1
        out += [via, fixes[end]] if via else [fixes[end]]
        i = end
    return out


def _recognise(db, dep, arr, fixes: list[str], plain: dict, notes: list[str]) -> dict:
    sid = _match_procedure(db, dep, "sid", fixes)
    star = _match_procedure(db, arr, "star", fixes[sid[3]:] if sid else fixes)
    form, middle = dict(plain), fixes
    if star:
        form.update(star=star[0], star_trans=star[1], dest_rwy=star[2])
        middle = middle[:len(fixes) - star[3] + 1]
    if sid:
        form.update(sid=sid[0], sid_trans=sid[1], orig_rwy=sid[2])
        middle = middle[sid[3] - 1:]
    form["route"] = " ".join(_airways(db, middle, first=not sid))
    if form == plain:
        return plain
    # Never let a guess change the path: every fix in the file must still be flown, in order.
    try:
        built = iter([p.ident for p in route.build(db, form | {"altitude": 45000, "aircraft": _ANY_AIRCRAFT}, _Calm).points])
    except PlanError:
        return plain
    if not all(f in built for f in fixes):
        return plain
    for kind, hit in (("SID", sid), ("STAR", star)):
        if hit:
            notes.append(f"The fixes match {kind} {hit[0]}, so it was filled in. Set it to None if you did not plan it.")
    return form


# -- Wi-Fi receiver ------------------------------------------------------------
def lan_address() -> str:
    """This PC's address on the local network. Connecting a UDP socket sends nothing."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        try:
            s.connect(("192.0.2.1", 9))
            return s.getsockname()[0]
        except OSError:
            return "127.0.0.1"


class Receiver:
    """Accepts a plan POSTed from the local network and does nothing else.

    ``take(raw)`` returns the line shown on the iPad. A plan received here only waits
    in the planner: it changes nothing until the pilot loads it and presses Send.
    """

    def __init__(self, port: int, take):
        class Handler(BaseHTTPRequestHandler):
            timeout = 10

            def log_message(self, *a):
                pass

            def _reply(self, code: int, text: str) -> None:
                body = text.encode()
                self.send_response(code)
                self.send_header("Content-Type", "text/plain; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Connection", "close")
                self.end_headers()
                self.wfile.write(body)

            def _allowed(self) -> bool:
                # Local network only, and never from a web page (browsers send Origin on a POST).
                return ipaddress.ip_address(self.client_address[0]).is_private and not self.headers.get("Origin")

            def do_GET(self):
                if not self._allowed():
                    return self._reply(403, "Not allowed.")
                self._reply(200, "The flight planner is ready to receive a ForeFlight plan.")

            def do_POST(self):
                if not self._allowed():
                    return self._reply(403, "Not allowed.")
                try:
                    n = int(self.headers.get("Content-Length") or 0)
                except ValueError:
                    n = 0
                if not 0 < n <= MAX_BYTES:
                    return self._reply(400, "Send the .fpl file as the request body.")
                try:
                    self._reply(200, take(self.rfile.read(n)))
                except PlanError as exc:
                    self._reply(400, str(exc))

        self.srv = ThreadingHTTPServer(("0.0.0.0", port), Handler)
        self.srv.daemon_threads = True
        self.url = f"http://{lan_address()}:{self.srv.server_address[1]}/"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def close(self) -> None:
        self.srv.shutdown()
        self.srv.server_close()
