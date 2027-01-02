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

- `1` to `8`, or a click, work the switches: MASTER, LIGHTS, PITOT HEAT, COM2, BOOST PUMP, CARB HEAT, ALTERNATE STATIC, RESET BREAKERS.
  On `n7153w` the seventh is BREAK VSI GLASS, as the airplane has no alternate static source. Broken is broken: it lasts the flight.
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
| `pitot` | Airspeed falls to zero, or acts like an altimeter: up in a climb, down in a descent | Pitot heat; fly a known power and attitude | Drain open, or blocked too |
| `static` | Altimeter stuck, VSI at zero, airspeed low above that altitude and high below it | Alternate static source, or on `n7153w` break the glass of the VSI. Altitude and airspeed then read a little high. With the glass broken the VSI is no use: it reads the wrong way round | |
| `carb_ice` | RPM drops, airspeed follows, then roughness, and after about 10 minutes the engine stops | Full carburetor heat until it clears. It gets a little worse first | |
| `fuel_pump` | Fuel pressure at zero, the engine stops seconds later | Boost pump on; the engine restarts in about 5 s | |
| `oil` | Oil pressure falls to zero | Look at the temperature. Nearest airport either way | A leak: the temperature rises and the engine stops after 12 to 20 minutes. Or only the gauge |
| `gps` | INTEG, the GPS needle flagged, no position on the unit's map | CDI to VLOC and a VOR or localizer; no GPS approach | |
| `nav1` | NAV flag on a good frequency, no ident | GPS, or NAV2 | |
| `glideslope` | GS flag on an ILS, the localizer stays | Localizer minimums, or go missed | |

Pitot heat and carburetor heat also prevent: that failure waits for as long as the heat is on.

A full battery lasts about 40 minutes with everything on, and about twice that with the lights and COM2 off. Switching the master
off darkens all radios for as long as it is off.

### Where this comes from

- The ammeter, the two breakers and the 30 seconds with the master off: the Cherokee owner's handbook (pp. 9-10).
- The time the battery lasts, and the signs of vacuum, pitot and static failures: the FAA's Instrument Flying Handbook, FAA-H-8083-15B
  (pp. 5-2, 5-3 and 11-4 to 11-8).
- Breaking the VSI glass: the same handbook (p. 11-8). That the needle then goes the wrong way is worked out from how a VSI is built.
- Carburetor ice, power loss, fuel and oil pressure: the emergency sections of the Cherokee 180 handbooks of 1969 and 1972.
- INTEG, "Poor GPS coverage" and the missing airplane symbol: the GNS 430 Pilot's Guide.
- The airspeed, altimeter and VSI errors are worked out from the pressures shut in the blocked lines.
- How a dead or spinning attitude indicator moves is an estimate. So are all rates (how fast ice grows, gyros run down
  and oil is lost), the electrical loads, and the voltage at which each thing quits.

**For training only.** In the airplane, its own handbook and checklists count.

### Limits

- The autopilot and the heading you steer use the true attitude, heading and altitude, so a failed gyro or static port does not mislead them.
- The COM radios' sound in X-Plane and BeyondATC does not stop when the battery is flat.
- Following X-Plane (`--xplane-feed`), the instruments and radios fail but X-Plane's own engine keeps running.
- The moving map of the `gps` and `stack` panels stays, as a tablet with its own GPS would.

## Typical failures not simulated yet

| Failure | Symptoms | Remedy |
|---|---|---|
| Two-way radio failure | No replies, no sidetone | Check volume, squelch, the other COM; squawk 7600; 14 CFR 91.185: route assigned, vectored, expected, filed; the highest of assigned, minimum and expected altitude |
| Heading indicator or turn coordinator alone | One instrument disagrees with the others | Cross-check, cover it, partial panel |
| Autopilot or trim runaway | Uncommanded pitch or roll, TRIM light | Disconnect, pull its breaker, trim by hand |
| Airframe ice | Airspeed falls at the same power, ice on the wing | Pitot heat, leave the icing altitude, no steep turns, fast approach |
| Magneto failure | RPM drop, roughness, no help from carburetor heat | Try L, R and BOTH; land as soon as practical |
| Engine failure that does not come back | No power with fuel, pumps and heat on | 80 mph, nearest field, 121.5 and 7700, then the shutdown items |
| Electrical smoke or fire | Smell, smoke | Master off, vents open, cabin heat off, land as soon as possible |
| GPS integrity lost inside the final approach fix | RAIM message | Go missed |
| GPS or transponder unit failure | Blank screen, or ATC loses the target | The other unit, the other radio; tell ATC |
