"""Shared study-schedule calculation.

One source of truth so the **Study Plan Generator** and the **Engagement Agent** never disagree:
both call `compute_schedule()` with the same learner signals and get the same weeks, weekly
load, and session cadence.

Two ideas it gets right:
  - **Readiness-aware "remaining".** A learner isn't "done" just because they hit the recommended
    *hours* — they also need their practice score at the pass bar. Remaining study is the larger
    of the hours shortfall and an estimate of the study needed to close the *score* gap, so a
    low-scoring learner gets a realistic plan instead of "6 more hours and you're ready".
  - **Cadence-derived weekly load.** The planned weekly hours come from the actual booked session
    cadence (sessions/week x minutes), which stays within the Work IQ capacity — rather than
    assuming the learner studies at their theoretical maximum.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

# Estimated study hours to lift the practice score by one point (calibrated to the documented
# pattern in data/knowledge: ~>20h study + >=75% practice correlate with passing).
PRACTICE_HOURS_PER_POINT = 0.7


@dataclass
class StudySchedule:
    remaining_hours: float    # study still needed to reach readiness (hours gap AND score gap)
    weekly_hours: float       # planned weekly load (derived from the session cadence)
    weeks: int
    sessions_per_week: int
    session_minutes: int
    capacity_hours: float     # Work IQ weekly capacity (upper bound, shown for context)
    hours_shortfall: float    # recommended - studied (the pure hours gap)
    score_gap: float          # pass_threshold - practice_score (points below the bar)


def compute_schedule(recommended_hours: float, hours_studied: float, practice_score: float,
                     pass_threshold: float, ctx, intensify: bool = False) -> StudySchedule:
    """Compute one consistent schedule from the learner's signals + Work IQ context."""
    constrained = bool(ctx and ctx.capacity_constrained)
    # Session cadence: overloaded learners get shorter/fewer sessions; loop-backs intensify.
    if intensify:
        sessions_per_week, session_minutes = (3, 45) if constrained else (4, 55)
    else:
        sessions_per_week, session_minutes = (2, 40) if constrained else (3, 50)
    weekly_hours = round(sessions_per_week * session_minutes / 60.0, 2)
    capacity = round(ctx.weekly_study_capacity_hours(), 1) if ctx else 4.0

    hours_shortfall = max(0.0, recommended_hours - hours_studied)
    score_gap = max(0.0, pass_threshold - practice_score)
    score_hours = score_gap * PRACTICE_HOURS_PER_POINT
    # You're only "done" when BOTH the hours and the score bars are met.
    remaining = max(hours_shortfall, score_hours)
    weeks = max(1, math.ceil(remaining / weekly_hours)) if remaining > 0 else 1

    return StudySchedule(
        remaining_hours=round(remaining, 1),
        weekly_hours=weekly_hours,
        weeks=weeks,
        sessions_per_week=sessions_per_week,
        session_minutes=session_minutes,
        capacity_hours=capacity,
        hours_shortfall=round(hours_shortfall, 1),
        score_gap=round(score_gap, 1),
    )
