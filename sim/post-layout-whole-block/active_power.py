"""Grade the strict active target from simultaneous full-period measurements."""
import math

from pvt_deck_map import matrix_points

SUPPLIES = ("vdd", "vddr1", "vddr2", "vddr3", "vddr4")


def nonnegative(value):
    return type(value) in (int, float) and math.isfinite(value) and value >= 0


def grade(points, target_uw):
    """Return the verdict, explanation, and corners with a measured analog term.

    Each observation covers the five analog supplies. Only matched digital
    leakage and switching measurements may complete it. Liberty estimates
    live outside this structure. Missing terms leave a nonnegative lower bound.
    """
    required = set(matrix_points())
    covered = []
    complete = set()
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
        digital = [point.get(k) for k in ("measured_digital_leakage_uw", "measured_digital_switching_uw")]
        measured = analog + sum(v for v in digital if nonnegative(v))
        if measured >= target_uw:
            failures.append(f"{corner[0]} / {corner[1]:g} C / {corner[2]:g} V ({measured:.2f} uW)")
        if all(nonnegative(v) for v in digital):
            complete.add(corner)
    if failures:
        return "unmet", "measured supply terms reach the limit at " + ", ".join(failures), covered
    if complete == required and len(covered) == len(required) == len(points):
        return "met", f"complete measured totals below {target_uw:g} uW at all {len(required)} points", covered
    return "not measured", f"complete active-power totals at {len(complete)} of {len(required)} required points", covered
