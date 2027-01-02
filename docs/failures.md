# Failures

[Back to the README](../README.md)

The trainer can fail something in flight, for you to notice, work out and deal with. Nothing fails unless you allow it.

```
python main.py --layout n7153w --plan "KBOS PVD KJFK" --failures "alternator,vacuum,pitot"
```

| Option | Default | What it does |
|---|---|---|
| `--failures "ID,ID"` | none | What may fail, by the ids in the table below |
| `--failure-count N` | 1 | How many of them do, picked at random |
| `--failure-window MIN-MAX` | 5-45 | The minutes of flight between which each one starts, at random. One number is that exact minute; `0` is at once |
| `--failure-alert now\|late\|never` | late | When the trainer names the failure in the top bar: at once, after you have had time to notice (20 s to 4 minutes, by failure), or never |

They also work in the settings file (`failures`, `failure_count`, `failure_window`, `failure_alert`). On exit the trainer prints
what failed, when, and how long it took you to do the right thing. The flight log has it too. Time warp speeds failures up with the flight.

## Switches and checklists

Press `/` on any panel to open the window, and again (or `Esc`) to close it. While it is open:

- The key in front of each switch, or a click, works it: `1` MASTER, `2` LIGHTS, `3` PITOT HEAT, `4` COM2, `5` BOOST PUMP, `6` CARB HEAT,
  `7` ALTERNATE STATIC, `8` RESET BREAKERS, `9` GNS, `0` TRANSPONDER, `-` AUDIO PANEL, `=` MAGNETOS (BOTH, L, R), and on the panels
  that have them `[` GNS 2 and `]` AUTOPILOT. With `--dual`, COM2 is part of GNS 2 and goes with it.
- `n7153w` has neither of the last two. There `[` is AVIONICS LEFT and `]` AVIONICS CENTER, two of the toggles under the timers.
- On `n7153w` the seventh is BREAK VSI GLASS, as the airplane has no alternate static source. Broken is broken: it lasts the flight.
- `Up` / `Down`, or a click, go through the checklists. They are listed by what you see, not by what has failed.
- Below the switches are the gauges most panels lack: amps, vacuum, fuel and oil pressure, oil temperature.

If the trainer has named a failure, the window opens on its checklist. On `n7153w` the GENERATOR and AMP breakers on the panel work
as well, and the engine gauges show the failures. The other panels have no ammeter, so they show LOW VOLTS when the alternator gives nothing.

## What can fail

| Id | What you see | What to do | What can differ from time to time |
|---|---|---|---|
| `alternator` | Ammeter at zero. Later the battery runs down and the GPS, transponder, COM2, turn coordinator and electric gauges quit, in that order | Shed load. Reset a popped breaker once. None popped: master off for 30 s. Still zero: minimum load, land as soon as practical | Field breaker, output breaker, overvoltage relay, a short that pops the breaker again, or the alternator itself |
| `vacuum` | Attitude and heading indicators drift off, slowly at first. Turn coordinator, compass and pitot-static instruments disagree | Partial panel, no-gyro vectors | Which way they drift |
| `attitude` | Only the attitude indicator is wrong. Dead: it stops where it is, then sinks to one side over a minute and a half. Or it spins. Vacuum gauge, heading and all else are normal | Partial panel, but with the heading indicator | Dead or spinning, and which way |
| `heading` | Only the heading indicator is wrong: it no longer turns with the airplane, or it spins. Vacuum gauge and horizon are normal | Magnetic compass and timed turns, or the GPS track | Dead or spinning |
| `turn` | The turn coordinator shows no turn in a turn | Attitude and heading indicators; get out of the clouds | |
| `pitot` | Airspeed falls to zero, or acts like an altimeter: up in a climb, down in a descent | Pitot heat; fly a known power and attitude | Drain open, or blocked too |
| `static` | Altimeter stuck, VSI at zero, airspeed low above that altitude and high below it | Alternate static source, or on `n7153w` break the glass of the VSI. Altitude and airspeed then read a little high. With the glass broken the VSI is no use: it reads the wrong way round | |
| `carb_ice` | RPM drops, airspeed follows, then roughness, and after about 10 minutes the engine stops | Full carburetor heat until it clears. It gets a little worse first | |
| `magneto` | ENGINE ROUGH, rpm and airspeed a little down; carburetor heat does not help | Magnetos to L, then R, and stay on the smooth one | Which one is bad. On the bad one alone it is much worse |
| `engine` | The engine stops and nothing brings it back | 80 mph, nearest field, 7700 or 121.5, then the shutdown items | |
| `fuel_pump` | Fuel pressure at zero, the engine stops seconds later | Boost pump on; the engine restarts in about 5 s | |
| `oil` | Oil pressure falls to zero | Look at the temperature. Nearest airport either way | A leak: the temperature rises and the engine stops after 12 to 20 minutes. Or only the gauge |
| `airframe_ice` | ICE ON THE WING; the airspeed falls, and without pitot heat the pitot tube freezes too | Pitot heat, and 1,500 ft up or down. The ice then goes in about 10 minutes | |
| `autopilot` | The airplane rolls into a turn, or climbs or descends with the TRIM light on. It waits until the autopilot is flying | Disconnect it, and leave it off: engaged again, it does it again | Left, right, up or down |
| `com` | ATC DOES NOT ANSWER | The other COM's MIC. If that is dead too: squawk 7600 and follow 14 CFR 91.185, as the checklist says | COM1 only ("COM has failed" on the GNS), or every radio |
| `gns` | The first GNS goes dark, with its COM1 and NAV1 | Reset its breaker once; switch it off for 5 s and on; else COM2 and vectors | Breaker, a unit that only hangs, or dead for good |
| `transponder` | The transponder goes dark | The same; else tell ATC | The same |
| `raim` | INTEG and "RAIM position warning" on a GPS approach, past the final approach fix. It waits for one | Climb at once and go missed | |
| `smoke` | SMELL OF BURNING, later SMOKE IN THE CABIN | Master off; then everything off, master on, and back on one at a time. It returns with the one that caused it | GNS, COM2, transponder, audio panel or lights |
| `gps` | INTEG, the GPS needle flagged, no position on the unit's map | CDI to VLOC and a VOR or localizer; no GPS approach | |
| `nav1` | NAV flag on a good frequency, no ident | GPS, or NAV2 | |
| `glideslope` | GS flag on an ILS, the localizer stays | Localizer minimums, or go missed | |

The words in capitals at the left of the top bar (ENGINE ROUGH, SMELL OF BURNING, ICE ON THE WING, ATC DOES NOT ANSWER) are what you would
hear, smell or see, not the trainer naming the failure. `--failure-alert never` does not hide them.

Pitot heat and carburetor heat also prevent: that failure waits for as long as the heat is on.

A full battery lasts about 40 minutes with everything on, and about twice that with the lights and COM2 off. Switching the master
off darkens all radios for as long as it is off.

### Power switches

Each radio has its own switch, and what is off draws nothing, so the ammeter drops and the battery lasts longer: GNS 3.5 amps,
transponder 1.5, COM2 0.6, audio panel 0.5, autopilot 1.5, pitot heat 9, lights 9, boost pump 2. A GNS that is off takes its COM and NAV
receivers with it, and starts up from the beginning when it is back, [without its flight plan](panels.md#switching-on). With the audio panel off you hear COM1 only, as its fail-safe wiring does, and no idents.

On `n7153w` the units' own controls do the same: turn the GNS's or the SL 40's volume knob down past zero, press the transponder's OFF,
SBY, ON or ALT key, or click the audio panel's PILOT knob. Of the three toggles
under the timers, the left and center ones are avionics switches and the right one is pitot heat; click one to flip it, up is on. That the
left one feeds the GNS and the audio panel, and the center one COM2 and the transponder, is a guess.

The TXP and GPS/COM breakers pop out on the panel; click to reset.

### Where this comes from

- The ammeter, the two breakers and the 30 seconds with the master off: the Cherokee owner's handbook (pp. 9-10).
- The time the battery lasts, and the signs of vacuum, pitot and static failures: the FAA's Instrument Flying Handbook, FAA-H-8083-15B
  (pp. 5-2, 5-3 and 11-4 to 11-8).
- Breaking the VSI glass: the same handbook (p. 11-8). That the needle then goes the wrong way is worked out from how a VSI is built.
- Carburetor ice, power loss, fuel and oil pressure: the emergency sections of the Cherokee 180 handbooks of 1969 and 1972.
- INTEG, "Poor GPS coverage" and the missing airplane symbol: the GNS 430 Pilot's Guide.
- The airspeed, altimeter and VSI errors are worked out from the pressures shut in the blocked lines.
- How a dead or spinning attitude indicator moves is an estimate. So are all rates (how fast ice grows, a spinning gyro turns, gyros run down
  and oil is lost), the electrical loads, and the voltage at which each thing quits.

**For training only.** In the airplane, its own handbook and checklists count.

### Limits

- The autopilot and the heading you steer use the true attitude, heading and altitude, so a failed gyro or static port does not mislead them.
- The COM radios' sound in X-Plane and BeyondATC does not stop when the battery is flat, a radio is switched off or `com` has failed it.
- Airframe ice does not look at the temperature, and only the speed and the climb suffer.
- Following X-Plane (`--xplane-feed`), the instruments and radios fail but X-Plane's own engine keeps running.
- The moving map of the `gps` and `stack` panels stays, as a tablet with its own GPS would.

## Typical failures not simulated

| Failure | Why |
|---|---|
| A single wrong number: an altimeter off by 200 ft, a compass card turned over | Could be added the same way |
| Flaps, trim wheel, brakes, door open | The trainer has none of them to work |
| A failure that only shows in how the airplane handles | The trainer is not hand-flown: that is what X-Plane is for |
