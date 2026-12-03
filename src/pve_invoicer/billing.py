"""Turn a month of daily usage rows into one priced draft usage statement per customer."""

from __future__ import annotations

import calendar
from collections import defaultdict
from functools import lru_cache
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal

from .config import Config, Rates
from .notes import BillingInfo, parse_notes

CENT = Decimal("0.01")


def round_cents(x: Decimal) -> Decimal:
    return x.quantize(CENT, rounding=ROUND_HALF_UP)


def month_days(year: int, month: int) -> list[date]:
    n = calendar.monthrange(year, month)[1]
    return [date(year, month, d) for d in range(1, n + 1)]


# Per-day usage_daily columns that are summed over the month.
SUMMED = ("running_hours", "vcpu_hours", "ram_gib_hours", "disk_gib_days", "net_in_gb", "net_out_gb")


@dataclass
class Usage:
    days: int = 0
    running_hours: float = 0.0
    vcpu_hours: float = 0.0
    ram_gib_hours: float = 0.0
    disk_gib_days: float = 0.0
    net_in_gb: float = 0.0
    net_out_gb: float = 0.0

    def add(self, r) -> None:
        self.days += 1
        for f in SUMMED:
            setattr(self, f, getattr(self, f) + float(r[f]))

    @property
    def net_gb(self) -> float:
        return self.net_in_gb + self.net_out_gb

    def is_zero(self) -> bool:
        return not any((self.vcpu_hours, self.ram_gib_hours, self.disk_gib_days, self.net_gb))


@dataclass
class Line:
    guest_id: str
    name: str
    usage: Usage
    cpu: Decimal
    ram: Decimal
    disk: Decimal
    net: Decimal
    disk_gib_avg: float  # average allocated GiB over the month

    @property
    def total(self) -> Decimal:
        return self.cpu + self.ram + self.disk + self.net


def price_line(guest_id: str, name: str, usage: Usage, rates: Rates, days_in_month: int) -> Line:
    D = lambda f: Decimal(repr(f))  # noqa: E731  exact decimal of the float as stored
    disk_gib_months = D(usage.disk_gib_days) / Decimal(days_in_month)
    return Line(
        guest_id=guest_id,
        name=name,
        usage=usage,
        cpu=round_cents(D(usage.vcpu_hours) * rates.vcpu_hour),
        ram=round_cents(D(usage.ram_gib_hours) * rates.ram_gib_hour),
        disk=round_cents(disk_gib_months * rates.disk_gib_month),
        net=round_cents(D(usage.net_gb) * rates.network_gb),
        disk_gib_avg=usage.disk_gib_days / days_in_month,
    )


@dataclass
class Draft:
    customer: BillingInfo
    lines: list[Line]
    hold_reason: str | None = None

    @property
    def total(self) -> Decimal:
        return sum((l.total for l in self.lines), Decimal("0.00"))


@dataclass
class Unbilled:
    guest_id: str
    name: str
    reason: str
    usage: Usage = field(default_factory=Usage)


@dataclass
class MonthResult:
    period: str
    days: list[date]
    drafts: list[Draft]
    unbilled: list[Unbilled]
    warnings: list[str]


def _nearest_notes(conn, side: str, day: str) -> dict[str, str]:
    """Per guest, the notes recorded on the last day before `day` or the first day after it."""
    op, pick = {"before": ("<", "MAX"), "after": (">", "MIN")}[side]
    return {
        r["guest_id"]: r["description"]
        for r in conn.execute(
            f"""SELECT u.guest_id, u.description FROM usage_daily u
                JOIN (SELECT guest_id, {pick}(day) AS day FROM usage_daily
                      WHERE day {op} ? AND description IS NOT NULL GROUP BY guest_id) n
                ON u.guest_id = n.guest_id AND u.day = n.day""",
            (day,),
        )
    }


def build_month(conn, cfg: Config, year: int, month: int) -> MonthResult:
    days = month_days(year, month)
    first, last = days[0].isoformat(), days[-1].isoformat()
    period = f"{year:04d}-{month:02d}"
    warnings: list[str] = []

    rows = conn.execute(
        "SELECT * FROM usage_daily WHERE day BETWEEN ? AND ? ORDER BY guest_id, day", (first, last)
    ).fetchall()

    # Notes known before the month starts, to carry into days where notes were not read.
    before = _nearest_notes(conn, "before", first)
    # Notes first recorded after the month, for guests with none before or in it (a month that was
    # backfilled from the RRD history before the hourly snapshot recorded any notes).
    after = _nearest_notes(conn, "after", last)

    by_guest: dict[str, list] = defaultdict(list)
    for r in rows:
        by_guest[r["guest_id"]].append(r)

    parsed = lru_cache(maxsize=None)(parse_notes)  # many guest-days share the same notes

    usage: dict[str, dict[str, Usage]] = defaultdict(lambda: defaultdict(Usage))  # customer -> guest -> usage
    names: dict[str, str] = {}
    latest_info: dict[str, tuple[str, BillingInfo]] = {}  # customer -> (day, info)
    identities: dict[str, dict[tuple, set[str]]] = defaultdict(lambda: defaultdict(set))
    unbilled: dict[str, Unbilled] = {}

    coarse: dict[str, int] = {}  # day -> coarsest RRD step used
    for gid, grows in sorted(by_guest.items()):
        carry = before.get(gid)
        if carry is None:  # no notes before the month: use the first notes seen in it
            carry = next((r["description"] for r in grows if r["description"] is not None), after.get(gid))
        for r in grows:
            names[gid] = r["name"] or names.get(gid, "")
            if r["description"] is not None:
                carry = r["description"]
            if r["coverage"] < cfg.min_coverage and r["running_hours"] > 0:
                warnings.append(
                    f"{gid} ({r['name']}) on {r['day']}: only {r['coverage']:.0%} of expected samples, may be under-billed"
                )
            if r["resolution_s"] > 60:
                coarse[r["day"]] = max(coarse.get(r["day"], 0), r["resolution_s"])
            res = parsed(carry)
            if not res.ok:
                reason = "no notes recorded" if carry is None else "; ".join(res.errors)
                u = unbilled.setdefault(gid, Unbilled(gid, r["name"], reason))
                u.reason = reason
                u.usage.add(r)
                continue
            info = res.info
            usage[info.customer_id][gid].add(r)
            identities[info.customer_id][info.identity()].add(f"{gid} on {r['day']}")
            prev = latest_info.get(info.customer_id)
            if prev is None or r["day"] >= prev[0]:
                latest_info[info.customer_id] = (r["day"], info)

    for day, step in sorted(coarse.items()):
        warnings.append(
            f"{day}: partly built from {step // 60}-minute RRD averages (hourly snapshots missed?), "
            "running time is approximate"
        )

    drafts: list[Draft] = []
    for cust in sorted(latest_info):
        lines = [
            price_line(gid, names.get(gid, ""), u, cfg.rates, len(days))
            for gid, u in sorted(usage[cust].items())
            if not u.is_zero()
        ]
        if not lines:
            continue
        hold = None
        ids = identities[cust]
        if len(ids) > 1:
            variants = "; ".join(
                f"{email}{' cc ' + ','.join(cc) if cc else ''} ({len(seen)} guest-days, e.g. {sorted(seen)[0]})"
                for (email, cc), seen in sorted(ids.items())
            )
            hold = f"email/cc differs between guests or changed during the month: {variants}"
        drafts.append(Draft(latest_info[cust][1], lines, hold))

    unbilled_list = [u for u in sorted(unbilled.values(), key=lambda u: u.guest_id) if not u.usage.is_zero()]
    return MonthResult(period, days, drafts, unbilled_list, warnings)


def previous_month(today: date) -> tuple[int, int]:
    d = today.replace(day=1) - timedelta(days=1)
    return d.year, d.month
