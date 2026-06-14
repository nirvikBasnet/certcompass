"""Study calendar integration.

Turns the Engagement Agent's Work-IQ-timed study windows into **concrete, bookable calendar
events** — the step from *recommendation* to *action*. Events are grounded in the learner's
real signals: the preferred learning slot sets the time of day, the timezone is carried
through, and the capacity-constrained flag sets session length + cadence (shorter/fewer when
the learner is overloaded).

Output paths (graceful, zero-config first):
  - **ICS export** — a standard VCALENDAR string that imports directly into Google Calendar,
    Outlook, or Apple Calendar with no auth. This always works and needs no external service.
  - **Live booking** — `CalendarMCPClient.book()` posts the same events to a configured Google
    Calendar MCP server (streamable-HTTP, the same transport as the Microsoft Learn MCP) by
    calling its `create_event` tool. Google Calendar requires the user's own OAuth, so this is
    enabled only when `CALENDAR_MCP_URL` (+ `CALENDAR_MCP_TOKEN`) is set; absent or on any
    failure, callers fall back to the ICS, so the demo always runs.

No PII: events reference the synthetic learner id and the certification only.
"""
from __future__ import annotations

import asyncio
import threading
from dataclasses import dataclass
from datetime import date, datetime, timedelta

# Preferred-slot -> local start hour (24h).
_SLOT_START = {"Morning": 8, "Afternoon": 13, "Evening": 18}
# Weekday spreads so sessions don't bunch up (0=Mon ... 6=Sun).
_SPREAD = {2: [1, 3], 3: [0, 2, 4], 4: [0, 2, 3, 5]}


@dataclass
class StudyEvent:
    summary: str
    start: datetime          # local naive datetime (floating time)
    duration_min: int
    timezone: str
    description: str

    @property
    def end(self) -> datetime:
        return self.start + timedelta(minutes=self.duration_min)

    def human(self) -> str:
        return (f"{self.start:%a %d %b %H:%M}–{self.end:%H:%M} ({self.timezone}) "
                f"· {self.duration_min}min · {self.summary}")


def _next_weekday(anchor: date, weekday: int) -> date:
    """The next date on/after `anchor` that falls on `weekday` (0=Mon)."""
    delta = (weekday - anchor.weekday()) % 7
    return anchor + timedelta(days=delta)


def build_study_events(
    learner_id: str,
    certification: str,
    slot: str,
    timezone: str,
    sessions_per_week: int,
    session_minutes: int,
    weeks: int,
    anchor: date | None = None,
) -> list[StudyEvent]:
    """Generate bookable study sessions matching the shared study schedule (same cadence and
    number of weeks the Study Plan Generator used, so the two agents always agree)."""
    anchor = anchor or (date.today() + timedelta(days=1))  # start tomorrow
    start_hour = _SLOT_START.get(slot, 9)
    per_week, duration = sessions_per_week, session_minutes
    weekdays = _SPREAD.get(per_week, [0, 2, 4, 1, 3][:per_week] or [0, 2, 4])

    events: list[StudyEvent] = []
    for wk in range(weeks):
        for wd in weekdays:
            day = _next_weekday(anchor, wd) + timedelta(weeks=wk)
            start = datetime(day.year, day.month, day.day, start_hour, 0)
            events.append(StudyEvent(
                summary=f"Study: {certification} — {slot} focus block",
                start=start,
                duration_min=duration,
                timezone=timezone,
                description=(f"CertCompass study session for {certification} "
                             f"({learner_id}). Auto-scheduled from your Work IQ "
                             f"signals (preferred slot: {slot})."),
            ))
    events.sort(key=lambda e: e.start)
    return events


def to_ics(events: list[StudyEvent]) -> str:
    """Render events as a standard ICS (VCALENDAR) document — imports into Google Calendar."""
    def fmt(dt: datetime) -> str:
        return dt.strftime("%Y%m%dT%H%M%S")

    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//CertCompass//Study Scheduler//EN",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
    ]
    for i, e in enumerate(events):
        # Stable, deterministic UID (no clock/random) so re-imports update, not duplicate.
        uid = f"{fmt(e.start)}-{i}@certcompass"
        lines += [
            "BEGIN:VEVENT",
            f"UID:{uid}",
            f"DTSTART:{fmt(e.start)}",
            f"DTEND:{fmt(e.end)}",
            f"SUMMARY:{e.summary}",
            f"DESCRIPTION:{e.description}",
            "END:VEVENT",
        ]
    lines.append("END:VCALENDAR")
    return "\r\n".join(lines) + "\r\n"


def to_mcp_payloads(events: list[StudyEvent]) -> list[dict]:
    """Shape events for a calendar MCP / Google Calendar API `create_event` call."""
    return [
        {
            "summary": e.summary,
            "description": e.description,
            "start": e.start.isoformat(),
            "end": e.end.isoformat(),
            "timezone": e.timezone,
        }
        for e in events
    ]


def _offset_from_tz(tz: str) -> str:
    """Map a 'UTC-8' / 'UTC+1' / 'UTC' label to an ISO offset '-08:00' / '+01:00' / '+00:00'.
    We embed the offset in dateTime so we never depend on an IANA timezone name."""
    tz = (tz or "").strip().upper().replace("UTC", "") or "+0"
    sign = "-" if tz.startswith("-") else "+"
    digits = tz.lstrip("+-") or "0"
    try:
        hours = int(float(digits))
    except ValueError:
        hours = 0
    return f"{sign}{abs(hours):02d}:00"


def to_google_events(events: list[StudyEvent]) -> list[dict]:
    """Shape events for the Google Calendar API `events().insert()` body.

    When the learner's Work IQ timezone is an IANA name (e.g. 'Australia/Sydney') the wall-clock
    time is sent with a `timeZone` field, so the session lands at that local time. A legacy
    'UTC-8' offset is instead embedded in the dateTime. Either way no IANA lookup table is
    needed."""
    out = []
    for e in events:
        start_wall = e.start.strftime("%Y-%m-%dT%H:%M:%S")
        end_wall = e.end.strftime("%Y-%m-%dT%H:%M:%S")
        if e.timezone and "/" in e.timezone:  # IANA zone
            start = {"dateTime": start_wall, "timeZone": e.timezone}
            end = {"dateTime": end_wall, "timeZone": e.timezone}
        else:  # legacy UTC offset label
            off = _offset_from_tz(e.timezone)
            start = {"dateTime": start_wall + off}
            end = {"dateTime": end_wall + off}
        out.append({
            "summary": e.summary,
            "description": e.description,
            "start": start,
            "end": end,
        })
    return out


def with_timezone(google_events: list[dict], iana: str) -> list[dict]:
    """Re-interpret each event's *wall-clock* time in an IANA zone (e.g. 'Australia/Sydney').
    The "8am study block" then lands at 8am in that zone, regardless of the synthetic learner's
    sampled UTC offset — what you want when booking onto your own calendar."""
    if not iana:
        return google_events
    out = []
    for ev in google_events:
        ev = dict(ev)
        for key in ("start", "end"):
            wall = ev[key]["dateTime"][:19]  # YYYY-MM-DDTHH:MM:SS (drop any offset)
            ev[key] = {"dateTime": wall, "timeZone": iana}
        out.append(ev)
    return out


@dataclass
class BookingResult:
    live: bool          # True only if a real booking call was attempted against the backend
    booked: int         # events successfully created
    total: int          # events offered
    detail: str         # human-readable status (shown in UI / CLI)
    links: list | None = None  # htmlLink for each created event (Google API path)


class CalendarMCPClient:
    """Books study events on a **Google Calendar MCP server** (streamable-HTTP), the same
    transport used for the Microsoft Learn MCP. Calls the server's `create_event` tool once
    per event.

    Google Calendar needs the user's OAuth, so this is active only when ``CALENDAR_MCP_URL``
    is configured (with an optional bearer ``CALENDAR_MCP_TOKEN``). When it isn't — or on any
    error — ``book()`` returns ``live=False`` and the caller falls back to the ICS export, so
    the demo always runs.
    """

    def __init__(self, url: str = "", token: str = "", tool: str = "create_event",
                 timeout: float = 20.0):
        self.url = url
        self.token = token
        self.tool = tool or "create_event"
        self.timeout = timeout

    @property
    def is_configured(self) -> bool:
        return bool(self.url)

    def book(self, payloads: list[dict]) -> BookingResult:
        """Create each event on the configured calendar MCP. Graceful on every failure."""
        total = len(payloads)
        if not self.is_configured:
            return BookingResult(
                live=False, booked=0, total=total,
                detail="Google Calendar MCP not configured (set CALENDAR_MCP_URL). "
                       "Use the .ics export to import instead.",
            )
        if total == 0:
            return BookingResult(True, 0, 0, "No events to book.")
        try:
            booked = self._run_async(lambda: self._book_async(payloads))
        except Exception as exc:  # pragma: no cover - network/runtime dependent
            return BookingResult(
                live=False, booked=0, total=total,
                detail=f"Booking failed ({exc}). Falling back to the .ics export.",
            )
        return BookingResult(
            live=True, booked=booked, total=total,
            detail=f"Booked {booked}/{total} study session(s) on Google Calendar via MCP.",
        )

    async def _book_async(self, payloads: list[dict]) -> int:
        from mcp.client.session import ClientSession
        from mcp.client.streamable_http import streamablehttp_client

        headers = {"Authorization": f"Bearer {self.token}"} if self.token else None
        booked = 0
        async with streamablehttp_client(self.url, headers=headers) as (read, write, _):
            async with ClientSession(read, write) as session:
                await session.initialize()
                for p in payloads:
                    res = await session.call_tool(self.tool, p)
                    if not getattr(res, "isError", False):
                        booked += 1
        return booked

    def _run_async(self, make_coro):
        """Run a coroutine from sync code, even if a loop is already running (mirrors the
        Learn MCP client so behaviour is consistent across hosts)."""
        async def _wrapped():
            return await asyncio.wait_for(make_coro(), timeout=self.timeout)

        try:
            return asyncio.run(_wrapped())
        except RuntimeError:
            box: dict = {}

            def runner():
                loop = asyncio.new_event_loop()
                try:
                    box["value"] = loop.run_until_complete(_wrapped())
                finally:
                    loop.close()

            t = threading.Thread(target=runner)
            t.start()
            t.join()
            return box.get("value", 0)
