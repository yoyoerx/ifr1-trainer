# ARCHITECTURE.md

Living structural map of **octavi-ifr-trainer**. Update this whenever a module is
added, its responsibility shifts, or a cross-cutting convention changes. Keep it
short — it is a map, not a manual.

Last updated: 2026-12-29

---

## 1. What this is

A lightweight IFR procedures trainer. It simulates a **Garmin GNS 530** and the
nav instruments around it (CDI/HSI, bearing pointer, DME, marker beacons),
rendered with cheap 2D drawing. Input comes from an **Octavi IFR-1** over USB
HID. It runs standalone on its own simple motion model, and can optionally slave
aircraft position to a running copy of X-Plane 12.

Navigation data comes from the **FAA's free public-domain digital products**
(CIFP + NASR), refreshed on the 28-day AIRAC cycle, with a validity window the
app displays and enforces like a real GPS. US coverage only for now.

Design priorities, in order: correct avionics behaviour, current & valid nav
data, low CPU/GPU cost, hackability. Not a scenery sim, not a real-world nav tool.

---

## 2. Runtime shape

Single Python process, one main loop (~20-30 Hz):

```
        ┌────────────┐      events        ┌───────────────┐
        │  ifr1.py   │ ─────────────────▶ │  gns530.py    │  avionics state machine
        │ (HID in)   │  mode/knob/keys    │  (the "brain") │
        └────────────┘                    └───────┬───────┘
              ▲  LEDs                             │ derived nav state
              │                                   ▼
        ┌─────┴──────┐   position/track   ┌───────────────┐   ┌────────────┐
        │ motion src │ ─────────────────▶ │ instruments.py │──▶│ render.py  │──▶ screen
        │ sim_model  │                    │ (CDI/HSI/DME) │   │ (pygame)   │
        │  or        │                    └───────────────┘   └────────────┘
        │ xplane_feed│
        └────────────┘
                            navdata.py  ──  loaded nav database, used by gns530 + sim_model
                            navmath.py  ──  pure geometry, used by everyone

   offline / on-demand, never in the loop:
        datasrc/  ──  fetch FAA CIFP + NASR for a cycle, cache, write manifest
                      navdata.py loads from this cache
```

The loop: drain IFR-1 events → feed `gns530` → step motion source → recompute
`instruments` from ownship + active nav source → `render`. No threads except
optional UDP receivers (`xplane_feed`, `foreflight_discovery`), the opt-in
`wx_auto` refresh, and one-shot plate downloads. **No network in the loop** — data
fetching is a separate CLI step.

---

## 3. Module map

| Module | Responsibility | Depends on | Status |
|---|---|---|---|
| `ifr1.py` | HID open/read/write for the IFR-1. `normalize_frame` → canonical frame (report-id kept at [0]); `Layout` holds byte offsets; decodes to `State` / edge-triggered `Event`. LED output. **Long-press events**: the device only pushes a report on a state CHANGE, so `IFR1.poll()` times a held button off the wall clock (`_press_time`, checked every call, not just on new frames) and fires one synthetic `Event.long_press` once a button crosses `LONG_PRESS_S` (0.6 s) — `main.route_event` wires `CLR`-hold → Default NAV (FMS mode) and COM `SWAP`-hold → 121.500 emergency. `__main__`: `raw` (diagnostic) / `explore`. | `hid` | **done — protocol confirmed on real hardware (Windows); 47 tests (logic + 23 captured frames + long-press timing)** |
| `navmath.py` | Pure functions: great-circle distance/bearing, destination, cross-track / along-track, radial-DME fixes, radial intersection, wind triangle, turn radius / anticipation, hold-entry sector, angle helpers. No I/O, stdlib only. | stdlib `math` | **done (67 tests)** |
| `datasrc/airac.py` | AIRAC cycle ↔ date math. `current_cycle(on)`, `cycle_from_ident("2610")`, `cycle_from_date`, next/prev, `contains`, `days_until_expiry`, `is_expired`. Handles 13- and 14-cycle years. Pure, no I/O. | stdlib `datetime` | **done (67 tests)** |
| `datasrc/faa.py` | Resolve per-cycle FAA URLs (CIFP candidate names; NASR by scraping the landing page; `artcc`/`airspace` are date-stamped directly). Fetch CIFP (`FAACIFP18`) + NASR CSVs into `data/faa/<ident>/`, sha256, write `manifest.json`, zip-slip guard. Two opt-in kinds (never in the default `cifp,nasr`, F62): `artcc` (`AFF.txt` -> `artcc.json` via `datasrc/aff.py`) and `airspace` (Class Airspace shapefile -> `airspace.json` via `datasrc/shp.py`, ~150 MB download). CLI: `status` / `update [--cycle] [--kinds] [--force]` / `list`. HTTP behind `_http_get*` for test stubbing. | `airac`, stdlib `urllib`/`zipfile` | **done (19 tests, live-verified)** |
| `datasrc/aff.py` | Stdlib regex parser for `AFF.txt` (ARTCC RCAG ground-station sites + VHF frequencies) - anchor-based, not column-sliced (no documented field widths). | stdlib `re` | **done (F62)** |
| `datasrc/shp.py` | Stdlib ESRI Shapefile (.shp/.dbf) reader (Polygon/PolygonZ only) + an iterative Douglas-Peucker simplifier, so the FAA's Class Airspace shapefile doesn't need pyshp/shapely. `extract_class_airspace` keeps Class B/C/D, drops Class E. | stdlib `struct` | **done (F62)** |
| `navdata/` | Load a nav database into memory. `model.py` (loader-agnostic types: `Waypoint`/`VhfNavaid`/`NdbNavaid`/`Runway`/`Airport`/`LegType`/`ProcedureLeg`/`Procedure`/`AirwayPoint`/`Airway`/`CenterSite`/`Fss`/`Airspace`/`NavDatabase` with `find`/`nearest_*`), `arinc424.py` (ARINC 424-18 field parsers), `cifp.py` (parse `FAACIFP18` — sections D VOR/DME, DB NDB, EA/PC waypoints, PA airports, PG runways, **PI airport localizers** with course + runway, PD/PE/PF procedures, ER airways), `nasr.py` (merge `FRQ.csv` comm frequencies + `APT_RWY.csv` surface/lighting + `FRQ.csv` RCO rows onto airports/`db.fss` + `FRQ.csv` "CLASS B"/"CLASS C" rows and each airport's own tower onto `db.airspace_controlling`, F64), `__init__.load()` (also reads the opt-in `artcc.json`/`airspace.json` into `db.centers`/`db.airspaces`, F62). **Sole source: FAA CIFP + NASR** — no X-Plane fallback (`navdata/xplane.py` removed 2026-09-11, see §5.2); `load()` raises `FileNotFoundError` with the fix-it command if no cycle is cached. `load()` **pickle-caches the parsed DB** to `data/faa/<cycle>/navdb-<hash>.pkl` (keyed on CIFP size+mtime + `comms`/`areas` + schema version, currently 7) → ~2 s cold, ~0.7 s warm; procedure legs stay **lazy** and are not pickled. | `navmath`, `datasrc` | **DONE — CIFP + NASR comm merge + nearest-N + DB cache. Follow-ups (transitions split, VOR-only filter) parked in WORKING.md.** |
| `faa2xp/` | Offline CLI: back-port the cached FAA CIFP into an X-Plane 12 install's `Custom Data/` (`extract.py` CIFP -> X-Plane rows, `merge.py` format + merge over default `earth_*.dat`, `install.py` reversible install/restore with manifest). Never imported by the runtime loop. See §5.4. |
| `batc/` | Offline-of-the-loop web app (`python -m batc`): plans a flight and serves it to **BeyondATC** in SimBrief's JSON shape. `route.py` (form -> checked `Plan`: SID/STAR/airway expansion on `navdata`, profile + times on `navmath`/`wmm`), `weather.py` (`datasrc.wx` cache for METAR/TAF; nearest-forecast-point `WindsAloftProfile` per route point), `mora.py` (CIFP grid MORA, section A.S), `ofp.py` + `ofp_skeleton.json` (SimBrief-shaped reply, `.fms` export), `server.py` + `index.html` (localhost UI/API; can launch `main.py` on the planned route), `link.ps1` (temporary hosts/cert redirect). Never imported by the runtime loop. See §5.5. | `navdata`, `navmath`, `wmm`, `windsaloft`, `datasrc.wx`, `wx_auto` | **done (39 tests)** |
| `gpsnav.py` | **The trainer's core** — the variant-independent GPS/RNAV navigator. `FlightPlan` (append/insert/delete/activate-leg), `DirectTo` (frozen course; resumes into the plan if the target is on it; `cancel_direct_to` re-picks the closest leg), auto waypoint sequencing w/ turn anticipation (capped — `tan(x/2)` blows up near a 180° reversal) → SUSP at the end **and at the MAP / manual legs**; **a hold is actually flown, not just suspended** (`_start_hold`/`_step_hold`/`_complete_hold_lap`: the AIM 5-3-9 entry via `navmath.hold_entry`, then synthetic outbound/inbound legs through the normal dtk/xtk `NavState` fields so `follow_leg`/a coupled AP fly it unmodified; a single-circuit `HF` auto-continues once re-established inbound, `HM`/`HA` repeat until a hold-aware `toggle_suspend()` arms a release at the next inbound crossing) (`PlanWaypoint.stop_here`, latched), OBS (`toggle_obs` / `nudge_obs`), CDI source GPS/VLOC, **phase-of-flight CDI full-scale** (`NavState.cdi_scale_nm`, gradual 5.0→1.0→0.30 nm slew), `NEXT DTK`/`TURN TO` staging, nav-data-expiry annunciation + message queue. `load_procedure` assembles a CIFP procedure and **synthesises a fix for every non-fix ARINC leg** (`_expand_leg`: CA/VA/FA/CD/VD/FD/FC/CR/VR/CI/VI/PI/HM/HA/FM/VM + DME/RF arcs, which are *not* synthesised: the fix ending an arc carries `arc_centre`/`arc_turn` and `update()` flies the circle - tangent DTK, off-circle XTK, arc-length DTG, F45), so a full published approach loads; it also resolves an `RW..` MAP fix to the runway threshold (`_RwyFix` / `_resolve_proc_fix`) and stages the approach frequency (`approach_freq` / `approach_ref` via `_approach_vloc_freq` — runway `ils_ident`, else the first post-FAF `recnav_ident`) for `main` to drop into VLOC standby. `update(pos, track, gs, dt=None)` → `NavState`. `PageCursor` NAV·WPT·AUX·NRST + big/small-knob (clamped) + CRSR; `handle_event` is a **page-aware dispatch** — the Select Direct-To dialog (`DirectToEntry`) is a modal overlay: ENT always confirms the typed identifier first (`DirectToEntry.confirming` → "Activate?" highlighted, knobs locked out) and a **second** ENT actually activates (`_confirm`) — per the Pilot's Guide sec.4.1, this is true even re-centring on the already-active waypoint, no single-ENT shortcut; CLR while confirming backs out to editing rather than closing the page. The Flight Plan page edits/adds/deletes waypoints in place; WPT pages type an identifier (`wpt_entry` + `lookup()`); NRST pages scroll `nearest_for_page()` — WPT/NRST ENT flies a Direct-To directly (a documented page-specific shortcut, separate from the DCT-key dialog above). Each `PlanWaypoint` carries `proc_kind`/`proc_ident` (`""` for a plain enroute fix) marking which loaded procedure, if any, it belongs to — `load_procedure` tags every leg it adds and, loading a second procedure of a kind already present, first calls `remove_procedure(kind)` (Pilot's Guide p.56-57: Select Approach?/Arrival?/Departure? "replace the current ... with a new selection" — legs don't stack). CLR on the Flight Plan page no longer deletes on the spot: it opens a `_remove_confirm` modal (`REMOVE WAYPOINT`, p.49; or, on a row belonging to a loaded procedure, `REMOVE <procedure>` — CLR on any of that procedure's legs removes the whole thing, standing in for the title-row shortcut on p.59) — ENT on "Yes?" applies it, CLR cancels with nothing changed (F67). The **PROC key** opens a second modal overlay, `ProcSelect` (`begin_proc_select` / `_proc_event`): a MENU → PROC → TRANS → **LOADACT** wizard (Pilot's Guide sec.5 p.61 step 5: "highlight 'Load?' or 'Activate?' (approaches only) and press ENT" - `_proc_begin_loadact`) that ends in `load_procedure` (VECTORS = final segment only) and, for "Activate?", an immediate `_activate_approach` in the same pass rather than a separate PROC-menu round trip; **Activate Approach / Vectors-To-Final** remain available from the MENU step too, for re-activating something already loaded (F34) — reactivating one **already being flown**, before its MAP, instead opens a `_restart_confirm` modal (`RESTART APPROACH`, p.62) rather than silently resetting progress; past the MAP, or before first activation, it proceeds unconfirmed exactly as before (F67). The **MNU key** opens a third modal overlay, `FplMenu`, on the Flight Plan / Flight Plan Catalog pages: **Invert Flight Plan** (`invert_flight_plan` — reverses waypoint order, reactivates leg 1), **Copy Flight Plan** (stores the active plan, or a selected catalog entry, into the first empty catalog slot), **Sort Catalog** (`catalog_sort` — alphabetizes by comment, empties packed last), **Delete Flight Plan** (clears the active plan, or a catalog slot), and — only for a kind of procedure currently loaded — **Remove Approach/Arrival/Departure** (p.58, opens the same `_remove_confirm` modal as the CLR shortcut, via `remove_procedure`). The **Flight Plan Catalog** page (`fpl_catalog`, 19 stored plans = FPL 01-19; FPL 00 is always the active `self.fpl`) lists each slot's `FlightPlan.comment` (auto "ORIGIN/DEST", or `catalog_set_comment`) + waypoint count; cursor-on ENT recalls a slot as the active plan and jumps to Flight Plan, CLR deletes it in place (`catalog_store`/`catalog_store_first_empty`/`catalog_load`/`catalog_delete`). `crossfill(other)` copies the active plan to another `GpsNav` instance (no live 2nd FMS unit in `main.World` yet). The **VNAV page** (`VnavProfile`/`VnavStatus`, ALT bezel key → `PageCursor.go_to_vnav`) programs a target fix/altitude/descent-angle picked from the remaining flight plan (cursor-on outer = field, inner = value); `vnav_status(alt_ft)` reports distance-to-target, top-of-descent distance and vertical deviation once armed — deliberately decoupled from `update()`/`NavState` (altitude isn't otherwise part of this core's state) so no existing caller's signature changed. The **Charts page** (`chart_airport_sel`/`chart_sel`) tracks browse position only — no I/O in this pure core; ENT there is intercepted in `main.route_event` (`_open_selected_chart`) before `handle_event` even sees it, since opening a PDF is real file I/O, not avionics state. `Variant` + `VARIANT_530` / `VARIANT_430`. | `navmath`, `navdata`, `ifr1` | **done — core + 115 tests (108 gns530 scenario + 7 gpsnav)** |
| `gns530.py` / `gns430.py` | Thin views over `gpsnav.GpsNav`: `class Gns530(GpsNav)` binds `VARIANT_530`, `class Gns430(GpsNav)` binds `VARIANT_430`; `class Gns530W(GpsNav)` binds `VARIANT_530W` (the WAAS 530W: `Variant.waas` is a capability flag - LPV/L-VNAV `glidepath()`, level-of-service annunciations, 2 nm enroute / angular approach CDI scaling - not a fork of the state machine; path-point data from `navdata.cifp`); each re-exports the shared types so `from gns530 import …` keeps working. **No avionics logic** — the state machine does not fork; only the display (screen height, visible-row count, faceplate art) differs. | `gpsnav` | **done (M8)** |
| `radios.py` | `ComRadio` (+ `set_emergency` 121.5) / `NavReceiver` (active+standby, split MHz/kHz knob tuning, swap, per-receiver OBS) / `Transponder` (octal digits + `cursor`/`move_cursor` + mode + `ident()`) / `RadioStack`. `NavReceiver.resolve(db, pos, alt_ft)` re-evaluates reception as the aircraft moves: a **VOR/DME** is usable inside its **altitude-dependent service volume** (`_navaid_range_nm` — terminal 25, low 40, high 40/100/130 nm by the ARINC class char) capped by radio line of sight; a **localizer is directional** (`_localizer_receivable` — ≤25 nm and within ±35° of the runway centreline, front *or* back). The locked station is held with hysteresis until it drops out of range or a decisively closer co-frequency station appears, so the receiver **times out when you leave a service volume and picks up a new emitter when you fly into one**, without flicker. LOC course + glideslope come from the CIFP section P·I record; geometric runway pairing is the fallback. A P·I localizer course is **magnetic** and doesn't carry its own `magvar_deg`, so `_bind` converts it with the **airport's** published station declination (`Airport.magvar_deg`) — not a smooth WMM value, and not zero (an earlier shortcut that put the CDI persistently off-centre by several degrees). **VLOC Morse ident**: `morse_pattern`/`morse_is_keyed(ident, t)` — a pure dot-dash timeline (dot=1 unit/dash=3/gaps per ITU timing, FAA keying per F81; `ident_slot` leaves out the DME's period); `render._ident_dot` samples it each frame to blink an indicator beside the station ident, and `ident_audio.py` plays it. `AudioPanel` holds what is heard and how loud (COM1/2, NAV1/2). Pure, no I/O. | `navmath`, `navdata` | **done (25 tests)** |
| `ident_audio.py` | The NAV1/NAV2 Morse ident as sound: `render_ident` builds 1020 Hz samples (stdlib), `IdentAudio.update(t, radios)` plays each sending on a mixer channel per receiver. `t` is real time (`Scene.ident_t`), never the warped session clock. Optional: no sound device, no sound. | `radios`, pygame mixer | **done (7 tests)** |
| `autopilot.py` | `Autopilot` - an **S-TEC Fifty Five X** style (rate-based) state machine. Lateral OFF/LVL(wings level)/HDG/NAV/APR/REV, vertical OFF/VS/ALT/GS. NAV & APR arm->capture on needle-alive; **GPSS** roll-steering modifier; **REV** = back-course; VS/ALT knob; altitude-selector preselect capture; TRIM annunciator. `update(nav, own, magvar, vloc_*, gs_*)` -> `Commands` for `SimModel`. Pure. | `navmath` | **done (18 tests)** |
| `instruments.py` | Pure CDI/HSI/bearing-pointer/DME/marker math + `compute_panel(own, nav_state, nav1/nav2/adf, phase, markers)` -> `Panel`. GPS CDI is linear — full-scale from `NavState.cdi_scale_nm` when set (gpsnav's gradual 5/1/0.30 nm slew), else the `GPS_FULL_SCALE_NM[Phase]` table (5/1/0.30); VOR/LOC CDI is angular, derived from position vs the course line through the station (unambiguous TO/FROM in every quadrant); DME is slant range; the ASI (`six_pack`) reads **indicated** airspeed (`Ownship.ias_kt`, TAS fallback); all displayed values magnetic. `+` deflection = fly right. `gps_nav_head(nav, panel)` repackages `panel.cdi` (the same GPS-or-VLOC-switched CDI `compute_panel` already builds) into a `NavHead`, so the round NAV1 head can be drawn by the exact same `render.draw_nav_head` a real VOR/LOC receiver uses - the GNS's own CDI key genuinely re-sources what that instrument displays, not just the CDI strip on the GNS screen (F33). | `navmath`, `gns530` (NavState, duck-typed) | **done (28 tests)** |
| `sim_model.py` | `SimModel` point-mass ownship: `command(heading/altitude/tas/ias/vs)` or `follow_leg(nav_state)`. Coordinated 3 deg/s turns, capped VS (or explicit VS hold), speed lag, vector wind solve -> `Ownship` (pos/heading/track/gs/tas/**ias**/alt/vs/bank/**pitch/turn_rate/slip**). A held **IAS set-point** (the trainer's pseudo speed manager — no throttle model) drives `target_tas` from the current altitude via `tas_from_ias` (ISA `density_ratio`), so a constant-IAS climb reads rising TAS/GS; an explicit `tas=` cancels it. `ias_from_tas` gives the ASI reading. **`winds_aloft`** (a `windsaloft.WindsAloftProfile`, optional) overrides the uniform `wind_from`/`wind_kt` — `_wind_solve`/`follow_leg`/the IAS-hold TAS conversion all read it at the current altitude; `set_wind()` clears it (one wind source wins, like `target_tas` vs `target_ias`). `density_ratio(altitude_ft, oat_c=None)` scales sigma by ISA-standard vs actual absolute temperature when an OAT is given, so a profile's temperature changes TAS for a held IAS, not just groundspeed. Fallback when no X-Plane feed. | `navmath`, `windsaloft` | **done (21 tests)** |
| `windsaloft.py` | Pure: `WindLevel`/`WindsAloftProfile` — an altitude-sorted table of wind (dir/kt) + optional temperature (C), interpolated by `wind_at(alt_ft)`/`temp_at(alt_ft)` (direction blended via vector components so it crosses the short way through north; holds the nearest level's value outside the table, no extrapolation). `parse_cli` reads the `--winds-aloft "ALT:DIR/SPD[/TEMPC] ..."` format; `from_fd_levels` bridges a `datasrc.wx` FD decode. | stdlib `math` | **done (14 tests)** |
| `datasrc/wx.py` | Live weather: fetch + cache METAR/TAF (NWS Aviation Weather Center JSON API) and an hourly winds/temps-aloft **point forecast per station**. The NWS retired the coded FB/FD winds-aloft tables for CONUS/AK/HI on 2026-11-03 with the NAM (SCN 26-47) and AWC's suggested replacement (GFA) has no API, so winds aloft come from Open-Meteo's `/v1/gfs` endpoint (NOAA HRRR/GFS on 20 pressure levels: wind, temperature, geopotential height), and `model_to_fb_levels` interpolates them (u/v components) to the FB altitudes: by geopotential height below 18 000 ft, by ISA pressure altitude (flight levels) from FL180 up, dropping levels within 1500 ft of the ground. `fetch_and_cache_winds_aloft(root, station, lat, lon)` caches 24 hourly forecasts under `windtemp/<STATION>_latest.json`; `load_winds_aloft_profile(root, station, on=)` returns the hour nearest `on` as a `windsaloft.WindsAloftProfile` (a legacy FD-region cache file reads as nothing cached). The CLI resolves a station's position from the cached nav data (`resolve_station_position`) unless `--lat/--lon` are given. `decode_fd_text`/`decode_fd_group` remain as a legacy FD text decoder; nothing fetches FD text any more. Time-sensitive, not AIRAC-cycled: each fetch writes a dated file plus a `<key>_latest.json` pointer under `data/wx/`, with a staleness check instead of a hard expiry. METAR/TAF are cached **per station** so `load_metar(root, ident)` / `load_taf(root, ident)` can address any one independently. `fetch_and_cache_metar`/`_taf`/`_winds_aloft` are the shared fetch+cache entry points used by the CLI and by `wx_auto.WxAutoUpdater` (whose `winds_station` callable supplies `(ident, lat, lon)` from `main._wx_station_point`). HTTP behind `_http_get_text` for test stubbing. CLI: `metar IDENT...` / `taf IDENT...` / `winds-aloft STATION [--lat --lon --model]` / `status`. | `windsaloft`, `navdata` (CLI station lookup only), stdlib `urllib`/`json` | **done — METAR/TAF live-verified; Open-Meteo winds path unit-tested against synthetic responses** |
| `datasrc/dtpp.py` | Approach plates: fetch + cache the d-TPP chart index (`d-TPP_Metafile.xml`, `parse_metafile` -> `ChartRecord` list, pickle-cached alongside the raw XML since parsing ~16 MB / ~24k records isn't free) and individual plate PDFs on demand (`fetch_and_cache_chart` — cycle-scoped plates never change once published, so a cached one is never re-fetched). `charts_for_airport(records, ident)` matches the FAA LID the metafile uses against an ICAO ident by trying both with and without a leading "K". `open_with_os_default` hands a cached PDF to the OS's own viewer (`os.startfile` / `open` / `xdg-open`) — nothing here renders a PDF. CLI: `update-index` / `list IDENT` / `fetch IDENT SELECTOR` / `open IDENT SELECTOR` (selector = list-number or a case-insensitive chart-name substring). HTTP behind `_http_get` for test stubbing, same convention as the rest of `datasrc/`. | stdlib `urllib`/`xml.etree`/`pickle`/`subprocess` | **done (21 tests) — live-verified against real aeronav.faa.gov data (24 231 real chart records parsed, a real KLNS ILS plate PDF fetched and confirmed `%PDF-1.4`)** |
| `wx_auto.py` | Opt-in (`--wx-auto-refresh`) background weather refresh. `WxAutoUpdater` runs `datasrc.wx.fetch_and_cache_*` in its own daemon thread on a per-product schedule (`METAR_REFRESH_S` 20 min, `TAF_REFRESH_S`/`WINDS_ALOFT_REFRESH_S` 60 min — all overridable, floored at 60 s), re-deriving the station list (`stations()`, typically `GpsNav.wx_station_idents`) and region (`region()`) each cycle rather than freezing them at construction. Fetches once immediately on `start()`; a fetch failure is recorded (`last_metar_error` etc.) and retried next cycle, never raised. Scheduling (`poll_once(now=...)`) is separated from the thread loop (`_run`) so it's testable without real threads or sleeps. `on_winds_aloft` callback lets `main.World` re-apply a freshly-fetched winds-aloft profile to `SimModel` after each successful region fetch. | `datasrc.wx`, stdlib `threading` | **done (13 tests) — live-verified against a real METAR/TAF fetch** |
| `xplane_feed.py` | Optional live ownship from X-Plane. `build_rref_request` / `parse_rref_response` are pure `RREF`-protocol codecs; `feed_state_from_values` -> `FeedState` (same attrs/units as `sim_model.Ownship`). `XPlaneFeed` binds a UDP socket, subscribes to 11 position datarefs, `poll()` drains packets, `.alive` / `.state` gate on freshness (`stale_after_s`). `--xplane-feed`; `main.World` swaps motion source per-tick and syncs the fallback sim so a dropout doesn't teleport. | stdlib `socket`/`struct`, `navmath` | **done (9 tests + loopback)** |
| `xplane_drive.py` | Optional: the trainer flies X-Plane's aircraft (`--xplane-drive`), so BeyondATC's own X-Plane plugin follows this flight. Pure encoders `build_vehx` / `build_dref` / `build_cmnd` / `velocity_vector`; `SyncChannel` is the two-way "last change wins" rule for COM1/2, the audio panel (`RadioStack.audio`: mic, listen, volumes), transponder and baro; `XPlaneDriver` is the socket (`engage` / `send` / `release` / `sync_radios`). `World.toggle_xplane_drive` (F12) swaps between following (`xplane_feed`) and driving. |
| `flightlog.py` | Text record of each windowed run in `data/logs/flights/` (newest 30 kept; `--no-flight-log`): a line when the flying mode, autopilot, CDI, leg, knobs or messages change, plus the position every 30 s. `snapshot(world, frame)` is the pure part; `FlightLog.sample` runs once per real frame and never raises. | main | **done** |
| `gdl90_out.py` | Broadcast ownship as GDL90 over UDP:4000 for a tablet EFB (ForeFlight / Garmin Pilot). Pure encoders: `crc16` (CRC-16-CCITT), `frame_message` (`0x7E` framing + `0x7D` stuffing), `heartbeat` (0x00), `ownship_report` (0x0A), `ownship_geo_altitude` (0x0B), `foreflight_id` (0x65/00). `GDL90Sender.send(own)` rate-limits internally; `.addr` is a plain mutable `(host, port)` tuple, which is all `main._apply_ff_discovery` needs to retarget it live. `--gdl90` (off by default; X-Plane emits this natively). | stdlib `socket`/`struct` | **done (10 tests, CRC vs spec example)** |
| `foreflight_discovery.py` | Listens for ForeFlight's *own* UDP broadcast on port 63093 (`{"App":"ForeFlight","GDL90":{"port":4000}}` every ~5 s — the opposite direction from `gdl90_out.py`'s traffic; see the [GDL 90 Extended spec](https://www.foreflight.com/connect/spec/), "ForeFlight Broadcast"). `parse_discovery` is pure decode; `ForeFlightListener` is a non-blocking socket wrapper (same shape as `xplane_feed.py`'s RREF listener) tracking every device currently broadcasting, keyed by source IP, with `.primary` = most-recently-heard, `.devices` = all fresh ones. `main.py`'s `--gdl90-discover` (implies `--gdl90`) starts one and calls `_apply_ff_discovery` each tick to retarget `GDL90Sender.addr` to a discovered device's unicast `(ip, gdl90_port)`, falling back to the original broadcast address once the device goes stale (`stale_after_s`, default 15 s — a few missed ~5 s broadcasts). Nothing here sends anything; it only tells `main.py` where to aim. | stdlib `socket`/`json` | **done (13 tests incl. a loopback integration)** |
| `config.py` | Optional `octavi.toml` / `octavi.json` (cwd or `~/.config/octavi-ifr-trainer/`, or `--config PATH`). `DEFAULTS < file < CLI` via `merge()`; keys mirror the long flags. `main.parse_args` sets `argparse.SUPPRESS` defaults so only user-passed flags win. | stdlib `tomllib`/`json` | **done (7 tests)** |
| `wmm.py` | World Magnetic Model 2025 declination for ownship magvar. `WmmModel.from_cof` parses the vendored `assets/wmm/WMM2025.COF`; `field()` is the degree/order-12 spherical-harmonic synthesis (NOAA's public-domain method); `declination()` returns degrees **east-positive**. `main._local_magvar` prefers it, nearest-navaid declination is the fallback. Matches NOAA's test table to < 0.01 deg. | stdlib `math`, WMM2025.COF | **done (103 tests vs NOAA reference)** |
| `photo_panel.py` | The `n7153w` layout: a straightened photo as background with every moving part drawn over it. All geometry is in one 3168x1344 master frame (`DIALS`, `SCREENS`, ...), scaled once per window size; dials are drawn at 2x and smoothed down. Art comes from `data/panels/n7153w/` (local, gitignored) then `assets/panels/n7153w/`, all optional. `Renderer._n7153w_layout` drives it and draws the GNS through `_gns_screen`, the faceplate-free part of `_gns_unit`. | `pygame-ce`, `navmath` | **done** |
| `photo_controls.py` | Mouse control of the `n7153w` layout: `CONTROLS` (button and knob areas in the master frame), and `PhotoControls`, which turns clicks, holds and wheel notches into the same calls the keyboard and IFR-1 make. Also the hover outline and tooltip, audio-panel lamps, the three timers, and squawk entry. `main._photo_controls` hands it the actions that live in `main.py`. | `pygame-ce`, `ifr1` | **done** |
| `render.py` | Immediate-mode pygame-ce drawing, headless-safe. Bundled B612 Mono / DSEG7 fonts (`_load_font`, `Renderer.lcd`); GNS 530 faceplate SVG bezel (`_load_bezel`). `Renderer.draw(Scene)` branches on `Scene.layout`: **"gps"** = GNS bezel (530 or 430 faceplate SVG) + screen with page bodies (Default NAV, Flight Plan w/ per-leg DTK/DIS + procedure tags + in-place editing, **Flight Plan Catalog** (`_draw_fpl_catalog`), **VNAV** (`_draw_vnav_page`), an **in-screen Map** page (`_map` takes an optional `rect` so the same track-up drawing renders small inside the screen, not just beside the bezel), **WPT** identifier lookup, **NRST** nearest lists, **AUX** (`_draw_aux_page`: Trip Planning distance/ETE, Utility flight timer + GS/TAS/ALT, Setup unit/CDI-source/baro, Nav Data cycle/expiry/counts, **Weather** — `_draw_aux_weather` shows raw METAR/TAF for the flight plan's airports (`GpsNav.wx_station_idents`, outer-knob-scrolled `wx_sel`), word-wrapped (`Renderer._wrap`, pixel-measured) and read from `datasrc.wx`'s local cache via `Renderer._wx_read`, memoised ~5 s against `Scene.t` so the page isn't re-reading JSON every frame), **Charts** — `_draw_aux_charts` lists `datasrc.dtpp` plates for the same airport list, outer-knob airport / inner-knob chart (`chart_airport_sel`/`chart_sel`); the chart index is loaded once and held on the `Renderer` instance (`_dtpp_charts_for`/`self._dtpp_index`) since it covers every US airport and re-parsing it every frame would be a real cost, unlike the small per-station Weather reads; `ENT` doesn't open anything here (that's `main._open_selected_chart`'s job — real file I/O, kept out of the draw call and off gpsnav.py), active-leg marker, OBS course, `NEXT DTK`/`TURN TO` advisory, Message page, **Select Direct-To page** (`_direct_to_page` — identifier cells dim + lose the cursor once `DirectToEntry.confirming`, amber "Activate?" appears lower-right per Pilot's Guide Fig.4-3, hint line switches ENT=confirm -> ENT=activate/CLR=back), **PROC selector** (`_proc_page`), **MNU pop-up** (`_fpl_menu_page`)) + CDI strip (numeric full-scale) + FPL strip + track-up moving map (MAP-X / hold-ring / FAF-dot symbols) + HSI/DME/marker panel; **"steam"** = a large six-pack (left) + NAV1-over-NAV2 stacked at the exact six-pack gauge diameter (right; `draw_nav_head` — a classic round VOR needle via `_vor_cdi_face` (rotating card, centre CDI needle, TO/FROM triangle, OFF flag), GS diamond, right-hand info column; `draw_hsi_head` as the NAV1 `H`-key alt; ASI carries a cyan **IAS set-point bug** when managed) + full-width `draw_radio_strip` + `draw_ap_panel` (**S-TEC 55X** programmer, + `IAS SET`) beneath it. NAV1 in both layouts is picked by `Renderer._nav1_view` per `nav.cdi_source` — `instruments.gps_nav_head` (GPS) or the tuned receiver (VLOC), `source_kind` telling `draw_nav_head` to relabel "OBS"/"DME" -> "DTK"/"DIS" and skip the ident-blink dot for GPS (F33); NAV2 is the raw receiver single-unit; with `--dual` `Renderer._nav2_view` slaves it to FMS2 the same way (`World._panel2` -> `Frame.panel2`/`Scene.panel2`, F35). Single-unit `stack` also draws a COM2/NAV2 tuning panel (`_stack_radio2`, `radio:*` hit keys) where a second GNS would sit. NAV heads and the radio strip both blink a `_ident_dot` in time with `radios.morse_is_keyed`, driven by a new `Scene.t` / `World.t` elapsed-seconds field. `Scene.time_warp` drives an amber `WARP nx` annunciator (top strip) whenever sim speed is above 1x. **"stack"** = `_stack_layout` — one-page IFR panel, mouse-driven, see §8. | `pygame-ce`, `navmath`, `datasrc.wx`, `datasrc.dtpp`, `pypdfium2` (stack PLATE tab only) | **done (render/main 101 tests, headless)** |
| `main.py` | `parse_args` -> `config.merge` -> `Config`; `World` (nav db + `Gns530`/`Gns430` per `--unit` + `SimModel` + optional `XPlaneFeed` + `RadioStack` + `Autopilot`; `show_msg` / `baro_inhg` UI state) with `tick(dt) -> Frame` (feed drives motion when alive, else the sim); `route_event` dispatches IFR-1 events by mode selector — **FMS1/2 remaps the AP row to GNS bezel keys** (`_FMS_BEZEL`); in COM1/COM2/NAV1/NAV2/XPDR the **KNOB press toggles a latched shift** (`World.shift_latched`, cleared on a mode-selector change; a `SHIFT <fn>` hint renders + the active radio's standby freq turns amber) that repurposes the knobs (COM1 heading bug, COM2 altimeter, NAV OBS/CRS card, XPDR mode); SWAP is flip-flop only, and in XPDR fires IDENT; AP mode outer/inner = ALT preselect / VS target, and **shift-latched inner = IAS set-point** (`World.set_ias_target` -> `sim.command(ias=)`; `,`/`.` keys too). `World._panel` feeds the tuned NAV receivers to `compute_panel` only while the CDI source is VLOC, so the FMS CDI key's toggle drives the HSI from the NAV1 course. `--approach "ICAO IDENT [TRANS]"` loads a CIFP approach at start-up and stages its frequency to VLOC standby; `World._auto_vloc` then activates it near the FAF **only when nobody is at the controls** (`gps_follow` and the autopilot off) and auto-switches the CDI GPS→VLOC once it's being received — the GNS 530W behaviour. With the autopilot flying the approach (APR/GS) the pilot must press SWAP themselves, same as the real unit, so a one-shot `TUNE VLOC ###.### (ident)` message reminds them near the FAF instead of APR/GS silently never capturing. In FMS mode the **VS key opens the PROC selector** (`_fms_bezel` "PROC" → `gns.begin_proc_select`; keyboard `R`), which then owns every FMS key until it closes, and the **ALT key opens the VNAV page** (`gns.cursor.go_to_vnav`). `route_event` also reads `Event.long_press`: `CLR`-hold → Default NAV in FMS mode, COM `SWAP`-hold → the 121.500 emergency channel (F8/F9's real trigger; keyboard `Home`/`F11` stay as a no-hardware fallback). `World.t` (elapsed session seconds, advanced in `tick`) drives the VLOC ident blink and the AUX/Utility flight timer. `World._check_ground_contact` runs after every physics step (built-in flight model only, not an X-Plane feed): once altitude reaches the nearest airport's field elevation (the trainer's only source of "ground" - no general terrain database), it checks every runway for containment (`navmath.point_on_runway`), sets `ground_status` to `LANDED`/`CRASHED` and `paused = True`, and `tick()` skips `sim.step()` from then on - `render.py` draws a full-screen banner over whatever layout is active. `--wx-auto-refresh` starts a `wx_auto.WxAutoUpdater` in `World.__init__` (stations = `gns.wx_station_idents`, winds_station = `--wx-station`'s `(ident, lat, lon)` from `_wx_station_point` if given) and `run()` stops it on exit alongside the device/feed/GDL90 cleanup; `World._reload_cached_winds_aloft` is its `on_winds_aloft` callback, re-applying a freshly-fetched profile to `SimModel` — only when the active profile itself came from `--wx-station` (`World._wx_from_cache`), never overriding a hand-typed `--winds-aloft`. **Time warp** (`TIME_WARP_LEVELS = (1, 5, 10, 20)`, keys `1`-`4`, `--time-warp` for the starting speed): `run()`'s loop calls `w.tick(dt)` N times per rendered frame (N = the warp level) instead of once with an N-times-larger `dt`, so every dt-sensitive threshold in `sim_model`/`autopilot`/`gpsnav` sees the same real-time step it would at 1x — rendering/LEDs/nearby-airport refresh still run once per real frame off the last sub-tick's `Frame`; `Scene.time_warp` drives an amber `WARP nx` annunciator. Inert while `--xplane-feed` is connected (not special-cased — `World.tick` already ignores `dt` for kinematics whenever a feed is live). `run` owns the ~30 Hz loop, writes AP-row LEDs, feeds `GDL90Sender` when `--gdl90`. `--gdl90-discover` starts a `foreflight_discovery.ForeFlightListener`; each tick `_apply_ff_discovery` (a plain, directly testable function - no sockets/pygame needed to exercise it) retargets `GDL90Sender.addr` to whatever device is currently `.primary`, falling back to the original broadcast address once it goes stale. `route_event` intercepts ENT on the AUX Charts page (`_open_selected_chart`) before handing off to `gns.handle_event` — fetches the selected `datasrc.dtpp` plate (if not cached) and hands it to the OS's PDF viewer, on a one-shot background thread so a slow download can't stall the loop; progress/errors surface as `GpsNav.messages`, not a return value. `run` also keeps ownship magvar fresh via `wmm`. **`stack` layout**: `run()`
resizes the window (`render.STACK_W/STACK_H`) on entering/leaving it and
routes `pygame.MOUSEBUTTONDOWN` to `_on_stack_click` while it's active (see
§8); `_open_stack_plate` is the PLATE tab's off-thread fetch+rasterize.
Flags: `--config --unit --layout --xplane-feed --xplane-drive --xplane-host --gdl90 --gdl90-host/-port --gdl90-discover --headless --no-flight-log --time-warp --wx-auto-refresh --wx-metar-minutes --wx-taf-minutes --wx-winds-aloft-minutes` (+ the earlier plan/approach/wind/winds-aloft/wx-station (`--wx-region` is accepted but obsolete)/tas/altitude/no-device/manual). `cli()` is the `octavi-trainer` entry point. | all | **done** |
| `scoring.py` | Pure session-scoring accumulator. `ScoreTracker.sample(nav, own, panel, nav_head, alt_target)` one snapshot/loop; `.summary()` → `ScoreSummary` (xtk / CDI / glideslope RMS + max, TKE RMS, needle-peg count, altitude-vs-selected RMS, a 0-100 score + A-F grade against ¾-scale ACS tolerances). Only `LEG` / `DTO` samples score. `main.World.tick` feeds it; `run` prints `.lines()` on exit. | stdlib `math` | **done (6 tests)** |
| `pyproject.toml` | setuptools packaging: `octavi-trainer = main:cli` console script, `pygame-ce` runtime dep, `device` (hidapi) + `dev` (pytest) extras, pytest config. Editable install (`pip install -e .`) is the supported mode (assets resolve via `__file__`). | setuptools | **done** |
| `tests/` | pytest. `navmath`, `airac`, `navdata` parsers get real coverage; `gpsnav` / `instruments` / `sim_model` get scenario + sign-convention tests; `wmm` is checked against NOAA's published table; `gdl90` CRC against the spec example. `faa.py`/`wx.py` network calls are mocked; CIFP tests use verbatim public-domain record lines as fixtures. | `pytest` | over 1,000 passing; `pytest --co -q` lists the count per file |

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
- **No blocking I/O in the loop.** HID reads are non-blocking; UDP is threaded;
  FAA downloads happen only in the `datasrc` CLI.

---

## 5. Navigation data

### 5.1 Primary source — FAA digital products (public domain, US only)

Fetched by `datasrc/faa.py` into `data/faa/<cycle>/`, then loaded by `navdata.py`.

| Product | Gives us | Format |
|---|---|---|
| **CIFP** `FAACIFP18` | Instrument procedures (APPCH/SID/STAR), enroute airways, VHF/NDB navaids, waypoints, runway coding | one ARINC 424-18 fixed-width file |
| **28 Day NASR Subscription** | Comm frequencies (`navdata/nasr.py` merges TWR/GND/ATIS/CLNC/APP/DEP/CTAF/UNICOM onto `Airport.comms`); `APT_BASE` FAA↔ICAO crosswalk. Navaid freq/magvar cross-check still TODO. | CSV bundle (`FRQ.csv`, `APT_BASE.csv`, `NAV_BASE.csv`, `ILS_BASE.csv`, …) |
| **d-TPP** | Approach plate PDFs (`aeronav.faa.gov/d-tpp/<cycle>/<pdf_name>`, fetched individually - no bulk archive) + the chart index `d-TPP_Metafile.xml` (`.../xml_data/`, ~16 MB, per-chart `chart_code`/`chart_name`/`useraction` Added-Changed-Deleted flag/`pdf_name`) - **done 2026-09-11**, `datasrc/dtpp.py` | PDF + XML |

Both core products are US-Government public domain: we may cache, convert, and
redistribute them. Published every 28 days with explicit effective/expiration
dates. Download entry points (resolved per cycle in code):

- CIFP: <https://www.faa.gov/air_traffic/flight_info/aeronav/digital_products/cifp/download/>
- NASR: `…/aero_data/NASR_Subscription/<YYYY-MM-DD>/`

### 5.2 X-Plane fallback source — REMOVED (2026-09-11)

Through 2026-09-11 `navdata/xplane.py` parsed `earth_fix.dat` + `earth_nav.dat`
(VOR/NDB only — no airports, procedures, airways) into the same `NavDatabase`,
selected by `navdata.load(xplane_dir=…)` or the `XPLANE_DIR` env var, as an
offline / non-US fallback when no FAA cycle was cached.

**Removed at the user's explicit request** ("I don't want to do the X-Plane
fallback anymore... I'd rather just have us pull from the FAA data as the
only source") — deliberately dropping non-US / fully-offline coverage rather
than staying coupled to whatever nav data a local X-Plane install happens to
have (which is also Navigraph/Jeppesen-licensed and was stamped a stale
AIRAC 2406, ~15 cycles behind the FAA cycle). `navdata.load()` now has one
code path: the cached FAA CIFP, full stop — raises `FileNotFoundError` with
the exact `datasrc.faa update` command if nothing is cached. `navdata/xplane.py`
and `tests/test_xplane.py` are deleted, not archived; git history (once this
becomes a repo) is the record if it's ever needed again. This is unrelated
to `--xplane-feed` (`xplane_feed.py`, §3 module map) — that takes live
*ownship position* from a running X-Plane over UDP and was explicitly kept;
only the *nav database* fallback was in scope for removal.

### 5.3 Validity handling

`manifest.json` records the loaded cycle + effective/expiration. `navdata.py`
exposes it; `gns530.py` shows a `NAV DATA EXPIRES mm-dd-yy` line on the AUX page
and an amber annunciation once past expiration. The app still runs on expired
data (training tool) but says so, loudly.

### 5.4 X-Plane data back-port (`faa2xp/`)

`faa2xp/` (offline CLI, never imported by the runtime loop) back-ports the FAA
CIFP into an X-Plane 12 install's `Custom Data/`, so the sim also gets current US
nav data without a Navigraph subscription. `extract.py` reads `FAACIFP18` into
X-Plane-shaped rows (reusing `navdata.cifp` line parsers); `merge.py` formats
them and merges over the pristine `Resources/default data/earth_{nav,fix,awy,hold}.dat`
(a base row is replaced only when the FAA data supplies the same ident+area+
region; everything else is kept); `install.py` copies into `Custom Data/` with a
SHA-256 manifest and backups so `restore` is exact. Per Laminar's "Navdata in
X-Plane 11 and 12" article (developer.x-plane.com), `Custom Data/earth_*.dat`
*completely replace* the base layer (default `CIFP/` included) and must all share
one cycle, so install also copies `CIFP/` and restamps `earth_mora/msa` to the
cycle; a `FAACIFP18` there then overrides terminal procedures per US airport
(and its cycle must match the layer below). Non-US procedures therefore keep the
bundled 2406 files. 2026-09-20 first attempt omitted `CIFP/` -> "No Procedures
found in 'CIFP' folder" at startup.

### 5.5 BeyondATC flight planner (`batc/`)

BeyondATC accepts IFR plans only from SimBrief, whose free tier is stuck on an old
AIRAC cycle. `batc/` plans on the same FAA cycle `faa2xp` installs into X-Plane, so the
plan, the sim and ATC agree. BeyondATC requests
`https://www.simbrief.com/api/xml.fetcher.php?json=1&userid=...` (fixed address), so
`link.ps1` points that name at 127.0.0.1 while its window is open: two marked hosts
lines plus a 2-day, non-exportable, single-name certificate, all removed on exit or by
`scripts/batc-undo.cmd`. The planner itself needs no admin rights.

- State lives in `data/batc/` (gitignored): `config.json`, `aircraft.json`,
  `flights.json`, `active-plan.json` (what the link serves), `active-info.json`,
  `link-status.json` (link heartbeat + last fetch), `link-log.txt`, `trainer.log`,
  `hosts-backup.txt` (the hosts file before the link first changed it).
- The API only answers requests whose Host (and Origin, if sent) is the planner itself.
- Live winds: a calm-wind pass lays out the route, `weather.wind_points` picks whole-degree
  points about every 100 nm with their passing times, and each is an hourly
  `datasrc.wx` point forecast cached as `windtemp/<40N077W>`. An hour more than 90 minutes
  from the passing time is not used.
- Missing data is sent as `{}` (SimBrief's "empty"), never as a plausible value.
  Not provided: NOTAMs, SIGMETs, takeoff/landing data, terrain height (sent as 0).
- An airway point with no outbound distance ends a published segment;
  `route._airway` refuses to cross it (idents repeat: V457 exists in PA and in Alaska).

---

## 6. Key decisions

| Decision | Why |
|---|---|
| Python + pygame-ce, single process | Fastest iteration on the state-machine work; rendering load is trivial at this fidelity. |
| Standalone motion model, X-Plane feed optional | Practice without launching a sim; still usable as a better 530 panel when the sim runs. |
| **FAA CIFP + NASR as the sole nav data source, US-only** | Authoritative, public-domain, AIRAC-current, free, redistributable. X-Plane's bundled data is stale (2406) and Navigraph-licensed — and, as of 2026-09-11, deliberately not a fallback either: the user didn't want the trainer coupled to whatever nav data a local X-Plane install happens to have, even as a last resort. Non-US / fully-offline coverage is a known, accepted gap rather than something worth that coupling. |
| **Data fetch is a separate CLI (`datasrc`), cached, with a manifest** | Keeps the network out of the runtime loop; gives a real validity window; makes updates explicit and reproducible. |
| `navmath` / `airac` are pure & dependency-free | Tricky math stays unit-testable in isolation; everything builds on them. |
| Spherical earth | Sub-knot error at these ranges; keeps the math readable. |
| IFR-1 byte offsets from 3rd-party script, kept behind `ifr1.py` + explorer | Single place to correct if on-hardware bytes differ. |
| **GPS state machine is one core (`gpsnav.py`), 530/430 are view configs** | The avionics logic is identical; only screen size / row count differ. Avoids a fork. |
| **Instrument faces drawn vector-native; only MIT/OFL assets vendored** | Keeps the repo permissive (see sec.7). We already vector-draw the HSI; CDI/AI/AP are the same kind of work. |
| Autopilot is a pure state machine emitting `SimModel` commands | Same test discipline as the rest; the AP can later drive an X-Plane feed instead. |
| **X-Plane feed swaps the motion source, doesn't replace it** | `World.tick` picks `feed.state` when the feed is alive, else the sim; the sim is kept synced to the last live position so a UDP dropout is seamless, not a teleport. |
| **WMM 2025 for ownship magvar; coefficient file vendored** | The `.COF` is public-domain U.S. Government data; the synthesis is NOAA's published method. Removes the "nearest VOR declination" approximation for the aircraft's own position. Nearest-navaid stays as the no-file fallback. |
| **GDL90 output is opt-in** | X-Plane already broadcasts GDL90 natively; this module matters only for the standalone `sim_model`. Off by default to avoid duplicate traffic. |
| **ForeFlight discovery retargets GDL90, doesn't replace broadcast** | `--gdl90-discover` upgrades from broadcast to direct unicast once a tablet answers, and degrades back to broadcast the moment it stops - never leaves the pilot silently un-tracked because a tablet's Wi-Fi napped. |

## 7. Instrument art / open-source assets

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
| **GNS 530 faceplate** (bezel outline, button/knob cutouts, engraved labels) | `allanglen/c172-flight-sim-panel` `parts/avionics/garmin-gns-530/faceplate.svg` | **Apache-2.0** | **bundled** `assets/instruments/garmin-gns-530/`; `render._load_bezel` recolours the laser-cut red to grey and draws it as the GPS-layout bezel; hand-drawn panel is the fallback |
| **GNS 430 faceplate** (shorter unit — same width, ~half height) | `allanglen/c172-flight-sim-panel` `parts/avionics/garmin-gns-430/faceplate.svg` | **Apache-2.0** | **bundled** `assets/instruments/garmin-gns-430/`; used when `--unit 430`, same `_load_bezel` path; `gpsnav.VARIANT_430.screen_frac` measured off a raster |
| Six-pack faces (ASI, AI, ALT, TC, HI, VSI) | `sebmatton/jQuery-Flight-Indicators` (+ ports) | **GPL-3.0** *(README says MIT; the LICENSE file is GPLv3 — LICENSE wins)* | **not vendored** — gauges drawn as vectors; provenance noted for a possible later swap |
| CDI / HSI / RMI faces; S-TEC / King bezels; radio faces | **FlightGear** (`Aircraft/Instruments-3d`) | **GPL-2.0** | visual reference only |

pygame-ce 2.5.3 loads SVG natively (`pygame.image.load_sized_svg`), so a raster
or vector face set drops in through `_load_bezel` / a sibling loader.

---

## 8. `stack` layout — one-page IFR panel

Built 2026-09-17 (see `WORKING.md`'s Done log). A fourth layout
(`--layout stack`, mockup in `docs/mockups/stack-layout-mockup.png`; `L`
cycles `gps → steam → stack → gps`, `+ dual` as a 4th stop under `--dual`)
putting everything relevant to instrument flight on one screen instead of
paging between GNS pages and separate reference material. Window resizes to
`render.STACK_W, STACK_H` (1360×860) only while it's active; the other three
layouts stay at `WIN_W, WIN_H` (1000×640). `Renderer._stack_layout` draws
three columns:

- **Left** — a tabbed reference panel, independent of the GNS units
  (`Renderer._stack_tabs` + `_stack_tab_content`): WX = METAR/TAF for any of
  the flight plan's airports, click an ident in the strip to switch station
  (reuses `_draw_aux_weather`, which now also registers a `wx:airport:N` hit
  rect per ident - the strip existed before but had no way to drive it
  without a bezel outer knob), MAP = the existing moving map (`_map`), PLATE
  = the selected approach plate rendered **inline** as a rasterized PDF, with
  its own clickable airport strip (`plate:airport:N`) and, when an airport
  has more than one cached plate, a filter-chip row (`plate:filter:CODE`,
  one per distinct `chart_code` present plus `ALL`) over a scrollable list of
  full chart names (`plate:chart:N`, 4-row window, same technique as
  `_draw_nrst_page`) rather than a bare row of `chart_code`s, which was both
  meaningless (every approach chart reads "IAP") and unbounded for a busy
  airport - `_draw_stack_plate`, SETTINGS = in-flight-adjustable trainer
  options (wind, time-warp; `_draw_stack_settings`). Below it, HDG/IAS/ALT
  autopilot **set-point** bugs (`_stack_setpoint_bugs`), shown *and* directly
  editable (click `+`/`-`) - the corresponding *actual* values are shown
  next to the HDG dial instead (see Middle), not here, so this row is
  unambiguously "what you're telling the autopilot". A rendered plate image
  (`_draw_stack_plate`) sizes itself off the tab's actual rect, so it grows
  with the column rather than a hardcoded size.
- **Middle** — NAV1 and NAV2 as Bendix/King-style round CDI heads
  (`draw_nav_head`, reused unchanged from `steam`), plus a standalone heading
  indicator with a heading bug (`draw_hdg_indicator`, sharing its dial-drawing
  with `draw_six_pack`'s HDG cell via the extracted `_hdg_card` helper rather
  than duplicating it; left-biased via `_card_geometry`, the same call
  `draw_nav_head` and `_stack_layout`'s own info-column placement use - it
  used to draw centered while the info column beside it assumed a
  left-biased position, so the two overlapped). Fixed 380px width
  (`_stack_layout`'s `mid_w`, tuned down from an initial 440px - still not
  window-width-derived), leaving NAV1/NAV2 a small margin past their info
  column and the HDG box's own info column (next) enough room -
  `draw_nav_head` left-biases its round card, so past this the box is just
  dead panel background; the left tab column gets whatever the window leaves
  over instead. Actual HDG/IAS/ALT (read-only, from `Scene.sixpack` - the
  same snapshot `draw_six_pack` itself reads) plus BARO (`Scene.baro_inhg`
  - "stack" has no altimeter dial of its own the way "steam"'s six-pack
  does, so this is the only place it's shown at all) are in
  `Renderer._stack_hdg_actuals`, a column to the right of the HDG dial at the
  same x `_card_geometry` gives NAV1/NAV2's own OBS info column - not the
  editable set points, which live under the tab column instead (see Left).
- **Right** — GNS 530 + GNS 430 (when `--dual`) + transponder + S-TEC 55X
  autopilot, stacked as one visually continuous column. The GNS units drop
  the photorealistic faceplate SVG bezel here (`_gns_unit(..., no_bezel=True)`
  forces the existing flat-panel fallback style, matching the transponder/AP
  boxes) and gain inline COM/NAV active+standby frequency annunciation
  (`_gns_unit(..., freq=(com, nav, label))`) the way the real unit's screen
  shows it — scoped to `stack` only for now, not the other layouts. Full GNS
  page navigation (Default NAV/Flight Plan/DTO/PROC/MSG/etc.) is unchanged,
  same bezel-key routing as `gps`/`dual`, just restyled. A compact
  `_stack_xpdr` box replaces the full `draw_radio_strip` (which doesn't fit
  the column's height budget) since COM/NAV are now on the GNS screens
  themselves. `draw_ap_panel(..., show_info=False)` drops its own side
  HDG BUG/ALT SEL info box (shown/edited elsewhere now, see Left/Middle) and
  wraps its VS-window readout onto its own line when it doesn't fit beside
  the mode-button row at this column's width, rather than overflowing past
  the box's own edge (`steam`'s call is unaffected - `show_info=True` is the
  default, and its much wider `ap_rect` never triggers the wrap).

**New capabilities, both scoped to `stack` only:**
- **Mouse input.** The only layout with any mouse surface. `_stack_layout`
  and its helpers rebuild `Renderer._stack_hit` (rect name → `pygame.Rect`)
  every frame; `main.run()`'s event loop calls `main._on_stack_click` on
  `pygame.MOUSEBUTTONDOWN` only while `stack` is active, which hit-tests the
  click and dispatches by name (`tab:*`, `warp:*`, `wind_dir:±`, `wind_kt:±`,
  `bug:hdg/ias/alt:±`, `wx:airport:N`, `plate:airport:N`, `plate:chart:N`,
  `plate:filter:CODE`, `plate:load`). Click-only — no `MOUSEWHEEL` handling
  yet (backlog in `WORKING.md`).
- **PDF rasterization**, via a new dependency: **`pypdfium2`** (small,
  MIT-licensed, pure-wheel — the dev machine has no system `poppler`, so a
  `pdftoppm`-shelling approach wasn't an option). Used only by the PLATE tab.
  `main._open_stack_plate` fetches (via the existing
  `datasrc.dtpp.fetch_and_cache_chart` — unchanged) and rasterizes page 1
  off-thread into `Renderer._plate_cache` (keyed by pdf filename, alongside
  `_plate_loading`/`_plate_error`); `Renderer._draw_stack_plate` only ever
  reads that cache, never blocks on I/O in a draw call — same
  fetch-off-thread convention as `main._open_selected_chart`'s OS-viewer
  hand-off for the other layouts' AUX>Charts page.

**Scoped down from the original design** (see `WORKING.md`'s backlog): the
SETTINGS wind editor adjusts the single uniform `--wind` value
(`SimModel.set_wind`) rather than a full per-altitude winds-aloft profile.
