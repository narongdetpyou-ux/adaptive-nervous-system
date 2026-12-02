"""Export an opt-in decision trace from the existing development simulator."""

import argparse
import json

from v4_environment import REGIME_CONFIGS
from v4_scenarios import GROUPS, SPLIT_SEEDS, generate_scenarios
from v6_simulation import simulate


POLICIES = ("capacity_balance", "v6_full")
DEVELOPMENT_SEEDS = SPLIT_SEEDS["development"]


def _trace_step(record):
    observation = record["decision_input"]
    feedback = record["feedback_input"]
    return {
        "tick": record["t"],
        "phase": record["phase"],
        "observation": {
            key: observation[key]
            for key in ("source_t", "delivery_t", "observation_age", "queues",
                        "arrival", "history", "committed_staff")
        },
        "proposal": {"delta": record["raw_proposal_delta"], "reason": record["branch"]},
        "application": {
            key: record[key]
            for key in ("applied_delta", "committed_staff", "active_staff", "pending_staff",
                        "effective_staff", "ready_at")
        },
        "feedback": {
            key: feedback[key]
            for key in ("source_t", "delivery_t", "observation_age", "effective_staff",
                        "flow", "end_queue")
        },
        "work": {
            "offered": record["offered_cumulative"],
            "completed": record["completed_cumulative"],
            "dropped": record["cumulative_drops"],
            "retained": record["retained_work"],
        },
    }


def record_development_trace(policy, *, family, seed, regime):
    """Run the original controller once and export its decisions and outcomes."""
    if policy not in POLICIES:
        raise ValueError(f"Unsupported trace policy: {policy}")
    if family not in GROUPS:
        raise ValueError(f"Unknown development family: {family}")
    if type(seed) is not int or seed not in DEVELOPMENT_SEEDS:
        raise ValueError(f"Seed {seed} is outside the V4 development split")
    if regime not in REGIME_CONFIGS:
        raise ValueError(f"Unknown physical regime: {regime}")

    case = next(case for case in generate_scenarios("development")
                if case.group == family and case.seed == seed)
    summary, trace = simulate(policy, case, regime=regime, detailed=True)
    return {
        "schema_version": 1,
        "split": "development",
        "summary": summary,
        "steps": [_trace_step(record) for record in trace],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--policy", choices=POLICIES, required=True)
    parser.add_argument("--family", choices=GROUPS, required=True)
    parser.add_argument("--seed", type=int, choices=DEVELOPMENT_SEEDS, required=True)
    parser.add_argument("--regime", choices=REGIME_CONFIGS, required=True)
    args = parser.parse_args()
    result = record_development_trace(args.policy, family=args.family, seed=args.seed, regime=args.regime)
    print(json.dumps(result, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
