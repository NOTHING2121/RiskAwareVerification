"""The four selection policies (PLAN.md section 5).

Budget b is the target verification rate calibrated on dev: the share of events
sent to the diagnostic. It is a calibration target, not a cap. There is no
per-trajectory ledger; each event is decided on its own.

  none     never verify
  always   verify every event
  random   verify each event independently with probability b
  adaptive verify when risk > tau; when risk == tau verify with probability q

tau and q are calibrated per hook and per budget on the dev risk distribution, so
that the expected verification rate of each hook on dev is exactly b. On other
trajectories the realized rate follows their risk distribution and must be reported.
"""
from __future__ import annotations

import bisect
import random
from typing import Optional

POLICIES = ("none", "always", "random", "adaptive", "gate")
BUDGETS = (0.10, 0.25, 0.50, 0.75)


def calibrate(table: list[float], budget: float) -> dict[str, float]:
    """Threshold and tie probability for one hook from its sorted dev risk values.

    tau is the (1 - b) quantile. q = (b - P(risk > tau)) / P(risk == tau) spreads the
    remaining budget over the events tied at tau.
    """
    if not table:
        return {"threshold": 0.0, "tie_probability": budget}
    n = len(table)
    tau = table[min(n - 1, int((1 - budget) * n + 1e-9))]
    above = (n - bisect.bisect_right(table, tau)) / n
    at = (bisect.bisect_right(table, tau) - bisect.bisect_left(table, tau)) / n
    q = min(1.0, max(0.0, (budget - above) / at)) if at else 0.0
    return {"threshold": tau, "tie_probability": round(q, 6)}


def calibrate_all(quantiles: dict[str, list[float]], budgets=BUDGETS) -> dict[str, dict[str, dict[str, float]]]:
    """{budget: {hook: {threshold, tie_probability}}} for the config file."""
    return {str(b): {hook: calibrate(table, b) for hook, table in quantiles.items()} for b in budgets}


def select_probability(policy: str, budget: float, risk: float,
                       cut: Optional[dict[str, float]] = None) -> float:
    """Probability that this event is verified. Used as is by the offline replay."""
    if policy == "always":
        return 1.0
    if policy == "none":
        return 0.0
    if policy == "random":
        return budget
    if policy == "gate":
        return float(risk > 0)
    if risk > cut["threshold"]:
        return 1.0
    return cut["tie_probability"] if risk == cut["threshold"] else 0.0


class Policy:
    """One instance per trajectory. Random and Adaptive draw from separate, seeded streams."""

    def __init__(self, name: str, budget: float = 0.0,
                 thresholds: Optional[dict[str, dict[str, float]]] = None, seed: str = ""):
        if name not in POLICIES:
            raise ValueError(f"unknown policy {name!r}")
        if name == "adaptive" and not thresholds:
            raise ValueError("adaptive needs the per-hook thresholds for this budget")
        self.name = name
        self.budget = {"none": 0.0, "always": 1.0}.get(name, budget)
        self.thresholds = thresholds or {}
        self.rng = random.Random(f"{name}|{seed}|{budget}")  # fixed per (scenario, budget)

    def select(self, hook: str, risk: float) -> dict:
        cut = self.thresholds.get(hook) if self.name == "adaptive" else None
        if self.name == "gate":
            cut = {"threshold": 0.0, "tie_probability": 0.0}
        p = select_probability(self.name, self.budget, risk, cut)
        chosen = p >= 1.0 or (p > 0.0 and self.rng.random() < p)
        return {"selected": chosen, "select_probability": p,
                "threshold": cut["threshold"] if cut else None,
                "tie_probability": cut["tie_probability"] if cut else None}
