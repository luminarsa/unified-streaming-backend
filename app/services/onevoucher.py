import calendar
import hashlib
import hmac
import logging
import re

from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
from uuid import UUID

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.commercial import Plan, Subscription
from app.models.identity import Account
from app.models.onevoucher_payment import OneVoucherPayment
from app.models.payment_transaction import PaymentTransaction
from app.services.payment_security import fingerprint_payment_token
from app.services.creator_program import (
    accrue_creator_commission,
    defer_creator_benefit_for_paid_subscription,
)

logger = logging.getLogger(__name__)

CENT = Decimal("0.01")
MOCK_TEST_PIN = "1111222233334444"


class OneVoucherError(Exception):
    """Raised when a 1Voucher checkout or redemption cannot proceed."""


def _fingerprint_voucher_pin(pin: str) -> str:
    """
    Create a keyed fingerprint for a low-entropy numeric PIN.

    Plain SHA-256 is not appropriate for a 16-digit PIN because a leaked
    database could be brute-forced offline. Use a dedicated secret pepper,
    falling back to the existing high-entropy payment encryption setting.
    """
    secret = (
        getattr(settings, "onevoucher_pin_fingerprint_key", "")
        or getattr(settings, "payment_encryption_key", "")
    )
    if not secret:
        raise OneVoucherError(
            "Configure ONEVOUCHER_PIN_FINGERPRINT_KEY (or PAYMENT_ENCRYPTION_KEY) "
            "before accepting voucher PINs."
        )
    return hmac.new(
        secret.encode("utf-8"),
        pin.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


def _add_one_month(value: datetime) -> datetime:
    year = value.year
    month = value.month + 1
    if month > 12:
        month = 1
        year += 1
    day = min(value.day, calendar.monthrange(year, month)[1])
    return value.replace(year=year, month=month, day=day)


def _plan_amount_zar(plan: Plan) -> Decimal:
    try:
        amount = (
            Decimal(str(plan.price_minor)) / Decimal("100")
        ).quantize(CENT, rounding=ROUND_HALF_UP)
    except Exception as exc:
        raise OneVoucherError("The selected plan has an invalid ZAR price.") from exc

    if not amount.is_finite() or amount <= 0:
        raise OneVoucherError("The selected plan price must be greater than zero.")
    if (plan.currency or "").upper() != "ZAR":
        raise OneVoucherError("1Voucher checkout only supports ZAR plans.")
    if (plan.billing_interval or "").lower() != "monthly":
        raise OneVoucherError("1Voucher checkout currently supports monthly plans only.")
    return amount


def create_onevoucher_checkout(
    db: Session,
    account_id: UUID,
    plan_id: UUID,
    idempotency_key: str,
) -> dict:
    """Create a pending subscription and ZAR payment transaction."""

    if not idempotency_key:
        raise OneVoucherError("An idempotency key is required.")

    try:
        existing = (
            db.query(PaymentTransaction)
            .filter(
                PaymentTransaction.account_id == account_id,
                PaymentTransaction.provider == "onevoucher",
                PaymentTransaction.idempotency_key == idempotency_key,
            )
            .first()
        )
        if existing:
            if existing.status == "pending":
                return {
                    "success": True,
                    "message": "Existing 1Voucher checkout returned.",
                    "subscription_id": str(existing.subscription_id),
                    "transaction_id": str(existing.id),
                    "amount": str(existing.amount),
                    "currency": existing.currency,
                    "payment_status": existing.status,
                    "voucher_entry_required": True,
                }
            raise OneVoucherError(
                "This idempotency key has already been used. Use a new key."
            )

        account = (\n            db.query(Account)\n            .filter(Account.id == account_id)\n            .with_for_update()\n            .first()\n        )
        if not account:
            raise OneVoucherError("Account not found.")
        if getattr(account, "status", "active") != "active":
            raise OneVoucherError("This account is not active.")

        plan = db.query(Plan).filter(Plan.id == plan_id).first()
        if not plan or not plan.is_active:
            raise OneVoucherError("The selected plan was not found or is inactive.")

        amount = _plan_amount_zar(plan)

        # Do not create a second pending/active subscription for the account.
        existing_subscription = (
            db.query(Subscription)
            .filter(
                Subscription.account_id == account_id,
                Subscription.status.in_(["pending", "active"]),
            )
            .order_by(Subscription.created_at.desc())
            .first()
        )
        if existing_subscription:
            raise OneVoucherError(
                "This account already has a pending or active subscription. "
                "Resolve that subscription before starting another checkout."
            )

        subscription = Subscription(
            account_id=account.id,
            plan_id=plan.id,
            status="pending",
            provider="onevoucher",
            cancel_at_period_end=False,
        )
        db.add(subscription)
        db.flush()

        transaction = PaymentTransaction(
            account_id=account.id,
            subscription_id=subscription.id,
            transaction_type="initial",
            provider="onevoucher",
            amount=amount,
            gross_amount=amount,
            discount_amount=Decimal("0.00"),
            currency="ZAR",
            status="pending",
            idempotency_key=idempotency_key,
        )
        db.add(transaction)
        db.commit()
        db.refresh(subscription)
        db.refresh(transaction)

        return {
            "success": True,
            "message": "1Voucher checkout created. Submit a 16-digit voucher PIN to continue.",
            "subscription_id": str(subscription.id),
            "transaction_id": str(transaction.id),
            "amount": str(amount),
            "currency": "ZAR",
            "payment_status": "pending",
            "voucher_entry_required": True,
            "provider_mode": getattr(settings, "onevoucher_mode", "disabled"),
        }

    except IntegrityError as exc:
        db.rollback()
        raise OneVoucherError(
            "A checkout with this idempotency key already exists. "
            "Please retry using a new key."
        ) from exc
    except Exception:
        db.rollback()
        raise


def _redeem_with_configured_provider(pin: str, expected_amount: Decimal) -> dict:
    """
    Provider adapter boundary.

    Until Flash issues Lumina merchant credentials and the account-specific
    API specification, only an explicitly enabled non-production mock is
    available. No live redemption is attempted or simulated in production.
    """

    mode = (getattr(settings, "onevoucher_mode", "disabled") or "disabled").lower()

    if mode == "mock":
        if (getattr(settings, "environment", "development") or "").lower() in (
            "production",
            "prod",
        ):
            raise OneVoucherError("The 1Voucher mock provider is disabled in production.")

        if pin != MOCK_TEST_PIN:
            return {
                "successful": False,
                "provider_transaction_id": None,
                "amount": Decimal("0.00"),
                "failure_code": "MOCK_VOUCHER_REJECTED",
                "failure_message": "The test provider rejected this voucher PIN.",
            }

        return {
            "successful": True,
            "provider_transaction_id": "MOCK-" + _fingerprint_voucher_pin(pin)[:24],
            "amount": expected_amount,
            "failure_code": None,
            "failure_message": None,
        }

    if mode == "flash":
        raise OneVoucherError(
            "Flash 1Voucher redemption is not configured yet. "
            "Obtain Lumina's merchant credentials and current API documentation from Flash."
        )

    raise OneVoucherError(
        "1Voucher checkout is not enabled. Set ONEVOUCHER_MODE=mock for "
        "non-production testing, or configure the Flash integration after onboarding."
    )


def redeem_onevoucher(
    db: Session,
    account_id: UUID,
    transaction_id: UUID,
    pin: str,
) -> dict:
    """Record a voucher attempt and activate the subscription only on success."""

    if not re.fullmatch(r"\d{16}", pin or ""):
        raise OneVoucherError("The voucher PIN must contain exactly 16 digits.")

    mode = (getattr(settings, "onevoucher_mode", "disabled") or "disabled").lower()
    if mode not in ("mock", "flash"):
        raise OneVoucherError(
            "1Voucher redemption is not enabled. Configure the provider before accepting PINs."
        )
    if mode == "mock" and (
        (getattr(settings, "environment", "development") or "").lower()
        in ("production", "prod")
    ):
        raise OneVoucherError("The 1Voucher mock provider is disabled in production.")

    fingerprint = _fingerprint_voucher_pin(pin)

    try:
        transaction = (
            db.query(PaymentTransaction)
            .filter(
                PaymentTransaction.id == transaction_id,
                PaymentTransaction.account_id == account_id,
            )
            .with_for_update()
            .first()
        )
        if not transaction:
            raise OneVoucherError("The checkout transaction was not found.")
        if transaction.provider != "onevoucher":
            raise OneVoucherError("The transaction is not a 1Voucher checkout.")
        if transaction.status == "completed":
            return {
                "success": True,
                "message": "This checkout has already been paid.",
                "payment_status": "completed",
                "already_processed": True,
                "subscription_id": str(transaction.subscription_id),
            }
        if transaction.status != "pending":
            raise OneVoucherError("This checkout is no longer awaiting payment.")

        subscription = (
            db.query(Subscription)
            .filter(Subscription.id == transaction.subscription_id)
            .with_for_update()
            .first()
        )
        if not subscription or subscription.account_id != account_id:
            raise OneVoucherError("The associated subscription was not found.")
        if subscription.status != "pending":
            raise OneVoucherError("The subscription is not awaiting payment.")

        duplicate = (
            db.query(OneVoucherPayment)
            .filter(OneVoucherPayment.voucher_id == fingerprint)
            .first()
        )
        if duplicate:
            raise OneVoucherError("This voucher PIN has already been submitted.")

        # For live Flash mode this intentionally fails closed until the
        # merchant-specific API contract and credentials are configured.
        if mode == "flash":
            raise OneVoucherError(
                "Flash redemption is not connected yet. No voucher has been redeemed."
            )

        expected_amount = Decimal(str(transaction.amount)).quantize(CENT)
        provider_result = _redeem_with_configured_provider(pin, expected_amount)

        attempt = OneVoucherPayment(
            account_id=account_id,
            subscription_id=subscription.id,
            plan_id=subscription.plan_id,
            payment_transaction_id=transaction.id,
            voucher_id=fingerprint,
            redemption_state=(
                "redeemed" if provider_result["successful"] else "unredeemed"
            ),
            redemption_status=(
                "successful" if provider_result["successful"] else "failed"
            ),
            provider_transaction_id=provider_result["provider_transaction_id"],
            redeemed_amount=provider_result["amount"],
            currency="ZAR",
            failure_code=provider_result["failure_code"],
            failure_message=provider_result["failure_message"],
        )
        db.add(attempt)

        if not provider_result["successful"]:
            db.commit()
            return {
                "success": False,
                "message": "Voucher redemption failed. You may submit another valid voucher.",
                "payment_status": "pending",
                "redemption_status": "failed",
                "redemption_state": "unredeemed",
                "failure_code": provider_result["failure_code"],
                "subscription_id": str(subscription.id),
            }

        redeemed_amount = Decimal(str(provider_result["amount"])).quantize(CENT)
        if redeemed_amount != expected_amount:
            # Never activate on a partial, excess, or otherwise mismatched amount.
            # Keep the transaction pending for manual reconciliation because
            # an external provider may already have redeemed the voucher.
            attempt.redemption_status = "failed"
            attempt.redemption_state = "redeemed"
            attempt.failure_code = "REDEEMED_AMOUNT_MISMATCH"
            attempt.failure_message = (
                f"Expected ZAR {expected_amount}; provider reported ZAR {redeemed_amount}. "
                "Manual reconciliation is required."
            )
            db.commit()
            return {
                "success": False,
                "message": "Voucher was redeemed but the amount did not match. Subscription was not activated; contact support.",
                "payment_status": "pending",
                "redemption_status": "failed",
                "redemption_state": "redeemed",
                "failure_code": "REDEEMED_AMOUNT_MISMATCH",
                "subscription_id": str(subscription.id),
            }

        now = datetime.now(timezone.utc)
        period_end = _add_one_month(now)

        transaction.status = "completed"
        transaction.provider_payment_date = now
        transaction.completed_at = now
        transaction.billing_period_start = now
        transaction.billing_period_end = period_end

        subscription.status = "active"
        subscription.provider = "onevoucher"
        subscription.current_period_start = now
        subscription.current_period_end = period_end
        subscription.next_billing_at = period_end
        subscription.grace_period_ends_at = None

        defer_creator_benefit_for_paid_subscription(
            db,
            transaction.account_id,
            subscription,
        )
        accrue_creator_commission(db, transaction)

        db.commit()

        logger.info(
            "1Voucher payment completed. transaction_id=%s subscription_id=%s",
            transaction.id,
            subscription.id,
        )

        return {
            "success": True,
            "message": "1Voucher redeemed successfully. Subscription activated.",
            "payment_status": "completed",
            "redemption_status": "successful",
            "redemption_state": "redeemed",
            "subscription_id": str(subscription.id),
            "subscription_status": "active",
            "transaction_id": str(transaction.id),
            "amount": str(redeemed_amount),
            "currency": "ZAR",
            "current_period_start": now.isoformat(),
            "current_period_end": period_end.isoformat(),
            "already_processed": False,
        }

    except IntegrityError as exc:
        db.rollback()
        raise OneVoucherError(
            "This voucher has already been submitted or a database conflict occurred."
        ) from exc
    except Exception:
        db.rollback()
        raise


def get_onevoucher_transaction_status(
    db: Session,
    account_id: UUID,
    transaction_id: UUID,
) -> dict:
    transaction = (
        db.query(PaymentTransaction)
        .filter(
            PaymentTransaction.id == transaction_id,
            PaymentTransaction.account_id == account_id,
            PaymentTransaction.provider == "onevoucher",
        )
        .first()
    )
    if not transaction:
        raise OneVoucherError("1Voucher transaction not found.")

    attempts = (
        db.query(OneVoucherPayment)
        .filter(OneVoucherPayment.payment_transaction_id == transaction.id)
        .order_by(OneVoucherPayment.created_at.asc())
        .all()
    )

    return {
        "transaction_id": str(transaction.id),
        "subscription_id": str(transaction.subscription_id),
        "payment_status": transaction.status,
        "amount": str(transaction.amount),
        "currency": transaction.currency,
        "voucher_attempts": [
            {
                "entry_uuid": str(item.entry_uuid),
                "redemption_state": item.redemption_state,
                "redemption_status": item.redemption_status,
                "provider_transaction_id": item.provider_transaction_id,
                "redeemed_amount": (
                    str(item.redeemed_amount)
                    if item.redeemed_amount is not None
                    else None
                ),
                "failure_code": item.failure_code,
                "created_at": item.created_at.isoformat() if item.created_at else None,
                "updated_at": item.updated_at.isoformat() if item.updated_at else None,
            }
            for item in attempts
        ],
    }
