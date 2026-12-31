# Nav data and charts

[Back to the README](../README.md)

The trainer uses the FAA's free digital products only, so it covers the **US only**. They change every
28 days (the AIRAC cycle). The trainer shows when the data expires and warns you once it has, but it keeps
working.

## Downloading a cycle

```
python -m datasrc.faa update                 # current cycle: procedures, navaids, airports, frequencies
python -m datasrc.faa status                 # what is cached, and until when it is valid
python -m datasrc.faa update --kinds cifp,nasr,artcc,airspace,obstacles   # everything, see below
```

Files go to `data/faa/<cycle>/`, which is not in git. The first start after a download takes about two
seconds longer while the trainer builds its own copy.

| Kind | What it gives you | Default |
|---|---|---|
| `cifp` | Procedures, airways, navaids, waypoints, runways | yes |
| `nasr` | Frequencies, runway surface and lighting, Flight Service outlets | yes |
| `artcc` | Center sites and frequencies, for the Nearest ARTCC page | no |
| `airspace` | Class B, C and D boundaries for the map, the Nearest Airspace page and airspace alerts (about 150 MB) | no |
| `obstacles` | Towers and other obstacles of 200 ft or more, for the [TERRAIN page](panels.md#terrain) of the GNS 430 (about 21 MB). The FAA renews it daily; the trainer uses the newest one you have, also from an earlier cycle | no |

With `airspace` cached, the message page warns when you are near, heading into or inside Class B, C or D.
These alerts cannot be turned off.

## Land map and terrain

These come with the trainer, in `assets/basemap/`, and do not expire: `land.bin` (water, borders, roads, railroads, towns),
`terrain.bin` (the highest ground in each 30 arc-second cell, for TERRAIN) and `ground.bin` (the average ground, which the aircraft
can hit). Their sources are listed in
[PROVENANCE.md](../assets/basemap/PROVENANCE.md). `python -m datasrc.landmap_build` and `python -m datasrc.terrain_build` remake
them; there is normally no reason to.

## Updating every cycle

`scripts\update-navdata.ps1` does the whole refresh: the current cycle, its chart list and, if X-Plane is
behind, the [X-Plane nav data](xplane-and-tablet.md#current-nav-data-in-x-plane). It skips X-Plane while the sim
is running, and does nothing when all is current, so it suits Windows Task Scheduler on each 28-day date. Pass
`-XPlane` and `-Python` if your paths differ from its defaults. It logs to `data\logs\update-navdata.log`.

## Approach plates

The FAA's plates (d-TPP) are one PDF per chart, downloaded when you ask for them.

- **AUX > Charts** on the GNS: outer knob for the airport, inner knob for the chart, `ENT` to open it in
  your PDF viewer.
- **PLATE** tab on the `stack` panel: draws the plate in the panel.

Both list the airports in your flight plan. If the cycle's chart list (about 16 MB) is missing, `ENT` or the
tab's button downloads it.

```
python -m datasrc.dtpp update-index         # chart list, once per cycle
python -m datasrc.dtpp list KLNS            # charts for an airport
python -m datasrc.dtpp fetch KLNS 4         # download chart 4 from that list
python -m datasrc.dtpp open KLNS 4          # download and open it
```

Airports in Alaska and Hawaii (`PA..`, `PH..`) are not matched to their charts yet.
