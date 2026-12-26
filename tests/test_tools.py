import csv
import json

import pytest

from app import rules
from app.context import tokens
from app.store import Store
from tests.conftest import DATA


def problems(tools, **kw):
    ok, r = tools.run("find_problems", kw)
    assert ok, r
    return r["problems"]


def test_thresholds_match_sop_text(data):
    s = data.sops
    for text in ("7.5 to 9.0 °C", "3 hours or more"):
        assert text in s["SOP-H02"]
    assert "**1.0 kl/h** for **2 or more" in s["SOP-W01"] and "above 3.0 kl/h" in s["SOP-W01"]
    for text in ("60 to 100", "Above 100 for 2 or more", "Above 150"):
        assert text in s["SOP-A03"]
    assert "**45%**" in s["SOP-E04"] and "4 or more consecutive" in s["SOP-E04"]
    assert (rules.CHW_WARN, rules.CHW_HIGH, rules.CHW_WARN_HOURS) == (7.5, 9.0, 3)
    assert (rules.LEAK_FLOW, rules.LEAK_HOURS, rules.LEAK_ISOLATE) == (1.0, 2, 3.0)
    assert (rules.PM_ADVISORY, rules.PM_HIGH, rules.PM_HIGH_HOURS, rules.PM_NOTIFY) == (60, 100, 2, 150)
    assert (rules.NIGHT_SHARE, rules.NIGHT_HOURS) == (0.45, 4)


@pytest.mark.parametrize("name", ["GIFT-D1", "d1", "Data Centre 1", "the data center"])
def test_building_aliases(data, name):
    assert data.resolve(name) == "GIFT-D1"


@pytest.mark.parametrize("name", ["GIFT-X9", "Tower 3", "Data Centre 2", "tower", "commercial office"])
def test_unknown_building_is_an_error_not_a_guess(tools, name):
    ok, r = tools.run("query_readings", {"metric": "pm25_ugm3", "building": name})
    assert not ok and "No building" in r["error"] and "GIFT-T1" in r["error"]


def test_daily_water_total_matches_csv(tools):
    rows = csv.DictReader(open(DATA / "readings.csv", encoding="utf-8"))
    want = sum(float(r["value"]) for r in rows if r["building_id"] == "GIFT-T2"
               and r["metric"] == "water_kl" and r["timestamp"].startswith("2026-12-11"))
    ok, r = tools.run("query_readings", {"metric": "water_kl", "building": "Tower 2", "start": "2026-12-11"})
    assert ok and r["results"][0]["total"] == round(want, 2) and r["results"][0]["hours"] == 24


def test_dates_outside_the_data(tools):
    ok, r = tools.run("query_readings", {"metric": "energy_kwh", "building": "GIFT-T1", "start": "2026-12-01"})
    assert not ok and "2026-12-07 to 2026-12-13" in r["error"]


def test_worst_air(tools):
    _, r = tools.run("query_readings", {"metric": "pm25_ugm3", "building": "all"})
    assert (r["results"][0]["building_id"], r["results"][0]["max"], r["results"][0]["max_at"]) == (
        "GIFT-R1", 151.0, "2026-12-09 20:00")
    assert "total" not in r["results"][0]


def test_data_centre_chiller_event(tools):
    [e] = problems(tools, building="GIFT-D1", issue="chilled_water")
    assert (e["priority"], e["team"], e["peak"], e["hours"], e["notify"]) == (
        "P1", "HVAC-Critical", 11.2, 4, "Vikram Desai")


def test_single_warm_hour_needs_no_work_order(tools):
    [e] = problems(tools, building="GIFT-T2", issue="chilled_water")
    assert e["peak"] == 8.4 and "priority" not in e


def test_overnight_energy_run_stays_whole_across_midnight(tools):
    [e] = problems(tools, building="all", issue="after_hours_energy", start="2026-12-11")
    assert (e["building_id"], e["hours"], e["first_hour"], e["last_hour"]) == (
        "GIFT-T1", 10, "2026-12-10 20:00", "2026-12-11 05:00")


def test_leaks_and_steady_data_centre_flow(tools):
    found = {e["building_id"]: e for e in problems(tools, building="all", issue="water_leak")}
    assert set(found) == {"GIFT-T2", "GIFT-D1"}  # residential is exempt
    assert found["GIFT-T2"]["peak"] == 3.49 and "all 7 nights" not in found["GIFT-T2"]["detail"]
    assert "all 7 nights" in found["GIFT-D1"]["detail"]


def test_air_advisory_versus_action(tools):
    found = {e["building_id"]: e for e in problems(tools, building="all", issue="air_quality")}
    assert found["GIFT-R1"]["priority"] == "P2" and "priority" not in found["GIFT-T1"]


@pytest.mark.parametrize("query,sop", [
    ("high chilled water temperature", "SOP-H02"), ("water leak at night", "SOP-W01"),
    ("PM2.5 air quality", "SOP-A03"), ("equipment left running overnight", "SOP-E04"),
    ("what does SOP-W01 say", "SOP-W01"), ("chiller", "SOP-H02")])
def test_sop_search(tools, query, sop):
    ok, r = tools.run("search_sops", {"query": query})
    assert ok and r["sop_id"] == sop


def test_sop_search_miss(tools):
    ok, r = tools.run("search_sops", {"query": "lift breakdown"})
    assert not ok and "No SOP covers" in r["error"]


def test_bad_calls_return_readable_errors(tools):
    assert "Did you mean query_readings" in tools.run("query_reading", {})[1]["error"]
    assert "Allowed arguments" in tools.run("query_readings", {"metric": "gas", "building": "T1"})[1]["error"]
    assert "Extra inputs" in tools.run("lookup_building", {"building": "T1", "x": 1})[1]["error"]
    assert "Cannot read date" in tools.run(
        "query_readings", {"metric": "water_kl", "building": "T1", "start": "last Tuesday"})[1]["error"]
    assert not tools.run("lookup_building", "{oops")[0] and not tools.run("lookup_building", [1])[0]


def test_every_result_is_small(tools):
    for name, args in [("lookup_building", {"building": "all"}), ("find_problems", {"building": "all"}),
                       ("query_readings", {"metric": "energy_kwh", "building": "all"}),
                       ("query_readings", {"metric": "energy_kwh", "building": "T1"}),
                       ("search_sops", {"query": "chiller"})]:
        ok, r = tools.run(name, args)
        assert ok and tokens(r) < 1500, (name, tokens(r))


def test_work_order_is_filled_from_data_deduplicated_and_durable(tools, tmp_path):
    ok, first = tools.run("create_work_order", {"building": "GIFT-D1", "issue": "chilled_water"}, session_id="s")
    order = first["work_order"]
    assert ok and first["created"] and (order["priority"], order["team"]) == ("P1", "HVAC-Critical")
    assert "11.2 °C, 4 hour(s) above 9.0 °C" in order["description"]
    _, again = tools.run("create_work_order", {"building": "D1", "issue": "chilled_water"}, session_id="s2")
    assert not again["created"] and again["work_order"]["work_order_id"] == order["work_order_id"]
    assert len(Store(tmp_path / "ops.db").work_orders()) == 1  # a new process sees it


def test_no_work_order_without_an_sop_trigger(tools, store):
    ok, r = tools.run("create_work_order", {"building": "GIFT-T2", "issue": "chilled_water"})
    assert not ok and "meets the SOP trigger" in r["error"] and store.work_orders() == []
