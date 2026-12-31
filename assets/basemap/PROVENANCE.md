# Land map and terrain - sources

The first two files are used by the GNS 430's map and TERRAIN pages, the third for hitting the ground. All sources are in the public domain; no credit is required, and it is given
here. Nothing in them comes from Garmin or Jeppesen. For training only, not for navigation.

## land.bin

Made by `python -m datasrc.landmap_build`, read by `landmap.py`. Pulled 2026-12-30. Simplified, cut into tiles and compressed.

| What | Source |
|---|---|
| US lakes, rivers, roads, railroads, borders, coast, towns | U.S. Geological Survey, National Atlas small-scale data, 1:1,000,000 (`prd-tnm.s3.amazonaws.com/StagedProducts/Small-scale`) |
| Canada and Mexico, and the national borders | Natural Earth 1:10m (`naturalearthdata.com`) |

Road numbers and town populations are of about 2010 to 2014, the date of the USGS layers.

## terrain.bin

Made by `python -m datasrc.terrain_build`, read by `terrain.py`. Pulled 2026-12-30. The highest value of the USGS 100-meter elevation grids (contiguous
US, Alaska, Hawaii, Puerto Rico; 2012) in each 30 arc-second cell, rounded up to 20 ft.

## ground.bin

Made with terrain.bin, from the same grids, read by `terrain.GroundGrid`. The average of each 15 arc-second cell in steps of 40 ft, or of
each 30 arc-second cell in steps of 20 ft in one-degree tiles where that comes to nearly the same.
