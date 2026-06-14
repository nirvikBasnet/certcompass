"""Synthetic data generator.

Nothing about a learner is hand-authored. The roster (learners + Work IQ signals) is
*generated* from a seeded RNG so it is reproducible but not hardcoded:

  - role            : sampled from the Fabric IQ ontology roles
  - certification   : **derived from the role** (Fabric IQ role -> primary cert), not typed
  - practice_score  : sampled performance signal (stands in for LMS telemetry)
  - hours_studied   : sampled around the cert's recommended hours
  - work signals    : sampled meeting/focus load + preferred slot

Determinism: a fixed seed (LEARN_AGENT_DATA_SEED, default 42) keeps the demo and evals
reproducible. Set the seed env var to a different value for a fresh roster, or call
``generate_dataset(seed=...)`` directly. Run ``python -m src.synthetic_data`` to (re)write
the JSON exports in data/ for inspection.
"""
from __future__ import annotations

import json
import os
import random
from pathlib import Path

from .config import DATA_DIR
from .iq.fabric_iq import FabricIQ

SLOTS = ["Morning", "Afternoon", "Evening"]
# Location is a Work IQ signal: a city label + a real IANA timezone. Used for location-aware
# scheduling and for booking study sessions in the learner's actual local time.
LOCATIONS = [
    ("Sydney, AU", "Australia/Sydney"),
    ("San Francisco, US", "America/Los_Angeles"),
    ("New York, US", "America/New_York"),
    ("London, UK", "Europe/London"),
    ("Singapore, SG", "Asia/Singapore"),
    ("Mumbai, IN", "Asia/Kolkata"),
]
TEAMS = ["TEAM-A", "TEAM-B", "TEAM-C"]

DEFAULT_SEED = int(os.getenv("LEARN_AGENT_DATA_SEED", "42"))
DEFAULT_COUNT = int(os.getenv("LEARN_AGENT_DATA_COUNT", "6"))

_cache: dict[tuple[int, int], dict] = {}


def generate_dataset(seed: int = DEFAULT_SEED, count: int = DEFAULT_COUNT) -> dict:
    """Generate a reproducible roster of learners + aligned Work IQ signals."""
    rng = random.Random(seed)
    fabric = FabricIQ()
    roles = [r["role"] for r in fabric.model["roles"]]

    learners: list[dict] = []
    signals: list[dict] = []
    for i in range(count):
        learner_id = f"L-{1001 + i}"
        employee_id = f"EMP-{i + 1:03d}"
        team_id = TEAMS[i % len(TEAMS)]
        role = rng.choice(roles)

        # Certification is DERIVED from the role via the ontology — never hand-typed.
        cert_id = fabric.primary_cert_for_role(role) or rng.choice(
            [c["id"] for c in fabric.model["certifications"]]
        )
        cert = fabric.certification(cert_id)
        recommended = cert.recommended_hours if cert else 20

        # Sampled performance signals (stand-in for real LMS telemetry). The first two
        # learners are drawn from constrained ranges to guarantee one clearly-not-ready and
        # one clearly-ready exemplar (stratified sampling), so both decision branches always
        # demo; the rest are fully random.
        if i == 0:  # guaranteed NOT READY
            practice_score_avg = rng.randint(58, 70)
            hours_studied = rng.randint(round(recommended * 0.5), max(1, recommended - 2))
        elif i == 1:  # guaranteed READY
            practice_score_avg = rng.randint(80, 92)
            hours_studied = rng.randint(recommended, round(recommended * 1.2))
        else:
            practice_score_avg = rng.randint(58, 92)
            hours_studied = rng.randint(round(recommended * 0.6), round(recommended * 1.25))

        # Most recent prior exam attempt (historical workforce signal). These learners are
        # currently preparing, so prior attempts skew toward Fail; the chance of a prior Pass
        # rises with practice ability (the documented practice→outcome correlation). Tuned to
        # land near the documented ~68% baseline without being uniform.
        pass_prob = max(0.05, min(0.85, (practice_score_avg - 50) / 55))
        exam_outcome = "Pass" if rng.random() < pass_prob else "Fail"

        # Certs already held: the prerequisites of their primary cert (you complete the
        # prereqs before enrolling in an advanced cert). So the prerequisite gap only surfaces
        # when a learner's *topics* push them to a cert beyond what they've earned.
        completed_certs = list(fabric.prerequisites_for(cert_id))

        learners.append({
            "learner_id": learner_id,
            "employee_id": employee_id,
            "team_id": team_id,
            "role": role,
            "certification": cert_id,           # current enrolment, derived from role
            "practice_score_avg": practice_score_avg,
            "hours_studied": hours_studied,
            "exam_outcome": exam_outcome,       # prior attempt — feeds historical pass-rate
            "completed_certs": completed_certs,  # for prerequisite-aware dispatching
        })

        # Sampled work-context signals. Ranges are balanced so the capacity-constrained flag
        # (meetings > 20 OR focus < 15) trips for a realistic minority of the team, not nearly
        # everyone — focus skews healthier and meeting load is mostly moderate.
        # Location (Work IQ signal). The first learner is pinned to Sydney so the default demo
        # books study sessions in a sensible local time for AU; the rest are sampled globally.
        city, tzname = LOCATIONS[0] if i == 0 else rng.choice(LOCATIONS)
        signals.append({
            "employee_id": employee_id,
            "team_id": team_id,
            "meeting_hours_per_week": rng.randint(10, 26),
            "focus_hours_per_week": rng.randint(10, 24),
            "preferred_learning_slot": rng.choice(SLOTS),
            "location": city,
            "timezone": tzname,
        })

    return {
        "_note": "SYNTHETIC, generated (not hand-authored). Seeded for reproducibility. No PII.",
        "seed": seed,
        "learners": learners,
        "work_signals": signals,
    }


def get_dataset(seed: int | None = None, count: int | None = None) -> dict:
    """Cached accessor so learners and Work IQ signals share one consistent roster."""
    key = (DEFAULT_SEED if seed is None else seed,
           DEFAULT_COUNT if count is None else count)
    if key not in _cache:
        _cache[key] = generate_dataset(*key)
    return _cache[key]


def _write_exports() -> None:
    """Write the generated roster to data/*.json for inspection / submission."""
    data = get_dataset()
    learners = {
        "_note": data["_note"],
        "seed": data["seed"],
        "learners": data["learners"],
    }
    signals = {
        "_note": data["_note"],
        "seed": data["seed"],
        "work_signals": data["work_signals"],
    }
    (DATA_DIR / "learners.json").write_text(
        json.dumps(learners, indent=2) + "\n", encoding="utf-8"
    )
    (DATA_DIR / "work_signals.json").write_text(
        json.dumps(signals, indent=2) + "\n", encoding="utf-8"
    )
    print(f"Wrote {len(data['learners'])} learners + work signals "
          f"(seed {data['seed']}) to {DATA_DIR}")


if __name__ == "__main__":
    _write_exports()
