"""Grade the strict active target from simultaneous full-period measurements."""
import math

from pvt_deck_map import matrix_points

SUPPLIES = ("vdd", "vddr1", "vddr2", "vddr3", "vddr4")
COUPLED_MATRIX_RECORD = "20261201-034131-ca14b027.json"


def nonnegative(value):
    return type(value) in (int, float) and math.isfinite(value) and value >= 0


def grade(points, target_uw):
    """Return the verdict, explanation, and corners with a measured analog term.

    Each coupled observation covers the five analog supplies. The digital
    model has no supply terminal. Until a matched digital measurement and
    baseline exist, the measured sum is a lower bound at each corner.
    """
    required = set(matrix_points())
    covered = []
    failures = []
    for point in points or []:
        if not isinstance(point, dict):
            continue
        corner = (point.get("process"), point.get("temp_c"), point.get("vdd_v"))
        currents = point.get("delivered_cycle_a", {})
        window = point.get("window_ns", [])
        if (not isinstance(window, list) or not isinstance(currents, dict)
                or not isinstance(corner[0], str) or type(corner[1]) not in (float, int)
                or not nonnegative(corner[2]) or corner not in required or point.get("clock_period_ns") != 20_000
                or len(window) != 2 or not all(nonnegative(t) for t in window)
                or window[1] - window[0] != 20_000
                or point.get("rings_on") is not True or point.get("reset_released") is not True
                or not all(nonnegative(currents.get(rail)) for rail in SUPPLIES)):
            continue
        covered.append(point)
        analog = 1e6 * point["vdd_v"] * sum(currents[r] for r in SUPPLIES)
        if analog >= target_uw:
            failures.append(f"{corner[0]} / {corner[1]:g} C / {corner[2]:g} V ({analog:.2f} uW)")
    if failures:
        return "unmet", "measured supply terms reach the limit at " + ", ".join(failures), covered
    return "not measured", "matched digital leakage and switching measurements are unavailable", covered
