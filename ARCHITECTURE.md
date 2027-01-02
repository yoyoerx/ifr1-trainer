# ARCHITECTURE.md

How **octavi-ifr-trainer** fits together: the modules, how data flows between them, and the conventions
they share. Update it when a module is added, its job changes, or a convention changes. Keep it a map:
function-level detail belongs in docstrings, and the reason for a fix belongs in `FINDINGS.md`.

Section numbers are cited from code comments, so do not renumber them.

1. [What this is](#1-what-this-is)
2. [Runtime shape](#2-runtime-shape)
3. [Modules](#3-modules)
4. [Conventions](#4-conventions)
5. [Navigation data](#5-navigation-data)
6. [Key decisions](#6-key-decisions)
7. [Instrument art and open-source assets](#7-instrument-art-and-open-source-assets)
8. [`stack` layout](#8-stack-layout)

---

## 1. What this is

An IFR procedures trainer. It simulates a **Garmin GNS 530, 530W or 430** and the instruments around it with
cheap 2D drawing. Input is an **Octavi IFR-1** over USB HID, the keyboard, or the mouse on two of the panels. It
flies its own simple motion model, can follow a running X-Plane 12, and can fly X-Plane's aircraft.

Navigation data is the FAA's free public-domain CIFP and NASR, refreshed on the 28-day AIRAC cycle, with a
validity window the trainer shows and annunciates. US only.

Priorities, in order: correct avionics behaviour, current and valid nav data, low CPU/GPU cost, hackability. It is
not a scenery sim and not a real-world nav tool.

---

## 2. Runtime shape

One Python process with one main loop at about 30 Hz (`main.run`):

```
 IFR-1 (ifr1.py) ──┐
 keyboard ─────────┼─▶ main.py ──▶ gpsnav.py (via gns530 / gns430)  avionics: plan, sequencing, CDI source
 mouse ────────────┘      │   ──▶ radios.py, autopilot.py
                          ▼
 sim_model.py  or  xplane_feed.py ──▶ instruments.py ──▶ render.py ──▶ screen
        motion                         CDI/HSI/DME       (+ photo_panel.py)
                          │
                          ├─▶ ident_audio.py (Morse)   gdl90_out.py (tablet)
                          └─▶ xplane_drive.py (X-Plane's aircraft)   flightlog.py, scoring.py

 navdata/   the nav database in memory          navmath.py   geometry, used everywhere

 Separate programs, never imported by the loop:
   python -m datasrc.faa | wx | dtpp   download and cache FAA data, weather, charts
   python -m faa2xp                    install the FAA cycle into X-Plane 12
   python -m batc                      flight planner for BeyondATC
```

Each pass: read input events, step the motion source, run `gpsnav` and the autopilot, compute the instruments,
draw. `World.tick(dt)` in `main.py` is that step without the drawing.

**No blocking I/O in the loop.** HID and all UDP sockets are non-blocking and polled. The only threads are the
opt-in weather refresh (`wx_auto`) and the short-lived chart downloads. Everything else that needs the network is a
separate command that writes to `data/`.

**Time warp** runs N ticks of the normal `dt` per frame. It never scales `dt`, so capture bands, sequencing
and turn anticipation behave as at 1x. It has no effect while an X-Plane feed is live, and is held at 1x while
driving X-Plane.

---

## 3. Modules

### 3.1 The trainer

| Module | Job |
|---|---|
| `main.py` | Options, `World` (all state), `tick`, input routing, the loop. `cli()` is the `octavi-trainer` command. |
| `config.py` | Settings file. `DEFAULTS` < file < command line. |
| `ifr1.py` | IFR-1 USB HID: frames to `State` and `Event`, long presses, LEDs. See `docs/ifr1-protocol.md`. |
| `gpsnav.py` | **The core.** Flight plan, Direct-To, sequencing, holds, OBS, procedures, CDI source and scale, VNAV, pages and menus. |
| `gns530.py`, `gns430.py` | Thin views of `gpsnav.GpsNav` that bind a `Variant` (530, 530W, 430). No logic. |
| `guide_pages.py` | Mixed into `GpsNav`: the page sets, menus, Direct-to page, map pointer and page keys of a unit that follows its own Pilot's Guide closely (every unit). Pure. |
| `guide_extras.py`, `guide_extras_screen.py` | Mixed into `GpsNav` and `Screen430`: airspace alarms, user waypoint pages, crossfill and the 530W's own pages, and how they are drawn. |
| `user_waypoints.py`, `stored_plans.py`, `facility_search.py` | User waypoints, the stored flight plans and crossfill, and Direct-To by name or city. Pure. |
| `scheduler.py` | The Scheduler page: timed reminders that go to the unit's messages. Pure. |
| `fuel_planning.py`, `checklists.py` | The Fuel Planning and Checklists pages. Pure. |
| `startup.py` | `GpsNav.set_power`, the startup pages and the search for a position; `navigating` says whether the unit gives guidance. Pure. |
| `startup_screen.py` | How those three are drawn on both screens. |
| `unit_memory.py`, `unit_settings.py` | Keep each unit's settings, user waypoints and stored plans in `data/gns-memory.json`; `unit_settings` says which settings. |
| `planner_plans.py` | Puts the planner's saved flights (`data/batc/trainer-plans.json`, written by `batc/server.py`) in each unit's catalog. Polled by `main`. |
| `gns430_screen.py`, `gns430_font.py` | The 430's screen at its real 240 x 128 pixels, and its letters. Drawn small, then enlarged. |
| `gns530_screen.py`, `gns530_font.py` | The same for the 530 and 530W, 320 x 234. `Screen530` is a `Screen430` with its own page layouts, so map, windows and icons are drawn by the same code. |
| `gns430_map.py` | Part of both screens: the land under the map, Map Setup, and the TERRAIN page. The land is drawn once a second and kept. |
| `gns430_bezel.py`, `gns530_bezel.py` | The fronts: keys, knobs and case. |
| `radios.py` | COM, NAV, transponder, audio panel state, station reception, Morse keying. Pure. |
| `ident_audio.py` | Plays the NAV idents `radios.py` keys and the autopilot's alert tone, on pygame's mixer. |
| `autopilot.py` | S-TEC Fifty Five X style state machine. Emits commands for `SimModel`. Pure. |
| `instruments.py` | CDI, HSI, bearing pointer, DME, marker and glideslope math into a `Panel`, the wet compass (`WetCompass`) and the VSI's lag (`VerticalSpeed`). Pure. |
| `sim_model.py` | Point-mass aircraft: turns and climbs (eased into and out of), wind, IAS hold. |
| `windsaloft.py` | Wind and temperature by altitude. Pure. |
| `navmath.py` | Great-circle, cross-track, wind, turn, hold-entry and angle math. Pure. |
| `landmap.py` | Reads the land map, `assets/basemap/land.bin`: tiles in three levels of detail, loaded as needed. |
| `terrain.py` | The TERRAIN option: elevation grid, obstacles, colors, look-ahead and too-low alerts (`TerrainUnit`). Also `GroundGrid`, the ground to hit. |
| `wmm.py` | World Magnetic Model 2025, for variation and dip at the aircraft. |
| `scoring.py` | Grades each final approach flown, from one `Sample` per tick (`World._score`). `new_attempt()` closes the current one when the airplane is repositioned. Pure. |
| `flightlog.py` | Text log of modes, knobs and position in `data/logs/flights/` (newest 30 kept). |
| `render.py` | All pygame drawing except the photo panel. Works headless. |
| `breakout.py` | What is in sight near the landing airport: in cloud, approach lights, runway. From cached METARs or `--ceiling` / `--visibility`. Stdlib and `navmath` only, no clock, no files. |
| `failures.py` | What can fail: the switches (one per radio), electrical system, gyros, pitot-static lines and engine, when a failure starts, and the checklists. Stdlib only, no clock; the planner reads `FAILURES`. |
| `restart.py` | Where the airplane goes to fly the loaded approach again (`\`): before the initial approach fix, or on a vector. Pure; `World.restart` moves it and counts `World.attempt`. |
| `restart_window.py` | The `\` window and the line with the new heading and altitude. |
| `switches_window.py` | The `/` window: switches, system gauges, checklists, and what a click in it hit. |
| `performance.py` | The `n7153w` panel's Cherokee: drag, thrust and propeller speed, so speed, climb and RPM agree. Pure. |
| `fuel.py` | The `n7153w` panel's two tanks, selector and burn rate. Pure. |
| `photo_panel.py`, `photo_controls.py` | The `n7153w` photo panel, and its mouse controls. |

### 3.2 Connections

| Module | Job |
|---|---|
| `xplane_feed.py` | Position from X-Plane over UDP (`RREF`). `FeedState` has the same attributes as `sim_model.Ownship`. |
| `xplane_drive.py` | Moves X-Plane's aircraft (`VEHX`) and syncs radios, transponder and altimeter both ways. |
| `gdl90_out.py` | Sends position as GDL90 to a tablet. |
| `foreflight_discovery.py` | Hears ForeFlight's own broadcast, so GDL90 can go straight to that tablet. |
| `wx_auto.py` | Opt-in background weather refresh, using `datasrc.wx`. |

### 3.3 Data and separate programs

| Module | Job |
|---|---|
| `navdata/` | Parses the cached CIFP and NASR into `NavDatabase`. |
| `datasrc/airac.py` | AIRAC cycle and date math. The only place it lives. |
| `datasrc/faa.py` | Downloads CIFP, NASR and the optional `artcc`, `airspace` and `obstacles` data, with a manifest. |
| `datasrc/aff.py`, `datasrc/shp.py` | Parsers for the ARTCC site file and the Class Airspace shapefile. |
| `datasrc/landmap_build.py`, `datasrc/terrain_build.py` | Make the files in `assets/basemap/` from USGS and Natural Earth data. Run by hand, need shapely and numpy. |
| `datasrc/wx.py` | METAR, TAF and winds aloft. |
| `datasrc/dtpp.py` | Approach plate index and PDFs. |
| `faa2xp/` | Installs the FAA cycle into X-Plane 12 (§5.4). |
| `batc/` | Flight planner that feeds BeyondATC (§5.5). |
| `scripts/` | Windows helpers: `update-navdata.ps1`, `batc-start.cmd`, `batc-undo.cmd`. |
| `tests/` | pytest. Network calls are stubbed, CIFP fixtures are public-domain record lines, and nothing needs hardware or nav data. |

### 3.4 Notes on `gpsnav.py`

- **One state machine for every unit.** 530, 530W and 430 differ only by `Variant` fields: screen size, page set,
  data fields, map ranges, faceplate and the `waas` flag. If a change seems to need an `if` on the unit, it belongs in a field.
- **`update(pos, track, gs, dt)`** returns a `NavState` snapshot. Altitude is not part of it: `vnav_status(alt)`
  and `glidepath(alt)` are asked separately, and `update_terrain(alt, vs, dt)` runs the TERRAIN alerts.
- **Procedures.** `load_procedure` turns every ARINC leg without a fix into a synthetic one (`_expand_leg`). DME
  and RF arcs are flown as circles (`arc_centre`, F45). Each leg is tagged with its procedure, so loading a second
  one of the same kind replaces the first (F67).
- **Holds are flown**, not just suspended: AIM entry, then laps as ordinary legs, so the autopilot needs no special
  case. A course reversal (`HF`) continues by itself; `HM` and `HA` repeat until SUSP is released.
- **CDI scale** ramps between 5.0, 1.0 and 0.30 nm by phase of flight. The 530W uses 2.0 nm enroute, terminal scale within 31 nm
  (`Variant.terminal_nm`, 30 on the others) and angular scaling on final (F55).
- **Vectors-To-Final** is a `DirectTo` with `vtf` set: its course is the final approach course, not the one from the aircraft (F103).
- **Dialogs are modal** and own the keys while open: Direct-To, PROC, menus and confirmations. ENT confirms an
  identifier first and activates second, as in the Pilot's Guide.
- **No I/O.** Opening a chart is intercepted in `main.route_event`; weather pages are read in `render.py`.
- **Gotcha:** a Direct-To a fix already in the plan leaves `fpl.active` on the earlier leg. Use `_active_index()` for
  approach-phase checks.

### 3.5 Notes on the other modules

- **`main.py` input.** The IFR-1 mode selector decides what an event does. In FMS1/FMS2 the AP row becomes GNS
  bezel keys (`_FMS_BEZEL`); in other modes the knob press latches a "shift" (`_SHIFT_FN`) until the selector moves.
- **`main.py` approaches.** `_auto_vloc` switches the CDI from GPS to VLOC near the FAF once the right station is
  received. It tunes the frequency itself only when nobody is flying (GPS-follow on, autopilot off); otherwise it
  posts a "TUNE VLOC" reminder.
- **`main.py` ground contact.** The ground is `terrain.GroundGrid` (averages, not the highest points the TERRAIN alerts use). Within
  1 nm of a runway it blends into the field elevation, and where there is no data the nearest airport's elevation counts (F71, F91). While driving X-Plane, a touchdown on a runway hands the aircraft back.
- **`radios.py` reception.** A VOR is limited by its service volume and line of sight, and a localizer to 25 nm and
  35° of the centreline. The locked station has hysteresis. The GNS passes the approach's own ident as a hint,
  because the two ends of a runway can share a frequency; the other end then counts as off the air (F75, F89). With no approach loaded it is the end being flown (F93).
- **`radios.py` localizer courses** are magnetic and are converted with the airport's variation, not the WMM's.
- **`autopilot.py`** flies the GPS track or the localizer whatever the course knob says. The knob matters only on
  a VOR (F80). It works in indicated altitude: `World.tick` converts to and from the true altitude of `SimModel` with
  `World.altimeter_error_ft` (altimeter setting against the pressure of the nearest cached METAR, F88).
- **`instruments.py`** feeds the NAV1 head from the GPS or the receiver, following the CDI key (F33). With `--dual`,
  NAV2 follows the second unit the same way.
- **`instruments.WetCompass`** keeps state from tick to tick (`World.compass`). `World._six_pack` fills
  `SixPack.compass_deg`; every other heading readout stays exact.
- **`navdata.load()`** pickles the parsed database next to the CIFP file. Raise `_CACHE_SCHEMA` when a model class
  changes.
- **`ident_audio.py`** runs on real time, never the warped session clock.
- **`photo_panel.py`** keeps all geometry in one 3168x1344 frame measured off the straightened photo, scaled once
  per window size. Art is optional: `data/panels/n7153w/` (local), then
  `assets/panels/n7153w/`, which is copyrighted and not under the MIT License.
- **`xplane_drive.py`** uses "last change wins" for each synced value (`SyncChannel`). `World.toggle_xplane_drive`
  (`F12`) swaps between following and driving, and keeps `sim_model` in step so there is no jump.

---

## 4. Conventions

- **Units:** nautical miles, knots, feet, degrees. Time in seconds internally.
- **Angles:** degrees, `0..360`. True unless a name says `_mag`. `navmath.norm360`
  / `norm180` / `angle_diff` (signed, `-180..180`) / `reciprocal` are the only
  blessed helpers — don't hand-roll modulo.
- **Cross-track sign:** `+` = ownship is **right** of the desired course, `-` =
  left. (A right deviation drives the CDI needle left / "fly left".)
- **Wind direction:** meteorological — the direction the wind blows *from*.
- **Bearings from a station:** a VOR "radial" is magnetic *from* the station;
  convert with `true = norm360(radial + station_magvar)`, `station_magvar` signed
  per the source (NASR / ARINC 424 give it explicitly).
- **Lat/lon:** decimal degrees, north/east positive. `navmath.Point(lat, lon)`.
- **Coordinates model:** spherical earth, `R = 3440.065 nm`. Good to well under a
  knot of error at GA ranges; no WGS84 ellipsoid, no terrain.
- **Magnetic variation:** station/airport magvar comes from the nav data.
  Ownship-position variation is the **WMM 2025** model (`wmm.py`, east-positive
  declination); nearest-navaid declination is the fallback if the coefficient
  file is missing. An X-Plane feed supplies its own magvar when connected.
- **AIRAC cycle ident:** ICAO `YYNN` (e.g. `2610` = 10th cycle of 2026). FAA
  d-TPP uses the same numbering. Anchor: cycle `2601` effective `2026-01-22`,
  28-day period. `datasrc/airac.py` is the only place that math lives.
- **Dates:** store as `datetime.date`; a cycle is `[effective, expiration)` where
  `expiration` == next cycle's effective.
- **Course angles:** `GpsNav.obs_course` is **true**; a NAV receiver's `obs_deg` and every on-screen readout
  are **magnetic** (`mag = true - magvar`).

---

## 5. Navigation data

### 5.1 Primary source — FAA digital products (public domain, US only)

Fetched by `datasrc/faa.py` into `data/faa/<cycle>/`, then loaded by `navdata/`.

| Product | Gives us | Format |
|---|---|---|
| **CIFP** `FAACIFP18` | Instrument procedures (APPCH/SID/STAR), enroute airways, VHF/NDB navaids, waypoints, runway coding | one ARINC 424-18 fixed-width file |
| **28 Day NASR Subscription** | Comm frequencies (`navdata/nasr.py` merges TWR/GND/ATIS/CLNC/APP/DEP/CTAF/UNICOM onto `Airport.comms`); `APT_BASE` FAA↔ICAO crosswalk, city, use and fuel; `NAV_BASE` navaid city. | CSV bundle (`FRQ.csv`, `APT_BASE.csv`, `NAV_BASE.csv`, `ILS_BASE.csv`, …) |
| **d-TPP** | Approach plate PDFs (`aeronav.faa.gov/d-tpp/<cycle>/<pdf_name>`, fetched individually - no bulk archive) + the chart index `d-TPP_Metafile.xml` (`.../xml_data/`, ~16 MB, per-chart `chart_code`/`chart_name`/`useraction` Added-Changed-Deleted flag/`pdf_name`); see `datasrc/dtpp.py` | PDF + XML |

Both core products are US-Government public domain: we may cache, convert, and
redistribute them. Published every 28 days with explicit effective/expiration
dates. Download entry points (resolved per cycle in code):

- CIFP: <https://www.faa.gov/air_traffic/flight_info/aeronav/digital_products/cifp/download/>
- NASR: `…/aero_data/NASR_Subscription/<YYYY-MM-DD>/`

### 5.2 No X-Plane fallback

`navdata/` once read X-Plane's `earth_*.dat` files when no FAA cycle was cached. That was removed on 2026-09-11 by
user decision: the FAA data is the only source, even though that means no coverage outside the US. `navdata.load()`
raises `FileNotFoundError` with the command to run if nothing is cached. `--xplane-feed` is unrelated; it takes
position, not nav data.

### 5.3 Validity handling

`manifest.json` records the loaded cycle + effective/expiration. `navdata/`
exposes it; the GNS shows a `NAV DATA EXPIRES mm-dd-yy` line on the AUX page
and an amber annunciation once past expiration. The app still runs on expired
data (training tool) but says so, loudly.

### 5.4 X-Plane data back-port (`faa2xp/`)

`faa2xp/` (offline CLI, never imported by the runtime loop) back-ports the FAA
CIFP into an X-Plane 12 install's `Custom Data/`, so the sim also gets current US
nav data without a Navigraph subscription. `extract.py` reads `FAACIFP18` into
X-Plane-shaped rows (reusing `navdata.cifp` line parsers); `merge.py` formats
them and merges over the pristine `Resources/default data/earth_{nav,fix,awy,hold,msa,mora}.dat`
(a base row is replaced only when the FAA data supplies the same ident+area+
region; path points and MSAs go airport by airport, grid MORAs square by square;
everything else is kept, such as markers and GLS); `install.py` copies into `Custom Data/` with a
SHA-256 manifest and backups so `restore` is exact. Per Laminar's "Navdata in
X-Plane 11 and 12" article (developer.x-plane.com), `Custom Data/earth_*.dat`
*completely replace* the base layer (default `CIFP/` included) and must all share
one cycle, so install also copies `CIFP/`; a `FAACIFP18` there then overrides terminal procedures per US airport
(and its cycle must match the layer below). Non-US procedures therefore keep the
bundled 2406 files. Without `CIFP/`, X-Plane stops at start-up with "No Procedures
found in 'CIFP' folder".

### 5.5 BeyondATC flight planner (`batc/`)

BeyondATC accepts IFR plans only from SimBrief, whose free tier is stuck on an old
AIRAC cycle. `batc/` plans on the same FAA cycle `faa2xp` installs into X-Plane, so the
plan, the sim and ATC agree. BeyondATC requests
`https://www.simbrief.com/api/xml.fetcher.php?json=1&userid=...` (fixed address), so
`link.ps1` points that name at 127.0.0.1 while its window is open: two marked hosts
lines plus a 2-day, non-exportable, single-name certificate, all removed on exit or by
`scripts/batc-undo.cmd`. The planner itself needs no admin rights.

- State lives in `data/batc/` (gitignored): `config.json`, `aircraft.json`,
  `flights.json`, `trainer-plans.json` (the saved flights as waypoints, for the trainer), `active-plan.json` (what the link serves), `active-info.json`,
  `link-status.json` (link heartbeat + last fetch), `link-log.txt`, `trainer.log`,
  `hosts-backup.txt` (the hosts file before the link first changed it).
- `launch.py` holds the one list of trainer options. The page draws its boxes from it, and `arguments` turns the choices
  (`launch.json`) into `main.py` flags, leaving out what the trainer would do anyway. A new trainer option needs one line
  there; a tick box also needs its `--no-` flag in `parse_args`. Failures come from the trainer's own `failures.py`, if it has one.
- The API only answers requests whose Host (and Origin, if sent) is the planner itself.
- Live winds: a calm-wind pass lays out the route, `weather.wind_points` picks whole-degree
  points about every 100 nm with their passing times, and each is an hourly
  `datasrc.wx` point forecast cached as `windtemp/<40N077W>`. An hour more than 90 minutes
  from the passing time is not used.
- Missing data is sent as `{}` (SimBrief's "empty"), never as a plausible value.
  Not provided: NOTAMs, SIGMETs, takeoff/landing data, terrain height (sent as 0).
- An airway point with no outbound distance ends a published segment;
  `route._airway` refuses to cross it (idents repeat: V457 exists in PA and in Alaska).

### 5.6 Weather and winds aloft

METARs and TAFs come from the NWS Aviation Weather Center API. The NWS retired its coded winds-aloft tables on
2026-11-03, so winds come from Open-Meteo's `/v1/gfs` endpoint (NOAA HRRR and GFS). `model_to_fb_levels`
interpolates its pressure levels to the usual altitudes: by geopotential height below 18,000 ft, by pressure altitude
above. Each fetch caches 24 hourly forecasts per station in `data/wx/`, and
`load_winds_aloft_profile` returns the hour nearest the one asked for. `decode_fd_text` still reads an old-style table, but
nothing downloads one.

---

## 6. Key decisions

| Decision | Why |
|---|---|
| Python + pygame-ce, single process | Fastest iteration on the state-machine work; rendering load is trivial at this fidelity. |
| Standalone motion model, X-Plane feed optional | Practice without launching a sim; still usable as a better 530 panel when the sim runs. |
| **FAA CIFP + NASR as the sole nav data source, US-only** | Authoritative, public-domain, AIRAC-current, free, redistributable. X-Plane's bundled data is stale (2406) and Navigraph-licensed, so it is not a fallback either (§5.2). No coverage outside the US is an accepted gap. |
| **Data fetch is a separate CLI (`datasrc`), cached, with a manifest** | Keeps the network out of the runtime loop; gives a real validity window; makes updates explicit and reproducible. |
| `navmath` / `airac` are pure & dependency-free | Tricky math stays unit-testable in isolation; everything builds on them. |
| Spherical earth | Sub-knot error at these ranges; keeps the math readable. |
| IFR-1 byte offsets live only in `ifr1.py` | One place to correct. Confirmed on hardware and pinned by captured frames in `tests/test_ifr1.py`. |
| **GPS state machine is one core (`gpsnav.py`), 530/430 are view configs** | The avionics logic is identical; only screen size, row count, faceplate, the WAAS flag and the page set differ. Avoids a fork. |
| **Instrument faces drawn vector-native; only MIT/OFL assets vendored** | Keeps the repo permissive (see sec.7). We already vector-draw the HSI; CDI/AI/AP are the same kind of work. |
| Autopilot is a pure state machine emitting `SimModel` commands | Same test discipline as the rest; the AP can later drive an X-Plane feed instead. |
| **X-Plane feed swaps the motion source, doesn't replace it** | `World.tick` picks `feed.state` when the feed is alive, else the sim; the sim is kept synced to the last live position so a UDP dropout is seamless, not a teleport. |
| **WMM 2025 for ownship magvar; coefficient file vendored** | The `.COF` is public-domain U.S. Government data; the synthesis is NOAA's published method. Removes the "nearest VOR declination" approximation for the aircraft's own position. Nearest-navaid stays as the no-file fallback. |
| **GDL90 output is opt-in** | X-Plane already broadcasts GDL90 natively; this module matters only for the standalone `sim_model`. Off by default to avoid duplicate traffic. |
| **ForeFlight discovery retargets GDL90, doesn't replace broadcast** | `--gdl90-discover` upgrades from broadcast to direct unicast once a tablet answers, and degrades back to broadcast the moment it stops - never leaves the pilot silently un-tracked because a tablet's Wi-Fi napped. |
| **BeyondATC follows X-Plane, not the trainer** | BeyondATC connects only through its own X-Plane plugin, so `xplane_drive` moves X-Plane's aircraft over its standard UDP interface. |
| **The course knob steers the autopilot only on a VOR** | User decision (F80). A forgotten knob flew the aircraft off its GPS leg. |

## 7. Instrument art and open-source assets

Priorities: keep the repo **permissive (MIT/OFL)**, keep GPU cost trivial, stay
hackable. So faces are **drawn as vectors** in `render.py` (circles, ticks,
needles, a moving diamond) rather than blitted from textures. Assets we *may*
vendor, all under `assets/`:

Every vendored asset is logged in **`assets/instruments/PROVENANCE.md`** (source
URL, author, licence, pull date, how it's used, how to swap it) so any of it can
be replaced cleanly.

| Need | Source | License | Status |
|---|---|---|---|
| Cockpit label / data font | **B612** & **B612 Mono** (Airbus + ENAC) | **OFL-1.1** | **bundled** `assets/fonts/`; `render.py` uses it for all text, Consolas fallback |
| Digital 7-/14-segment readouts (freqs, squawk, altitude, heading) | **DSEG7 / DSEG14 Classic** (keshikan) | **OFL-1.1** | **bundled** `assets/fonts/`; `Renderer.lcd()` — digits / `.` / `:` / `-` only |
| **GNS 530 faceplate** | drawn by `gns530_bezel.py`, to the proportions of Figure 1-1 of its Pilot's Guide | MIT (this repo) | no asset file; `gpsnav.VARIANT_530.screen_frac` is `gns530_bezel.SCREEN`. The SVG used before (`assets/instruments/garmin-gns-530/`, Apache-2.0) is only drawn for a `Variant` that is not `native` |
| **GNS 430 faceplate** | drawn by `gns430_bezel.py`, to the proportions of Figure 1-1 of its Pilot's Guide | MIT (this repo) | no asset file; `gpsnav.VARIANT_430.screen_frac` is `gns430_bezel.SCREEN` |
| **Land map and terrain** (GNS map and TERRAIN page) | USGS 1:1,000,000-scale layers and 100 m elevation; Natural Earth 1:10m | public domain | **bundled** `assets/basemap/`, sources in its `PROVENANCE.md` |
| Six-pack faces (ASI, AI, ALT, TC, HI, VSI) | `sebmatton/jQuery-Flight-Indicators` (+ ports) | **GPL-3.0** *(README says MIT; the LICENSE file is GPLv3 — LICENSE wins)* | **not vendored** — gauges drawn as vectors; provenance noted for a possible later swap |
| CDI / HSI / RMI faces; S-TEC / King bezels; radio faces | **FlightGear** (`Aircraft/Instruments-3d`) | **GPL-2.0** | visual reference only |

pygame-ce 2.5.3 loads SVG natively (`pygame.image.load_sized_svg`), so a raster
or vector face set drops in through `_load_bezel` / a sibling loader.

---

## 8. `stack` layout

One page with everything for instrument flight, instead of paging between GNS pages and separate references.
Mock-up: `docs/mockups/stack-layout-mockup.png`. Using it: `docs/panels.md`. The original design record is in
`archive/WORKING-2026-12-30.md`.

`Renderer._stack_layout` draws three columns. The window is `STACK_W` x `STACK_H` (1360x860) while it is active, and
`WIN_W` x `WIN_H` (1000x640) on `gps`, `steam` and `dual`.

- **Left:** tabs (`_stack_tabs`, `_stack_tab_content`) over the autopilot **set points** (`_stack_setpoint_bugs`). WX
  reuses `_draw_aux_weather`, MAP reuses `_map`, PLATE is `_draw_stack_plate`, SETTINGS is `_draw_stack_settings`. This
  column takes whatever width is left.
- **Middle**, fixed at 380 px: NAV1 and NAV2 (`draw_nav_head`) and the heading dial (`draw_hdg_indicator`), with the
  **actual** heading, airspeed, altitude and baro beside it (`_stack_hdg_actuals`). Set points and actual values are kept
  apart on purpose (F32).
- **Right:** the GNS units without the faceplate and with their frequencies (`_gns_unit(no_bezel=True, freq=...)`),
  the transponder (`_stack_xpdr`) and the autopilot (`draw_ap_panel(show_info=False)`). With one unit,
  `_stack_radio2` tunes COM2 and NAV2 where the second would sit.

**Mouse.** Drawing rebuilds `Renderer._stack_hit` (name to `Rect`) every frame, and `main._on_stack_click` dispatches
by name, such as `tab:*`, `bug:hdg:+` or `plate:chart:N`. Clicks only; the wheel does nothing here.

**Plates.** `main._open_stack_plate` downloads and rasterizes page 1 with `pypdfium2` off the main thread into
`Renderer._plate_cache`. Drawing only reads that cache.
