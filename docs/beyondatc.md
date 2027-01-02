# BeyondATC

[Back to the README](../README.md)

Two separate tools work with BeyondATC:

- The **flight planner** gives BeyondATC its IFR plan, in place of SimBrief.
- **`--xplane-drive`** moves X-Plane's aircraft from the trainer, so BeyondATC can follow a flight you fly here.

## Flight planner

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
   header shows when BeyondATC has loaded it. BeyondATC only loads a flight while X-Plane 12 is
   running.
4. Press `Q` in the link window to restore the real www.simbrief.com.

### The form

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
your own; their figures are rough starting points, except that Vy and Vref of the PA28, C172 and SR22 come from handbooks. **Vy** and **Vref** (indicated knots) are
stored with the aircraft; the plan itself does not use them. **Saved flights** stores the whole form
under a name.

### Fly in the trainer

This section starts the trainer on the planned route, at the planned altitude and the aircraft's speed, with one wind profile
from the middle of the route. The tick boxes and lists are the trainer's [options](../README.md#options), so there is no command line to
remember. They are kept for the next start.

- **Approach to load** lists the destination's approaches. It is loaded, not activated, as with *Load* on the GPS: it follows the
  destination in the flight plan, and you activate it from PROC when ATC clears you.
- **Panel** overrules the aircraft's own dashboard, which *The aircraft's own* goes back to.
- **Fly in IFR trainer** starts it. Close a trainer started this way before starting another.
- **Fly in trainer + X-Plane** does the same, linked to a running X-Plane 12 so BeyondATC can follow the flight. Load a flight in
  X-Plane first. Unless you pick another way to start, the trainer follows X-Plane until you take off and press `F12` in the trainer
  window (see [Flying X-Plane's aircraft](#flying-x-planes-aircraft)).
- **Command line of the last start** shows what was run, to copy or to put in a script.
- **Failures allowed in the next flight** has a tick box for each of the trainer's [failures](failures.md), how many of the ticked ones
  happen, when, and when the trainer names them. The ticks stay for the next start: **None** clears them.

A settings file (`octavi.toml`) sets how the boxes start out. After that, the boxes win for flights started here.

### Saved flights in the trainer's GNS

A flight you save in the planner is also a stored flight plan in the trainer. Press `FPL`, turn to
**Flight Plan Catalog**, pick it by name and choose "Activate Flight Plan?" from the menu. A flight saved while the
trainer runs appears there within a few seconds.

- The catalog holds 19 plans, as on the real units. **Keep this flight in the trainer's GNS** chooses which ones;
  a new flight is ticked while there is room. Plans you store on the unit itself take places too, and if it is full it says
  FLIGHT PLAN CATALOG FULL.
- The name is cut to the unit's 16 characters. The plan has the whole route, airways, SID and STAR included, as
  waypoints. Load the approach in the trainer as usual.
- A 430 or 530 holds 31 waypoints in a plan, a 530W 100. From a longer route the fixes that change its shape least are left out.
- Editing or deleting a plan on the unit does not change the planner. Save the flight again in the planner to get it back.
  Deleting it in the planner also takes it off the unit, unless you edited it there.

### Other buttons

- **Save .fms for X-Plane** writes `BATC_<from><to>.fms` to X-Plane's `Output/FMS plans`.
- **Fuel (lb/hr)**, under **Edit aircraft**, also sets how fast the `n7153w` panel burns fuel.
- **Dashboard in the IFR trainer**, under **Edit aircraft**, picks the panel an aircraft opens in
  the trainer. An aircraft with tail number N7153W starts with its own.

### Live winds

With the wind boxes blank, the planner fetches NOAA forecast winds and
temperatures (through Open-Meteo) about every 100 nm along the route, for the hour the flight
passes each point. Forecasts reach about two days ahead. If one cannot be fetched, the plan
uses the nearest point within 250 nm, or calm wind with a warning.

### What the link changes

BeyondATC only fetches plans from www.simbrief.com. While the link
window is open, that name points to this PC: `batc/link.ps1` adds two lines to the Windows
hosts file and a certificate for that one name, valid for two days. The real SimBrief site
cannot be reached from this PC during that time. Closing with `Q` removes both. The link needs
port 443, so it stops with a message if another program such as IIS or Docker is using it.

### Settings and files

These are in `data/batc/` (not in git). `config.json` holds `xplane` (the
X-Plane 12 folder, for .fms files) and `port` (default 8765). `launch.json` holds the trainer options. If something fails, look at
`link-log.txt` for the link and `trainer.log` for a trainer started from the planner.

Fuel, weights and times are estimates. NOTAMs, SIGMETs, takeoff and landing performance and
terrain are not provided. Not for real-world flight planning.

## Flying X-Plane's aircraft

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

### Flying the approach again

The trainer's [restart near the approach](controls.md#flying-the-approach-again) is off while it is linked to X-Plane. BeyondATC follows
X-Plane's aircraft and keeps its own idea of how far along the flight is, and nothing can tell it that the aircraft was moved. Go
around and ask for vectors instead, or practice the approach without the link.
