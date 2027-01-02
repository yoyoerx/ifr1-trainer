# octavi-ifr-trainer

An IFR procedures trainer for the **Octavi IFR-1**. It simulates a Garmin GNS 530, 530W or 430 with a
CDI/HSI, radios, transponder and an S-TEC 55X style autopilot. It flies on its own simple flight model, or
follows X-Plane when you want it to. You can also fly it from the keyboard.

Nav data comes from the FAA, so it covers the US only. It is for training practice, not real-world
navigation, and is not affiliated with Octavi, Garmin or Laminar Research.

## Quick start

You need Python 3.11 or later.

```
git clone https://github.com/yoyoerx/ifr1-trainer.git
cd ifr1-trainer
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
python -m datasrc.faa update              # download the current FAA nav data (needed once per 28-day cycle)
python main.py --plan "KBOS PVD KJFK"     # fly
```

Without an IFR-1, add `--no-device`. If the trainer says the IFR-1 did not open but it is plugged in, close
whatever else is using it: X-Plane (its Octavi plugin grabs the device), MobiFlight or the Octavi config
app. `python ifr1.py` shows what the device is sending.

## Common starts

```
python main.py --approach "KLNS I08"               # load an approach (ILS 08 at Lancaster)
python main.py --plan "KBOS PVD KJFK" --wind 300/25
python main.py --unit 530w                         # WAAS unit: LPV and other GPS glidepaths
python main.py --dual                              # a 530 and a 430 together
python main.py --layout stack                      # everything on one page, with mouse
python main.py --layout n7153w                     # photo panel of a Piper Cherokee
python main.py --wx-station KBOS                   # fly a downloaded winds-aloft forecast
python main.py --xplane-feed                       # follow X-Plane's aircraft
python -m batc                                     # flight planner for BeyondATC, and tick boxes for these options
```

## Guides

| Guide | What is in it |
|---|---|
| [Controls](docs/controls.md) | IFR-1 controls, every keyboard key, Morse idents, autopilot, time warp |
| [Panels](docs/panels.md) | The five panels, the GPS units, two units at once, the mouse |
| [Failures](docs/failures.md) | What can fail in flight, the switches and the checklists |
| [Approach grades](docs/scoring.md) | How each approach is graded, and what is not judged |
| [Nav data and charts](docs/nav-data.md) | FAA downloads, automatic updates, approach plates |
| [Wind and weather](docs/weather.md) | Winds aloft, METAR and TAF, automatic refresh |
| [X-Plane and tablets](docs/xplane-and-tablet.md) | Following X-Plane, current nav data in X-Plane, ForeFlight |
| [BeyondATC](docs/beyondatc.md) | The flight planner, and flying X-Plane's aircraft from the trainer |

## In flight

With the autopilot off, the aircraft follows the GPS flight plan by itself. `N` turns that off so that you steer
with `←`/`→`; `--manual` starts that way. `A` turns the autopilot on and `F1`-`F6` pick its modes.

**Touching the ground ends the flight.** The ground is solid everywhere in the US, hills and mountains included: the trainer
freezes and shows **LANDED** (on a runway, with the touchdown point, rate of descent and speed) or **CRASHED** (anywhere else). Restart it to fly again. The heights are averages over
about a quarter mile, so sharp peaks are lower than in reality. Towers and buildings are not solid. A flight that would start
below the ground starts 1,500 to 2,000 ft above it instead. This does not apply
while X-Plane is flying the aircraft. When the trainer is flying X-Plane's aircraft, a runway touchdown
[hands it back to X-Plane](docs/beyondatc.md#flying-x-planes-aircraft).

Each approach you fly gets [a grade](docs/scoring.md) of 0 to 100, where 70 or more is within the instrument rating's tolerances.
It is on the LANDED screen, in the text log of the flight (`data/logs/flights/`, the last 30 are kept), and printed when you quit.

## Options

| Option | Default | What it does |
|---|---|---|
| `--plan "FIX FIX ..."` | | Flight plan, by identifier |
| `--approach "ICAO IDENT [TRANSITION]"` | | Load an approach, e.g. `"KASE RNV-F"` |
| `--altitude FT`, `--tas KT` | 5000, 140 (`n7153w`: 119) | Starting altitude and true airspeed |
| `--manual` | off | Start with GPS-follow off |
| `--unit 530\|430\|530w` | 530 | [GPS unit](docs/panels.md#gps-units) |
| `--dual` | off | Add a second unit |
| `--terrain` | off | The GPS units have the [TERRAIN option](docs/panels.md#terrain): its page and alerts |
| `--gns-startup` | off | The GPS units begin with their [startup pages](docs/panels.md#switching-on) |
| `--layout NAME` | gps | [Panel](docs/panels.md): `gps`, `steam`, `stack`, `dual` or `n7153w` |
| `--ap-course manual\|auto` | manual | [What the course pointer shows](docs/controls.md#the-course-knob---ap-course) |
| `--ap-test` | off | The autopilot runs its [power-up test](docs/controls.md#modifier-knob-and-disconnect) when switched on |
| `--time-warp 1\|5\|10\|20` | 1 | Starting [speed](docs/controls.md#time-warp) |
| `--no-device` | off | Do not look for an IFR-1 |
| `--fuel-burn GPH` | 10 | [Fuel burn](docs/panels.md) at 75% power on the `n7153w` panel, gal/hr |
| `--ceiling FT`, `--visibility SM` | the METAR | Weather at the landing airport, for the [breakout line](docs/weather.md#breaking-out); a range such as `200-600` keeps you guessing |
| `--failures "ID,ID"` | none | What may [fail in flight](docs/failures.md), e.g. `"alternator,vacuum"` |
| `--failure-count N`, `--failure-window MIN-MAX`, `--failure-alert now\|late\|never` | 1, 5-45, late | How many fail, when, and whether the trainer names them |
| `--wind DIR/SPD` | calm | One wind for all altitudes |
| `--winds-aloft "ALT:DIR/SPD[/TEMPC] ..."` | | [Wind by altitude](docs/weather.md) |
| `--wx-station IDENT` | | Fly the downloaded forecast for a station |
| `--wx-auto-refresh` | off | [Keep weather up to date](docs/weather.md#automatic-refresh) |
| `--wx-metar-minutes`, `--wx-taf-minutes`, `--wx-winds-aloft-minutes` | 20, 60, 60 | How often it refreshes |
| `--xplane-feed` | off | [Follow X-Plane's aircraft](docs/xplane-and-tablet.md#following-x-plane) |
| `--xplane-drive` | off | [Fly X-Plane's aircraft](docs/beyondatc.md#flying-x-planes-aircraft) |
| `--xplane-host IP` | 127.0.0.1 | The PC that runs X-Plane |
| `--gdl90` | off | [Send position to a tablet](docs/xplane-and-tablet.md#tablet-apps) |
| `--gdl90-host IP`, `--gdl90-port N` | broadcast, 4000 | Where to send it |
| `--gdl90-discover` | off | Find ForeFlight and send to it |
| `--no-flight-log` | | Do not write a flight log |
| `--headless` | off | Run a few frames and exit, as a check |
| `--config PATH` | | Use this settings file |

**Settings file.** Any option can go in `octavi.toml` or `octavi.json` in the trainer folder, or in `config.toml` or
`config.json` in `~/.config/octavi-ifr-trainer/`. Use underscores in the names. The command line wins.

```toml
# octavi.toml
plan = "KBOS PVD KJFK"
unit = "430"
layout = "steam"
flight_log = false        # the same as --no-flight-log
```

## For developers

`pip install -e .[dev]` and `pip install numpy`, then `pytest`. The suite has over 1,000 tests and needs no hardware
or nav data.

| Document | What is in it |
|---|---|
| [ARCHITECTURE.md](ARCHITECTURE.md) | How the code fits together, conventions, data sources, decisions |
| [FINDINGS.md](FINDINGS.md) | Every behavior checked against the Garmin and S-TEC manuals, and each fix |
| [WORKING.md](WORKING.md) | What is open, known gaps, recent changes |
| [IFR-1 protocol](docs/ifr1-protocol.md) | The device's USB reports |
| [Autopilot review](docs/AUTOPILOT_POH_REVIEW.md) | The autopilot compared with the S-TEC manual |

## License

MIT; see [LICENSE](LICENSE). Bundled fonts, faceplates and magnetic model data have their own licenses, listed in
[assets/fonts/README.md](assets/fonts/README.md), [assets/instruments/PROVENANCE.md](assets/instruments/PROVENANCE.md)
and [assets/wmm/PROVENANCE.md](assets/wmm/PROVENANCE.md). The N7153W panel artwork is copyrighted, all rights reserved, and
not under the MIT License: see [assets/panels/PROVENANCE.md](assets/panels/PROVENANCE.md).
