import calendar
from datetime import datetime, timedelta
from uuid import UUID

from sqlalchemy.orm import Session

from app.models.commercial import Subscription
from app.models.identity import Account
from app.models.referral_trial import ReferralTrial


def add_billing_interval(start: datetime, billing_interval: str) -> datetime:
    """Add a billing interval; monthly plans receive the full day-count of their start month."""
    interval = (billing_interval or "").strip().lower()
    if interval in ("monthly", "month"):
        days_in_start_month = calendar.monthrange(start.year, start.month)[1]
        return start + timedelta(days=days_in_start_month)
    elif interval in ("quarterly", "quarter"):
        months = 3
    elif interval in ("yearly", "annual", "annually", "year"):
        months = 12
    elif interval in ("weekly", "week"):
        return start + timedelta(days=7)
    else:
        raise ValueError(f"Unsupported billing interval: {billing_interval}")

    total_months = start.year * 12 + start.month - 1 + months
    year = total_months // 12
    month = total_months % 12 + 1
    day = min(start.day, calendar.monthrange(year, month)[1])
    return start.replace(year=year, month=month, day=day)


def calculate_queued_subscription_period(
    db: Session,
    account_id: UUID,
    subscription_id: UUID,
    requested_start: datetime,
    billing_interval: str = "monthly",
) -> tuple[datetime, datetime]:
    """
    Place a newly paid subscription after the latest already-active paid period.

    Periods are half-open: [start, end). The next subscription starts exactly
    at the previous period's end, so there is no overlap or access gap.
    """
    # Serialize activation for this account so simultaneous payments cannot
    # assign overlapping periods.
    db.query(Account).filter(Account.id == account_id).with_for_update().first()

    latest_end = (
        db.query(Subscription.current_period_end)
        .filter(
            Subscription.account_id == account_id,
            Subscription.id != subscription_id,
            Subscription.status.in_(("active", "scheduled")),
            Subscription.provider != "creator_reward",
            Subscription.current_period_end.isnot(None),
            Subscription.current_period_end > requested_start,
        )
        .order_by(Subscription.current_period_end.desc())
        .first()
    )

    period_start = requested_start
    if latest_end and latest_end[0] and latest_end[0] > period_start:
        period_start = latest_end[0]

    # A purchase completed during a referral trial starts at the exact
    # trial expiry timestamp, while preserving any later paid period.
    active_trial = db.query(ReferralTrial).filter(
        ReferralTrial.account_id == account_id,
        ReferralTrial.status == "active",
        ReferralTrial.started_at <= requested_start,
        ReferralTrial.expires_at > requested_start,
    ).with_for_update().first()
    if active_trial and active_trial.expires_at > period_start:
        period_start = active_trial.expires_at

    return period_start, add_billing_interval(period_start, billing_interval)
