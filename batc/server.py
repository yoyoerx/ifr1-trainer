"""The planner's local web server: ``python -m batc``.

Serves ``index.html`` and a small JSON API on 127.0.0.1 only. "Send" writes
``data/batc/active-plan.json``, which ``link.ps1`` hands to BeyondATC. Saved
flights, aircraft and settings live in the same (gitignored) folder.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import subprocess
import sys
import threading
import time
import traceback
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit

import navdata
import xplane_feed
from datasrc.airac import cycle_from_ident
from fuel import LB_PER_GAL
from gpsnav import CATALOG_SIZE, VARIANT_430
from planner_plans import FILE_NAME as TRAINER_PLANS

from . import launch, mora, ofp, route
from .launch import PANELS
from .route import PlanError
from .weather import ManualWinds, Weather, to_cli, wind_points

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
DEFAULT_CONFIG = {"xplane": "E:/SteamLibrary/steamapps/common/X-Plane 12", "port": 8765}
_FIELDS = ("id", "type", "name", "reg", "tas", "burn", "climb", "descent", "equip", "wake", "oew", "mtow", "tanks", "seats", "vy", "vref")
# Vy and Vref, kt: PA28, C172 and SR22 at maximum weight from their handbooks, A333 from SKYbrary; BE58 and B738 are typical values.
AIRCRAFT = [dict(zip(_FIELDS, row)) for row in (
    ("PA28", "PA28", "Piper Cherokee 180", "N180PA", 119, 69, 600, 500, "SFG/C", "L", 1301, 2400, 300, 4, 74, 66),
    ("C172", "C172", "Cessna 172", "N172SP", 120, 55, 600, 500, "SG/C", "L", 1680, 2550, 318, 4, 74, 65),
    ("SR22", "SR22", "Cirrus SR22", "N822SR", 170, 100, 1000, 700, "SBG/C", "L", 2250, 3600, 552, 4, 108, 80),
    ("BE58", "BE58", "Beechcraft Baron 58", "N58BE", 190, 180, 1200, 800, "SG/C", "L", 3900, 5500, 996, 6, 105, 95),
    ("B738", "B738", "Boeing 737-800", "N738XP", 450, 5300, 2000, 1800, "SDE2E3FGHIRWXY/LB1", "M", 91300, 174200, 46000, 189, 165, 140),
    ("A333", "A333", "Airbus A330-300", "N330XP", 470, 12500, 1700, 1800, "SDE2E3FGHIJ1RWXY/LB1D1", "H", 274000, 513600, 171000, 300, 175, 130),
)]


def with_speeds(rows: list[dict]) -> list[dict]:
    """Aircraft saved before the planner had Vy, Vref and a dashboard get starting values."""
    typical = {a["type"]: {k: a[k] for k in ("vy", "vref")} for a in AIRCRAFT}
    return [typical.get(r.get("type"), {}) | {"panel": default_panel(r.get("reg"))} | r for r in rows]


def panel_for(aircraft: dict) -> str:
    """The dashboard this aircraft opens in; "" for the standard one."""
    panel = aircraft.get("panel", default_panel(aircraft.get("reg")))
    return panel if panel in PANELS else ""


def approaches(db, airport: str) -> list[dict]:
    """The approaches to offer, named as the GPS names them."""
    from gns430_screen import approach_name       # only here: it loads pygame
    return [{"ident": p.ident, "name": approach_name(p.ident)[0], "trans": list(p.transition_names())}
            for p in sorted(db.approaches(airport), key=lambda p: p.ident)]


def default_panel(reg) -> str:
    """The dashboard made for this tail number, if there is one."""
    tail = str(reg or "").strip().lower()
    return tail if tail in PANELS else ""


class Store:
    """JSON files under ``data/batc``; writes are atomic because the link reads them live."""

    def __init__(self, root: Path):
        self.root = root
        root.mkdir(parents=True, exist_ok=True)

    def load(self, name: str, default):
        try:
            return json.loads((self.root / name).read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            return default

    def save(self, name: str, obj, *, indent: int | None = 1) -> None:
        tmp = self.root / (name + ".tmp")
        tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=indent), encoding="utf-8")
        for attempt in range(5):
            try:
                tmp.replace(self.root / name)
                return
            except PermissionError:                  # Windows: the link has it open for a moment
                if attempt == 4:
                    raise
                time.sleep(0.1)


class App:
    def __init__(self, data_root: Path | None = None, *, db=None, grid=None):
        from datasrc.wx import default_data_root
        self.root = data_root or default_data_root()
        self.db = db or navdata.load(data_dir=self.root)
        self.grid = mora.load(self.db.cycle, self.root) if grid is None else grid
        self.store = Store(self.root / "batc")
        self.cfg = DEFAULT_CONFIG | self.store.load("config.json", {})
        self.store.save("config.json", self.cfg)
        self.wx = Weather(self.root)
        self.trainer: subprocess.Popen | None = None
        self.gns_notes: dict[str, str] = {}
        self._export_flights()

    # -- planning -----------------------------------------------------------
    def plan(self, form: dict):
        apts = [route.find_airport(self.db, form.get(k)) for k in ("orig", "dest", "altn")]
        manual = str(form.get("wind_spd") or "").strip() != ""
        idents = sorted({a.ident for a in apts if a})
        if manual:
            try:
                winds = ManualWinds(float(form.get("wind_dir") or 0), float(form["wind_spd"]))
            except ValueError:
                raise PlanError("Wind must be numbers.") from None
            self.wx.refresh(idents)
        else:
            # A calm-wind pass finds where the route goes and when, which is where forecasts are needed.
            calm = route.build(self.db, form, ManualWinds(0, 0), self.wx.surface_wind)
            depart = dt.datetime.fromtimestamp(ofp.departure_epoch(form, int(time.time())), dt.timezone.utc)
            points = wind_points(calm, depart)
            self.wx.refresh(idents, points)
            winds = self.wx.winds(points)
        p = route.build(self.db, form, winds, self.wx.surface_wind)
        route.runway_wind_notes(p, self.wx.surface_wind)
        if not manual and (winds.gaps or not winds.stations):
            p.warnings.append("No current winds aloft for part of this route; calm wind is assumed there.")
        exp = self.db.expires or cycle_from_ident(self.db.cycle).next().effective
        if exp <= time_date():
            p.warnings.append(f"Nav data cycle {self.db.cycle} has expired. Run python -m datasrc.faa update.")
        return p, winds

    def ofp(self, p, winds) -> dict:
        return ofp.build(p, self.db, self.wx, winds, self.grid)

    def view(self, p, winds, plan_json: dict) -> dict:
        def apt(a):
            return a and {"icao": a.ident, "name": a.name, "pos": tuple(a.pos)}
        reports = {}
        for a in (p.dep, p.arr, p.alt):
            if a:
                m, t = self.wx.metar(a.ident), self.wx.taf(a.ident)
                reports[a.ident] = {"metar": m.raw if m else "", "taf": t.raw if t else ""}
        return {
            "callsign": plan_json["atc"]["callsign"], "route": p.route, "distance": round(p.distance_nm),
            "minutes": round(p.time_s / 60), "burn": round(p.burn_lb), "cruise": p.cruise_ft, "cycle": self.db.cycle,
            "dep": apt(p.dep), "arr": apt(p.arr), "alt": apt(p.alt), "rwy": [p.dep_rwy, p.arr_rwy],
            "warnings": p.warnings + self.wx.problems, "winds": winds.source,
            "fpl": plan_json["atc"]["flightplan_text"], "reports": reports,
            "legs": [{"ident": x.point.ident, "via": x.point.via, "alt": x.alt_ft, "mag": round(x.track - x.magvar) % 360,
                      "dist": round(x.dist_nm, 1), "min": round(x.total_s / 60), "gs": round(x.gs), "pos": tuple(x.point.pos),
                      "wind": [round(x.wind[0]) % 360, round(x.wind[1])], "oat": round(x.oat_c),
                      "mora": mora.mora_at(self.grid, x.point.pos)} for x in p.legs]}

    # -- saved flights in the trainer's GNS ------------------------------------
    def flights(self) -> list[dict]:
        """The saved flights, each with a note when the GNS cannot have it, or not all of it."""
        return [x | {"note": self.gns_notes.get(x["name"], "")} for x in self.store.load("flights.json", [])]

    def _export_flights(self) -> None:
        """Write the flights marked ``gns`` as waypoints, for the trainer to put in its flight plan catalog."""
        rows = self.store.load("flights.json", [])
        used = sum(x.get("gns") is True for x in rows)
        unmarked = [x for x in rows if "gns" not in x]      # saved before the planner had the mark
        for x in unmarked:
            x["gns"] = used < CATALOG_SIZE
            used += x["gns"]
        if unmarked:
            self.store.save("flights.json", rows)
        self.gns_notes, plans = {}, []
        for x in rows:
            if not x["gns"]:
                continue
            try:
                form = dict(x["form"])
                form["aircraft"] = form.get("aircraft") or AIRCRAFT[0]       # its figures do not matter to the route
                points = route.build(self.db, form, ManualWinds(0, 0)).points
            except (PlanError, KeyError, TypeError, ValueError, AttributeError) as exc:
                self.gns_notes[x["name"]] = "Not in the GNS: " + (str(exc) if isinstance(exc, PlanError) else "the route could not be read.")
                continue
            if len(points) > VARIANT_430.plan_max:
                self.gns_notes[x["name"]] = (f"{len(points)} waypoints. A 430 or 530 holds {VARIANT_430.plan_max}, so the ones "
                                             "nearest a straight line are left out there.")
            plans.append({"name": x["name"], "saved": x.get("saved", 0),
                          "waypoints": [{"ident": p.ident, "kind": p.kind, "lat": p.pos.lat, "lon": p.pos.lon} for p in points]})
        self.store.save(TRAINER_PLANS, {"cycle": self.db.cycle, "plans": plans})

    def mark_flight(self, name: str, on: bool) -> list[dict]:
        """Keep a saved flight in the trainer's GNS, or not."""
        rows = self.store.load("flights.json", [])
        row = next((x for x in rows if x["name"] == name), None)
        if row is None:
            raise PlanError("That flight is not saved.")
        if on and not row.get("gns") and sum(bool(x.get("gns")) for x in rows) >= CATALOG_SIZE:
            raise PlanError(f"The GNS holds {CATALOG_SIZE} stored flight plans. Take another flight out first.")
        row["gns"] = on
        self.store.save("flights.json", rows)
        self._export_flights()
        return self.flights()

    def status(self) -> dict:
        link = self.store.load("link-status.json", {})
        return {"active": self.store.load("active-info.json", None), "cycle": self.db.cycle,
                "link": time.time() - link.get("beat", 0) < 15, "fetched": link.get("fetched") or 0}

    def approach_args(self, p) -> list[str]:
        """``--approach`` for the approach picked in the planner. Like Load on the unit's own
        approach page: it is added to the plan, and the pilot activates it."""
        ident = str(p.form.get("appr") or "").strip().upper()
        if not ident:
            return []
        proc = next((x for x in self.db.approaches(p.arr.ident) if x.ident == ident), None)
        if proc is None:
            raise PlanError(f"{p.arr.ident} has no approach {ident} in this cycle. Pick it again.")
        trans = str(p.form.get("appr_trans") or "").strip().upper()
        if trans and trans not in proc.transition_names():
            raise PlanError(f"{ident} at {p.arr.ident} has no transition {trans}. Pick it again.")
        return ["--approach", " ".join(x for x in (p.arr.ident, ident, trans) if x)]

    def fly_in_trainer(self, p, winds, *, xplane: bool = False) -> dict:
        """Start ``main.py`` on this route, with the planner's winds. ``xplane``
        links it to a running X-Plane: it follows the sim until F12."""
        if self.trainer is not None and self.trainer.poll() is None:
            raise PlanError("The IFR trainer is already running. Close it first.")
        form = p.form
        chosen = launch.clean(self.store.load("launch.json", {}))
        cmd = ["--plan", " ".join(x.ident for x in p.points),
               "--altitude", chosen["altitude"] or str(p.cruise_ft), "--tas", str(int(float(form["aircraft"]["tas"])))]
        cmd += self.approach_args(p)
        aircraft_panel = panel_for(form["aircraft"])
        cmd += launch.arguments(chosen, aircraft_panel=aircraft_panel, xplane=xplane)
        if launch.panel_of(chosen, aircraft_panel) in PANELS:
            burn = float(form["aircraft"].get("burn") or 0)            # lb/hr; the gauges are in gallons
            if burn > 0:
                cmd += ["--fuel-burn", f"{burn / LB_PER_GAL:.1f}"]
        prof = winds.profile(p.legs[len(p.legs) // 2].point.pos)
        if prof is not None:
            cmd += ["--winds-aloft", to_cli(prof)]
        if xplane:
            if not xplane_answers(**({"host": chosen["xplane_host"]} if chosen["xplane_host"] else {})):
                raise PlanError("X-Plane is not answering. Start X-Plane 12, load a flight, then try again.")
        log = self.store.root / "trainer.log"
        with open(log, "wb") as f:
            self.trainer = subprocess.Popen([sys.executable, str(REPO / "main.py"), *cmd], cwd=REPO, stdout=f, stderr=subprocess.STDOUT)
        try:
            self.trainer.wait(timeout=4)
        except subprocess.TimeoutExpired:
            return {"started": True, "command": "python main.py " + subprocess.list2cmdline(cmd)}
        tail = log.read_text(encoding="utf-8", errors="replace").strip().splitlines()[-1:]
        raise PlanError("The IFR trainer closed straight away: " + (tail[0] if tail else "no message."))

    # -- API ------------------------------------------------------------------
    def get(self, path: str, q: dict):
        if path == "/api/status":
            return self.status()
        if path == "/api/flights":
            return self.flights()
        if path == "/api/aircraft":
            return with_speeds(self.store.load("aircraft.json", AIRCRAFT))
        if path == "/api/launch":
            return launch.describe(self.store.load("launch.json", {}))
        if path == "/api/airport":
            a = route.find_airport(self.db, q.get("id", ""))
            if a is None:
                raise PlanError("Not in the FAA data (US only).")

            def procs(kind):
                return {p.ident: sorted(route.split_transitions(p)[1]) for p in
                        sorted(self.db.procs(a.ident, kind), key=lambda p: p.ident)}
            return {"icao": a.ident, "name": a.name, "elev": a.elev_ft, "sids": procs("sid"), "stars": procs("star"),
                    "approaches": approaches(self.db, a.ident),
                    "runways": [{"ident": r.number, "len": r.length_ft or 0}
                                for r in sorted(a.runways.values(), key=lambda r: r.ident)]}
        return None

    def post(self, path: str, b: dict):
        if path in ("/api/check", "/api/send", "/api/fms", "/api/trainer", "/api/trainer-xplane"):
            p, winds = self.plan(b)
            plan_json = self.ofp(p, winds)            # also validates the callsign and time
            out = self.view(p, winds, plan_json)
            if path == "/api/send":
                self.store.save("active-plan.json", plan_json, indent=None)
                self.store.save("active-info.json", {"callsign": out["callsign"], "orig": p.dep.ident, "dest": p.arr.ident,
                                                     "time": time.time()})
            elif path == "/api/fms":
                folder = Path(self.cfg["xplane"]) / "Output" / "FMS plans"
                if not folder.is_dir():
                    raise PlanError(f"{folder} does not exist. Set \"xplane\" in data/batc/config.json.")
                out["file"] = f"BATC_{p.dep.ident}{p.arr.ident}.fms"
                (folder / out["file"]).write_text(ofp.fms_text(p, self.db.cycle), encoding="ascii", newline="\n")
            elif path in ("/api/trainer", "/api/trainer-xplane"):
                out |= self.fly_in_trainer(p, winds, xplane=path.endswith("-xplane"))
            return out
        if path == "/api/flights/gns":
            return self.mark_flight(str(b.get("name") or ""), bool(b.get("on")))
        if path == "/api/launch/save":
            chosen = launch.clean(b)
            self.store.save("launch.json", chosen)
            return {"values": chosen}
        for kind, file, key, default in (("flights", "flights.json", "name", []), ("aircraft", "aircraft.json", "id", AIRCRAFT)):
            if path not in (f"/api/{kind}/save", f"/api/{kind}/delete"):
                continue
            item = b if path.endswith("save") else {key: b.get(key)}
            name = str(item.get(key) or "").strip()[:60]
            if not name:
                raise PlanError("Give it a name.")
            saved = self.store.load(file, default)
            rows = [x for x in saved if x[key] != name]
            if path.endswith("save"):
                if kind == "flights":
                    was = next((x.get("gns") for x in saved if x[key] == name), None)
                    room = sum(bool(x.get("gns")) for x in rows) < CATALOG_SIZE
                    item = {"form": item.get("form"), "saved": time.time(), "gns": room if was is None else was}
                rows.append(item | {key: name})
            elif not rows and kind == "aircraft":
                raise PlanError("Keep at least one aircraft.")
            if kind == "flights":
                rows.sort(key=lambda x: x[key].lower())
            self.store.save(file, rows)
            if kind == "flights":
                self._export_flights()
                return self.flights()
            return with_speeds(rows)
        return None


def xplane_answers(wait_s: float = 2.0, **feed) -> bool:
    """True if an X-Plane with a flight loaded is sending its position on this PC."""
    with xplane_feed.XPlaneFeed(**feed) as f:
        end = time.monotonic() + wait_s
        while time.monotonic() < end:
            f.poll()
            if f.alive:
                return True
            time.sleep(0.05)
    return False


def time_date():
    return dt.datetime.now(dt.timezone.utc).date()


def make_handler(app: App, port: int):
    hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
    lock = threading.Lock()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _reply(self, code: int, body, ctype: str = "application/json; charset=utf-8") -> None:
            if not isinstance(body, bytes):
                body = json.dumps(body, ensure_ascii=False).encode()
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _api(self, fn, *, serial: bool) -> None:
            # Only our own page may call the API, not other sites open in the same browser.
            origin = self.headers.get("Origin")
            if self.headers.get("Host") not in hosts or (origin and origin.removeprefix("http://") not in hosts):
                return self._reply(403, {"error": "Not allowed."})
            try:
                if serial:
                    with lock:
                        r = fn()
                else:
                    r = fn()
                self._reply(404 if r is None else 200, {"error": "Not found."} if r is None else r)
            except PlanError as exc:
                self._reply(400, {"error": str(exc)})
            except Exception as exc:                 # noqa: BLE001 - show it in the page, keep serving
                traceback.print_exc()
                self._reply(500, {"error": f"{type(exc).__name__}: {exc}"})

        def do_GET(self):
            u = urlsplit(self.path)
            if u.path == "/":
                return self._reply(200, (HERE / "index.html").read_bytes(), "text/html; charset=utf-8")
            self._api(lambda: app.get(u.path, dict(parse_qsl(u.query))), serial=u.path != "/api/status")

        def do_POST(self):
            n = int(self.headers.get("Content-Length") or 0)
            if "application/json" not in (self.headers.get("Content-Type") or "") or n > 1_000_000:
                return self._reply(400, {"error": "Bad request."})
            raw = self.rfile.read(n)
            self._api(lambda: app.post(self.path, json.loads(raw)), serial=True)

    return Handler


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m batc", description="BeyondATC flight planner (local web UI)")
    ap.add_argument("--data-dir", type=Path, default=None, help="nav data / weather cache root (default: data/)")
    ap.add_argument("--no-browser", action="store_true")
    args = ap.parse_args(argv)
    print("Loading nav data...", flush=True)
    try:
        app = App(args.data_dir)
    except FileNotFoundError as exc:
        print(exc)
        return 1
    port = int(app.cfg["port"])
    url = f"http://127.0.0.1:{port}/"
    try:
        srv = ThreadingHTTPServer(("127.0.0.1", port), make_handler(app, port))
    except OSError:
        print(f"Port {port} is busy. The planner may already be running at {url}")
        if not args.no_browser:
            webbrowser.open(url)
        return 1
    print(f"Flight planner ready at {url} (cycle {app.db.cycle}). Close this window to stop it.", flush=True)
    if not args.no_browser:
        webbrowser.open(url)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0
