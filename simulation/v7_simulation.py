"""Run the V7 candidate through the same observation and accounting as V6."""

from v4_environment import REGIME_CONFIGS
from v5_simulation import simulate_case
from v7_policy import V7Policy


def simulate(case, *, regime='legacy_instant', detailed=False, environment=None, env_factory=None):
    physics = REGIME_CONFIGS[regime] if environment is None else environment
    controller = V7Policy(physics)
    row, trace = simulate_case(
        'v5_full', case, regime=regime, detailed=detailed, controller=controller,
        environment=environment, env_factory=env_factory,
    )
    row['policy'] = controller.variant
    return row, trace
