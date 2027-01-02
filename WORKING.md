# WORKING.md

What is open in **octavi-ifr-trainer**, the known gaps, and recent changes. `FINDINGS.md` is the permanent log of
each fix (F1 onward). Finished task lists are in `archive/`.

`[ ]` open · `[x]` done · `[-]` decided against

Last updated: 2027-01-02

## Status

The trainer runs end to end on five panels (`gps`, `steam`, `stack`, `dual`, `n7153w`), from the IFR-1 or the keyboard,
with the mouse on `stack` and `n7153w`. Behavior is checked against the GNS 530(A) Pilot's Guide, the 500W Pilot's Guide and
the S-TEC 55X handbook. Five playtest rounds covered `gps`, `steam` and `dual`; round 5 passed 40 of 40.

`feature/android-port` holds the Android app and is kept separate. Desktop work goes to `main`, which is then merged
into it.

## To check

Built and tested by the test suite, but not yet confirmed in use:

- [ ] GNS 430: compare with the unit in the airplane: the land map, how far out each kind shows, and whether it has TERRAIN
- [x] `n7153w`: flown by the user, 2026-12-31
- [ ] `stack`: a playtest round of its own
- [ ] `--xplane-drive`: a flight with X-Plane 12 itself
- [x] NAV Morse idents: EMI and LRP heard with the right code, 2026-12-31
- [ ] `faa2xp`: in X-Plane, that the FAA procedures win (HADCI hold at 0G7 should read 7.4° and 3900 ft; the old data
      says 7.0° and 3400 ft), that an ILS tunes and captures, and that a non-US airport still lists procedures
- [ ] The autopilot's alert tone and power-up test (`--ap-test`): how fast it beeps, the test's timing and the order of the test are guesses to compare with
      a real unit
- [ ] Failures: how fast each one develops, and which of the switches N7153W really has
- [ ] GNS startup: how long each page and the first position take, and what the unit type and software pages look like
- [ ] The breakout line on a real low-weather METAR
- [ ] Restart near the approach (`\`): whether 5 nm and the vector's 2½ minutes are the right lengths
- [ ] Two units with `--dual`: crossfill, and a stored plan activated from its own page
- [ ] Flights saved in the planner, recalled from the trainer's Flight Plan Catalog
- [ ] Planner: the Baron 58 and Boeing 737 Vy and Vref are typical values, not from a handbook

## Known gaps

**GNS**
- [ ] 530W: no DPRT or OCN modes, LOW ALT, yellow LPV downgrade message, Data Field Configuration page, COM presets or arrival alarm
- [ ] Several AUX items are greyed out, such as Density Alt / TAS / Winds and RAIM Prediction

**Data**
- [ ] `faa2xp`: marker beacons and GLS approaches are kept from 2406, and heliport MSAs are not converted

**Autopilot** (see `docs/AUTOPILOT_POH_REVIEW.md`)
- [ ] FAIL states are not simulated
- [-] Pilot-selectable intercept angle, control-wheel steering, yaw damper (decided 2026-09-21)

## Ideas

- More failures: the list at the end of `docs/failures.md`
- Record and replay an IFR-1 session for regression tests
- GTN 650 variant
- Coverage outside the US, through a paid Navigraph API

## Recent changes

- **2027-01-02** — F160: `n7153w`: fuel burn follows the engine's power.
- **2027-01-02** — F119: `n7153w`: RPM, speed and climb follow the Cherokee 180 handbook charts.
- **2027-01-02** — F159: a Direct-To or "Activate Approach?" to a fix with a hold in lieu of a procedure turn flies the hold.
- **2027-01-02** — F148: a GNS that is switched on again goes through its startup pages, self-test and satellite search, and its active plan
  is gone. `--gns-startup` begins a flight that way. See `docs/panels.md`.
- **2027-01-02** — F146, F147: the Fuel Planning and Checklists pages. F145: SUSP comes when the missed approach point is crossed. F149: no
  TERRAIN alerts without a position.
- **2027-01-02** — F156: every approach flown gets its own grade, by the instrument rating's tolerances; parked time and vectors no
  longer count. See `docs/scoring.md`.
- **2027-01-02** — F150: near the landing airport the top bar says in cloud, broken out, approach lights or runway in sight, from the METAR or
  from `--ceiling` and `--visibility`. See `docs/weather.md`.
- **2027-01-02** — F153: `\` puts the airplane back near the initial approach fix, or on vectors to final, without a restart.
- **2027-01-01** — F120: `n7153w` has no alternate static source, so its remedy for a blocked static port is BREAK VSI GLASS.
- **2027-01-02** — F123: eleven more failures, 22 in all. F122: every radio has a power switch and a load, in the `/` window and on `n7153w`
  on the unit itself.
- **2027-01-01** — F121: the attitude indicator can fail alone (`attitude`), dead or spinning.
- **2027-01-01** — F120: failures in flight (`--failures`), eleven to choose from, with switches and checklists on `/`. See `docs/failures.md`.
- **2027-01-01** — F140: `n7153w` shows the alternator's two circuit breakers, GENERATOR and AMP, in place of two fuses.
- **2027-01-02** — F130: the planner has a "Fly in the trainer" section with the trainer's options as tick boxes and lists, and the
  destination's approaches. It remembers them.
- **2027-01-01** — F135: flights saved in the planner are in the trainer's Flight Plan Catalog, up to the unit's 19 plans.
- **2027-01-02** — F117: the vertical speed indicator lags like a real one, on every panel.
- **2027-01-02** — F118: `n7153w`: speed, climb, pitch attitude and RPM agree with each other, within what a Cherokee 180's engine can do.
  It starts at 119 knots unless `--tas` says otherwise.
- **2027-01-01** — F114 to F116: the trainer's own map draws Vectors-To-Final as a fixed course; two units with `--dual` are equally wide on
  `stack` and `dual`; a tuned ILS no longer arms GS while the CDI is on GPS. LANDED now says where and how the airplane touched down.
- **2027-01-01** — F113: the autopilot's alert is a high-pitched beep, fast for a disconnect and slow for TRIM. `n7153w`: the SL 40's
  active frequency is further right, and its digits are smaller.
- **2026-12-31** — F112: on `n7153w`, a tank run dry stops the engine and the airplane glides; switching tanks restarts it.
- **2026-12-31** — F111: a GNS keeps its settings between runs, such as the map's text sizes and ranges.
- **2026-12-31** — F110: the Scheduler page. On `n7153w` it has SWITCH TANKS every 30 minutes.
- **2026-12-31** — F109: the `n7153w` fuel gauges run down, and a click on one switches to that tank. `--fuel-burn`.
- **2026-12-31** — `n7153w`: the SL 40 (COM2) shows its frequencies as the real one does, in 16 dot-matrix characters on the left.
- **2026-12-31** — F108: the 430 no longer crashes when Vectors-To-Final is activated.
- **2026-12-31** — F107: climbs and descents ease in and out, by hand and on the autopilot.
- **2026-12-31** — The open items of this file:
  - F95: `Q` tunes the radios and transponder from the keyboard; the `stack` panel sets wind by altitude and takes the mouse wheel.
  - F96: autopilot alert tone, and a power-up test with `--ap-test`.
  - F97: charts for Alaska, Hawaii and the territories.
  - F98: special-use airspace, Airspace Alarms page and wind vector.
  - F99: user waypoints; they and the stored plans are kept between flights.
  - F100, F101: stored flight plans have their own page, and `--dual` units can crossfill.
  - F102: Direct-To by facility name or city.
  - F103: Vectors-To-Final gives the final approach course on every unit.
  - F104: the 530W's own pages, alerts and WAAS switch.
  - F105: `faa2xp` converts ILS DMEs, path points, MSAs and grid MORAs.
  - F106: planner speeds checked against handbooks.
  - The plain GNS pages from before F85 and F92 are gone from the code.
- **2026-12-31** — F94: turns roll in and out, bank matches speed, and flight-plan turns start early enough for it. `n7153w`: half
  standard rate on the turn coordinator.
- **2026-12-31** — `n7153w`: the true-airspeed knob's tooltip gives the pressure altitude to set, not the true altitude.
- **2026-12-31** — F93: with no approach loaded, the receiver stays on the localizer of the runway end being flown.
- **2026-12-31** — F92: the GNS 530 and 530W follow the 530 Pilot's Guide as the 430 does: screen at 320 x 234 pixels, pages,
  menus, windows, land map, Map Setup, front panel. `--terrain` works on every unit.
- **2026-12-31** — F91: terrain is solid everywhere in the US, and a landing beyond the first part of a runway no longer counts as a crash.
- **2026-12-31** — TERRAIN keeps alerting in a dive or a fast low pass near an airport, and the flight log records its alerts.
- **2026-12-31** — F90: airport frequency pages list ASOS and AWOS.
- **2026-12-31** — F89: far out on an ILS, the receiver no longer locks onto the localizer of the opposite runway end.
- **2026-12-31** — `n7153w`: a TAXI / TAKEOFF / LAND button for simulator software that can do these by itself.
- **2026-12-31** — F88: the autopilot holds the altitude the altimeter shows, and the air pressure comes from the nearest cached METAR.
- **2026-12-31** — F86, F87: the GNS 430 map shows lakes, rivers, borders, roads, railroads and towns, with the Map Setup window
  and Auto Zoom. `--terrain` adds the unit's TERRAIN option.
- **2026-12-30** — F85: the GNS 430 follows its own Pilot's Guide: screen at 240 x 128 pixels, page groups, menus, map
  pointer, Direct-to page, procedure pages and front panel.
- **2026-12-30** — The `n7153w` artwork is in the repository (`assets/panels/`), under its own copyright notice.
- **2026-12-30** — `n7153w`: the heading indicator drifts, and its knob spins the card to reset it.
- **2026-12-30** — `n7153w`: the wheel on the VSI sets the vertical speed, and the turn coordinator's L, R and airplane fly
  2-minute turns by hand. F84: VS can be engaged at the selected altitude.
- **2026-12-30** — `n7153w`: photo Hobbs meter and digits; the hour meters are saved during the flight.
- **2026-12-30** — `n7153w`: working true-airspeed ring, adjustable miniature airplane, hour meters that run, and fuel/oil
  pointers that pivot.
- **2026-12-30** — The `n7153w` magnetic compass has turning and acceleration errors (`instruments.WetCompass`).
- **2026-12-30** — F83: ENT in a window over the Charts page no longer opens a chart. New keys: `F` swaps COM1
  (`Shift`: COM2) and `W` swaps NAV1 (`Shift`: NAV2).
- **2026-12-30** — F82: `Enter` works on every GNS page from the keyboard.
- **2026-12-30** — Docs reorganized: a short README, guides in `docs/`, this file and `ARCHITECTURE.md` cut down.
- **2026-12-30** — F81: NAV1 and NAV2 Morse idents you can hear, selected on the audio panel (`ident_audio.py`).
- **2026-12-30** — `n7153w` photo panel with mouse controls, and a panel choice per aircraft in the planner
  (`photo_panel.py`, `photo_controls.py`).
- **2026-12-30** — Audio panel state (mic, listen, volume), shared with X-Plane.
- **2026-12-29** — F80: the course knob steers the autopilot only on a VOR.
- **2026-12-29** — `--xplane-drive`: fly X-Plane's aircraft from the trainer, so BeyondATC can follow
  (`xplane_drive.py`). Flight logs (`flightlog.py`). Chart list downloaded when it is missing.
- **2026-12-29** — BeyondATC flight planner (`batc/`), with live winds along the route and the alternate as a dashed line.
- **2026-12-21** — Winds aloft moved to NOAA model data, after the NWS retired its coded tables. OBS card fixed for magnetic
  variation. Approach activation tests. All fixes from the Android branch brought to `main`.

Earlier: [archive/WORKING-2026-12-30.md](archive/WORKING-2026-12-30.md) (September to December) and
[archive/WORKING-2026-09-11.md](archive/WORKING-2026-09-11.md) (the initial build).
