import calendar
import hashlib
import hmac
import re

from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
from uuid import UUID

from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy import or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.commercial import Card2CryptoPayment, Plan, Subscription
from app.models.identity import Account
from app.models.onevoucher_payment import OneVoucherPayment, OneVoucherVoucherRegistry
from app.models.payment_transaction import PaymentTransaction
from app.services.subscription_periods import calculate_queued_subscription_period

CENT = Decimal("0.01")


def _is_retired_card2crypto_checkout(
    pending_payments: list,
    processing_payments: list,
    linked_transactions: list,
    card2crypto_payments: dict,
) -> bool:
    """Return true only for unpaid legacy Card2Crypto attempts safe to retire."""
    if not pending_payments or processing_payments:
        return False
    if any(item.status == "completed" for item in linked_transactions):
        return False
    if not all(item.provider == "card2crypto" for item in pending_payments):
        return False

    for transaction in pending_payments:
        payment = card2crypto_payments.get(transaction.id)
        if payment is not None and payment.status not in ("pending", "failed", "expired"):
            return False
    return True


class OneVoucherError(Exception):
    """Raised when a 1Voucher checkout or voucher submission cannot proceed."""


def _fingerprint_voucher_pin(pin: str) -> str:
    secret = getattr(settings, "onevoucher_pin_fingerprint_key", "")
    if not secret:
        raise OneVoucherError("Configure ONEVOUCHER_PIN_FINGERPRINT_KEY before accepting voucher PINs.")
    return hmac.new(secret.encode(), pin.encode(), hashlib.sha256).hexdigest()


def _fernet() -> Fernet:
    key = getattr(settings, "onevoucher_pin_encryption_key", "")
    if not key:
        raise OneVoucherError("ONEVOUCHER_PIN_ENCRYPTION_KEY is not configured.")
    try:
        return Fernet(key.encode("ascii"))
    except (ValueError, TypeError, UnicodeEncodeError) as exc:
        raise OneVoucherError("ONEVOUCHER_PIN_ENCRYPTION_KEY must be a valid Fernet key.") from exc


def _encrypt_voucher_pin(pin: str) -> str:
    return _fernet().encrypt(pin.encode("ascii")).decode("ascii")


def _decrypt_voucher_pin(ciphertext: str) -> str:
    try:
        return _fernet().decrypt(ciphertext.encode("ascii")).decode("ascii")
    except (InvalidToken, ValueError, UnicodeDecodeError, AttributeError) as exc:
        raise OneVoucherError("Voucher PIN cannot be decrypted. Check the configured encryption key.") from exc


def _add_one_month(value: datetime) -> datetime:
    year, month = value.year, value.month + 1
    if month > 12:
        year, month = year + 1, 1
    return value.replace(year=year, month=month, day=min(value.day, calendar.monthrange(year, month)[1]))


def _plan_amount_zar(plan: Plan) -> Decimal:
    try:
        amount = (Decimal(str(plan.price_minor)) / Decimal("1000")).quantize(CENT, rounding=ROUND_HALF_UP)
    except Exception as exc:
        raise OneVoucherError("The selected plan has an invalid ZAR price.") from exc
    if not amount.is_finite() or amount <= 0:
        raise OneVoucherError("The selected plan price must be greater than zero.")
    if (plan.currency or "").upper() != "ZAR":
        raise OneVoucherError("1Voucher checkout only supports ZAR plans.")
    if (plan.billing_interval or "").lower() != "monthly":
        raise OneVoucherError("1Voucher checkout currently supports monthly plans only.")
    return amount


def create_onevoucher_checkout(db: Session, account_id: UUID, plan_id: UUID, idempotency_key: str) -> dict:
    if not idempotency_key:
        raise OneVoucherError("An idempotency key is required.")
    try:
        existing = db.query(PaymentTransaction).filter(
            PaymentTransaction.account_id == account_id,
            PaymentTransaction.provider == "onevoucher",
            PaymentTransaction.idempotency_key == idempotency_key,
        ).first()
        if existing:
            if existing.status in ("pending", "processing", "completed"):
                return {
                    "success": True, "message": "Existing 1Voucher checkout returned.",
                    "account_id": str(existing.account_id),
                    "subscription_id": str(existing.subscription_id),
                    "transaction_id": str(existing.id), "amount": str(existing.amount),
                    "currency": existing.currency, "payment_status": existing.status,
                    "voucher_entry_required": existing.status == "pending",
                }
            raise OneVoucherError("This idempotency key has already been used. Use a new key.")

        account = db.query(Account).filter(Account.id == account_id).with_for_update().first()
        if not account or account.status != "active":
            raise OneVoucherError("The account is not active.")
        plan = db.query(Plan).filter(Plan.id == plan_id).first()
        if not plan or not plan.is_active:
            raise OneVoucherError("The selected plan was not found or is inactive.")
        amount = _plan_amount_zar(plan)

        # The frontend may create a pending subscription request before it
        # starts the selected payment provider's checkout. Reuse that unpaid
        # request when it belongs to this plan and has no payment transaction.
        # Only a real unresolved payment transaction should block another
        # checkout; active subscriptions are deliberately not checked here.
        pending_subscriptions = db.query(Subscription).filter(
            Subscription.account_id == account_id,
            Subscription.status == "pending",
            or_(
                Subscription.provider.is_(None),
                Subscription.provider.in_(("onevoucher", "paypal", "card2crypto")),
            ),
        ).order_by(Subscription.created_at.desc()).all()

        subscription = None
        for pending_subscription in pending_subscriptions:
            linked_transactions = db.query(PaymentTransaction).filter(
                PaymentTransaction.subscription_id == pending_subscription.id,
                PaymentTransaction.account_id == account_id,
            ).all()

            pending_payments = [
                item for item in linked_transactions if item.status == "pending"
            ]
            processing_payments = [
                item for item in linked_transactions if item.status == "processing"
            ]

            # Card2Crypto has been retired in favour of 1Voucher. Cancel only
            # legacy Card2Crypto attempts that are still unpaid; never retire
            # a paid/processing provider record or a completed transaction.
            card2crypto_payments = {}
            if pending_payments and all(
                item.provider == "card2crypto" for item in pending_payments
            ):
                for item in pending_payments:
                    card_payment = db.query(Card2CryptoPayment).filter(
                        Card2CryptoPayment.payment_transaction_id == item.id
                    ).first()
                    card2crypto_payments[item.id] = card_payment

            if _is_retired_card2crypto_checkout(
                pending_payments,
                processing_payments,
                linked_transactions,
                card2crypto_payments,
            ):
                for item in pending_payments:
                    item.status = "cancelled"
                    card_payment = card2crypto_payments.get(item.id)
                    if card_payment is not None and card_payment.status == "pending":
                        card_payment.status = "expired"
                pending_subscription.status = "cancelled"
                continue

            # A OneVoucher checkout has no external invoice or wallet until the
            # PIN is submitted. It is therefore safe to reuse the same-plan
            # checkout or cancel an abandoned one when the customer changes plan.
            if pending_payments and not processing_payments and all(
                item.provider == "onevoucher" for item in pending_payments
            ):
                if (
                    pending_subscription.plan_id == plan.id
                    and len(pending_payments) == 1
                    and pending_payments[0].currency == "ZAR"
                    and Decimal(str(pending_payments[0].amount)) == amount
                ):
                    existing_transaction = pending_payments[0]
                    db.commit()
                    return {
                        "success": True,
                        "message": "Existing 1Voucher checkout returned. Submit the 16-digit voucher PIN to activate your subscription.",
                        "account_id": str(account.id),
                        "subscription_id": str(pending_subscription.id),
                        "transaction_id": str(existing_transaction.id),
                        "amount": str(existing_transaction.amount),
                        "currency": existing_transaction.currency,
                        "payment_status": existing_transaction.status,
                        "voucher_entry_required": True,
                        "provider_mode": "manual_admin_verification",
                    }

                for pending_payment in pending_payments:
                    pending_payment.status = "cancelled"
                pending_subscription.status = "cancelled"
                continue

            if pending_payments or processing_payments:
                raise OneVoucherError(
                    "This account already has a pending subscription checkout. "
                    "Complete or resolve it before starting another checkout."
                )

            # A completed transaction should never be attached to a pending
            # subscription. Do not silently reuse or overwrite that record.
            if any(item.status == "completed" for item in linked_transactions):
                raise OneVoucherError(
                    "A previous subscription payment needs administrator review "
                    "before another checkout can be started."
                )

            # Failed/cancelled/refunded attempts are no longer live checkouts.
            # A request with no transaction is only a pre-checkout placeholder.
            pending_subscription.status = "cancelled"

            if (
                pending_subscription.plan_id == plan.id
                and not linked_transactions
                and subscription is None
            ):
                subscription = pending_subscription
                subscription.status = "pending"
                subscription.provider = "onevoucher"
                subscription.cancel_at_period_end = False

        if subscription is None:
            subscription = Subscription(
                account_id=account.id, plan_id=plan.id, status="pending",
                provider="onevoucher", cancel_at_period_end=False,
            )
            db.add(subscription)
        db.flush()
        transaction = PaymentTransaction(
            account_id=account.id, subscription_id=subscription.id,
            transaction_type="initial", provider="onevoucher", amount=amount,
            gross_amount=amount, discount_amount=Decimal("0.00"),
            currency="ZAR", status="pending", idempotency_key=idempotency_key,
        )
        db.add(transaction)
        db.commit()
        db.refresh(subscription)
        db.refresh(transaction)
        return {
            "success": True, "message": "Checkout created. Submit the 16-digit voucher PIN to activate your subscription.",
            "account_id": str(account.id), "subscription_id": str(subscription.id),
            "transaction_id": str(transaction.id), "amount": str(amount),
            "currency": "ZAR", "payment_status": "pending",
            "voucher_entry_required": True, "provider_mode": "manual_admin_verification",
        }
    except IntegrityError as exc:
        db.rollback()
        raise OneVoucherError("A checkout with this idempotency key already exists. Retry with a new key.") from exc
    except Exception:
        db.rollback()
        raise


def redeem_onevoucher(db: Session, account_id: UUID, transaction_id: UUID, pin: str) -> dict:
    """Accept voucher, activate subscription immediately, and queue PIN for admin verification."""
    if not re.fullmatch(r"\d{16}", pin or ""):
        raise OneVoucherError("The voucher PIN must contain exactly 16 digits.")
    # Fail closed before accepting customer data unless both cryptographic keys exist.
    fingerprint = _fingerprint_voucher_pin(pin)
    encrypted_pin = _encrypt_voucher_pin(pin)
    try:
        account = db.query(Account).filter(Account.id == account_id).with_for_update().first()
        if not account or account.status != "active":
            raise OneVoucherError("The account is not active.")
        transaction = db.query(PaymentTransaction).filter(
            PaymentTransaction.id == transaction_id,
            PaymentTransaction.account_id == account_id,
        ).with_for_update().first()
        if not transaction or transaction.provider != "onevoucher":
            raise OneVoucherError("The 1Voucher checkout transaction was not found.")
        if transaction.status in ("processing", "completed"):
            prior = db.query(OneVoucherPayment).filter(
                OneVoucherPayment.payment_transaction_id == transaction.id
            ).first()
            if prior:
                message = (
                    "Voucher has already been approved."
                    if prior.redemption_status == "successful"
                    else "Voucher was already submitted and is awaiting administrator verification."
                    if prior.redemption_status == "pending"
                    else "This voucher submission has already been reviewed."
                )
                return {"success": True, "message": message,
                        "account_id": str(account_id), "subscription_id": str(transaction.subscription_id),
                        "transaction_id": str(transaction.id), "voucher_entry_id": str(prior.entry_uuid),
                        "payment_status": transaction.status, "admin_review_status": prior.redemption_status}
            raise OneVoucherError("This checkout has already been completed.")
        if transaction.status != "pending":
            raise OneVoucherError("This checkout is no longer awaiting voucher submission.")

        subscription = db.query(Subscription).filter(
            Subscription.id == transaction.subscription_id
        ).with_for_update().first()
        if not subscription or subscription.account_id != account_id or subscription.status != "pending":
            raise OneVoucherError("The associated subscription is not awaiting payment.")
        # Check the permanent fingerprint registry, not only the payment row.
        # The registry has no cascading foreign keys, so deleting an account,
        # subscription, or payment cannot make a previously used voucher reusable.
        if db.query(OneVoucherVoucherRegistry).filter(
            OneVoucherVoucherRegistry.voucher_fingerprint == fingerprint
        ).first():
            raise OneVoucherError("This voucher PIN has already been used for a subscription.")

        # The primary-key constraint is the final concurrency guard. Two
        # simultaneous submissions of the same PIN cannot both be accepted.
        registry_entry = OneVoucherVoucherRegistry(
            voucher_fingerprint=fingerprint,
            first_account_id=account_id,
            first_subscription_id=subscription.id,
            first_payment_transaction_id=transaction.id,
        )
        db.add(registry_entry)
        db.flush()

        now = datetime.now(timezone.utc)
        period_start, period_end = calculate_queued_subscription_period(
            db=db,
            account_id=account_id,
            subscription_id=subscription.id,
            requested_start=now,
            billing_interval="monthly",
        )
        attempt = OneVoucherPayment(
            account_id=account_id, subscription_id=subscription.id, plan_id=subscription.plan_id,
            payment_transaction_id=transaction.id, voucher_id=fingerprint,
            voucher_pin_encrypted=encrypted_pin, redemption_state="unredeemed",
            redemption_status="pending", currency="ZAR",
        )
        db.add(attempt)

        # Provisional activation is immediate. Admin review can later invalidate it.
        transaction.status = "processing"
        transaction.billing_period_start = period_start
        transaction.billing_period_end = period_end
        subscription.status = "scheduled" if period_start > now else "active"
        subscription.provider = "onevoucher"
        subscription.current_period_start = period_start
        subscription.current_period_end = period_end
        subscription.next_billing_at = period_end
        subscription.grace_period_ends_at = None

        db.commit()
        db.refresh(attempt)
        return {
            "success": True,
            "message": "Voucher submitted. Payment is provisionally accepted and awaits administrator verification; subscription access starts at its scheduled period start.",
            "account_id": str(account_id), "subscription_id": str(subscription.id),
            "transaction_id": str(transaction.id), "voucher_entry_id": str(attempt.entry_uuid),
            "payment_status": "processing", "subscription_status": subscription.status,
            "admin_review_status": "pending", "amount": str(transaction.amount), "currency": "ZAR",
            "current_period_start": period_start.isoformat(), "current_period_end": period_end.isoformat(),
        }
    except IntegrityError as exc:
        db.rollback()
        raise OneVoucherError("This voucher has already been submitted or a database conflict occurred.") from exc
    except Exception:
        db.rollback()
        raise


def get_onevoucher_transaction_status(db: Session, account_id: UUID, transaction_id: UUID) -> dict:
    transaction = db.query(PaymentTransaction).filter(
        PaymentTransaction.id == transaction_id,
        PaymentTransaction.account_id == account_id,
        PaymentTransaction.provider == "onevoucher",
    ).first()
    if not transaction:
        raise OneVoucherError("1Voucher transaction not found.")
    attempts = db.query(OneVoucherPayment).filter(
        OneVoucherPayment.payment_transaction_id == transaction.id
    ).order_by(OneVoucherPayment.created_at.asc()).all()
    account = db.get(Account, account_id)
    return {
        "account_id": str(transaction.account_id), "account_strikes": account.onevoucher_strikes if account else 0,
        "account_status": account.status if account else None,
        "transaction_id": str(transaction.id), "subscription_id": str(transaction.subscription_id),
        "payment_status": transaction.status, "amount": str(transaction.amount), "currency": transaction.currency,
        "voucher_attempts": [{
            "entry_uuid": str(item.entry_uuid), "redemption_state": item.redemption_state,
            "redemption_status": item.redemption_status, "admin_reviewed": item.admin_reviewed,
            "strike_applied": item.strike_applied, "strike_reversed": item.strike_reversed,
            "failure_code": item.failure_code, "created_at": item.created_at.isoformat() if item.created_at else None,
            "updated_at": item.updated_at.isoformat() if item.updated_at else None,
        } for item in attempts],
    }
