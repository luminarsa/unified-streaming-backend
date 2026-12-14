
from app.core.timezone import now_sast
import logging

from datetime import datetime, timezone

from sqlalchemy.orm import Session

from app.models.commercial import Subscription
from app.models.referral_trial import ReferralTrial


logger = logging.getLogger(__name__)


def expire_due_subscriptions(db: Session) -> dict:
    """
    Expires active subscriptions whose paid period has ended.

    Only subscriptions satisfying both conditions are updated:
    - status is active
    - current_period_end is less than or equal to current UTC time
    """

    now = now_sast()

    try:
        # Expire referral trials at their exact UTC boundary.
        expired_trials = db.query(ReferralTrial).filter(
            ReferralTrial.status == "active",
            ReferralTrial.expires_at.isnot(None),
            ReferralTrial.expires_at <= now,
        ).with_for_update().all()
        for trial in expired_trials:
            trial.status = "expired"

        # Expire a scheduled period if its entire paid window elapsed
        # before the worker observed its start.
        expired_scheduled_subscriptions = db.query(Subscription).filter(
            Subscription.status == "scheduled",
            Subscription.current_period_end.isnot(None),
            Subscription.current_period_end <= now,
        ).with_for_update().all()
        for subscription in expired_scheduled_subscriptions:
            subscription.status = "expired"

        # Start paid subscriptions whose verified payment was queued behind
        # a referral trial or another paid subscription period.
        scheduled_subscriptions = db.query(Subscription).filter(
            Subscription.status == "scheduled",
            Subscription.current_period_start.isnot(None),
            Subscription.current_period_start <= now,
            Subscription.current_period_end > now,
        ).with_for_update().all()
        for subscription in scheduled_subscriptions:
            subscription.status = "active"

        expired_subscriptions = (
            db.query(Subscription)
            .filter(
                Subscription.status == "active",
                Subscription.current_period_end.isnot(None),
                Subscription.current_period_end <= now,
            )
            .with_for_update()
            .all()
        )

        expired_count = len(expired_subscriptions)

        for subscription in expired_subscriptions:
            subscription.status = "expired"

        db.commit()

        logger.info(
            "Subscription expiration completed. Expired: %s",
            expired_count,
        )

        return {
            "success": True,
            "expired_count": expired_count,
            "activated_scheduled_count": len(scheduled_subscriptions),
            "expired_scheduled_count": len(expired_scheduled_subscriptions),
            "expired_trials_count": len(expired_trials),
            "checked_at": now.isoformat(),
        }

    except Exception:
        db.rollback()

        logger.exception(
            "Subscription expiration process failed."
        )

        raise
