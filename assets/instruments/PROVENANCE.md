# Instrument art provenance

Every file here is tracked so it can be swapped or removed cleanly later. The
files in this directory are not original to this project.

## garmin-gns-530/faceplate.svg

| | |
|---|---|
| **Source** | `allanglen/c172-flight-sim-panel`, `parts/avionics/garmin-gns-530/faceplate.svg` |
| **URL** | https://github.com/allanglen/c172-flight-sim-panel |
| **Author** | Allan Glen |
| **License** | **Apache-2.0** (permissive; full text in `garmin-gns-530/LICENSE`) |
| **Pulled** | 2026-09-09, from `master` |
| **What it is** | A laser-cut + engrave vector of a real GNS 530 front panel — 165 x 120 mm, screen cutout, all button/knob cutouts, engraved labels (GARMIN, GNS 530, COM/VLOC, GPS, VOL/ID, DEFAULT NAV). |
| **How we use it** | Since 2026-12-31 only for a `gpsnav.Variant` that is not `native`, which no unit of the trainer is: the 530's front is now drawn in code (below). `render.py` loads it via `pygame.image.load_sized_svg` and recolours the red cut-strokes to a bezel grey. |
| **To replace** | Drop a new `faceplate.svg` in `garmin-gns-530/` (or delete it for the fallback). Only `render.Renderer._load_bezel` and the `_SCREEN_FRAC` rect touch it. |

## GNS 430 and 530 fronts, letters and icons (no files here)

Drawn in code: `gns430_bezel.py`, `gns430_font.py`, `gns430_screen.py` and the same three for the 530. The proportions, letter shapes, icons and page
layouts were measured from the figures of the GNS 430(A) Pilot's Guide and Reference (Garmin 190-00140-00 Rev. P) and the
GNS 530(A) one (190-00181-00 Rev. H) and redrawn. Neither guide nor any picture from them is in this repository. The 430's
faceplate SVG used before is gone.

## Not vendored

* **`sebmatton/jQuery-Flight-Indicators`** six-pack SVGs — repo README says MIT but
  the `LICENSE` file is GPL-3.0. Six-pack gauges are drawn as vectors instead.
* **FlightGear** instrument art — GPL-2.0; visual reference only.
