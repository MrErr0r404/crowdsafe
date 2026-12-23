# Assumptions log

## Conflicts in the brief and how they were settled

| Issue | Decision |
|---|---|
| Section 8 sets risk from the 95th percentile, but Section 19 requires a small hotspot to raise an alert. A crush of 30 in a zone of 1,000 is above the 95th percentile. | Risk uses the higher of P95 and the density at least 10 people experience. |
| Section 10's heuristic balances exits but sends part of every zone to every exit, so crowds cross. | The heuristic sets each exit's load. An exact assignment then swaps cohorts to cut walking time. |
| Section 10 lists a 5% improvement rule only. | A replan must also save at least 10 s, the time an approval takes. |
| Section 5 names cKDTree for neighbours. | A Numba cell list is used in the hot loop. cKDTree checks it in the tests. |
| "Full evacuation" needs a supervisor, but all plans move everyone. | Starting an evacuation is "full". Rerouting one already under way is routine. |
| The API has one decision endpoint for plans. | Entry-control recommendations are plans of kind `inflow` and use it too. |
| Sections 2 and 18 ask for no cloud and hashed passwords, but the demo must be quick. | Passwordless demo roles work from the same computer only. Real accounts use scrypt. |

## Simulation

- People are discs of 0.20 to 0.25 m radius. The model does not calculate physical crush forces, falls or injuries.
- Only drawn zones are walkable, so nobody can stand somewhere unmonitored.
- Walking speed follows Weidmann on local density in a 1 m disc, the person included. Queues can reach about 7 to 8 people/m² in this measure.
- A person touching someone ahead walks just below that person's pace. Head-on, people squeeze past at 0.05 m/s and step right.
- People judge congestion over about 3 m when choosing a path to their exit.
- Unguided people know every exit, go to the nearest and learn that one is closed within 10 m of it. They then choose the nearest open exit.
- Guidance reaches each person after approval plus their own reaction delay (log-normal, sigma 0.6, 120 s at most).
- Within a zone, guidance goes to the people closest to each assigned exit. This assumes stewards can split a zone sensibly.
- Nobody within 25 m of an open exit they are heading for is turned around, checked both when a plan is approved and when guidance reaches them. Guided reduced-mobility groups keep their exit unless it closes. Slower walkers get the shortest routes.
- Companions share a group's speed, exit and step-free needs.
- Stairs cut speed to 60%. Smoke within 5 m cuts it to 60%.
- A fire grows as a circle. People caught inside can leave, but routing avoids the area.
- A reserved responder route costs crowd routing 8 times more to cross. It is not a wall. If blocking it would cut off a zone, the planner allows crossing and says so.
- Escalation, expiry and replanning use run time, so they pass faster at 5× speed.

## Planner

- It uses zone counts, exit states and people near exits. It never looks at individual simulated people.
- It assumes 80% follow guidance, whatever the scenario's real value.
- Moving people off the active plan costs them the 10 s approval delay plus a slow reaction (95th percentile of a 15 s median, about 40 s).
- Shares are rounded to 5%.
- The time range assumes full compliance at the low end, and 60% compliance, 80% exit flow and 80% walking speed at the high end.
- A plan is rejected if a whole zone's average would reach critical. Dense queues at exits are normal and do not reject a plan.

## Entry planner

- People arrive at a steady rate within each part of the period, and nobody is waiting when the gates open. If a queue forms earlier, the real wait is longer.
- Each lane keeps the same speed all the time. Everyone waits; nobody gives up or changes gate.
- A lane takes 1 m of gate width. A queue holds 2 people/m² safely. Both need checking on site.
- Nobody leaves before the event starts. Zones without a set capacity count as 1 person/m².
- If a gate fails, it is closed for the whole period and its people split over the others in their usual proportions.
- "Timed arrival slots" assumes 80% keep to an evenly spread slot and the rest arrive as before.
- The queue model keeps admitting people after the pause time, so waits after it would be longer than shown.
- The simulator check starts five minutes before entry ends or must pause, with people already spread evenly over their zones. Standing people do not step aside, so crowding where arrivals meet them may be overstated.

## Real counts

- Counts are trusted as given. A zone is unknown until it is counted, and again when its last count is over 120 s old.
- Density is the count divided by the zone's drawn area. Obstacles are not subtracted. Without a densest-spot value the average is used, and data confidence falls from 80% to 60%.
- The forecast needs three counts of a zone to see a trend. Without entry and exit numbers it uses the trend alone.
- The zone's own setting decides between walking and standing levels, because counts do not show movement.
- No early alert is raised below 40% forecast confidence.

## Video counting

- The camera does not move, and each marked area is a flat rectangle of floor with correctly measured sides.
- A person stands where the bottom of their box is. If their legs are hidden, they are placed too far from the camera.
- Risk uses the median of the last 5 samples, one per second, so a level reacts about 2 s late. The count shown is the one for that second.
- Walking speed and flow in and out are not measured. They add nothing to the score, so video risk rests on density and its trend.
- The detector's confidence is fixed at 0.8. A blank or covered picture gives "Unknown", but a blurred or badly lit one does not.

## Needs calibration before any real use

Density levels, score weights, lane width and queue density in the entry planner, replan limits, 48 people/m/min on steps, compliance, group share, reaction delay, reduced-mobility speed, hotspot size of 10 people, and every value in `backend/engine/config/defaults.json`. A qualified crowd-safety professional must review them.

## Announcements

Wording is fixed in `backend/engine/config/announcements.json`. No human has reviewed any language yet, including the Hindi and Marathi, and the interface says so. Nothing is ever sent.
