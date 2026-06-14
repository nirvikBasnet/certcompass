"""Direct Google Calendar API client.

The primary live-booking path for the Engagement Agent's study sessions: it calls the
Google Calendar REST API directly (`events().insert()`) — no MCP server to host. This is the
simplest reliable way to turn the recommended study windows into real calendar events.

Auth is the standard Google *desktop app* OAuth flow (least-privilege scope —
`calendar.events`, insert-only, not full calendar access):
  - `GOOGLE_CALENDAR_CREDENTIALS` (default `credentials.json`) — the OAuth client secrets you
    download from Google Cloud Console.
  - `GOOGLE_CALENDAR_TOKEN` (default `token.json`) — the cached user token (created on first
    consent, refreshed automatically). **Both are secrets — git-ignored, never committed.**
  - `GOOGLE_CALENDAR_ID` (default `primary`) — book onto a dedicated "Study" calendar instead
    of your primary by setting its id.

Resilience: the Google libraries and the credentials are both optional. When the libraries
aren't installed, or no credentials exist, or any API call fails, `book()` returns
`live=False` and the caller falls back to the ICS export — so the demo always runs.
"""
from __future__ import annotations

import os

from .calendar import BookingResult

# Insert-only scope — least privilege (cannot read/delete your other events).
SCOPES = ["https://www.googleapis.com/auth/calendar.events"]


class GoogleCalendarClient:
    def __init__(self, credentials_path: str = "credentials.json",
                 token_path: str = "token.json", calendar_id: str = "primary"):
        self.credentials_path = credentials_path
        self.token_path = token_path
        self.calendar_id = calendar_id or "primary"

    @property
    def libs_available(self) -> bool:
        try:
            import google.oauth2.credentials  # noqa: F401
            import google_auth_oauthlib.flow  # noqa: F401
            import googleapiclient.discovery  # noqa: F401
            return True
        except Exception:
            return False

    @property
    def is_configured(self) -> bool:
        """Ready to book if the libs are present AND we have either a token or client secrets."""
        return self.libs_available and (
            os.path.exists(self.token_path) or os.path.exists(self.credentials_path)
        )

    def book(self, google_events: list[dict],
             calendar_id: str | None = None) -> BookingResult:
        """Create each event on Google Calendar via the REST API. Graceful on every failure."""
        total = len(google_events)
        calendar_id = calendar_id or self.calendar_id

        if not self.libs_available:
            return BookingResult(
                live=False, booked=0, total=total,
                detail="Google API libraries not installed "
                       "(pip install google-api-python-client google-auth-oauthlib). "
                       "Use the .ics export instead.",
            )
        if not (os.path.exists(self.token_path) or os.path.exists(self.credentials_path)):
            return BookingResult(
                live=False, booked=0, total=total,
                detail=f"No Google OAuth credentials found (set GOOGLE_CALENDAR_CREDENTIALS, "
                       f"default '{self.credentials_path}'). Use the .ics export instead.",
            )
        if total == 0:
            return BookingResult(True, 0, 0, "No events to book.")

        try:
            service = self._service()
        except Exception as exc:  # pragma: no cover - auth/runtime dependent
            return BookingResult(
                live=False, booked=0, total=total,
                detail=f"Google Calendar auth failed ({exc}). Falling back to the .ics export.",
            )

        booked, links = 0, []
        try:
            for body in google_events:
                created = service.events().insert(
                    calendarId=calendar_id, body=body
                ).execute()
                booked += 1
                if created.get("htmlLink"):
                    links.append(created["htmlLink"])
        except Exception as exc:  # pragma: no cover - network dependent
            detail = (f"Booked {booked}/{total} before an error ({exc}). "
                      "Remaining events are in the .ics export.")
            return BookingResult(live=True, booked=booked, total=total,
                                 detail=detail, links=links)

        return BookingResult(
            live=True, booked=booked, total=total,
            detail=f"Booked {booked}/{total} study session(s) on Google Calendar "
                   f"(calendar: {calendar_id}).",
            links=links,
        )

    def _service(self):
        """Build an authorised Calendar service, running the consent flow once if needed."""
        from google.auth.transport.requests import Request
        from google.oauth2.credentials import Credentials
        from google_auth_oauthlib.flow import InstalledAppFlow
        from googleapiclient.discovery import build

        creds = None
        if os.path.exists(self.token_path):
            creds = Credentials.from_authorized_user_file(self.token_path, SCOPES)
        if not creds or not creds.valid:
            if creds and creds.expired and creds.refresh_token:
                creds.refresh(Request())
            else:
                flow = InstalledAppFlow.from_client_secrets_file(
                    self.credentials_path, SCOPES
                )
                creds = flow.run_local_server(port=0)
            with open(self.token_path, "w", encoding="utf-8") as fh:
                fh.write(creds.to_json())
        return build("calendar", "v3", credentials=creds, cache_discovery=False)
