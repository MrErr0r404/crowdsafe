# Technical report

Except for video counting, all results are from simulation. They show how CrowdSafe behaves in its own model, not what would happen at a real event. Full tables: [results.md](results.md). Raw data for every seed: [results.json](results.json).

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

**The cost:** fewer replans mean slightly more crowding. On seeds 201 to 210, time at high-risk density under guidance rose from 37,037 to 41,261 person-seconds in normal egress. That is still well below the baseline's 60,506.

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

See the last table in [results.md](results.md). The combined forecast catches about nine in ten changes to red, but about three warnings in ten are false, and the typical warning time is only about 18 s. (It was 35% and 15 s before the arrival fix described under Entry planner. The forecast did not change; the simulated crowds did.) The trend method alone has fewer false alarms at almost the same recall. The brief asks for the higher of the two forecasts, so that is what runs. A stricter rule for showing warnings is the best next improvement.

## Entry planner

Each gate is a queue: people arrive by the given pattern and leave at lanes × lane speed. The lanes needed are the fewest that keep both the wait and the queue inside their limits. For 3,000 people in 60 minutes at 10 people per lane per minute, the tests check these against hand calculations:

| Arrivals | Lanes | Longest wait | Lanes for no queue |
|---|---|---|---|
| Even | 4 | 15 min | 5 |
| 75% in the second half | 5 | 15 min | 8 |

It has not been compared with a real gate. Lane speed and arrival pattern decide the result, so measure both.

**A fault it exposed:** people arriving during a simulated run were ordered groups first, then people on their own, so "even" arrivals came mostly early. This is fixed. It changed only runs with arrivals, which in the published results means the arrival-surge part of the forecast table. That table has been measured again.

## Video counting

People are found with YOLOX-S, a general object detector (Apache 2.0), run on the whole picture and on four enlarged parts. It was tested on the [Mall dataset](https://personal.ie.cuhk.edu.hk/~ccloy/downloads_mall_dataset.html): one shopping-centre webcam, 640 × 480, every head labelled. Settings were chosen on frames 1 to 800. These are 114 later frames:

| People really there | Frames | Average error | Average over or under |
|---|---|---|---|
| 20 to 24 | 8 | 4.0 people (18%) | +2.8 |
| 25 to 34 | 70 | 2.5 people (8%) | +0.5 |
| 35 to 46 | 36 | 2.9 people (7%) | -1.5 |
| **20 to 46** | 114 | 2.7 people (8%) | 0.0 |

**The total looks better than the detail.** Only 75% of the people it marked were real and in the right place, and it found 75% of those there. The two kinds of mistake cancel out in a total. In a small marked area they may not.

An earlier version scored 3.0 people (9%) on similar frames but often counted one person twice. That was seen on frames 1200 to 1259 and fixed, so those frames are left out above.

**Not known:** accuracy in a dense crowd, at night, from other angles or on Indian festival or station footage. The test footage never came near a red level. People hide each other in a dense crowd, so counts there are probably too low, which is the dangerous direction. The density in people/m² was not checked against real measurements either.

To repeat it, download the dataset (research use only, not included here) and run `python backend/scripts/evaluate_video.py <folder>`. On the test laptop, one second of video takes about half a second to count.

## Known gaps

- **Real counts** have been tested with made-up numbers only. How accurately people count a dense crowd was not studied, and forecasts from minute-by-minute counts have not been measured.
- **Forecast map** colours whole zones. It does not predict where inside a zone a crush forms.
- **Not built:** live cameras, sensors, multi-level venues, weather visibility and phone views. The "data stale" rule is tested with made-up data only.
- **Video counts** are analysed after the event. They do not feed live runs or evacuation plans.
- **Not validated:** apart from the video head counts above, nothing has been compared with real crowd data. No crowd-safety professional has reviewed the thresholds.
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
4. Test video counting on dense, labelled footage, then try a crowd-density model beside the detector.
5. Connect a live camera.
