"""The four SOP triggers as plain code.

A 4B model cannot reliably scan 168 hourly values for consecutive-hour rules, so code
detects events and the model explains them. tests/test_rules.py fails if these
thresholds stop matching the SOP text.
"""
from datetime import timedelta
from statistics import mean

from .data import Data, fmt

CHW_WARN, CHW_HIGH, CHW_WARN_HOURS = 7.5, 9.0, 3
LEAK_FLOW, LEAK_HOURS, LEAK_ISOLATE = 1.0, 2, 3.0
PM_ADVISORY, PM_HIGH, PM_HIGH_HOURS, PM_NOTIFY = 60, 100, 2, 150
NIGHT_SHARE, NIGHT_HOURS = 0.45, 4

ISSUES = {
    "chilled_water": ("chw_supply_temp_c", "SOP-H02", "hvac_team"),
    "water_leak": ("water_kl", "SOP-W01", "plumbing_team"),
    "air_quality": ("pm25_ugm3", "SOP-A03", "hvac_team"),
    "after_hours_energy": ("energy_kwh", "SOP-E04", "hvac_team"),
}


def runs(series, test):
    """Group consecutive hours that pass test(ts, value) into lists of (ts, value)."""
    out, current = [], []
    for ts in sorted(series):
        if test(ts, series[ts]):
            if current and ts - current[-1][0] != timedelta(hours=1):
                out.append(current)
                current = []
            current.append((ts, series[ts]))
        elif current:
            out.append(current)
            current = []
    if current:
        out.append(current)
    return out


def event(data, bid, issue, run, priority, detail, notify=False, checks="", limit=None):
    _, sop, team_key = ISSUES[issue]
    b = data.buildings[bid]
    peak_ts, peak = max(run, key=lambda r: r[1])
    return {
        "building_id": bid, "issue": issue, "sop_id": sop,
        "first_hour": fmt(run[0][0]), "last_hour": fmt(run[-1][0]), "hours": len(run),
        "peak": peak, "peak_at": fmt(peak_ts),
        # Given ready-made because the model otherwise does the subtraction itself.
        "over_limit_by": round(peak - limit, 2) if limit else None,
        "priority": priority, "team": b[team_key] if priority else None,
        "work_order_needed": priority is not None,
        "detail": detail,
        "notify": b["facility_manager"] if notify else None,
        "checks": checks,
    }


def chilled_water(data, bid):
    series = data.series[bid, "chw_supply_temp_c"]
    critical = data.buildings[bid]["type"] == "data centre"
    for run in runs(series, lambda t, v: v > CHW_WARN):
        peak, over = max(v for _, v in run), sum(v > CHW_HIGH for _, v in run)
        if over:
            yield event(data, bid, "chilled_water", run, "P1" if critical else "P2",
                        f"Chilled-water supply peaked at {peak} °C, {over} hour(s) above {CHW_HIGH} °C",
                        notify=critical, checks="Check the standby chiller and start it if the "
                        "duty chiller has tripped." if critical else "", limit=CHW_HIGH)
        else:
            long = len(run) >= CHW_WARN_HOURS
            yield event(data, bid, "chilled_water", run, "P3" if long else None,
                        f"Chilled-water supply peaked at {peak} °C, {len(run)} hour(s) above "
                        f"{CHW_WARN} °C" + ("" if long else "; log and monitor only"), limit=CHW_WARN)


def water_leak(data, bid):
    if data.buildings[bid]["type"] == "residential":
        return
    series = data.series[bid, "water_kl"]
    found = [r for r in runs(series, lambda t, v: t.hour < 6 and v > LEAK_FLOW)
             if len(r) >= LEAK_HOURS]
    nights = len({t.date() for t in series if t.hour < 6})
    # Flow that breaches every single night is steady use, not a new leak. The SOP has no
    # exemption for it, so the breach is still reported, once, with a caveat.
    steady = nights >= 3 and len({r[0][0].date() for r in found}) == nights
    if steady:
        found = [max(found, key=lambda r: max(v for _, v in r))]
    for run in found:
        peak = max(v for _, v in run)
        checks = "Facility manager to check floor meter readings on site within 4 hours."
        if peak > LEAK_ISOLATE:
            checks += " Isolate riser valves floor by floor until the leak is found."
        detail = (f"Night water flow above {LEAK_FLOW} kl/h for {len(run)} consecutive hours, "
                  f"peak {peak} kl/h")
        if steady:
            detail += (f". Same on all {nights} nights in the data, so it may be normal use for "
                       "this building. The SOP gives no exemption; confirm with the facility "
                       "manager. Night with the highest peak shown")
        yield event(data, bid, "water_leak", run, "P1", detail, notify=True, checks=checks,
                    limit=LEAK_FLOW)


def air_quality(data, bid):
    for run in runs(data.series[bid, "pm25_ugm3"], lambda t, v: v >= PM_ADVISORY):
        peak = max(v for _, v in run)
        bad = max((len(r) for r in runs(dict(run), lambda t, v: v > PM_HIGH)), default=0)
        action = bad >= PM_HIGH_HOURS
        detail = f"Indoor PM2.5 peaked at {peak:g} µg/m³"
        detail += (f", {bad} consecutive hour(s) above {PM_HIGH} µg/m³" if bad else
                   f", {len(run)} hour(s) in the advisory band")
        if not action:
            detail += "; mention in the daily report, no work order"
        checks = "Inspect AHU filters and fresh-air dampers." if action else ""
        if peak > PM_NOTIFY:
            checks += " Tell occupants to keep windows closed."
        yield event(data, bid, "air_quality", run, "P2" if action else None, detail,
                    notify=peak > PM_NOTIFY, checks=checks.strip(), limit=PM_HIGH if action else PM_ADVISORY)


def after_hours_energy(data, bid):
    if data.buildings[bid]["type"] != "commercial office":
        return
    series = data.series[bid, "energy_kwh"]
    day = mean(v for t, v in series.items() if t.weekday() < 5 and 8 <= t.hour < 20)
    for run in runs(series, lambda t, v: (t.hour >= 20 or t.hour < 6) and v > NIGHT_SHARE * day):
        if len(run) >= NIGHT_HOURS:
            avg = mean(v for _, v in run)
            yield event(data, bid, "after_hours_energy", run, "P3",
                        f"After-hours energy averaged {avg:.1f} kWh for {len(run)} hours, "
                        f"{100 * avg / day:.1f}% of the weekday daytime average of {day:.1f} kWh "
                        f"(limit {NIGHT_SHARE:.0%})",
                        checks="Check BMS schedules and equipment left running.")


DETECTORS = {"chilled_water": chilled_water, "water_leak": water_leak,
             "air_quality": air_quality, "after_hours_energy": after_hours_energy}


def find_events(data: Data, bids, issues, lo, hi):
    """Rules run on the full series, then filter, so a run crossing midnight stays whole."""
    found = [e for bid in bids for i in issues for e in DETECTORS[i](data, bid)
             if e["first_hour"] <= fmt(hi) and e["last_hour"] >= fmt(lo)]
    return sorted(found, key=lambda e: (e["priority"] or "P9", e["first_hour"]))
