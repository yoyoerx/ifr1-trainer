# octavi-ifr-trainer

Lightweight IFR procedures trainer driven by the **Octavi IFR-1**. Simulates a
Garmin GNS 530 / GNS 430 and the associated nav instruments (CDI/HSI, bearing pointer,
DME, marker beacons) with cheap 2D rendering. Runs standalone with a basic
scripted flight model; optionally consumes live aircraft position from X-Plane
when the sim is running.

Not affiliated with Octavi, Garmin, or Laminar Research. For training practice,
not real-world navigation.

## Status

See `WORKING.md` for the detailed task tracker and `ARCHITECTURE.md` for the map.
`FINDINGS.md` records the GNS 530 validation against the Garmin Pilot's Guide.
Over 1,000 tests cover it (`pytest`). The trainer runs:

```
python main.py --plan "KBOS PVD KJFK" --wind 300/25       # 530 + moving map
python main.py --approach "KLNS I08"                      # CIFP approach: synth legs, SUSP at the MAP, ILS staged to VLOC standby
python main.py --unit 430                                 # GNS 430 (shorter unit, 5-row screen)
python main.py --unit 530w                                # GNS 530W (WAAS): LPV / L/VNAV glidepath, angular scaling
python main.py --layout steam                             # six-pack + CDIs + autopilot
python main.py --layout stack                             # one-page IFR panel, mouse-driven (see below)
python main.py --layout n7153w                            # photo panel of a real Cherokee (see below)
python main.py --dual                                     # a 530 on FMS1 + a 430 on FMS2, stacked
python main.py --no-device                                # hand-fly, keyboard only
python main.py --xplane-feed                              # take ownship position from X-Plane
python main.py --gdl90 --gdl90-host 192.168.1.255         # feed a tablet EFB (ForeFlight etc.)
python -m batc                                            # plan flights for BeyondATC (see below)
```

`L` switches layout, `H` toggles NAV1 needle<->HSI, `A`/`F1..F5` work the autopilot.
`S` suspend, `V` CDI source, `B` OBS (`-`/`=` course), `M` messages,
`Home` Default NAV, `D` opens the Select Direct-To page (arrows edit, Enter activates),
`R` opens the PROC selector (approach / arrival / departure, arrows + Enter, CLR backs out),
`,`/`.` trim the IAS set-point.

With `--dual`, the IFR-1's FMS1/FMS2 mode-selector positions drive two
independent GNS units - a real dual 530/430 stack - each with its own flight
plan, cursor and nav state; both start on the same plan, then diverge as you
page/fly them separately. `--unit` picks FMS1's unit, `--dual` puts the other
one on FMS2 (`--unit 530 --dual` -> 530/430; `--unit 430 --dual` -> 430/530).
Without the IFR-1, `U` toggles which unit the keyboard's GNS-page keys drive
(an annunciator shows `KBD FMS2` while it's the second unit); `L` also cycles
through a fourth layout, `dual`, that draws both units stacked on the left
with the moving map + HSI (tied to FMS1) on the right.

**`--layout stack`** puts everything relevant to instrument flight on one
page: GNS 530 + GNS 430 (flat vector skin, COM/NAV frequencies annunciated
inline, same bezel-key/knob input as the other layouts) + transponder + the
S-TEC 55X programmer in a right-hand column; NAV1/NAV2 as round
Bendix/King-style CDI+GS+OBS heads plus a standalone heading indicator in the
middle; and a tabbed WX/MAP/PLATE/SETTINGS reference panel with clickable
HDG/IAS/ALT autopilot-bug boxes on the left. It's the only layout with mouse
support - click a tab to switch it, click a bug box's `+`/`-` to edit it,
click an airport ident to switch which flight-plan station WX/PLATE shows.
Single-unit, a COM2/NAV2 panel (flip-flop + standby tuning buttons) sits above the transponder;
with `--dual`, FMS2 drives NAV2 the way FMS1 drives NAV1 instead.
The PLATE tab rasterizes the selected AUX>Charts plate inline (`pypdfium2`,
click-switchable between airports and, when more than one is cached, charts)
instead of handing the PDF to the OS viewer; SETTINGS exposes wind and
time-warp for changing in flight. The window resizes larger while `stack` is
active and back down when you leave it.

**`--layout n7153w`** is the photorealistic panel of N7153W, a Piper Cherokee: its flight
instruments, CDI with glideslope, GNS 430, SL 40 (COM2), GTX 330 and marker lamps, each where it
is in the airplane. It uses a GNS 430 unless `--unit` says otherwise, and the window fits the
screen. The GNS 430 is as small as the real one, so press `Z` or click its screen to show it
enlarged over the engine gauges. The top bar shows the autopilot, which the airplane doesn't have.
The airspeed dial reads **mph** outside and knots inside, as the real one does. The engine and
fuel gauges are for looks: the trainer has no engine model. There is no NAV2 or DME indicator.

The mouse works its buttons and knobs. Point at one to see what it does and its value. Click a
button, and turn a knob with the wheel. On a double knob the cap is the small knob and the ring is
the large one (or hold Shift for the large one); click the cap to push it. A single knob also
turns when you click its left or right half, and Shift turns it ten times as fast.

- **GMA 340**: COM1/COM2 listen buttons, NAV1/NAV2 (the Morse ident), COM1/COM2 MIC, TEST. The other keys have nothing to act on.
- **GNS 430**: every key, both double knobs, the COM volume and the VLOC volume (push: ident tone
  on/off). The left knob tunes COM; push it for
  VLOC. Hold (or right-click) CLR for Default NAV and the COM flip-flop for 121.500.
- **SL 40**: volume, flip-flop, tuning knob, EC, MON, MEM and RCL.
- **GTX 330**: every key. Type a squawk code with 0-7. FUNC shows pressure altitude, flight time or a
  count-up timer.
- **Timers**: STOP/START starts and stops the count. Click MIN or SEC, or hold STOP/START, to reset it.
- **Instruments**: the altimeter's knob sets the pressure, the CDI's sets the course, the heading
  indicator's sets the autopilot heading. The wheel over the airspeed, altimeter or heading dial itself
  changes the speed, altitude or heading to fly, because the airplane has no control for those.

The photo is not in the repository: put it at `data/panels/n7153w/panel.png` (`photo_panel.py`
lists the files), and without it the panel is drawn plain. `L` returns to this panel only in a
session that started on it.

**Starting conditions.** `--altitude FT` (default 5000) and `--tas KT` (default 140) set the
starting altitude and true airspeed. With the autopilot off, the aircraft follows the GPS
flight plan by itself; `--manual` starts with that off so you steer with `←`/`→`, and `N`
toggles it in flight. `--headless` runs a few frames and exits, as a smoke test.

**Touching the ground ends the flight.** With the built-in flight model, reaching field
elevation within 8 nm of an airport freezes the sim and shows **LANDED** (on a runway) or
**CRASHED** (anywhere else). Restart the trainer to fly again. This does not apply with
`--xplane-feed`.

Any long flag can go in a config file instead: `octavi.toml` / `octavi.json` in the
working dir, `config.toml` / `config.json` in `~/.config/octavi-ifr-trainer/`, or
`--config PATH`. Keys use underscores (`--ap-course` is `ap_course`), and the command
line overrides the file. Example:

```toml
# octavi.toml
plan = "KBOS PVD KJFK"
unit = "430"
layout = "steam"
xplane_feed = true
```

Bundled assets: **B612 Mono** + **DSEG7 Classic** fonts (`assets/fonts/`, SIL
OFL); **GNS 530 + GNS 430 faceplate SVGs** (`assets/instruments/`, Apache-2.0,
from [allanglen/c172-flight-sim-panel](https://github.com/allanglen/c172-flight-sim-panel));
and the **WMM 2025 coefficients** (`assets/wmm/WMM2025.COF`, NOAA/NGA public
domain) for ownship magnetic variation. Each origin + licence is logged in the
`PROVENANCE.md` alongside it.

- [x] `ifr1.py` - HID interface + protocol **confirmed on hardware**
- [x] `navmath.py` - great-circle, XTK, radial/DME, turn anticipation, holds
- [x] `datasrc/` - AIRAC cycle math + FAA CIFP/NASR fetch, cache, validity
- [x] `navdata/` - CIFP (navaids/waypoints/airports/runways/procedures/airways)
      + NASR comm-freq merge + nearest-N (FAA data is the sole source)
- [x] `gpsnav.py` - variant-independent GPS core: flight plan (editable in
      flight) / Direct-To / sequencing / OBS / phase-of-flight CDI scale /
      `NEXT DTK`-`TURN TO` / CDI source / expiry + message queue;
      `load_procedure` synthesises every non-fix ARINC leg + auto-SUSP at the
      MAP; **holds are actually flown** (AIM entry + one circuit, auto-continue
      for a single-circuit HILPT) rather than just suspended; WPT & NRST pages
      drive a Direct-To; the **PROC selector**
      (`ProcSelect`) loads an approach/arrival/departure + transition on-screen.
      `update()` -> `NavState` (validated vs the Pilot's Guide - see `FINDINGS.md`)
- [x] `scoring.py` - grades the flying (xtk / CDI / glideslope RMS, needle-peg
      count, TKE, altitude) and prints an ACS-style letter grade on exit
- [x] `gns530.py` / `gns430.py` - thin `Variant` views over `gpsnav.GpsNav`
      (screen height / row count / faceplate only; logic does not fork)
- [x] `instruments.py` - CDI/HSI, bearing pointers, DME, markers, glideslope, six-pack
- [x] `sim_model.py` - kinematic ownship: cmd hdg/alt/spd/vs or leg intercept
- [x] `radios.py` - COM/NAV stack, per-nav OBS, localizer+runway pairing, XPDR
- [x] `autopilot.py` - S-TEC Fifty Five X style AP (HDG/NAV/APR/REV, GPSS, VS/ALT/GS)
- [x] `render.py` - "gps" layout (530 + map), "steam" layout (six-pack + CDIs
      + AP), "dual" layout (two stacked GNS units + map, for `--dual`), and
      "stack" layout (one-page IFR panel, mouse-driven - see above)
- [x] `main.py` - ~30 Hz loop; IFR-1 mode selector routing (FMS AP-row -> bezel
      keys, knob-latched per-mode shift, AP-mode ALT/VS knobs); AP-row LEDs follow state
- [x] GNS 430 variant - `gpsnav.py` core split, `--unit 430`, own faceplate SVG
- [x] `--dual` - a second, independent GNS unit driven by the IFR-1's FMS2
      selector position (a real 530/430 stack); `"dual"` layout stacks both
      on screen, keyboard `U` swaps which unit the GNS-page keys drive
- [x] `xplane_feed.py` - optional live ownship from X-Plane over UDP (`RREF`),
      seamless fallback to the scripted model
- [x] `gdl90_out.py` - GDL90 broadcaster (`--gdl90`) for a tablet EFB
- [x] `foreflight_discovery.py` - finds a ForeFlight tablet for GDL90 (`--gdl90-discover`)
- [x] `windsaloft.py` - wind + temperature profile by altitude (`--winds-aloft`)
- [x] `datasrc/wx.py` + `wx_auto.py` - METAR/TAF/winds fetch + optional auto-refresh
- [x] `datasrc/dtpp.py` - FAA approach plate index + PDFs (AUX > Charts, `stack` PLATE tab)
- [x] `xplane_drive.py` - flies X-Plane's aircraft from the trainer, so BeyondATC can follow it
- [x] `flightlog.py` - records modes, knobs and position of each flight in `data/logs/flights/` (`--no-flight-log`)
- [x] `faa2xp/` - installs the FAA cycle into X-Plane 12
- [x] `batc/` - flight planner that feeds BeyondATC in place of SimBrief
- [x] `config.py` - `octavi.toml` / `octavi.json`, merged under the CLI
- [x] `wmm.py` - WMM 2025 declination for ownship magvar (matches NOAA's table)
- [x] `pyproject.toml` - `pip install -e .` gives the `octavi-trainer` command

## Quick start

```
git clone https://github.com/yoyoerx/ifr1-trainer.git
cd ifr1-trainer
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
python ifr1.py raw      # diagnostic: raw frames + which byte each control moves
python ifr1.py          # decoded view using the current LAYOUT
```

If the explorer says "No IFR-1 found" but it is plugged in, another process is
holding it open. Close X-Plane (the bundled Octavi `win.xpl` plugin grabs the
device), MobiFlight, or the Octavi config app.

## BeyondATC flight planner

`batc/` is a local flight planner that stands in for SimBrief, so BeyondATC gets IFR
plans built on the current FAA cycle. It needs the FAA data cached first
(`python -m datasrc.faa update`) and covers the US only.

```
scripts\batc-start.cmd     # planner in the browser + BeyondATC link (administrator prompt)
python -m batc              # just the planner, no link (--no-browser, --data-dir PATH)
scripts\batc-undo.cmd      # clean up if the link window was closed without pressing Q
```

1. Run `scripts\batc-start.cmd` and accept the administrator prompt. The planner opens at
   <http://127.0.0.1:8765/> and the header shows **BeyondATC link on**.
2. Fill in the flight and press **Check route**. Notes and warnings appear on the plan.
3. Press **Send to BeyondATC**, then load the SimBrief flight in BeyondATC as usual. The
   header shows when BeyondATC has loaded it.
4. Press `Q` in the link window to restore the real www.simbrief.com.

**The form**

| Field | Notes |
|---|---|
| Airports | ICAO ident, or the three-letter one. The alternate is optional; the plan map draws it as a dashed line from the destination. |
| Runways | *Automatic* picks the best headwind among the longer runways, from the METAR. |
| SID / STAR | Pick from the lists, or type them at the start and end of the route. |
| Route | Fixes and airways, e.g. `EMI V457 LRP`. Blank is direct. |
| Cruise | Feet; a number below 1000 is read as a flight level. |
| Departure | UTC, e.g. `14:30`. Blank is 30 minutes from now. |
| Airline / flight number | Leave both blank to use the aircraft's tail number as the callsign. |
| Wind | One true direction and speed for the whole flight. Blank uses live winds (see below). |

**Edit aircraft** changes the built-in profiles (PA28, C172, SR22, BE58, B738, A333) or adds
your own; their figures are rough starting points. **Vy** and **Vref** (indicated knots) are
kept with the aircraft for test tools that fly the climb-out and landing; the plan itself
does not use them. **Saved flights** stores the whole form
under a name.

**Other buttons**

- **Save .fms for X-Plane** writes `BATC_<from><to>.fms` to X-Plane's `Output/FMS plans`.
- **Fly in IFR trainer** starts the trainer on the same route, altitude and cruise speed. It
  uses one wind profile, from the middle of the route. Close a trainer started this way
  before starting another.
- **Dashboard in the IFR trainer**, under **Edit aircraft**, picks the panel an aircraft opens in
  the trainer. An aircraft with tail number N7153W starts with its own.
- **Fly in trainer + X-Plane** does the same, linked to a running X-Plane 12 so BeyondATC can
  follow the flight. Load a flight in X-Plane first. The trainer follows X-Plane until you
  take off and press `F12` in the trainer window (see "Flying X-Plane's aircraft" below).

**Live winds.** With the wind boxes blank, the planner fetches NOAA forecast winds and
temperatures (through Open-Meteo) about every 100 nm along the route, for the hour the flight
passes each point. Forecasts reach about two days ahead. If one cannot be fetched, the plan
uses the nearest point within 250 nm, or calm wind with a warning.

**What the link changes.** BeyondATC only fetches plans from www.simbrief.com. While the link
window is open, that name points to this PC: `batc/link.ps1` adds two lines to the Windows
hosts file and a certificate for that one name, valid for two days. The real SimBrief site
cannot be reached from this PC during that time. Closing with `Q` removes both. The link needs
port 443, so it stops with a message if another program such as IIS or Docker is using it.

**Settings and files** are in `data/batc/` (not in git). `config.json` holds `xplane` (the
X-Plane 12 folder, for .fms files) and `port` (default 8765). If something fails, look at
`link-log.txt` for the link and `trainer.log` for a trainer started from the planner.

Fuel, weights and times are estimates. NOTAMs, SIGMETs, takeoff and landing performance and
terrain are not provided. Not for real-world flight planning.

## IFR-1 HID protocol

**Confirmed on real hardware** (IFR-1, Windows, 2026-09-09) — every control
decodes correctly with the layout below. hidapi keeps the report-id byte;
`product='IFR1'`, HID interface 2, usage 1/5. Diagnose any future unit with
`python ifr1.py raw`. Reference: <https://github.com/acehoss/IFR1-FlyWithLua>.

| Property      | Value                                                        |
|---------------|-------------------------------------------------------------|
| VID / PID     | `0x04D8` / `0xE6D6`                                          |
| Input report  | ID `0x0B`, pushed on any change                             |
| Output report | ID `0x0B`, 1 payload byte = AP-row LED bitmask              |

**Canonical frame** — `ifr1.py` always keeps the report-id byte at index 0
(synthesising it if a hidapi backend stripped it), so every offset below is
relative to that byte:

| Byte | Meaning                                                             |
|------|-------------------------------------------------------------------|
| 0    | report id `0x0B`                                                   |
| 1    | buttons A: `DCT 0x10`  `MNU 0x20`  `CLR 0x40`  `ENT 0x80`          |
| 2    | buttons B: `SWAP 0x01`  `KNOB 0x02`  `AP 0x40`  `HDG 0x80`         |
| 3    | buttons C: `NAV 0x01`  `APR 0x02`  `ALT 0x04`  `VS 0x08`           |
| 4    | reserved — stayed `00` for every control (the unit has 12 buttons); non-zero is surfaced as `UNKNOWN` |
| 5    | outer knob: signed delta since last report (-128..127)            |
| 6    | inner knob: signed delta since last report                        |
| 7    | mode selector: `0 COM1 1 COM2 2 NAV1 3 NAV2 4 FMS1 5 FMS2 6 AP 7 XPDR` |

> An earlier version parsed a *stripped* frame with these same offsets, i.e. it
> read the encoders/mode one byte too far (mode stuck on COM1). Fixed 2026-09-09;
> the decode logic + 23 captured frames are pinned by `tests/test_ifr1.py`.

The **KNOB press** toggles a latched "shift" in the modes that have a secondary
axis (COM1 heading, COM2 baro, NAV1/NAV2 course, XPDR mode); it clears on a
mode-selector change. This is how one dual encoder covers ~12 functions. (An
earlier build used *held* SWAP for this; that was removed - SWAP is now the
flip-flop / IDENT key only.)

LED bitmask (output): `bit0 AP  bit1 HDG  bit2 NAV  bit3 APR  bit4 ALT  bit5 VS`.

### Mapping to the GNS 530

The IFR-1 was built around this interaction model, so FMS mode is close to 1:1:

| IFR-1 (FMS1/FMS2 mode) | GNS 530 bezel                          |
|------------------------|----------------------------------------|
| outer knob             | large (outer) knob - page group / cursor field (stops at the ends, no wrap) |
| inner knob             | small (inner) knob - page / character (no wrap) |
| KNOB push              | CRSR                                    |
| DCT                    | opens the **Select Direct-To** page: big knob = cursor, small knob = character, ENT resolves + activates, CLR closes the page. MENU opens **Direct-to Options** → "Cancel Direct-To NAV?" → ENT cancels an active Direct-To and resumes the flight plan on the closest leg. |
| MNU                    | MENU                                    |
| CLR                    | CLR (idle press = Default NAV)          |
| ENT                    | ENT                                     |
| SWAP                   | CDI source toggle (GPS <-> VLOC)        |
| **AP row → bezel keys**: AP=CDI, HDG=OBS, NAV=MSG, APR=FPL, ALT=VNAV, VS=PROC ||
| VS (PROC)              | opens the **PROC selector**: menu (Select Approach / Arrival / Departure, plus Activate Approach / Vectors-To-Final once one is loaded) → procedure list → transition list (incl. VECTORS) → loads it and jumps to the Flight Plan page. Knob scrolls, ENT confirms, CLR steps back / closes. |

In the other modes the mode selector routes the knobs and the AP row drives the
autopilot. In COM1/COM2/NAV1/NAV2/XPDR the **KNOB press toggles a latched
"shift"** — it stays on until you press the knob again or move the mode
selector, and a `SHIFT …` hint shows what it does:

| Mode | knobs (normal) | SWAP | shift latched |
|---|---|---|---|
| COM1 | outer MHz, inner kHz | flip active/standby | knob → heading bug |
| COM2 | outer MHz, inner kHz | flip active/standby | knob → altimeter setting |
| NAV1 / NAV2 | outer MHz, inner kHz | flip active/standby | knob turns the OBS / CRS card |
| XPDR | inner = digit value, outer = digit select (underlined) | **IDENT** pulse | knob → transponder mode |
| AP | outer = altitude select (100 ft), inner = vertical speed (100 fpm) | — | inner → **IAS set-point** (5 kt) |

The **IAS set-point** is a pseudo speed manager (there is no throttle model): it
holds an indicated airspeed and the sim converts it to TAS for the current
altitude, so a constant-IAS climb reads rising TAS / groundspeed. Keyboard
`,` / `.` trim the same set-point.

## Keyboard reference

The keyboard works alongside or instead of the IFR-1 (`--no-device` needs no
hardware at all). This is the full list, straight from `main._on_key`.

**Global** (work anytime):

| Key | Action |
|---|---|
| `Esc` | Quit |
| `←` / `→` | Manual heading −5° / +5° |
| `↑` / `↓` | Target altitude +500 / −500 ft |
| `,` / `.` | IAS set-point −5 / +5 kt |
| `1` `2` `3` `4` | Time warp: 1x / 5x / 10x / 20x |
| `N` | GPS-follow on/off: whether the aircraft flies the flight plan by itself while the autopilot is off (`--manual` starts with it off) |
| `L` | Cycle layout: gps → steam → stack → gps (→ `dual` too, with `--dual`) |
| `Z` | Enlarge the GNS screen (`n7153w` layout) |
| `H` | NAV1 CDI ↔ HSI face |

**GNS 530 pages & flight plan:**

| Key | Action |
|---|---|
| `PgUp` / `PgDn` | Page within the current group (small knob) |
| `Shift+PgUp` / `Shift+PgDn` | Page **group**: NAV → WPT → AUX → NRST (large knob) — the only keyboard route to WPT, AUX (incl. Weather), and NRST |
| GNS pages, cursor on | On Nearest Airport / Nearest VOR, WPT > Airport Freq / VOR and NAV > NAV/COM, the large knob highlights a frequency and **ENT** puts it in the COM or VLOC **standby** field (then flip-flop) - FINDINGS F59. On Nearest ARTCC / Nearest FSS the knobs swap: **small** picks the facility, **large** the frequency - FINDINGS F62 |
| `Tab` | CRSR (cursor on/off) |
| `D` | Open the Direct-To entry page. With the cursor on a Flight Plan leg, press `D` twice for "Activate Leg?", then `Enter` |
| `C` | CLR — closes the Direct-To page or backs out of "Activate?", deletes the selected Flight Plan/Catalog row, or backs out to Default NAV (does **not** cancel an active Direct-To by itself — see `X` below) |
| `R` | Open PROC (approach/SID/STAR selector) |
| `X` | MNU — opens the Flight Plan / Flight Plan Catalog page menu (Invert/Copy/Sort/Delete, plus Activate Leg with the cursor on a leg), or, with the Direct-To page open, **Direct-to Options** → "Cancel Direct-To NAV?" (the documented way to cancel an active Direct-To and resume the flight plan on the closest leg); Up/Down/Enter/Esc drive it once open |
| `[` / `]` | Map range out / in |
| `Home` | Jump to Default NAV page |
| `S` | Suspend (SUSP) |
| `V` | CDI source (GPS ↔ VLOC) |
| `Y` | (530W only) cycle the simulated SBAS condition: OK -> ADV LOST -> DEGRADED -> LOSS (a training control - see FINDINGS F58) |
| `B` | OBS on/off |
| `-` / `=` | OBS course −1 / +1 (hold `Shift` for ×10) |
| `M` | Messages page |
| `U` | *(`--dual` only)* Swap which unit — FMS1 or FMS2 — every key in this table drives; shows a `KBD FMS2` annunciator while it's the second unit |

**Radios & autopilot:**

| Key | Action |
|---|---|
| `O` / `Shift+O` | NAV1 OBS −1 / +1 |
| `K` / `P` | NAV2 OBS −1 / +1 |
| `F11` | COM1 emergency (121.5) |
| `E` / `T` | Hear COM2 on/off (`Shift+E`: COM1) / transmit on COM1 or COM2 |
| `I` `J` | COM1 / COM2 volume up; with `Shift` down |
| `F7` `F8` | Hear the NAV1 / NAV2 Morse ident on/off |
| `F9` `F10` | NAV1 / NAV2 ident volume up; with `Shift` down |
| `F12` | With `--xplane-drive --xplane-feed`: take the aircraft from X-Plane / give it back |
| `A` | AP master |
| `F1` `F2` `F3` `F4` `F5` `F6` | AP: HDG / NAV / APR / REV / ALT / VS |
| `G` | GPSS toggle |
| `9` / `0` | AP VS knob −1 / +1 |

**Identifying a station.** Select NAV1 or NAV2 on the audio panel (`F7` / `F8`, or the GMA 340 keys on
`--layout n7153w`) to hear the Morse ident of the VOR or localizer that receiver is picking up; both start
off. It is keyed as FAA navaids are (AC 00-31A): a 1020 Hz tone, 0.125 s dots, sent every 7.5 seconds. Where
the station has a DME, every fourth one is silent, because that is the DME's turn. Out of range there is no
ident. Time warp does not speed it up, and the dot beside the ident on screen blinks with it.

**Autopilot and the course knob (`--ap-course`).** The NAV1 CRS knob (`O` / `Shift+O`) changes what the
autopilot flies **only on a VOR**. On a GPS leg, NAV and APR fly the GPS desired track, and on a localizer they
fly the beam, wherever the knob is set. You still turn the knob yourself so that the HSI reads correctly, and the
530 posts **"Set course to ###°"** when it is more than 10° off (Pilot's Guide p.175). `--ap-course auto` makes
the pointer follow the GPS track or beam instead (display only; config key `ap_course`, default `manual`). The
S-TEC manual says the same for GPSS (NAV pressed twice); plain NAV and a localizer use the HSI course there, and
the trainer deliberately does not (`FINDINGS.md` F80).

**Autopilot states.** Master (`A`) brings up **RDY** and nothing steers; `F1`/`F2`/`F3`/`F4` (HDG/NAV/APR/REV)
engage a roll mode; ALT/VS (`F5`/`F6`) are ignored until one is engaged (S-TEC POH sec.3.1.4/3.1.5). Pressing
the engaged mode's button again releases it back to RDY. NAV APR replaces GPSS.

**Glideslope.** Pressing APR on an ILS arms only the localizer. With **ALT engaged** (S-TEC POH sec.3.2.1.1) the GS
arms itself once you are within 50% of the localizer and more than 10% below the beam, and engages at 5% GDI. APR
while it is armed disarms it (GS flashes) and APR again re-arms it; ALT with the beam available engages it
immediately. NAV, APR, REV and GS blink beyond 50% needle deflection or on a flag.

**Knobs and disconnect.** The AP-mode inner knob (or `9`/`0`) is the S-TEC modifier knob: **ALT** moves the held altitude
20 ft per click (+/-360 ft from where it was captured), **VS** 100 fpm per click (+/-1600 fpm from the rate that VS
captured, 1600 max). VS captures the rate you are flying when you press it. With a roll mode engaged the AP key
disconnects to a flashing RDY (5 s); from RDY it switches the unit off.

**While a modal page is open** (these keys are captured, overriding the tables above):

*Direct-To entry page* (opened by `D` or the IFR-1 DCT key):

| Key | Action |
|---|---|
| `←` / `→` | Move identifier cursor |
| `↑` / `↓` | Scroll character at cursor |
| `Enter` | Confirm ident → "Activate?" → confirm again to activate |
| `Esc` / `Backspace` | Back out one step (editing → close) |

*PROC selector* (opened by `R`):

| Key | Action |
|---|---|
| `↑`/`←`, `↓`/`→` | Move selection |
| `Enter` | Confirm / advance |
| `Esc` / `Backspace` | Back out |

*Flight Plan page with the cursor on* (`Tab`):

| Key | Action |
|---|---|
| `↑` / `↓` | Pick a row |
| `Enter` | Open the row for editing; `←`/`→` move the cursor, `↑`/`↓` change the character, `Enter` confirms |
| `Backspace` | CLR: ask to remove the selected waypoint (`Enter` confirms), or back out of an edit |

One known gap: there is no keyboard key that dials a COM, NAV or transponder
standby value; that needs the IFR-1. Without it you can still send a listed
frequency to standby with `Enter` from the GNS pages (above), and tune COM2/NAV2
with the mouse in the `stack` layout.

## Time warp

Real time isn't always the interesting part. Keys `1`/`2`/`3`/`4` set the
simulation speed to 1x/5x/10x/20x at any point while running (`--time-warp`
picks the starting speed: `python main.py --time-warp 5`). An amber
`WARP 5x`-style annunciator appears in the top strip whenever it's above 1x,
so it's never silently running fast.

Under the hood this runs several nav/physics ticks per rendered frame, each
with the *same* real-time step it would use at 1x — not one tick with an
inflated one — so altitude/glideslope capture, waypoint sequencing, and turn
anticipation stay exactly as fine-grained as at 1x; only the picture updates
less often per second of flight. Rendering, the IFR-1/keyboard, and the score
tracker all still run at the normal ~30 Hz. Warp has no effect while
`--xplane-feed` is connected — X-Plane's own clock is real-world and can't be
sped up from here, same as it would be in the aircraft.

## Nav data

**The FAA's free public-domain digital products are the only source** (US
only), refreshed on the 28-day AIRAC cycle — nothing here reads from a local
X-Plane install:

* **CIFP** (`FAACIFP18`, one ARINC 424-18 file) — instrument procedures, enroute
  airways, VHF/NDB navaids, waypoints, runways.
* **28-Day NASR Subscription** (CSV bundle) — comm frequencies, runway surface/
  lighting, and Flight Service remote comm outlets, merged onto airports.
* **artcc** (`AFF.txt`, opt-in) — ARTCC remote ground-station sites and their
  frequencies, for the Nearest Center page. Small; not fetched by default.
* **airspace** (Class Airspace shapefile, opt-in) — Class B/C/D boundaries, for
  the Nearest Airspace page and the map overlay. ~150 MB zipped; not fetched
  by default — `python -m datasrc.faa update --kinds cifp,nasr,artcc,airspace`.
  See FINDINGS F62. With airspace cached, the message page also warns when you
  are near, heading into or inside Class B/C/D airspace; these alerts cannot be
  turned off (FINDINGS F63).

`python -m datasrc.faa update` fetches + caches them under `data/faa/<cycle>/`
with a `manifest.json`; `navdata.load()` parses them and stamps the validity
window the trainer displays and annunciates. No network in the runtime loop.
The parsed database is pickle-cached alongside the raw file (`navdb-*.pkl`), so
subsequent loads are ~0.7 s instead of ~2 s. `navdata.load()` raises
`FileNotFoundError` with the exact fix-it command if nothing is cached yet.

(An X-Plane `earth_*.dat` offline fallback existed through 2026-09-11 and was
deliberately removed — the trainer no longer couples to whatever nav data
happens to be sitting in a local X-Plane install; FAA CIFP/NASR is the only
source now, full stop. `--xplane-feed`, below, is unrelated — that's live
*ownship position* from a running sim, not nav data.)

See `ARCHITECTURE.md` §5 for the full sourcing story.

## Winds aloft & weather (optional)

Wind used to be a single uniform DIR/SPD for the whole flight. It's now a
multi-altitude profile the sim interpolates against the ownship's altitude,
with an optional temperature that actually changes TAS for a held IAS:

```
python main.py --winds-aloft "3000:280/20/-05 9000:300/35/-15 18000:310/55/-30"
```

`ALT:DIR/SPD[/TEMPC]` — altitude ft MSL, direction true degrees, speed knots,
temperature (optional) Celsius. `--wind DIR/SPD` still works as the uniform
fallback when `--winds-aloft` is not given.

For a live forecast instead of hand-typed numbers, `datasrc/wx.py` fetches +
caches aviation weather (METAR, TAF, and a winds/temps-aloft forecast) the
same way `datasrc/faa.py` fetches nav data — a separate, cached,
offline CLI; nothing here runs inside the trainer loop:

```
python -m datasrc.wx metar KLNS KJFK        # current METARs
python -m datasrc.wx taf KLNS               # current TAF
python -m datasrc.wx winds-aloft KBOS       # winds/temps aloft over one station
python -m datasrc.wx winds-aloft XYZ --lat 41.5 --lon -72.1   # any point
python -m datasrc.wx status                 # what's cached, and how stale

python main.py --wx-station KBOS            # fly the cached forecast
```

**Where winds aloft come from now.** The NWS stopped issuing the coded
winds/temps-aloft tables (FB, formerly FD) for CONUS, Alaska and Hawaii on
**3 Nov 2026**, when the NAM model behind them was retired (NWS SCN 26-47);
AWC's `windtemp` API no longer returns them. AWC points pilots to the GFA
wind/temperature layer instead, but that is graphical only, with no API. So
`winds-aloft` now asks [Open-Meteo](https://open-meteo.com/en/docs/gfs-api)
(free, no key, non-commercial use) for NOAA's own model output (HRRR for the
first couple of days in CONUS, then GFS) on 20 pressure levels over the
station, and interpolates it to the familiar FB altitudes: 3000, 6000, 9000,
12000 ft MSL and FL180, 240, 300, 340, 390. As on the FB table, a level
within 1500 ft of the ground is left out. Each fetch caches the next 24
hourly forecasts (`data/wx/windtemp/<STATION>_latest.json`) and the trainer
flies the hour nearest the current time, so one fetch stays good for a day.
`--model` forces a specific Open-Meteo model id.

The station can be any airport, VOR, NDB or fix in the cached FAA nav data
(it's only used for its position); `--lat/--lon` skip the lookup. A one-off
manual fetch doesn't auto-refresh (see `--wx-auto-refresh` below for that).
`--wx-region` is obsolete and ignored; a config file that still sets it
just prints a note.

Once `metar`/`taf` have been fetched, the GNS **AUX group has a Weather page**
that shows the raw METAR and TAF for the flight plan's airports — departure,
enroute stops, destination — one station at a time; press the KNOB (CRSR) and
turn the outer knob to scroll between stations. Reaching AUX needs the large
(outer) knob — on the keyboard that's `Shift+PgUp`/`Shift+PgDn` (plain
`PgUp`/`PgDn` is the small knob, page-within-group). It reads straight from
`datasrc/wx.py`'s local cache, so fetch first:

```
python -m datasrc.wx metar KBOS KJFK
python -m datasrc.wx taf KBOS KJFK
python main.py --plan "KBOS ... KJFK"   # then Shift+PgUp to AUX, PgDn to Weather
```

The page shows flight-plan *airports* only (no substitute station for a plain
enroute fix).

### Keeping it live: `--wx-auto-refresh`

By default weather is a manual, one-off fetch — the trainer never talks to
the network on its own, same as the AIRAC nav-data cache. Add
`--wx-auto-refresh` to change that: it starts a background thread that keeps
re-fetching METAR/TAF for whatever airports are currently in the flight plan
(and, with `--wx-station`, the winds-aloft forecast too), each on its own
schedule, and writes to the same local cache the Weather page and
`--wx-station` already read — so nothing else needs to change,
the numbers just get newer on their own:

```
python main.py --plan "KBOS ... KJFK" --wx-auto-refresh
python main.py --plan "KBOS ... KJFK" --wx-station KBOS --wx-auto-refresh
```

Default intervals (override with `--wx-metar-minutes` / `--wx-taf-minutes` /
`--wx-winds-aloft-minutes`):

| Product | Default | Why |
|---|---|---|
| METAR | 20 min | frequent enough to catch a SPECI reasonably promptly, without hammering a free public API |
| TAF | 60 min | TAFs are issued ~4x/day plus occasional amendments; hourly is generous |
| Winds/temps aloft | 60 min | the model updates hourly at best, and each fetch already holds 24 hourly forecasts |

It fetches once immediately on start (so the Weather page isn't empty for
the first 20 minutes), then on schedule; a fetch is retried on the intervals
above if it fails (no network, station not found, etc.) rather than giving
up, and any failure is silent past the console — check
`python -m datasrc.wx status` if numbers seem stale. The background thread
is stopped cleanly on exit and never blocks the ~30 Hz render/physics loop —
all the actual HTTP work happens off the main thread. If the active
winds-aloft profile came from `--wx-station` (not a hand-typed
`--winds-aloft`), a fresh fetch is applied to the sim automatically too.

## X-Plane data back-port (optional, `faa2xp`)

X-Plane's bundled nav data is AIRAC 2406. `faa2xp` refreshes the US portion from
the cached FAA CIFP (after `python -m datasrc.faa update`):

```
python -m faa2xp build   --xplane "E:/SteamLibrary/steamapps/common/X-Plane 12"
python -m faa2xp install --xplane "..."          # dry run; add --yes to apply
python -m faa2xp status  --xplane "..."
python -m faa2xp restore --xplane "..." --yes    # exact undo (originals put back)
```

`scripts\update-navdata.ps1` does the whole refresh in one step: it fetches the current FAA
cycle and, if X-Plane is behind, builds and reinstalls. It skips X-Plane while the sim is
running and logs to `data\logs\update-navdata.log`, so it suits Windows Task Scheduler on
each 28-day cycle date. Pass `-XPlane` and `-Python` if your paths differ from its defaults.

It writes only into `Custom Data/` (`earth_nav/fix/awy/hold.dat` merged over the
default files, plus a copy of the default `CIFP/` and `FAACIFP18`, which X-Plane overrides US
procedures from) and never
touches `Resources/default data`. Unofficial; not for real-world navigation.

## Approach plates (d-TPP)

Real charts, not a redrawn approximation — FAA d-TPP (digital Terminal
Procedures Publication) is a PDF per chart (approach, SID, STAR, airport
diagram, takeoff/alternate minimums). The GNS **AUX group has a Charts
page**: outer knob picks an airport (from the flight plan, same list as the
Weather page), inner knob scrolls that airport's charts, `ENT` fetches the
selected one (if not already cached) and hands it to your OS's default PDF
viewer — no PDF rendering happens inside the trainer itself, so you get a
real viewer's pan/zoom/search instead of a reimplementation.

```
python -m datasrc.dtpp update-index         # fetch the chart index (~16 MB, once per cycle)
python -m datasrc.dtpp list KLNS            # see what's available before flying
python -m datasrc.dtpp fetch KLNS 4         # download chart #4 without opening it
python -m datasrc.dtpp open KLNS 4          # fetch + open chart #4 from that list directly
```

The index maps airport + chart name to a PDF filename; individual plates are
fetched on demand (not the whole cycle, which is many gigabytes) and cached
forever once downloaded — a cycle's charts don't change after publication.
Each 28-day cycle has its own index. If the current one is missing, the
Charts page says so and `ENT` downloads it (the PLATE tab has a button);
`scripts/update-navdata.ps1` fetches it together with the nav data.

## X-Plane feed (optional)

`python main.py --xplane-feed` (add `--xplane-host <ip>` if X-Plane is on
another machine). `xplane_feed.py` subscribes over UDP (`RREF`) to
`sim/flightmodel/position/` `latitude` / `longitude` / `elevation` /
`groundspeed` / `hpath` / `psi` / `magnetic_variation` / `vh_ind_fpm` /
`true_airspeed` / `phi` / `theta`. While the sim is answering, its position
drives the trainer; if the feed goes quiet for ~2 s the trainer falls back to
its own kinematic model (kept synced to the last live position, so no jump).

## Flying X-Plane's aircraft, for BeyondATC (optional)

BeyondATC connects to X-Plane 12 through its own plugin, which runs inside X-Plane, so it
cannot see the trainer directly. `--xplane-drive` goes through X-Plane instead: the trainer
moves X-Plane's aircraft, and BeyondATC follows X-Plane as it normally does. X-Plane 12 has to
be running with a flight loaded, and the BeyondATC plugin installed.

```
python main.py --xplane-feed --xplane-drive --plan "KFDK EMI KLNS"   # take off in X-Plane, then F12
python main.py --xplane-drive --plan "KFDK EMI KLNS"                 # airborne from the start
```

With both flags the trainer starts by following X-Plane, so you can get your clearance, taxi and
take off there (the trainer has no ground handling). Once airborne above 50 kt, press `F12`: X-Plane's
physics switch off and the trainer's flight model and autopilot fly. Press `F12` again to
give it back for the landing. If you land on a runway with the trainer flying, it gives the aircraft
back at touchdown, for X-Plane to roll out and taxi. The window title says who is flying. Quitting
also gives it back.

COM1/COM2 active and standby, the transponder code and mode, and the altimeter setting stay the
same on both sides; the last change on either side wins, so a frequency BeyondATC tunes shows up
in the trainer. IDENT is sent as well. Time warp is held at 1x while the trainer is flying X-Plane.
It uses X-Plane's standard UDP port 49000 (`--xplane-host` for another machine); X-Plane must
not have "Disable Incoming Traffic" set under Settings > Network.

## Tablet EFB output (optional)

`python main.py --gdl90` broadcasts ownship as **GDL90** on UDP:4000 so
ForeFlight / Garmin Pilot / FltPlan Go show the aeroplane moving. Off by
default — when slaved to X-Plane, use the sim's own "Send to ForeFlight"
instead. `--gdl90-host` sets the destination (default `255.255.255.255`) and
`--gdl90-port` the port (default 4000).

Broadcast doesn't reach every network — some Wi-Fi setups (hotel/FBO
guest networks, some home routers) isolate clients from each other and
drop it. Add `--gdl90-discover` to fix that for ForeFlight specifically:
ForeFlight itself broadcasts a small "here I am" UDP message on port 63093
every ~5 s (`{"App":"ForeFlight","GDL90":{"port":4000}}`, per the
[GDL 90 Extended spec](https://www.foreflight.com/connect/spec/)); the
trainer listens for it, learns the iPad's actual IP, and switches from
broadcasting blindly to sending GDL90 straight to that address. It falls
back to broadcast automatically if the tablet goes quiet (ForeFlight closed,
walked out of range). `--gdl90-discover` implies `--gdl90` (there's no point
discovering a peer you're not going to send to):

```
python main.py --gdl90-discover
```
