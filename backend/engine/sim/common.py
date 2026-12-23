"""Constants and small formulas shared by the simulation and the planner."""
from __future__ import annotations

import numpy as np
from shapely.geometry import LineString

DT = 0.1
DWELL, MOVING, OUT, ARRIVING, SURGE, PENDING = range(6)
RHO_MAX = 5.4
MIN_SPEED = 0.05
DISCOVER_M = 10.0
ARRIVING_M = 25.0  # this close to an open exit, nobody is turned around
REFRESH_STEPS = 20
HAZARD_COST, RESERVED_COST = 30.0, 8.0


def weidmann(rho):
    """Speed factor from density. Zero density is full speed; at 5.4/m2 and above it is zero."""
    rho = np.asarray(rho, float)
    with np.errstate(divide="ignore"):
        f = 1 - np.exp(-1.913 * (1 / np.maximum(rho, 1e-9) - 1 / RHO_MAX))
    return np.clip(np.where(rho <= 0, 1.0, f), 0, 1)


def simplify(points, tol=0.75):
    if len(points) < 2:
        return [(round(float(x), 2), round(float(y), 2)) for x, y in points]
    return [(round(x, 2), round(y, 2)) for x, y in LineString(points).simplify(tol).coords]
