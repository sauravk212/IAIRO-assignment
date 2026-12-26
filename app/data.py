"""Loads the starter kit once at startup. 2,688 rows fit easily in memory."""
import csv
import json
import re
from collections import defaultdict
from datetime import datetime, timedelta

METRICS = {
    "energy_kwh": "kWh",
    "water_kl": "kl",
    "chw_supply_temp_c": "°C",
    "pm25_ugm3": "µg/m³",
}
SUMMABLE = {"energy_kwh", "water_kl"}  # adding up temperatures is meaningless


class ToolError(Exception):
    """A problem the model can read and act on."""


def fmt(ts: datetime) -> str:
    return ts.strftime("%Y-%m-%d %H:%M")


class Data:
    def __init__(self, data_dir):
        self.buildings = {b["building_id"]: b for b in
                          json.loads((data_dir / "buildings.json").read_text("utf-8"))}
        self.series = defaultdict(dict)  # (building_id, metric) -> {datetime: value}
        with open(data_dir / "readings.csv", newline="", encoding="utf-8") as f:
            for row in csv.DictReader(f):
                # All timestamps are IST, so the offset is dropped for simple comparisons.
                ts = datetime.fromisoformat(row["timestamp"]).replace(tzinfo=None)
                self.series[row["building_id"], row["metric"]][ts] = float(row["value"])
        self.sops = {}
        for path in sorted((data_dir / "sops").glob("*.md")):
            text = path.read_text("utf-8").strip()
            self.sops[re.search(r"SOP-\w+", text).group()] = text
        stamps = [t for s in self.series.values() for t in s]
        self.first, self.last = min(stamps), max(stamps)
        self.aliases = self._aliases()

    def _aliases(self):
        out = {}
        for bid, b in self.buildings.items():
            for name in (bid, bid.split("-")[-1], b["name"]):
                out[self._norm(name)] = bid
        # A type is a usable alias only while a single building has it.
        for bid, b in self.buildings.items():
            if sum(x["type"] == b["type"] for x in self.buildings.values()) == 1:
                out[self._norm(b["type"])] = bid
        return out

    @staticmethod
    def _norm(name):
        name = name.lower().replace("center", "centre")
        name = re.sub(r"^\s*the\s+", "", name)
        return re.sub(r"[^a-z0-9]", "", name)

    @property
    def coverage(self):
        return f"{self.first:%Y-%m-%d} to {self.last:%Y-%m-%d}"

    def resolve(self, name: str) -> str:
        """Exact alias match only: fuzzy matching would turn GIFT-X9 into a real building."""
        bid = self.aliases.get(self._norm(name))
        if not bid:
            known = ", ".join(f"{k} ({b['name']})" for k, b in self.buildings.items())
            raise ToolError(f"No building '{name}' exists. Known buildings: {known}.")
        return bid

    def targets(self, name: str) -> list[str]:
        if self._norm(name) in ("all", "any", "allbuildings"):
            return list(self.buildings)
        return [self.resolve(name)]

    def period(self, start: str | None, end: str | None):
        """Parse an inclusive range. A bare end date means the whole of that day."""
        def parse(text, is_end):
            try:
                ts = datetime.fromisoformat(text.strip()).replace(tzinfo=None)
            except ValueError:
                raise ToolError(f"Cannot read date '{text}'. Use YYYY-MM-DD or YYYY-MM-DDTHH:00.")
            return ts + timedelta(hours=23) if is_end and len(text.strip()) == 10 else ts

        if not start and not end:
            return self.first, self.last
        lo = parse(start or end, False)
        hi = parse(end or start, True)
        if lo > hi:
            raise ToolError("start is after end.")
        if hi < self.first or lo > self.last:
            raise ToolError(f"No data for {lo:%Y-%m-%d} to {hi:%Y-%m-%d}. "
                            f"Readings only cover {self.coverage}.")
        return max(lo, self.first), min(hi, self.last)
