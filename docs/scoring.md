# The grade for each approach

Every final approach gets a grade of its own. Cruise, vectors and time on the ground do not count. For example:

```
KFDK ILS 23: 95 of 100, within instrument rating tolerances, landed
  course needle: average 6% of full scale, most 22% (right of course)
  glidepath needle: average 18% of full scale, most 68% (high)
  altitudes: NUMBE at 2,800 ft (lowest allowed 2,800), RICKE at 1,788 ft (lowest allowed 1,700)
  lowest 26 ft above the runway, 98 to 99 kt, steered by hand 100%
```

After a landing it is on the LANDED screen. Every grade is also in the flight log (`data/logs/flights/`), and all of them are printed when
you quit. After a missed approach nothing appears on the panel, because you are busy then.

## What the number means

70 or more means that everything stayed within the FAA's instrument rating standards (FAA-S-ACS-8C). 100 is a perfect approach. If one item
went outside, the grade is no higher than that item's.

| Item | Weight | Tolerance |
|---|---|---|
| Course needle, from the final approach fix | 40 | 3/4 of full scale |
| Glideslope or glidepath needle, when there is one | 40 | 3/4 of full scale |
| Altitude at each fix of the approach | 20 | 100 ft below the published altitude |

- A needle may be outside for 2 seconds in all.
- The needles count down to 200 ft above the runway, or to your lowest point if you go missed.
- With vectors-to-final, the fixes before the final approach fix do not count.
- An altitude above the published one is not marked down, and with a glideslope the step-down fixes after the final approach fix do not count.
- The grade is 69 at most if the CDI was on GPS during an ILS, or the course needle was flagged for more than 15 seconds and you went on.
- A crash is 0.

## When an approach begins and ends

It begins when you pass the final approach fix inbound, or join the final closer in, at least a mile out. An ILS that you tune without
loading it in the GPS counts from 5 miles out. It ends with a landing, a missed approach, turning away, a crash, or a restart. Circling to
another runway is allowed: the needles stop counting when you turn away. Less than 20 seconds of final is not graded.

## What it does not judge

- **Minimums.** The FAA's data does not have them. Compare the lowest height with your chart.
- **Airspeed.** The range is shown, but the trainer holds the speed for you.
- **Who was flying.** The last line says how much was steered by hand, by the autopilot or by GPS follow, which score well by themselves.
