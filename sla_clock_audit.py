"""Audit minute-aligned UTC service-level clocks from an offline snapshot."""

import argparse
from datetime import date, datetime, time, timedelta, timezone
import json
from pathlib import Path
import re
import sys

DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
DAY = timedelta(days=1)
MINUTE = timedelta(minutes=1)
CLOCK = re.compile(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]")
STAMP = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T(?:[01][0-9]|2[0-3]):[0-5][0-9](?::00)?Z")
DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")


def obj(value, label):
    if not isinstance(value, dict):
        raise ValueError(f"{label}: expected an object")
    return value


def arr(value, label):
    if not isinstance(value, list):
        raise ValueError(f"{label}: expected an array")
    return value


def moment(value, label):
    if not isinstance(value, str) or not STAMP.fullmatch(value):
        raise ValueError(f"{label}: expected a minute-aligned UTC timestamp ending in Z")
    try:
        return datetime.fromisoformat(value[:-1]).replace(tzinfo=timezone.utc)
    except ValueError as exc:
        raise ValueError(f"{label}: invalid calendar date") from exc


def day_date(value):
    if not isinstance(value, str) or not DATE.fullmatch(value):
        raise ValueError("holidays: expected YYYY-MM-DD dates")
    return date.fromisoformat(value)


def clock(value, *, end=False):
    if value == "24:00" and end:
        return 1440
    if not isinstance(value, str) or not CLOCK.fullmatch(value):
        raise ValueError("weekly shifts: expected HH:MM times (24:00 only as an end)")
    h, m = map(int, value.split(":"))
    return h * 60 + m


def calendar(raw):
    data = obj(raw, "calendar")
    weekly = obj(data.get("weekly"), "calendar.weekly")
    if set(weekly) - set(DAYS):
        raise ValueError("calendar.weekly: expected only mon, tue, wed, thu, fri, sat, sun")
    holidays = {day_date(x) for x in arr(data.get("holidays", []), "calendar.holidays")}
    shifts = []
    for day in DAYS:
        slots = []
        for span in arr(weekly.get(day, []), f"weekly.{day}"):
            if not isinstance(span, list) or len(span) != 2:
                raise ValueError(f"weekly.{day}: expected [start, end]")
            start, end = clock(span[0]), clock(span[1], end=True)
            if start >= end:
                raise ValueError(f"weekly.{day}: end must be later than start")
            slots.append((start, end))
        slots.sort()
        if any(a[1] > b[0] for a, b in zip(slots, slots[1:])):
            raise ValueError(f"weekly.{day}: overlapping shifts")
        shifts.append(slots)
    return shifts, holidays


def business_minutes(active_from, active_to, cal):
    shifts, holidays = cal
    if active_from >= active_to:
        return 0
    total = 0
    first, last = active_from.date(), (active_to - MINUTE).date()
    day = first
    while True:
        if day not in holidays:
            midnight = datetime.combine(day, time(), tzinfo=timezone.utc)
            lo = (active_from - midnight) // MINUTE if day == first else 0
            hi = min(1440, (active_to - midnight) // MINUTE) if day == last else 1440
            total += sum(max(0, min(end, hi) - max(start, lo)) for start, end in shifts[day.weekday()])
        if day == last:
            return total
        day += DAY


def ticket_result(data, cal, as_of):
    t = obj(data, "ticket")
    identifier = t.get("id")
    if not isinstance(identifier, str) or not identifier.strip():
        raise ValueError("ticket.id: expected a non-empty string")
    target = t.get("target_minutes")
    if type(target) is not int or target < 1:
        raise ValueError(f"{identifier}: target_minutes must be a positive integer")
    state = "open"
    active_since = created = moment(t.get("opened"), f"{identifier}.opened")
    if not 0 <= (as_of - created).total_seconds() <= 3660 * 86400:
        raise ValueError(f"{identifier}: opened must be within 3660 days before as_of")
    previous = created
    elapsed = 0
    for i, raw in enumerate(arr(t.get("events", []), f"{identifier}.events")):
        event = obj(raw, f"{identifier}.events[{i}]")
        point = moment(event.get("at"), f"{identifier}.events[{i}].at")
        if not previous <= point <= as_of:
            raise ValueError(f"{identifier}: events must be chronologically ordered within the snapshot")
        previous = point
        kind = event.get("kind")
        if kind == "pause" and state == "open":
            elapsed += business_minutes(active_since, point, cal)
            state = "paused"
        elif kind == "resume" and state == "paused":
            active_since, state = point, "open"
        elif kind == "resolve" and state in ("open", "paused"):
            if state == "open":
                elapsed += business_minutes(active_since, point, cal)
            state = "resolved"
        else:
            raise ValueError(f"{identifier}: invalid {kind!r} event while {state}")
    if state == "open":
        elapsed += business_minutes(active_since, as_of, cal)

    balance = target - elapsed
    if balance < 0:
        result = "breached"
        action = "review_resolution" if state == "resolved" else "prioritize_ticket"
    elif state == "resolved":
        result, action = "met", "none"
    elif balance == 0:
        result, action = "at_limit", "resolve_before_next_business_minute"
    else:
        result = "within_target"
        action = "review_pause" if state == "paused" else "monitor"
    return {
        "id": identifier, "state": state, "elapsed_minutes": elapsed, "target_minutes": target,
        "remaining_minutes": max(balance, 0), "overdue_minutes": max(-balance, 0),
        "result": result, "suggested_action": action,
    }


def audit(raw):
    data = obj(raw, "snapshot")
    cutoff = moment(data.get("as_of"), "as_of")
    cal = calendar(data.get("calendar"))
    seen = set()
    rows = []
    for t in arr(data.get("tickets"), "tickets"):
        row = ticket_result(t, cal, cutoff)
        if row["id"] in seen:
            raise ValueError(f"duplicate ticket ID: {row['id']}")
        seen.add(row["id"])
        rows.append(row)
    rows.sort(key=lambda row: row["id"])
    results = ("met", "within_target", "at_limit", "breached")
    counts = {k: sum(row["result"] == k for row in rows) for k in results}
    return {"as_of": cutoff.isoformat(timespec="minutes").replace("+00:00", "Z"), "summary": counts, "tickets": rows}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("--fail-on-breach", action="store_true", help="return 1 if any ticket is breached")
    args = parser.parse_args(argv)
    try:
        result = audit(json.loads(args.snapshot.read_text(encoding="utf-8")))
    except (OSError, ValueError, RecursionError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(result, indent=2))
    return int(args.fail_on_breach and result["summary"]["breached"] > 0)


if __name__ == "__main__":
    raise SystemExit(main())
