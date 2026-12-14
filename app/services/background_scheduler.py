
from app.core.timezone import now_sast
import asyncio
import logging
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from app.db.session import SessionLocal

from app.services.paypal_reconciliation.reconciliation_runner import (
    run_paypal_reconciliation,
)

from app.services.subscription_expiration import (
    expire_due_subscriptions,
)
from app.services.creator_program import (
    process_creator_benefit_renewals,
    prepare_weekly_payout_batch,
)
from app.services.currency_rates import get_usd_to_zar_rate
from app.models.creator_program import CreatorPayoutBatch


logger = logging.getLogger(__name__)


# ---------------------------------------------------------
# SCHEDULER CONFIGURATION
# ---------------------------------------------------------

PAYPAL_RECONCILIATION_INTERVAL_SECONDS = 60

SUBSCRIPTION_EXPIRATION_INTERVAL_SECONDS = 60


# ---------------------------------------------------------
# PAYPAL RECONCILIATION BACKGROUND LOOP
# ---------------------------------------------------------

async def paypal_reconciliation_loop():
    """
    Runs PayPal reconciliation continuously.

    A new database session is created for every cycle.
    """

    while True:

        db = SessionLocal()

        try:

            logger.info(
                "Starting scheduled PayPal reconciliation."
            )

            result = await run_paypal_reconciliation(db)

            logger.info(
                "Scheduled PayPal reconciliation finished: %s",
                result,
            )

        except asyncio.CancelledError:
            raise

        except Exception:

            db.rollback()

            logger.exception(
                "Scheduled PayPal reconciliation failed."
            )

        finally:
            db.close()

        await asyncio.sleep(
            PAYPAL_RECONCILIATION_INTERVAL_SECONDS
        )


# ---------------------------------------------------------
# SUBSCRIPTION EXPIRATION BACKGROUND LOOP
# ---------------------------------------------------------

async def subscription_expiration_loop():
    """
    Checks for expired subscriptions continuously.

    A new database session is created for every check.
    """

    while True:

        db = SessionLocal()

        try:

            logger.info(
                "Starting scheduled subscription expiration check."
            )

            result = expire_due_subscriptions(db)

            logger.info(
                "Subscription expiration finished: %s",
                result,
            )

        except asyncio.CancelledError:
            raise

        except Exception:

            db.rollback()

            logger.exception(
                "Scheduled subscription expiration failed."
            )

        finally:
            db.close()

        await asyncio.sleep(
            SUBSCRIPTION_EXPIRATION_INTERVAL_SECONDS
        )


# ---------------------------------------------------------
# CREATOR BENEFIT RENEWAL LOOP
# ---------------------------------------------------------

async def creator_benefit_loop():
    while True:
        db = SessionLocal()
        try:
            result = process_creator_benefit_renewals(db)
            logger.info("Creator benefit processing: %s", result)
        except asyncio.CancelledError:
            raise
        except Exception:
            db.rollback()
            logger.exception("Creator benefit processing failed.")
        finally:
            db.close()
        await asyncio.sleep(60)


# ---------------------------------------------------------
# WEEKLY CREATOR PAYOUT BATCH LOOP
# ---------------------------------------------------------

async def creator_payout_loop():
    """Create one idempotent payout batch every Friday after 17:00 SAST."""
    sast = ZoneInfo("Africa/Johannesburg")
    while True:
        now = now_sast()
        if now.weekday() == 4 and (now.hour, now.minute) >= (17, 0):
            batch_key = "creator-payout-" + now.strftime("%Y-%m-%d")
            db = SessionLocal()
            try:
                end = now.astimezone(timezone.utc)
                start = (now - timedelta(days=7)).astimezone(timezone.utc)
                existing_batch = db.query(CreatorPayoutBatch).filter(
                    CreatorPayoutBatch.batch_key == batch_key
                ).first()

                if existing_batch:
                    logger.debug("Creator payout batch already exists: %s", existing_batch.id)
                else:
                    usd_to_zar_rate = await get_usd_to_zar_rate()
                    batch = prepare_weekly_payout_batch(
                        db=db,
                        batch_key=batch_key,
                        period_start=start,
                        period_end=end,
                        usd_to_zar_rate=usd_to_zar_rate,
                    )
                    logger.info(
                        "Creator payout batch prepared: %s at USD/ZAR %s",
                        batch.id,
                        batch.usd_to_zar_rate,
                    )
            except asyncio.CancelledError:
                raise
            except Exception:
                db.rollback()
                logger.exception("Creator payout batch preparation failed.")
            finally:
                db.close()
        await asyncio.sleep(60)


# ---------------------------------------------------------
# START BACKGROUND JOBS
# ---------------------------------------------------------

def start_background_jobs() -> list[asyncio.Task]:
    """
    Starts all Lumina background jobs.
    """

    tasks = [
        asyncio.create_task(
            paypal_reconciliation_loop(),
            name="paypal_reconciliation",
        ),
        asyncio.create_task(
            subscription_expiration_loop(),
            name="subscription_expiration",
        ),
        asyncio.create_task(
            creator_benefit_loop(),
            name="creator_benefits",
        ),
        asyncio.create_task(
            creator_payout_loop(),
            name="creator_payouts",
        ),
    ]

    logger.info(
        "Lumina background jobs started."
    )

    return tasks


# ---------------------------------------------------------
# STOP BACKGROUND JOBS
# ---------------------------------------------------------

async def stop_background_jobs(
    tasks: list[asyncio.Task],
):
    """
    Cancels all background jobs during application shutdown.
    """

    for task in tasks:
        task.cancel()

    results = await asyncio.gather(
        *tasks,
        return_exceptions=True,
    )

    for result in results:
        if isinstance(result, Exception) and not isinstance(
            result,
            asyncio.CancelledError,
        ):
            logger.error(
                "Background task shutdown error: %s",
                result,
            )

    logger.info(
        "Lumina background jobs stopped."
    )
