# SLA Clock Audit

Rebuild a support ticket's business-time clock from a JSON ticket export, a service calendar, and its pause history. Use the elapsed, remaining, and overdue minutes to explain a breach or catch a clock that is already at its limit. This tool works offline and makes no system changes.

## Quick start

Requires Python 3.10+; no installation or dependencies.

```sh
python3 sla_clock_audit.py examples/snapshot.json
python3 sla_clock_audit.py --fail-on-breach examples/snapshot.json
python3 -m unittest discover -s tests -v
```

The first command exits successfully and reports four different outcomes. The second prints the same report but exits 1 because one ticket is breached.

| Ticket | Elapsed / target | Result |
| --- | ---: | --- |
| `demo-breach` | 210 / 180 min | Prioritize: already 30 minutes overdue despite a weekend, holiday, and pause. |
| `demo-limit` | 120 / 120 min | Resolve before the next counted minute. |
| `demo-paused` | 30 / 90 min | Review the still-paused ticket; 60 minutes remain. |
| `demo-resolved` | 60 / 60 min | Met: resolved exactly at the limit. |

## JSON input

- **`as_of`**: explicit report cutoff, such as `2027-01-12T12:00Z`. The machine clock is never used.
- **`calendar.weekly`**: lowercase three-letter weekday keys with zero or more non-overlapping `["HH:MM", "HH:MM"]` shifts. Missing weekdays are closed. Split overnight coverage between days, using `24:00` only as a shift end.
- **`calendar.holidays`**: optional list of `YYYY-MM-DD` UTC dates that override the weekly schedule.
- **`tickets`**: array of objects with a unique nonblank `id`, an `opened` timestamp, a positive integer `target_minutes`, and optional `events`.
- **`events`**: ordered `{"at": "2027-01-12T10:00Z", "kind": "pause"}` objects. A ticket starts open and can alternate `pause` and `resume`; `resolve` is terminal and may happen while paused. Equal timestamps preserve input order. Events outside the snapshot, invalid transitions, conflicting shifts, and duplicate IDs are rejected.

Shift and active intervals are start-inclusive, end-exclusive. Only intersecting whole minutes count. A resolved ticket meets the SLA when elapsed is at most the target; an unresolved ticket exactly at the target is flagged separately. JSON rows are sorted by ID. Standard output is machine-readable; invalid input produces diagnostics on standard error and exits 2.

This is a reporting tool, not a ticket-system integration. Calendars are strictly UTC (no DST conversion), timestamps must be minute-aligned, and a snapshot covers at most 3,660 days from a ticket's opening. It does not infer pause reasons or per-ticket calendars. The example data is synthetic.

## License

MIT.
