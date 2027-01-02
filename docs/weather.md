# Wind and weather

[Back to the README](../README.md)

Wind can be one direction and speed for all altitudes, or a profile that the trainer interpolates
at your altitude. With a temperature, the profile also changes true airspeed for a held IAS.

## Setting the wind by hand

```
python main.py --winds-aloft "3000:280/20/-05 9000:300/35/-15 18000:310/55/-30"
```

`ALT:DIR/SPD[/TEMPC]` — altitude ft MSL, direction true degrees, speed knots,
temperature (optional) Celsius. `--wind DIR/SPD` still works as the uniform
fallback when `--winds-aloft` is not given.

## Live weather

`datasrc.wx` downloads METARs, TAFs and winds aloft and keeps them in `data/wx/`. The trainer itself
only reads that cache.

```
python -m datasrc.wx metar KLNS KJFK        # current METARs
python -m datasrc.wx taf KLNS               # current TAF
python -m datasrc.wx winds-aloft KBOS       # winds/temps aloft over one station
python -m datasrc.wx winds-aloft XYZ --lat 41.5 --lon -72.1   # any point
python -m datasrc.wx status                 # what's cached, and how stale

python main.py --wx-station KBOS            # fly the cached forecast
```

### Where winds aloft come from

The NWS stopped issuing its coded winds-aloft tables (FB, formerly FD) for CONUS, Alaska and Hawaii on
3 November 2026 (NWS SCN 26-47), and its suggested replacement has no API. `winds-aloft` therefore asks
[Open-Meteo](https://open-meteo.com/en/docs/gfs-api) (free, no key, non-commercial use) for NOAA's own model
output (HRRR, then GFS) and interpolates it to the usual levels: 3000, 6000, 9000 and 12000 ft, and FL180,
240, 300, 340 and 390. Levels within 1500 ft of the ground are left out.

One fetch holds the next 24 hourly forecasts, and the trainer flies the hour nearest the current time.
`--model` forces a specific Open-Meteo model.

The station can be any airport, VOR, NDB or fix in the cached FAA nav data
(it is only used for its position); `--lat/--lon` skip the lookup. `--wx-region` is
obsolete and ignored.

### Reading it in flight

The `stack` panel's **WX** tab shows the METAR and TAF of the airports in
your flight plan. Fetch them first:

```
python -m datasrc.wx metar KBOS KJFK
python -m datasrc.wx taf KBOS KJFK
python main.py --plan "KBOS ... KJFK"   # then Shift+PgUp to AUX, PgDn to Weather
```

On the GNS page, press the KNOB and turn the outer knob to change airport.

## Air pressure

The altimeter reads right when it is set to the altimeter setting of the nearest downloaded METAR, within 100 nm and up
to 3 hours old. The planner downloads METARs for its route, and so do the commands above. Without one the pressure is
29.92. Each 0.01 off the right setting is 10 ft on the altimeter, and the autopilot follows the altimeter.

## Breaking out

The trainer has no outside view. Within 15 nm of the landing airport, the top bar says what you would see, on every panel:

| Line | Meaning |
|---|---|
| `IN CLOUD` | You are above the ceiling. The trainer does not know where the cloud tops are |
| `BROKEN OUT, RUNWAY 08 NOT IN SIGHT` | Below the ceiling, but the visibility is too low to see the runway from here, or it is behind you |
| `APPROACH LIGHTS IN SIGHT` | The approach lights are within the visibility, the runway is not yet |
| `RUNWAY 08 IN SIGHT` | The runway is within the visibility |
| `NO METAR NEAR KMRB` | No METAR from the last 3 hours within 30 nm of the airport |

In front of it is the weather used, such as `KMRB CEILING 400 VIS 3/4`. The landing airport and runway are those of the loaded
approach. Without one it is the last airport of the plan, or a Direct-To airport, and any of its runways counts.

The weather is the airport's downloaded METAR, or the nearest one. The ceiling is its lowest broken, overcast or vertical
visibility layer. To practice with other weather, set it in the planner or on the command line:

```
python main.py --ceiling 300 --visibility 1/2
python main.py --ceiling 200-600 --visibility 1/2-2     # picked at random, and not shown: will you break out?
```

A range is picked again for each approach. The line does not know the approach's minimums, since the FAA's procedure data has none:
take them from the plate. It leaves out runway visual range, cloud tops and that a runway can be hard to pick out by day. At
minimums with neither in sight, go missed (14 CFR 91.175).

Where approach lights are, and how long, comes from the FAA's airport data, from the next download on
(`python -m datasrc.faa update --force` gets it now). Until then, every runway with an ILS is taken to have 2,400 ft of them.

## Automatic refresh

`--wx-auto-refresh` keeps downloading in the background: METARs and TAFs for the airports in the flight
plan and, with `--wx-station`, the winds aloft. It is off by default.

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

The first download happens at start-up. A failed one is retried on the same schedule; check
`python -m datasrc.wx status` if the numbers look old. New winds are applied in flight, unless you set
the wind by hand with `--winds-aloft`.
