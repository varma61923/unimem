"""Entitlements: what a plan actually permits, enforced in the Hub."""

from __future__ import annotations

import math
from dataclasses import dataclass

ACTIVE_AGENT_WINDOW_DAYS = 30

UNATTRIBUTED_AGENT_ID = "unattributed"

DEFAULT_PLAN = "free"

UNLIMITED = -1

SUBMISSION_ACCEPTANCE_CREDIT = 25


@dataclass(frozen=True)
class Plan:
    name: str
    max_traces: int
    commons_queries_per_month: int
    commons_access: bool
    summary: str
    max_agents: int = -1
    monthly_recalls_included: int = 50_000
    annual_recalls_included: int | None = None
    recall_overage_per_1k_usd: float = 0.0
    monthly_price_usd: int = 0
    annual_price_usd: int | None = None
    term_price_usd: int | None = None
    term_weeks: int | None = None
    writes_billed: bool = False
    outcomes_billed: bool = False


PLANS: dict[str, Plan] = {
    "developer": Plan(
        name="developer",
        max_traces=10_000,
        commons_queries_per_month=100,
        max_agents=5,
        commons_access=True,
        monthly_recalls_included=50_000,
        monthly_price_usd=0,
        summary="Free Developer tier: 50,000 monthly API recalls included; writes and outcome "
        "reporting are free within fair-use rate limits.",
    ),
    "growth": Plan(
        name="growth",
        max_traces=UNLIMITED,
        commons_queries_per_month=5_000,
        max_agents=25,
        commons_access=True,
        monthly_recalls_included=100_000,
        recall_overage_per_1k_usd=0.50,
        monthly_price_usd=29,
        summary="29/month: 100,000 tested monthly API recalls included plus transparent per-1K "
        "overage (0.50/1K). Randomized holdouts, auto-withdrawal, and team memory included.",
    ),
    "enterprise": Plan(
        name="enterprise",
        max_traces=UNLIMITED,
        commons_queries_per_month=250_000,
        max_agents=UNLIMITED,
        commons_access=True,
        monthly_recalls_included=5_000_000,
        annual_recalls_included=60_000_000,
        recall_overage_per_1k_usd=0.50,
        annual_price_usd=30_000,
        summary="30,000/year: 60,000,000 annual VPC/cloud recalls (0.50 per 1K all-in, bundling "
        "storage, writes, and holdout tests), SSO/OIDC/SCIM, KMS encryption, audit trails, and SLA.",
    ),
    "pilot_12w": Plan(
        name="pilot_12w",
        max_traces=UNLIMITED,
        commons_queries_per_month=50_000,
        max_agents=UNLIMITED,
        commons_access=True,
        monthly_recalls_included=5_000_000,
        annual_recalls_included=15_000_000,
        recall_overage_per_1k_usd=0.50,
        term_price_usd=7_500,
        term_weeks=12,
        summary="7,500 for a 12-week live VPC pilot (100% creditable toward Year 1 Enterprise). "
        "Includes one live connector workflow, dated holdout proof report, and rollback handover.",
    ),
    # Legacy plan keys retained for backward compatibility with existing org rows and license tokens.
    "free": Plan(
        name="free",
        max_traces=1_000,
        commons_queries_per_month=20,
        max_agents=5,
        commons_access=True,
        monthly_recalls_included=50_000,
        summary="Legacy alias for free Developer evaluation: 50,000 monthly API recalls included; "
        "writes and outcome reporting are free within fair-use limits.",
    ),
    "team": Plan(
        name="team",
        max_traces=50_000,
        commons_queries_per_month=1_000,
        max_agents=25,
        commons_access=True,
        monthly_recalls_included=100_000,
        recall_overage_per_1k_usd=0.50,
        monthly_price_usd=29,
        summary="Legacy alias for Growth tier: 100,000 tested monthly API recalls included, then 0.50 per 1K.",
    ),
    "scale": Plan(
        name="scale",
        max_traces=UNLIMITED,
        commons_queries_per_month=25_000,
        max_agents=UNLIMITED,
        commons_access=True,
        monthly_recalls_included=1_000_000,
        recall_overage_per_1k_usd=0.50,
        summary="Legacy alias for high-volume Growth tier: unmetered storage and metered recalls.",
    ),
    "operator": Plan(
        name="operator",
        max_traces=UNLIMITED,
        commons_queries_per_month=UNLIMITED,
        max_agents=UNLIMITED,
        commons_access=True,
        monthly_recalls_included=UNLIMITED,
        summary="Operator-internal. Not for sale; excluded from revenue reporting.",
    ),
}

VALUE_CAPTURE_SHARE = 0.20

VALUE_BILLED_ONLY_ON_ESTABLISHED_EFFECTS = True


def billable_value(value_report, share: float = VALUE_CAPTURE_SHARE) -> float | None:
    """The value-linked component, or None when there is nothing to bill on."""
    if value_report is None or not getattr(value_report, "readable", False):
        return None
    money = value_report.money
    if not _finite(money) or not _finite(share) or not 0 <= share <= 1:
        return None
    return money * share


def _finite(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


BILLABLE_PLANS = ("growth", "enterprise", "pilot_12w", "team", "scale")


class EntitlementExceeded(Exception):
    """Raised instead of silently truncating or silently serving."""

    def __init__(self, metric: str, limit: int, used: int, plan: str, remedy: str):
        self.metric = metric
        self.limit = limit
        self.used = used
        self.plan = plan
        self.remedy = remedy
        super().__init__(f"{metric} limit reached for plan '{plan}': {used}/{limit}. {remedy}")


def get(plan_name: str | None) -> Plan:
    """Resolve a plan name, failing closed."""
    return PLANS.get((plan_name or "").strip().lower() or DEFAULT_PLAN, PLANS[DEFAULT_PLAN])


def query_allowance(plan: Plan, bonus: int = 0) -> int:
    if plan.commons_queries_per_month == UNLIMITED:
        return UNLIMITED
    return plan.commons_queries_per_month + max(bonus, 0)


def recall_usage_summary(plan: Plan, used: int) -> dict[str, object]:
    """Compute metered API recall usage, remaining quota, and transparent overage."""
    used_clean = max(int(used), 0)
    allowance = plan.monthly_recalls_included
    if allowance == UNLIMITED:
        return {
            "used": used_clean,
            "allowance": UNLIMITED,
            "annual_allowance": UNLIMITED,
            "remaining": UNLIMITED,
            "overage_recalls": 0,
            "overage_rate_per_1k_usd": 0.0,
            "estimated_overage_usd": 0.0,
            "writes_billed": plan.writes_billed,
            "outcomes_billed": plan.outcomes_billed,
        }
    overage = max(0, used_clean - allowance)
    estimated_usd = round((overage / 1000.0) * plan.recall_overage_per_1k_usd, 4) if overage else 0.0
    return {
        "used": used_clean,
        "allowance": allowance,
        "annual_allowance": plan.annual_recalls_included,
        "remaining": max(0, allowance - used_clean),
        "overage_recalls": overage,
        "overage_rate_per_1k_usd": plan.recall_overage_per_1k_usd,
        "estimated_overage_usd": estimated_usd,
        "writes_billed": plan.writes_billed,
        "outcomes_billed": plan.outcomes_billed,
    }


def within(limit: int, used: int) -> bool:
    return limit == UNLIMITED or used < limit


def describe(limit: int) -> str:
    return "unlimited" if limit == UNLIMITED else f"{limit:,}"
