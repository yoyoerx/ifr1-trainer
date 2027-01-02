# Panels

[Back to the README](../README.md)

`--layout` picks the panel to start on, and `L` cycles through them in flight.

| `--layout` | What it shows | Mouse |
|---|---|---|
| `gps` (default) | The GNS unit with a moving map, HSI, DME and marker lamps | no |
| `steam` | Six-pack, NAV1 and NAV2 heads, radios, autopilot | no |
| `stack` | One page with GNS, NAV heads, transponder, autopilot, weather, map and plates | yes |
| `dual` | Two GNS units stacked, with the map and HSI of the first; needs `--dual` | no |
| `n7153w` | Photo panel of a Piper Cherokee | yes |

`L` goes gps → steam → stack, then `dual` if you started with `--dual`, and `n7153w` only if you
started on it. `H` switches the NAV1 head between a round CDI and an HSI on `steam`.

## GPS units

`--unit` picks the GPS:

- `530` (default): GNS 530.
- `430`: GNS 430 (not WAAS).
- `530w`: the WAAS GNS 530W, with LPV, L/VNAV, LNAV+V and LP+V glidepaths, angular scaling on
  approach and a 2 nm enroute CDI. `Y` simulates a loss of WAAS integrity.

`--dual` adds a second, independent unit: a 430 beside a 530 or 530W, or a 530 beside a 430. Both
start on the same plan, and then each keeps its own plan, cursor and nav state. [Crossfill](controls.md#the-pages-and-windows)
copies plans between two units that are both WAAS or both not. The IFR-1's FMS1 and
FMS2 selector positions drive them. On the keyboard, `U` swaps which one the GNS keys work, and
`KBD FMS2` shows while it is the second. Both are drawn equally wide, as the real ones are. Without `--layout`, `--dual` starts on the `dual` panel.

NAV1 follows the GNS's CDI key: GPS course and deviation on GPS, the tuned receiver on VLOC. With
`--dual`, NAV2 follows the second unit the same way.

### How close they are to the real units

Each unit's screen is drawn at its real pixels, 320 x 234 for the 530 and 530W and 240 x 128 for the 430, and then enlarged.
Pages, menus, windows and keys follow the unit's own Pilot's Guide:

| Group | 530, 530W | 430 |
|---|---|---|
| NAV | Default NAV (a map), Map, NAV/COM, Satellite Status | Default NAV, Map, NAV/COM, Position, Satellite Status, VNAV |
| WPT | 10 pages | 10 pages |
| AUX | Flight Planning, Utility, Setup | 4 pages |
| NRST | 8 pages | 8 pages |
| FPL key | Active plan, catalog | the same |
| VNAV key | VNAV | no such key |

The 530W has the pages of the 530 with what its own guide shows differently: two Setup pages, an SBAS (WAAS) switch, turn
alerts that count down, and the approach's level of service. A few of its pages are missing; [WORKING.md](../WORKING.md) lists them.

For weather and approach plates, use the tabs of the `stack` panel: the real units have no such pages. For the keys, see the
[controls guide](controls.md#the-pages-and-windows). These parts of the real units are not simulated:

- Traffic and weather overlays
- The AUX items and menu options shown in grey, such as RAIM Prediction
- Real satellites: the Satellite Status page shows made-up ones

Private airfields are left off the map and the nearest list.

The map shows lakes, rivers, coasts, borders, roads, railroads and towns, as the unit's own "basemap" does. Setup Map? on
the page menu sets how far out each kind shows, and CLR removes them in steps. Below 10 nm the map says "overzoom", because the
land is then drawn larger than its accuracy, and below 1 nm "no map". The land covers the United States in detail and Canada and
Mexico roughly. It comes with the trainer: nothing to download.

### Switching on

A flight begins with the units running. Switch one off and on (see [power switches](failures.md#power-switches)), or start with
`--gns-startup`, and it comes up as the real one does:

1. The unit type, then the software version, for a few seconds.
2. Database Versions, in yellow if out of date. Press ENT.
3. Instrument Panel Self-Test. Compare the CDI, the HSI and the glideslope with the list: half left, half up, TO, no flags. Here you can enter
   fuel capacity, fuel on board and fuel flow, set full fuel, or go to the checklists. ENT on OK? goes on.
4. Satellite Status until the position is found, about 45 seconds after switching on, then the Map page.

**Switching off erases the active flight plan**, as in the airplane. Stored plans, settings, fuel figures and checklists stay. `--gns-startup` keeps the plan
you started with. Until the unit is up it gives no guidance: the airplane holds its heading.

### TERRAIN

The page is third in the NAV group: `Home`, then two clicks of the small knob.

Some units have the TERRAIN option and some do not. `--terrain` (or `terrain = true` in the settings file) gives the
trainer's units that option, both of them with `--dual`; without it the page and the alerts are absent, as on a unit that
lacks it. To see which one an airplane has, count the NAV pages: with TERRAIN a 430 has 7 and a 530 has 5, with TERRAIN right after the map.

- The page colors the ground by your altitude: **red** is above you or less than 100 ft below, **yellow** is 100 to 1000 ft
  below, black is lower. Obstacles use the same colors, on ranges up to 10 nm.
- A yellow `TERRAIN` at the lower left is an alert. It is steady for an advisory (about a minute ahead) and flashes for a caution
  (about half a minute). On other pages a window comes up too. Red crosses mark where the path meets the ground.
- `TOO LOW - TERRAIN` means you are well under a normal approach path.
- `TER INHB`: alerts inhibited on the page menu. `TER N/A`: outside the data. `TER FAIL`: no terrain data.

The ground heights come with the trainer. The obstacles need one download, see [nav data](nav-data.md#downloading-a-cycle). The
trainer has the highest ground of each half-mile cell, and no finer airport data as the unit has, so an alert close to rising ground
can come earlier than in the airplane. **For training only.**


## `stack`

The window is larger on this panel (1360 x 860) and goes back when you leave it.

- **Left:** tabs, with the autopilot targets below them. Click `+` or `-` to change heading, airspeed
  or altitude, or turn the mouse wheel on the number.
  - **WX:** METAR and TAF. Click an airport of the flight plan to switch.
  - **MAP:** the moving map.
  - **PLATE:** approach plates, drawn in the panel. Click an airport, a chart type and a chart.
  - **SETTINGS:** wind and time warp. Pick an altitude at "AT" to set the wind there, or all altitudes at once.
- **Middle:** NAV1, NAV2 and a heading indicator, with the actual heading, airspeed, altitude and
  altimeter setting beside it.
- **Right:** the GNS with its COM and NAV frequencies, the second GNS with `--dual` (or a COM2/NAV2
  tuning box without it), the transponder and the S-TEC 55X autopilot.

## `n7153w`

This is the photorealistic panel of N7153W, a Piper Cherokee: its flight
instruments, CDI with glideslope, GNS 430, SL 40 (COM2), GTX 330 and marker lamps, each where it
is in the airplane. It uses a GNS 430 unless `--unit` says otherwise, and the window fits the
screen. The GNS 430 is as small as the real one, so press `Z` or click its screen to show it
enlarged over the engine gauges. The top bar shows the autopilot, which the airplane doesn't have.
The airspeed dial reads **mph** outside and knots inside, as the real one does. The engine
gauges follow an estimate, as the trainer has no engine model, and show [failures](failures.md). The fuel gauges run. There is no NAV2 or DME indicator.

The magnetic compass has the errors of a real one, sized by the magnetic dip where you are:

- **Turning**: a turn away from north first shows a turn the other way, then lags. A turn away from south leads.
  Around 40° north at standard rate, roll out about 30° early for north and about 30° late for south.
- **Speed changes** on east or west: speeding up shows a turn to the north, slowing down a turn to the south.

It settles a few seconds after the wings are level and the speed is steady.

The heading indicator drifts like a real gyro, 1.5 to 3° every 15 minutes, left or right by chance for each flight. Turn
its knob to spin the card until it agrees with the compass, with the wings level and the speed steady. It starts
each flight set correctly. The autopilot and the heading you steer use the true magnetic heading, not the card.

The vertical speed indicator lags on every panel, as the real one does: the needle moves at once, and shows the rate 6 to 9
seconds after it has settled. Use it for the trend first, and set the climb or descent with pitch and power.

On this panel the speed, climb and tachometer depend on each other as in a Cherokee 180. Speed comes from power or from
altitude: speeding up in level flight raises the RPM first, a descent at a steady speed lowers it, and a descent too steep
for idle gains speed. Full throttle climbs about 750 fpm at sea level and less higher up, so a steeper climb costs speed,
down to the best climb speed of 85 mph. The nose sits higher the slower you fly. A flight started faster than 140 knots, for
another airplane, has none of this.

The Hobbs meter's white last digit is tenths of an hour. The tachometer's hours and the Hobbs meter run with the
flight, faster under time warp. The Hobbs runs at clock speed and the tach hours by engine speed (even at 2400 rpm).
They start at the photo's readings and add up from one flight to the next, saved every 30 seconds and on exit in
`data/panels/n7153w/hours.json`; delete it to start over, or edit it to match the airplane.

### Mouse

The mouse works its buttons and knobs. Point at one to see what it does and its value. Click a
button, and turn a knob with the wheel. On a double knob the cap is the small knob and the ring is
the large one (or hold Shift for the large one); click the cap to push it. A single knob also
turns when you click its left or right half, and Shift turns it ten times as fast.

- **GMA 340**: COM1/COM2 listen buttons, NAV1/NAV2 (the Morse ident), COM1/COM2 MIC, TEST, and the PILOT knob: [power](failures.md#power-switches). The other keys have nothing to act on.
- **GNS**: every key, both double knobs, the COM volume and the VLOC volume (push: ident tone
  on/off). The left knob tunes COM; push it for
  VLOC. Hold (or right-click) CLR for Default NAV and the COM flip-flop for 121.500.
- **SL 40**: volume (past zero: off), flip-flop, tuning knob, EC, MON, MEM and RCL. The display shows the active
  frequency, then `s` and the standby, with two decimals each, so 121.925 reads 121.92. The tooltips give all three.
- **GTX 330**: every key. Type a squawk code with 0-7. FUNC shows pressure altitude, flight time or a
  count-up timer.
- **Timers**: MIN and SEC (click or wheel) set a countdown and STOP/START runs it; with nothing set it counts
  up from zero. The display flashes when a countdown ends. Hold any of the three buttons to reset.
- **True airspeed ring**: turn the airspeed indicator's knob until your pressure altitude (thousands of feet, top
  window) stands over the outside air temperature (C, warm to the left). Then read true airspeed in mph under the
  needle, in the white window. The knob's tooltip gives both numbers. Pressure altitude is what the altimeter would
  read at 29.92, so it differs from the altitude you are flying whenever the setting is anything else.
- **Miniature airplane**: the attitude indicator's knob moves the yellow bar up and down.
- **Instruments**: the altimeter's knob sets the pressure, the CDI's sets the course, the heading
  indicator's spins its card. The wheel over the airspeed, altimeter or heading dial itself
  changes the speed, altitude or heading to fly, because the airplane has no control for those.
- **Vertical speed indicator**: the wheel sets the autopilot's vertical speed, 100 fpm a notch (500 with Shift). If the
  autopilot is steering but not in VS, the first notch engages VS from the rate being flown. With the autopilot off it
  sets the rate you fly by hand; back to zero, or a new altitude on the altimeter, ends it. The rate builds and
  dies at 200 fpm a second, so level off a little before the altitude you want: about 10 ft at 500 fpm, 40 ft at 1000.
- **Turn coordinator**: click **L** or **R** for a standard-rate (2-minute, 3° a second) turn, and between
  the level mark and the mark below it, on either side, for half that rate. Click the airplane in the middle to level
  the wings. The turn goes on until you stop it, for practicing timed turns. It takes 3 seconds to roll into or out of a
  standard-rate turn, so level the wings about 5° before the heading you want; the minutes still come out right. You are flying it by hand,
  so it disconnects the autopilot and stops following the flight plan; the climb or altitude being flown stays. `N`
  follows the plan again.

- **Circuit breakers** (GENERATOR and AMP, left of the cigar lighter): click one that has popped to push it back in. GENERATOR
  is the alternator's 60 amp output and AMP its 5 amp field. TXP and GPS/COM, below the timers, do the same for those two units.
- **Toggle switches** (under the timers): avionics left, avionics center and pitot heat. Up is on. See [what they feed](failures.md#power-switches).
- **Fuel gauges**: the left gauge is the left tank. Click a gauge to switch to that tank. Each flight starts with 25 gallons
  a side, on the left tank, and only the tank in use runs down. The wheel over a gauge adds or drains a gallon (5 with Shift). The
  cruise burn is 10 gal/hr, the handbook's figure for 75% power; `--fuel-burn` changes it, and the
  [flight planner](beyondatc.md) sends its aircraft's own. Fuel burn
  follows the engine's power: 7.2 gal/hr at 55%, 13.5 at full power, 1.5 idling, so slowing down or descending saves fuel. With an
  X-Plane feed, or an airplane started faster than 140 knots, a climb burns up to 35% more than cruise and a descent up to 40% less. The top bar
  shows the tank in use and what is left in it, also while the enlarged GNS covers the gauges. If that tank runs dry, the
  engine quits: the fuel pressure drops to zero, the airplane slows to its best glide speed (80 mph) and glides down at about
  800 fpm. You can still steer, and the autopilot still steers, but it lets go of the altitude. Switch to a tank with fuel
  and about 5 seconds later the engine runs again and the airplane levels off where it is. Press ALT to have
  the autopilot hold that altitude. While you follow X-Plane (`--xplane-feed`), its own engine is the one that counts.
- **TAXI / TAKEOFF / LAND button** (lower right, only with [`--xplane-drive`](beyondatc.md#flying-x-planes-aircraft)): for
  simulator software that can taxi, take off and land by itself and offers the next step in the dataref
  `ifr1_trainer/next_action`. The word is lit when you can click it and dim while it is under way or waiting for ATC;
  point at it to see why. LAND also gives the aircraft back, as `F12` does. X-Plane by itself offers nothing, so the
  button stays blank.

### Artwork

The panel's images are in `assets/panels/n7153w/`. They are copyrighted and not under the MIT License: see
[PROVENANCE.md](../assets/panels/PROVENANCE.md). To use your own, put files with the same names in
`data/panels/n7153w/`, which is looked at first (`photo_panel.py` lists them). Without any, the panel is drawn plain.
