# X-Plane and tablets

[Back to the README](../README.md)

All of this is optional. The trainer flies on its own without X-Plane.

| To | Use |
|---|---|
| Show X-Plane's flight on the trainer's panel | [`--xplane-feed`](#following-x-plane) |
| Fly X-Plane's aircraft from the trainer | [`--xplane-drive`](beyondatc.md#flying-x-planes-aircraft) |
| Give X-Plane current US nav data | [`faa2xp`](#current-nav-data-in-x-plane) |
| Show the trainer's position in ForeFlight or another app | [`--gdl90`](#tablet-apps) |

## Following X-Plane

```
python main.py --xplane-feed                       # X-Plane on this PC
python main.py --xplane-feed --xplane-host 192.168.1.20
```

The trainer takes its position, track, speed and attitude from X-Plane over UDP. If X-Plane goes quiet for
about two seconds, the trainer's own flight model carries on from the last position.

## Current nav data in X-Plane

X-Plane's bundled nav data is AIRAC 2406. `faa2xp` refreshes the US portion from
the cached FAA data (run `python -m datasrc.faa update` first):

```
python -m faa2xp build   --xplane "E:/SteamLibrary/steamapps/common/X-Plane 12"
python -m faa2xp install --xplane "..."          # dry run; add --yes to apply
python -m faa2xp status  --xplane "..."
python -m faa2xp restore --xplane "..." --yes    # exact undo (originals put back)
```

[`scripts\update-navdata.ps1`](nav-data.md#updating-every-cycle) does this for you each cycle.

It writes only into `Custom Data/` (`earth_nav/fix/awy/hold/msa/mora.dat` merged over the
default files; marker beacons and GLS approaches stay 2406, a copy of the default `CIFP/`, and `FAACIFP18`, which X-Plane reads US procedures
from). It never touches `Resources/default data`. Unofficial; not for real-world navigation.

## Tablet apps

```
python main.py --gdl90                             # broadcast to the network
python main.py --gdl90 --gdl90-host 192.168.1.50   # send to one tablet
python main.py --gdl90-discover                    # find ForeFlight and send to it
```

The trainer sends its position as **GDL90**, which ForeFlight, Garmin Pilot and FltPlan Go can show. It uses
UDP port 4000 (`--gdl90-port`). When you are following X-Plane, use X-Plane's own output instead.

Some Wi-Fi networks block broadcasts between devices. `--gdl90-discover` (which turns on `--gdl90`) gets around
that for ForeFlight: ForeFlight [announces itself](https://www.foreflight.com/connect/spec/) on UDP port 63093,
and the trainer then sends straight to that tablet. It goes back to broadcasting if the tablet goes quiet.
