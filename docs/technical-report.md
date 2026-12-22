# Technical report

All results are from simulation. They show how CrowdSafe behaves in its own model, not what would happen at a real event. Full tables: [results.md](results.md). Raw data for every seed: [results.json](results.json).

## What guidance changes

| Situation | Finding |
|---|---|
| Exit A blocked | Guidance clears the venue much sooner in every seed tested. |
| Everyone leaves, all exits open | Guidance gets 95% out sooner and cuts time in dense areas. |
| Normal egress, 3,000 people | A small gain: about 20 to 30 s off the total. The baseline still won 5 of 30 seeds. |
| Fire | 95% leave sooner. Total time is usually shorter, but in some seeds a few people leave very late (up to 544 s against a median near 300 s). |

### The late-replan problem, and its fix

Early versions made normal egress slower than no guidance. With small queues there is little to gain, and late replans sent slow walkers on long detours. Turning replans off after the first minute removed the problem (253 s against 363 s on seeds 201 to 210), which showed that they were the cause. A time cutoff would be unsafe in a real incident, so the faults behind it were fixed instead:

1. **Nobody close to an open exit is turned around.** At first there was no such rule. Then it was checked only when a plan was approved, but guidance lands after each person's reaction delay, when they may have nearly arrived. It is now checked at that moment too.
2. **Redirecting people has a cost.** The estimate now adds the approval delay and a slow reaction (about 50 s in total) for everyone moved off the active plan. Small paper gains no longer trigger a replan.
3. **Slower groups keep their exit** once guided, unless it closes.

Median total evacuation time in normal egress:

| Version | Seeds | Baseline | Guided | Seeds won by guidance |
|---|---|---|---|---|
| First version | 42 to 51 | 276 s | 404 s | 1 of 10 |
| Before this fix | 201 to 210 | 281 s | 363 s | 0 of 10 |
| Current | 201 to 210 | 281 s | 265 s | 9 of 10 |
| Current | 42 to 51 | 280 s | 262 s | 6 of 10 |
| **Current, seeds never used before** | 401 to 410 | 284 s | 255 s | 10 of 10 |

The fix was developed on seeds 201 to 210 and frozen before seeds 401 to 410 were run once. To repeat a set, run `python backend/scripts/evaluate.py --only compare --first-seed 401`.

**The cost:** fewer replans mean slightly more crowding. On seeds 201 to 210, time in red density under guidance rose from 37,037 to 41,261 person-seconds in normal egress. That is still well below the baseline's 60,506.

## Algorithms

- **Movement.** One Dijkstra flow field per exit on a 0.5 m grid, refreshed every 2 s and after each incident. Weidmann speed, separation, contact, and a token bucket at each exit.
- **Risk.** The brief's score and density levels. The final level is the higher of the two, with a 2 s delay to rise and 10 s to fall.
- **Forecast.** Theil-Sen trend over 20 s and a flow balance limited by people upstream.
- **Planner.** Cohorts of 50 go, longest walk first, to the exit that finishes them earliest. An exact assignment then shortens walking with the same exit loads. Up to three passes with congestion.
- **Baseline estimate.** Each part of the floor goes to its nearest exit, then on to the next if that is closed.

## Checks against known bounds

| Check | Bound or expectation | Simulated |
|---|---|---|
| 5,000 people, all exits open | No faster than 278 s | 418 s unguided in early runs |
| Planner's unguided estimate, all exits open | Should match the simulation | 418 s against 418 s |
| Planner's unguided estimate, Exit A blocked | Should match the simulation | 846 s against 788 s |
| Map redraws with 5,000 people | At least 30 per second | 144 per second in Microsoft Edge on the test laptop |

The two estimate rows compare a queue formula with the agent model for one seed. They used the same assumptions, so this is a consistency check, not proof of realism.

## Forecast quality

See the last table in [results.md](results.md). The combined forecast catches about nine in ten changes to red, but roughly one warning in three is false, and the typical warning time is only about 15 s. The trend method alone has fewer false alarms at almost the same recall. The brief asks for the higher of the two forecasts, so that is what runs. A stricter rule for showing warnings is the best next improvement.

## Known gaps

- **Not built:** all P2 items. Video, sensor, multi-level, weather visibility and phone views do not exist. The "data stale" and "unknown" rules are tested with made-up data only.
- **Not validated:** nothing has been compared with real crowd data. No crowd-safety professional has reviewed the thresholds.
- **Not reviewed:** the Hindi and Marathi announcements need a fluent speaker.
- **Responder routes** are drawn as a straight line between two clicks and can cross obstacles. Medical incidents get a proper route.
- **Reduced mobility** is a speed and a step-free need. Wheelchairs, carers' time and assisted carrying are not modelled.
- **Blueprint wall detection** was optional and is not built.
- **Live runs** end when the server restarts.
- **PostgreSQL** has a ready schema but has not been tested.
- **CI** has passed on Linux with Python 3.12 (GitHub Actions). Performance has only been measured on the one Windows laptop.
- **Accessibility** was designed for (icons with text, keyboard use, focus, contrast, colour-blind palette) but no WCAG audit or screen-reader test was done. The map itself cannot be explored by keyboard.

## Future work

1. Cut false warnings.
2. Find out why a few people leave very late in some fire runs.
3. Calibrate against recorded egress data with a safety professional.
4. Add a counting source behind `CrowdState`, starting with turnstiles.
