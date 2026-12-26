"""The tools the model can call. Every result is small and carries a one-line `summary`."""
import json
import math
import re
from difflib import get_close_matches
from statistics import mean
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from .data import METRICS, SUMMABLE, Data, ToolError, fmt
from .rules import ISSUES, find_events
from .store import Store

Metric = Literal["energy_kwh", "water_kl", "chw_supply_temp_c", "pm25_ugm3"]
Issue = Literal["chilled_water", "water_leak", "air_quality", "after_hours_energy"]
START = Field(None, description="YYYY-MM-DD, or YYYY-MM-DDTHH:00 for an hour. Omit for the full week.")
END = Field(None, description="Inclusive, same format as start. Omit for a single day.")


class Args(BaseModel):
    model_config = ConfigDict(extra="forbid")


class LookupBuilding(Args):
    """Building facts: type, floors, area, facility manager, HVAC and plumbing teams."""
    building: str = Field(description="Building ID or name as the user wrote it, or 'all'")


class QueryReadings(Args):
    """Totals, averages, minimum and maximum of one sensor metric. Use 'all' to compare buildings."""
    metric: Metric
    building: str = Field(description="Building ID or name as the user wrote it, or 'all'")
    start: str | None = START
    end: str | None = END


class FindProblems(Args):
    """Check readings against the SOP limits. Use for: anything wrong, leaks, chilled-water faults,
    bad air, equipment left running overnight."""
    building: str = Field(description="Building ID or name as the user wrote it, or 'all'")
    issue: Issue | Literal["all"] = "all"
    start: str | None = START
    end: str | None = END


class SearchSops(Args):
    """Read a standard operating procedure (SOP). The only source for what an SOP says or tells staff
    to do. Always call it for such questions, even if an SOP ID was already mentioned."""
    query: str = Field(description="Topic or SOP ID, e.g. 'high chilled water temperature'")


class CreateWorkOrder(Args):
    """Create a work order. Only when the user asks for one in this message. Priority, team and
    evidence are filled in from the SOP and the readings."""
    building: str = Field(description="Building ID or name")
    issue: Issue | Literal["other"]
    date: str | None = Field(None, description="YYYY-MM-DD of the problem, if known")
    priority: Literal["P1", "P2", "P3"] | None = Field(None, description="Only for issue 'other'")
    team: Literal["hvac", "plumbing"] | None = Field(None, description="Only for issue 'other'")
    description: str | None = Field(None, max_length=400, description="Only for issue 'other'")


class ListWorkOrders(Args):
    """List stored work orders. Work orders cannot be edited or deleted."""


SPECS = {"lookup_building": LookupBuilding, "query_readings": QueryReadings,
         "find_problems": FindProblems, "search_sops": SearchSops,
         "create_work_order": CreateWorkOrder, "list_work_orders": ListWorkOrders}


def _schema(name, model):
    """Flatten pydantic's JSON schema; small models do better without anyOf and titles."""
    raw = model.model_json_schema()
    props = {}
    for key, p in raw.get("properties", {}).items():
        options = [o for o in p.get("anyOf", [p]) if o.get("type") != "null"]
        enum = [v for o in options for v in o.get("enum", [o["const"]] if "const" in o else [])]
        props[key] = {"type": "string"}
        if enum:
            props[key]["enum"] = enum
        if p.get("description"):
            props[key]["description"] = p["description"]
    return {"type": "function", "function": {
        "name": name, "description": " ".join(model.__doc__.split()),
        "parameters": {"type": "object", "properties": props, "required": raw.get("required", [])}}}


SCHEMAS = [_schema(n, m) for n, m in SPECS.items()]

STOP = set("a an and any are at be by can do does for from how i if in is it of on or our please "
           "say sop sops procedure should tell the there this to was we were what when which with "
           "about".split())
SYNONYMS = {"chiller": "chilled", "chw": "chilled", "cooling": "chilled", "aqi": "pm2", "pm25": "pm2",
            "dust": "air", "leakage": "leak", "leaks": "leak", "overnight": "after", "night": "after",
            "electricity": "energy", "power": "energy", "equipment": "energy"}


def _words(text):
    return [SYNONYMS.get(w, w) for w in re.findall(r"[a-z]+\d*", text.lower()) if w not in STOP]


class Tools:
    def __init__(self, data: Data, store: Store):
        self.data, self.store = data, store

    def run(self, name, arguments, session_id="", **_):
        """Returns (ok, result). Bad calls come back as readable errors, never exceptions."""
        if name not in SPECS:
            near = get_close_matches(str(name), SPECS, 1, 0.5)
            hint = f" Did you mean {near[0]}?" if near else ""
            return False, self._err(f"There is no tool '{name}'.{hint} Tools: {', '.join(SPECS)}.")
        if isinstance(arguments, str):
            try:
                arguments = json.loads(arguments or "{}")
            except ValueError:
                return False, self._err("Arguments were not valid JSON.")
        if not isinstance(arguments, dict):
            return False, self._err("Arguments must be a JSON object.")
        if name == "create_work_order":
            arguments = self._tidy_work_order(arguments)
        # Small models often send "" or "null" for an optional argument they mean to omit.
        cleaned = {k: v for k, v in arguments.items() if v not in (None, "", "null", "None")}
        try:
            args = SPECS[name](**cleaned)
        except ValidationError as e:
            why = "; ".join(f"{'.'.join(map(str, x['loc'][:1]))}: {x['msg']}" for x in e.errors())
            allowed = ", ".join(SPECS[name].model_fields) or "none"
            return False, self._err(f"Wrong arguments for {name}: {why}. Allowed arguments: {allowed}.")
        try:
            if name == "create_work_order":
                return True, self.create_work_order(args, session_id)
            return True, getattr(self, name)(args)
        except ToolError as e:
            return False, self._err(str(e))

    @staticmethod
    def _tidy_work_order(arguments):
        """The model likes to repeat the priority and team it just read. For an SOP issue both come
        from the rule, so ignore them. For 'other', accept a team name such as HVAC-Critical."""
        out = dict(arguments)
        if out.get("issue") in ISSUES:
            for key in ("priority", "team", "description"):
                out.pop(key, None)
        team = str(out.get("team") or "").lower()
        if team.startswith(("hvac", "pl")):
            out["team"] = "hvac" if team.startswith("hvac") else "plumbing"
        return out

    @staticmethod
    def _err(text):
        return {"error": text, "summary": text}

    def lookup_building(self, a):
        found = [self.data.buildings[b] for b in self.data.targets(a.building)]
        return {"buildings": found, "summary": " ".join(
            f"{b['name']} ({b['building_id']}) is a {b['type']} with {b['floors']} floors; "
            f"facility manager {b['facility_manager']}." for b in found)}

    def query_readings(self, a):
        bids = self.data.targets(a.building)
        lo, hi = self.data.period(a.start, a.end)
        unit, rows, last = METRICS[a.metric], [], {}
        for bid in bids:
            last = {t: v for t, v in self.data.series[bid, a.metric].items() if lo <= t <= hi}
            if not last:
                raise ToolError(f"No {a.metric} readings for {bid} in that period.")
            top, low = max(last, key=last.get), min(last, key=last.get)
            row = {"building_id": bid, "hours": len(last)}
            if a.metric in SUMMABLE:
                row["total"] = round(math.fsum(last.values()), 2)
            row |= {"average": round(mean(last.values()), 2),
                    "max": last[top], "max_at": fmt(top), "min": last[low], "min_at": fmt(low)}
            rows.append(row)
        rows.sort(key=lambda r: -r["max"])
        out = {"metric": a.metric, "unit": unit, "from": fmt(lo), "to": fmt(hi), "results": rows}
        if len(bids) == 1 and len(last) <= 6:
            out["hourly"] = {fmt(t): v for t, v in sorted(last.items())}
        elif len(bids) == 1 and hi.date() > lo.date():
            days = {}
            for t, v in last.items():
                days.setdefault(f"{t:%Y-%m-%d}", []).append(v)
            total = a.metric in SUMMABLE
            out["daily_total" if total else "daily_max"] = {
                d: round(math.fsum(v), 2) if total else max(v) for d, v in sorted(days.items())}
        out["summary"] = f"{a.metric} from {fmt(lo)} to {fmt(hi)}: " + " ".join(
            f"{r['building_id']} " + (f"total {r['total']} {unit}, " if "total" in r else "")
            + f"average {r['average']} {unit}, highest {r['max']} {unit} at {r['max_at']}." for r in rows)
        return out

    def find_problems(self, a):
        bids = self.data.targets(a.building)
        lo, hi = self.data.period(a.start, a.end)
        issues = list(ISSUES) if a.issue == "all" else [a.issue]
        events = find_events(self.data, bids, issues, lo, hi)
        scope = f"{', '.join(bids)} for {', '.join(issues)}, {lo:%Y-%m-%d} to {hi:%Y-%m-%d}"
        if not events:
            return {"checked": scope, "problems": [], "summary": f"No SOP limits were exceeded: {scope}."}
        shown = [{k: v for k, v in e.items() if v and k != "checks"} for e in events[:6]]
        text = " ".join(
            f"{e['building_id']}: {e['detail']}, {e['first_hour']} to {e['last_hour']}. "
            + (f"{e['sop_id']} calls for a {e['priority']} work order to {e['team']}."
               if e["priority"] else f"{e['sop_id']} needs no work order.") for e in events[:6])
        return {"checked": scope, "problems": shown, "more": max(0, len(events) - 6), "summary": text}

    def search_sops(self, a):
        wanted = set(_words(a.query))
        docs = {sid: (_words(t), set(_words(t.splitlines()[0]))) for sid, t in self.data.sops.items()}
        scores = {}
        for sid, (body, title) in docs.items():
            score = 5.0 if sid.lower() in a.query.lower() else 0.0
            for w in wanted:
                df = sum(w in b for b, _ in docs.values())
                if w in body:
                    score += math.log(1 + len(docs) / df) * (3 if w in title else 1)
            scores[sid] = score
        best = max(scores, key=scores.get)
        titles = [t.splitlines()[0].lstrip("# ") for t in self.data.sops.values()]
        if scores[best] == 0:
            raise ToolError(f"No SOP covers '{a.query}'. Available: {'; '.join(titles)}.")
        text = self.data.sops[best]
        return {"sop_id": best, "text": text, "summary": f"From {text.lstrip('# ')}"}

    def create_work_order(self, a, session_id):
        bid = self.data.resolve(a.building)
        b, todo = self.data.buildings[bid], ""
        if a.issue == "other":
            if not (a.priority and a.team and a.description):
                raise ToolError("Issue 'other' needs priority, team and description. Ask the user for "
                                "any that are missing.")
            team = b[f"{a.team}_team"]
            key = f"{bid}|other|{a.description.strip().lower()}"
            fields = dict(sop_id=None, priority=a.priority, description=a.description.strip())
        else:
            lo, hi = self.data.period(a.date, None)
            events = [e for e in find_events(self.data, [bid], [a.issue], lo, hi) if e["priority"]]
            if not events:
                raise ToolError(f"No work order created. No {a.issue} event at {bid} between "
                                f"{lo:%Y-%m-%d} and {hi:%Y-%m-%d} meets the SOP trigger. If the user still "
                                "wants one, use issue 'other' with priority, team and description.")
            e = max(events, key=lambda e: (-int(e["priority"][1]), e["peak"]))
            team = e["team"]
            key = f"{bid}|{a.issue}|{e['first_hour']}"
            text = f"{b['name']}: {e['detail']}. Window {e['first_hour']} to {e['last_hour']} IST. {e['checks']}"
            if e["notify"]:
                text += f" Notify facility manager {e['notify']}."
                todo = f" Nobody has been notified yet: the user must contact {e['notify']} themselves."
            fields = dict(sop_id=e["sop_id"], priority=e["priority"], description=text)
        order, created = self.store.create_work_order(
            key, session_id=session_id, building_id=bid, issue=a.issue, team=team, **fields)
        order.pop("session_id")
        verb = "Created" if created else "Already exists, no duplicate made:"
        return {"created": created, "work_order": order, **({"still_to_do": todo.strip()} if todo else {}), "summary":
                f"{verb} {order['work_order_id']}, {order['priority']}, assigned to {order['team']}. "
                f"{order['description']}{todo}"}

    def list_work_orders(self, a):
        orders = self.store.work_orders()
        rows = [{k: o[k] for k in ("work_order_id", "building_id", "issue", "priority", "team", "status")}
                for o in orders[-10:]]
        listing = "; ".join(f"{o['work_order_id']} {o['priority']} {o['building_id']} {o['issue']}"
                            for o in rows)
        return {"count": len(orders), "latest": rows, "summary":
                f"{len(orders)} work order(s) stored" + (f": {listing}." if rows else ".")}
