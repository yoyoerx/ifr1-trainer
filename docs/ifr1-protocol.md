# IFR-1 USB protocol

[Back to the README](../README.md)

How `ifr1.py` talks to the device. For what each control does in the trainer, see [controls.md](controls.md).

**Confirmed on real hardware** (IFR-1, Windows, 2026-09-09) — every control
decodes correctly with the layout below. hidapi keeps the report-id byte;
`product='IFR1'`, HID interface 2, usage 1/5. Diagnose any future unit with
`python ifr1.py raw`. Reference: <https://github.com/acehoss/IFR1-FlyWithLua>.

| Property      | Value                                                        |
|---------------|-------------------------------------------------------------|
| VID / PID     | `0x04D8` / `0xE6D6`                                          |
| Input report  | ID `0x0B`, pushed on any change                             |
| Output report | ID `0x0B`, 1 payload byte = AP-row LED bitmask              |

**Canonical frame** — `ifr1.py` always keeps the report-id byte at index 0
(synthesising it if a hidapi backend stripped it), so every offset below is
relative to that byte:

| Byte | Meaning                                                             |
|------|-------------------------------------------------------------------|
| 0    | report id `0x0B`                                                   |
| 1    | buttons A: `DCT 0x10`  `MNU 0x20`  `CLR 0x40`  `ENT 0x80`          |
| 2    | buttons B: `SWAP 0x01`  `KNOB 0x02`  `AP 0x40`  `HDG 0x80`         |
| 3    | buttons C: `NAV 0x01`  `APR 0x02`  `ALT 0x04`  `VS 0x08`           |
| 4    | reserved — stayed `00` for every control (the unit has 12 buttons); non-zero is surfaced as `UNKNOWN` |
| 5    | outer knob: signed delta since last report (-128..127)            |
| 6    | inner knob: signed delta since last report                        |
| 7    | mode selector: `0 COM1 1 COM2 2 NAV1 3 NAV2 4 FMS1 5 FMS2 6 AP 7 XPDR` |

> An earlier version parsed a *stripped* frame with these same offsets, i.e. it
> read the encoders/mode one byte too far (mode stuck on COM1). Fixed 2026-09-09;
> the decode logic + 23 captured frames are pinned by `tests/test_ifr1.py`.

The **KNOB press** toggles a latched "shift" in the modes that have a secondary
axis (COM1 heading, COM2 baro, NAV1/NAV2 course, XPDR mode); it clears on a
mode-selector change. This is how one dual encoder covers ~12 functions. (An
earlier build used *held* SWAP for this; that was removed - SWAP is now the
flip-flop / IDENT key only.)

LED bitmask (output): `bit0 AP  bit1 HDG  bit2 NAV  bit3 APR  bit4 ALT  bit5 VS`.
