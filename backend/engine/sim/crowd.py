"""Who is in the crowd: groups, speeds, reactions, destinations and arrival times."""
from __future__ import annotations

import numpy as np

from ..venue.grid import CELL
from .common import DWELL, PENDING


class CrowdSetup:
    def _spawn_crowd(self):
        sc, rng, g = self.sc, self.rng, self.grid
        n0, n1 = sc.crowdSize, sc.arrivals.count
        n = n0 + n1
        index = {z: i for i, z in enumerate(g.zone_ids)}

        # Groups first, so members share a start area, speed, guidance and reaction.
        sizes: list[int] = []
        initial_groups = 0
        for part, total in enumerate((n0, n1)):
            left, grouped = total, int(round(total * sc.groupShare))
            while grouped >= 2:
                s = min(int(rng.integers(2, 6)), grouped)
                sizes.append(s)
                grouped -= s
                left -= s
            sizes += [1] * left
            if part == 0:
                initial_groups = len(sizes)
            else:  # arrival times follow this order, so groups and people on their own must be mixed
                sizes[initial_groups:] = rng.permutation(sizes[initial_groups:]).tolist() if total else []
        sizes_a = np.array(sizes)
        ng = len(sizes_a)
        self.group = np.repeat(np.arange(ng), sizes_a)
        self.leader = np.repeat(np.cumsum(sizes_a) - sizes_a, sizes_a)
        self.group_size = sizes_a

        def pick_zones(dist, count):
            if not dist:
                w = g.zone_area / g.zone_area.sum()
            else:
                w = np.zeros(len(g.zone_ids))
                for d in dist:
                    w[index[d.zoneId]] += d.share
                w /= w.sum()
            return rng.choice(len(w), size=count, p=w)

        g_zone = np.concatenate([pick_zones(sc.distribution, initial_groups),
                                 pick_zones(sc.arrivals.destinations or sc.distribution, ng - initial_groups)])
        self.x, self.y = np.zeros(n), np.zeros(n)
        gx, gy = np.zeros(ng), np.zeros(ng)
        for z in range(len(g.zone_ids)):
            members = np.nonzero(g_zone[:initial_groups] == z)[0]
            if len(members):
                cy, cx = np.nonzero(g.zone == z)
                k = rng.integers(0, len(cy), len(members))
                gx[members], gy[members] = cx[k], cy[k]
        ix = np.arange(n0)
        self.x[ix] = (gx[self.group[ix]] + rng.random(n0)) * CELL
        self.y[ix] = (gy[self.group[ix]] + rng.random(n0)) * CELL

        v0 = np.clip(rng.normal(sc.desiredSpeedMean, sc.desiredSpeedSd, n), 0.3, 2.0)
        self.rm = rng.random(n) < sc.reducedMobilityShare
        v0[self.rm] = np.clip(rng.normal(sc.reducedMobilitySpeed, 0.1, int(self.rm.sum())), 0.3, 2.0)
        slow = np.full(ng, np.inf)
        np.minimum.at(slow, self.group, v0)
        self.v0 = np.minimum(slow[self.group] * (1 + 0.3 * sc.urgency), 2.6)
        # Companions stay with a reduced-mobility member, so the whole group needs step-free routes.
        self.step_free = np.zeros(ng, bool)
        self.step_free[self.group[self.rm]] = True
        self.step_free = self.step_free[self.group]
        self.r = rng.uniform(0.20, 0.25, n)
        self.compliant = (rng.random(ng) < sc.compliance)[self.group]
        react = np.zeros(ng) if sc.reactionMedianSec == 0 else \
            np.minimum(rng.lognormal(np.log(sc.reactionMedianSec), 0.6, ng), 120)
        self.reaction = react[self.group]
        self.stop_at = rng.random(n)
        self.dest = g_zone[self.group]
        arrive = np.zeros(ng)
        when = np.sort(rng.random(ng - initial_groups))
        if profile := sc.arrivals.profile:
            done = np.cumsum([0, *profile]) / sum(profile)
            when = np.interp(when, done, np.linspace(0, 1, len(done)))
        arrive[initial_groups:] = when * sc.arrivals.durationSec
        self.arrive_at = arrive[self.group]
        nent = max(len(self.venue.entrances), 1)
        gate = np.arange(ng) % nent
        if sc.arrivals.entrances:
            share = {e.entranceId: e.share for e in sc.arrivals.entrances}
            upto = np.cumsum([share.get(e.id, 0) for e in self.venue.entrances])
            # Golden-ratio steps mix the gates evenly over time without using the random stream.
            gate = np.searchsorted(upto / upto[-1], np.arange(ng) * 0.6180339887 % 1, side="right")
        self.entrance = gate[self.group]
        self.state = np.full(n, DWELL, np.int8)
        self.state[n0:] = PENDING
        self.resume = self.state.copy()
        self.surge_until = np.zeros(n)
        self.start_at = np.full(n, np.inf)
        self.target = np.full(n, -1, np.int16)
        self.assigned = np.full(n, -1, np.int16)
        self.assigned_at = np.full(n, np.inf)
        self.known = np.zeros(n, np.int64)          # bitmask of exits this person believes are closed
        self.known_next = np.zeros(n, np.int64)     # the same, as announced with the pending guidance
        self.hx, self.hy = np.zeros(n), np.zeros(n)
        self.rho, self.speed = np.zeros(n), np.zeros(n)
        self.opposed = np.zeros(n)
        self.exit_time = np.full(n, np.nan)
