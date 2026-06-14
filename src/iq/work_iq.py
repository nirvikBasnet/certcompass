"""Work IQ — work-context signal layer.

Treats meetings, focus time, and preferred learning slots as contextual inputs and turns
them into supportive, privacy-conscious scheduling guidance for the Engagement Agent and
the planner. Mirrors the Work IQ pattern: organisational signals -> study windows and
reminder timing, rather than a one-size-fits-all schedule.
"""
from __future__ import annotations

from dataclasses import dataclass

# Heuristics grounded in data/knowledge/workload_insights_report.md
OPTIMAL_MEETING_LOW = 12
OPTIMAL_MEETING_HIGH = 18
MIN_FOCUS_HOURS = 15
HIGH_MEETING_LOAD = 20


@dataclass
class WorkContext:
    employee_id: str
    meeting_hours_per_week: int
    focus_hours_per_week: int
    preferred_learning_slot: str
    timezone: str           # IANA zone, e.g. "Australia/Sydney"
    location: str = ""      # human label, e.g. "Sydney, AU"

    @property
    def capacity_constrained(self) -> bool:
        return (
            self.meeting_hours_per_week > HIGH_MEETING_LOAD
            or self.focus_hours_per_week < MIN_FOCUS_HOURS
        )

    def weekly_study_capacity_hours(self) -> float:
        """Conservative weekly study capacity: a share of focus time, never overcommitting."""
        usable = max(0.0, self.focus_hours_per_week - 2)  # leave buffer
        return round(min(usable * 0.5, 8.0), 1)

    def recommended_windows(self) -> list[str]:
        slot = self.preferred_learning_slot
        if self.capacity_constrained:
            return [f"{slot} focus block (short 30–45 min sessions, 2–3x/week)"]
        return [
            f"{slot} focus block (45–60 min, 3–4x/week)",
            "Protected focus time outside peak meeting hours",
        ]

    def reminder_guidance(self) -> str:
        if self.meeting_hours_per_week > HIGH_MEETING_LOAD:
            return (
                f"High meeting load ({self.meeting_hours_per_week}h/wk). Send a single gentle "
                f"reminder at the start of the {self.preferred_learning_slot.lower()} slot; "
                "avoid mid-day pings during peak meetings."
            )
        return (
            f"Balanced load. Remind at the {self.preferred_learning_slot.lower()} slot and "
            "celebrate streaks to sustain momentum."
        )


class WorkIQ:
    def __init__(self, signals: list[dict] | None = None):
        if signals is None:
            from ..synthetic_data import get_dataset
            signals = get_dataset()["work_signals"]
        self._by_employee: dict[str, WorkContext] = {}
        for row in signals:
            self._by_employee[row["employee_id"]] = WorkContext(
                employee_id=row["employee_id"],
                meeting_hours_per_week=row["meeting_hours_per_week"],
                focus_hours_per_week=row["focus_hours_per_week"],
                preferred_learning_slot=row["preferred_learning_slot"],
                timezone=row.get("timezone", "UTC"),
                location=row.get("location", ""),
            )

    def context_for(self, employee_id: str) -> WorkContext | None:
        return self._by_employee.get(employee_id)

    def all_contexts(self) -> list[WorkContext]:
        return list(self._by_employee.values())
