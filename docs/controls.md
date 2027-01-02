# Controls

[Back to the README](../README.md)

- [IFR-1](#ifr-1)
- [Keyboard](#keyboard)
- [Morse idents](#morse-idents)
- [Autopilot](#autopilot)
- [Time warp](#time-warp)
- [Flying the approach again](#flying-the-approach-again)

For the mouse on the `stack` and `n7153w` panels, see [panels.md](panels.md).

## IFR-1

### FMS1 and FMS2 modes: the GNS

| IFR-1 (FMS1/FMS2 mode) | GNS 530 bezel                          |
|------------------------|----------------------------------------|
| outer knob             | large (outer) knob - page group / cursor field (stops at the ends, no wrap) |
| inner knob             | small (inner) knob - page / character (no wrap) |
| KNOB push              | CRSR                                    |
| DCT                    | Direct-to (see [below](#the-pages-and-windows)) |
| MNU                    | MENU                                    |
| CLR                    | CLR; held: Default NAV page             |
| ENT                    | ENT                                     |
| SWAP                   | CDI source toggle (GPS <-> VLOC)        |
| AP, HDG, NAV           | CDI, OBS (also releases SUSP), MSG      |
| APR, ALT               | FPL, VNAV                               |
| VS                     | PROC                                    |

With the cursor on, the pages work like this:

- On Nearest Airport, Nearest VOR, WPT > Airport Freq, WPT > VOR and NAV > NAV/COM, the outer knob
  highlights a frequency and **ENT** puts it in COM or VLOC **standby**.
- On Nearest ARTCC and Nearest FSS the knobs swap: inner picks the facility, outer the frequency.

### The pages and windows

On every unit the knobs and keys do what its Pilot's Guide says:

| Key | What it does |
|---|---|
| FPL, VNAV | Opens the flight plan or the VNAV page; press it again to go back to the page you were on. On the 430, which has no VNAV key, VNAV is the last NAV page |
| PROC | Opens Procedures; press it again to close. FPL, PROC and VNAV also close any other window |
| CLR | Map page: removes detail in four steps. Elsewhere it closes a window or deletes a highlighted waypoint. Only **holding** it goes to Default NAV |
| CRSR on the Map page | Map pointer: large knob left/right, small knob up/down. It names what it is on, also roads, rivers, lakes and towns. ENT opens an airport or navaid or, on an open spot, the airspace around it. DCT goes there, even to an open spot (`+MAP`). CLR ends it |
| MENU | Every page has its own menu: change the data fields, measure a distance, set up the map, flight plan options |
| Setup Map? (Map page menu) | Small knob: pick a group, such as Road or City. Large knob: move to a setting. Small knob again: pick its value, ENT to accept. A range is the widest map it shows on, so `Off` hides it. CLR closes |
| TERRAIN page (with `--terrain`) | MENU: inhibit the alerts, 120° or 360° view, aviation data. CLR also turns the aviation data on and off, and RNG steps from 1 to 100 nm |
| TERRAIN ALERT window | ENT opens the TERRAIN page, CLR stays where you are |
| DCT page | MENU offers "Cancel Direct-To NAV?", which returns to the closest leg of the flight plan. The small knob spells and the unit fills in the rest of the identifier. The large knob goes on to FPL (a waypoint of the plan), NRST (a nearby airport), CRS (your own course) and Activate? |
| DCT page, name and city | Large knob down to the facility name or city, small knob to spell it. The unit shows the first match; turning on steps through others of the same name |
| Flight plan catalog | ENT opens a stored plan to view or edit. MENU has "Activate Flight Plan?", copy, invert, sort and delete. With `--dual` it also has Crossfill, which sends plans and user waypoints between two units (not between a 530W and a 430). Flights saved in the [planner](beyondatc.md#saved-flights-in-the-trainers-gns) are here too |
| User waypoints | WPT group, User Waypoint page, or ENT with the map pointer on an open spot. They and the stored plans are kept in `data/gns-memory.json` |
| Scheduler | AUX > Flight Planning: up to nine reminders of your own, such as "SWITCH TANKS". The small knob changes a field, the large knob moves on, ENT accepts. **Periodic** comes every time the set time has gone by, **One Time** once, **Event** at a date and UTC time. When one is due MSG flashes; press MSG to read it. To delete one, press CLR on its text, then ENT |
| Fuel Planning | AUX > Flight Planning: fuel needed, left over, range and endurance for a plan (00 is the active one), one of its legs, or between two points (MENU changes over). Enter fuel on board and flow with the knobs and ENT; the unit counts the fuel down from there. It does not read the airplane's tanks |
| Checklists | AUX > Utility: up to nine lists of 30 items. MENU > Create New Checklist?, then type the name and each item, with ENT after each. ENT opens a list, and ticks an item and goes on to the next. Turning the small knob on an item puts a new one before it; MENU > Edit Item? changes one, and blanking it takes it out |
| What the unit remembers | Setup Map?, data fields, map ranges, alarms, CDI scale, crossfill method, the TERRAIN view, the Scheduler, fuel figures and checklists stay as you left them, for each unit (430, 530, 530W) on its own. Restore Defaults? in the Map page's menu brings the map back. CLR's declutter and Inhibit Terrain? start fresh each time |
| Vectors-To-Final (PROC) | Guides you along the final approach course, so the needle stays off center until you are on it |
| Airspace Alarms (AUX, Setup) | Which airspace gives a warning, and the altitude buffer. Prohibited areas always do |
| ILS, LOC and similar approaches | "NOT APPROVED FOR GPS" asks Yes or No before loading |
| Yes? or No? windows | Either knob moves between them, ENT answers |
| RNG | The unit's own ranges, 500 ft to 2000 nm. With Auto Zoom on (Setup Map?, group Map) the unit picks the range; pressing RNG stops that until the next waypoint. The 530's Default NAV page is a map too, with a range of its own, 5 to 200 nm; its MENU turns Auto Zoom off |

### Radio, transponder and autopilot modes

In the other modes the mode selector routes the knobs and the AP row drives the
autopilot. In every one of them the **KNOB press toggles a latched
"shift"**: it stays on until you press the knob again or move the mode
selector, and a `SHIFT …` hint shows what it does:

| Mode | knobs (normal) | SWAP | shift latched |
|---|---|---|---|
| COM1 | outer MHz, inner kHz | flip active/standby | knob → heading bug |
| COM2 | outer MHz, inner kHz | flip active/standby | knob → altimeter setting |
| NAV1 / NAV2 | outer MHz, inner kHz | flip active/standby | knob turns the OBS / CRS card |
| XPDR | inner = digit value, outer = digit select (underlined) | **IDENT** pulse | knob → transponder mode |
| AP | outer = altitude select (100 ft), inner = the [modifier knob](#modifier-knob-and-disconnect) (ALT 20 ft, VS 100 fpm) | — | inner → **IAS set-point** (5 kt) |

The **IAS set-point** is a pseudo speed manager (there is no throttle model): it
holds an indicated airspeed and the sim converts it to TAS for the current
altitude, so a constant-IAS climb reads rising TAS and groundspeed. The keyboard's
`,` and `.` trim the same set-point.

The autopilot's altitudes are altimeter altitudes: change the altimeter setting while it holds an altitude and the
aircraft climbs or descends until the altimeter reads that altitude again. See
[air pressure](weather.md#air-pressure) for what the right setting is.

Hold **SWAP** in COM1 or COM2 for 121.500.

## Keyboard

The keyboard works alongside the IFR-1 or without it (`--no-device`).

With the cursor on (`Tab`), `PgUp`/`PgDn` act as the inner knob and `Shift+PgUp`/`Shift+PgDn` as the outer
one, so you can scroll lists and change fields.

**Dialing a frequency or squawk code.** Press `Q` until the radio you want shows (COM1, COM2, NAV1, NAV2, XPDR;
`Shift+Q` or `←`/`→` also move between them), type the digits and press `Enter`. A frequency goes to standby: swap it to active with
`F` or `W`. `Backspace` deletes a digit and `Esc` closes.

### Anytime

| Key | Action |
|---|---|
| `Esc` | Quit |
| `←` / `→` | Manual heading −5° / +5° |
| `↑` / `↓` | Target altitude +500 / −500 ft (ends a vertical speed flown by hand) |
| `,` / `.` | IAS set-point −5 / +5 kt |
| `1` `2` `3` `4` | [Time warp](#time-warp): 1x / 5x / 10x / 20x |
| `N` | GPS-follow on/off: whether the aircraft flies the flight plan by itself while the autopilot is off (`--manual` starts with it off) |
| `/` | Open or close the [switches and checklists](failures.md#switches-and-checklists) |
| `\` | [Fly the approach again](#flying-the-approach-again) |
| `L` | Next panel (see [panels.md](panels.md)) |
| `Z` | Enlarge the GNS screen (`n7153w` layout) |
| `H` | NAV1 round CDI ↔ HSI (`steam`) |

### GNS pages and flight plan

| Key | Action |
|---|---|
| `PgUp` / `PgDn` | Page within the current group (small knob) |
| `Shift+PgUp` / `Shift+PgDn` | Page **group**: NAV → WPT → AUX → NRST (large knob) |
| `Tab` | CRSR (cursor on/off) |
| `Enter` | ENT: put the highlighted frequency in standby (Nearest, waypoint and NAV/COM pages), open the highlighted airport or navaid, arm VNAV, open a stored flight plan, or answer "Yes" in a confirmation window |
| `D` | Open the Direct-To entry page. With the cursor on a Flight Plan leg, press `D` twice for "Activate Leg?", then `Enter` |
| `C` | CLR: back out of a page, delete the selected Flight Plan or Catalog row, or remove detail from the map. It does **not** cancel an active Direct-To; use `X` for that |
| `R` | Open PROC (approach/SID/STAR selector) |
| `X` | MNU: the menu of the page you are on. With the Direct-To page open, it offers "Cancel Direct-To NAV?", which returns to the closest leg of the flight plan. `↑`/`↓`, `Enter` and `Esc` work the menu |
| `[` / `]` | Map range out / in |
| `Home` | Jump to Default NAV page (CLR held) |
| `S` | Suspend (SUSP) |
| `V` | CDI source (GPS ↔ VLOC) |
| `Y` | 530W only: step the simulated WAAS condition through OK, ADV LOST, DEGRADED and LOSS |
| `B` | OBS on/off |
| `-` / `=` | OBS course −1 / +1 (hold `Shift` for ×10) |
| `M` | Messages page |
| `U` | `--dual` only: swap which unit the keys in this table work. `KBD FMS2` shows while it is the second |

### Radios and autopilot

| Key | Action |
|---|---|
| `O` / `Shift+O` | NAV1 OBS −1 / +1 |
| `K` / `P` | NAV2 OBS −1 / +1 |
| `Q` | Type a frequency or squawk code (see above) |
| `F` / `Shift+F` | Swap standby and active on COM1 / COM2 |
| `W` / `Shift+W` | Swap standby and active on NAV1 / NAV2 |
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

### While a page is asking for input

These pages take over the keys above until you close them.

Whenever a window, the map pointer or the cursor is on, `←`/`→` turn the large knob and
`↑`/`↓` the small one (in a list, they move up and down). `Enter` is ENT and `Backspace` is CLR. `Esc` is CLR in a
window and quits otherwise. Turn the cursor off with `Tab` to steer with the arrows again.

## Morse idents

Select NAV1 or NAV2 on the audio panel (`F7` / `F8`, or the GMA 340 keys on
`--layout n7153w`) to hear the Morse ident of the VOR or localizer that receiver is picking up; both start
off. It is keyed as FAA navaids are (AC 00-31A): a 1020 Hz tone, 0.125 s dots, sent every 7.5 seconds. Where
the station has a DME, every fourth one is silent, because that is the DME's turn. Out of range there is no
ident. Time warp does not speed it up, and the dot beside the ident on screen blinks with it.

## Autopilot

The autopilot follows the S-TEC Fifty Five X. [AUTOPILOT_POH_REVIEW.md](AUTOPILOT_POH_REVIEW.md) compares it
with the manual point by point.

### The course knob (`--ap-course`)

The NAV1 CRS knob (`O` / `Shift+O`) changes what the
autopilot flies **only on a VOR**. On a GPS leg, NAV and APR fly the GPS desired track, and on a localizer they
fly the beam, wherever the knob is set. You still turn the knob yourself so that the HSI reads correctly, and the
530 posts **"Set course to ###°"** when it is more than 10° off (Pilot's Guide p.175). `--ap-course auto` makes
the pointer follow the GPS track or beam instead (display only; config key `ap_course`, default `manual`). The
S-TEC manual says the same for GPSS (NAV pressed twice); plain NAV and a localizer use the HSI course there, and
the trainer deliberately does not ([FINDINGS.md](../FINDINGS.md) F80).

### Modes

Master (`A`) brings up **RDY** and nothing steers; `F1`/`F2`/`F3`/`F4` (HDG/NAV/APR/REV)
engage a roll mode; ALT/VS (`F5`/`F6`) are ignored until one is engaged (S-TEC POH sec.3.1.4/3.1.5). Pressing
the engaged mode's button again releases it back to RDY. Pressing APR replaces GPSS.

### Glideslope

Pressing APR on an ILS arms only the localizer. With **ALT engaged** (S-TEC POH sec.3.2.1.1) the GS
arms itself once you are within 50% of the localizer and more than 10% below the beam, and engages at 5% GDI. APR
while it is armed disarms it (GS flashes) and APR again re-arms it; ALT with the beam available engages it
immediately. NAV, APR, REV and GS blink beyond 50% needle deflection or on a flag.

### Modifier knob and disconnect

The AP-mode inner knob (or `9`/`0`) is the S-TEC modifier knob: **ALT** moves the held altitude
20 ft per click (+/-360 ft from where it was captured), **VS** 100 fpm per click (+/-1600 fpm from the rate that VS
captured, 1600 max). VS captures the rate you are flying when you press it. With a roll mode engaged the AP key
disconnects to a flashing RDY (5 s); from RDY it switches the unit off. An alert tone sounds with the disconnect and with
TRIM UP/DN.

`--ap-test` makes the autopilot run its power-up test when you switch it on: every annunciation lights for 10 seconds, and
it is ready after 30.

## Time warp

Keys `1`/`2`/`3`/`4` set the
simulation speed to 1x/5x/10x/20x at any point while running (`--time-warp`
picks the starting speed: `python main.py --time-warp 5`). An amber
`WARP 5x`-style annunciator appears in the top strip whenever it's above 1x,
so you can always tell.

The trainer runs several normal-length steps for each frame it draws, so the autopilot, sequencing
and turn anticipation behave the same as at 1x. Warp has no effect while
`--xplane-feed` is connected or the trainer is flying X-Plane, because X-Plane runs in real time.

## Flying the approach again

Press `\` at any time, also after LANDED or CRASHED, to go back to the start of the loaded approach without restarting the
trainer. A window offers up to three places; press the number or click:

| | Where | What to do next |
|---|---|---|
| `1` | 5 nm before the initial approach fix, in line with the first leg | The GPS is going direct to the fix, as after "Activate Approach?" |
| `2` `3` | On a vector to the final approach course, from its left or right | Hold the heading shown, then join the course. Vectors-To-Final is active |

- **The vector** cuts the final approach course at 30° or less and meets it at least 3 nm before the final approach fix, about
  2½ minutes later at 120 knots. Nothing joins the course for you: press NAV or APR on the autopilot, turn by hand, or press `N` to
  let the airplane follow the GPS.
- **Altitude** is the one published at the fix, or higher if the ground nearby needs it (1,000 ft above the highest point within
  3 nm). It is not ATC's minimum vectoring altitude.
- **Set back:** the speed the flight began with, the CDI on GPS, time warp at 1x. An autopilot that was steering holds the new
  heading and altitude.
- **Kept:** fuel, failures, weather, radio frequencies and the altimeter setting.
- **With X-Plane** (`--xplane-drive`, or a live `--xplane-feed`) it is not offered. See
  [BeyondATC](beyondatc.md#flying-the-approach-again).
