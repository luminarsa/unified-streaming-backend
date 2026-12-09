from datetime import datetime, timezone
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.models.administration import AdminAuditLog
from app.models.commercial import Subscription
from app.models.identity import Account, AuthSession
from app.models.onevoucher_payment import OneVoucherPayment
from app.models.payment_transaction import PaymentTransaction
from app.services.onevoucher import _decrypt_voucher_pin
from app.services.creator_program import accrue_creator_commission, defer_creator_benefit_for_paid_subscription


def _now():
    return datetime.now(timezone.utc)


def _audit(db, admin_id, action, details=None):
    db.add(AdminAuditLog(
        admin_account_id=admin_id,
        action=action,
        details=details or {},
    ))


def _require_privileged_admin(auth_context):
    admin = auth_context["admin"]
    if admin.role not in ("admin", "super_admin"):
        raise HTTPException(status_code=403, detail="This administrator role cannot access voucher PINs or manage voucher reviews.")
    return admin


def list_onevoucher_admin_queue(db: Session, auth_context: dict, limit: int = 50) -> dict:
    _require_privileged_admin(auth_context)
    rows = db.query(OneVoucherPayment, Account, Subscription, PaymentTransaction).join(
        Account, Account.id == OneVoucherPayment.account_id
    ).join(
        Subscription, Subscription.id == OneVoucherPayment.subscription_id
    ).join(
        PaymentTransaction, PaymentTransaction.id == OneVoucherPayment.payment_transaction_id
    ).filter(
        OneVoucherPayment.admin_reviewed.is_(False)
    ).order_by(OneVoucherPayment.created_at.asc()).limit(limit).all()
    return {
        "success": True,
        "items": [{
            "entry_uuid": str(v.entry_uuid), "account_id": str(a.id),
            "account_email": a.email, "account_status": a.status,
            "account_strikes": a.onevoucher_strikes,
            "subscription_id": str(s.id), "subscription_status": s.status,
            "transaction_id": str(t.id), "amount": str(t.amount),
            "currency": t.currency, "redemption_status": v.redemption_status,
            "created_at": v.created_at.isoformat() if v.created_at else None,
        } for v, a, s, t in rows],
    }


def reveal_onevoucher_pin(db: Session, auth_context: dict, entry_uuid: UUID) -> dict:
    admin = _require_privileged_admin(auth_context)
    voucher = db.query(OneVoucherPayment).filter(OneVoucherPayment.entry_uuid == entry_uuid).with_for_update().first()
    if not voucher:
        raise HTTPException(status_code=404, detail="Voucher entry not found.")
    pin = _decrypt_voucher_pin(voucher.voucher_pin_encrypted)
    _audit(db, admin.id, "onevoucher.pin_revealed", {
        "entry_uuid": str(voucher.entry_uuid), "account_id": str(voucher.account_id),
    })
    db.commit()
    return {
        "success": True, "entry_uuid": str(voucher.entry_uuid),
        "account_id": str(voucher.account_id), "voucher_pin": pin,
        "warning": "This PIN is revealed once in this response. Do not copy it into logs or support notes.",
    }


def review_onevoucher(db: Session, auth_context: dict, entry_uuid: UUID, valid: bool, notes: str | None = None) -> dict:
    admin = _require_privileged_admin(auth_context)
    voucher = db.query(OneVoucherPayment).filter(OneVoucherPayment.entry_uuid == entry_uuid).with_for_update().first()
    if not voucher:
        raise HTTPException(status_code=404, detail="Voucher entry not found.")
    if voucher.admin_reviewed:
        raise HTTPException(status_code=409, detail="This voucher has already been reviewed.")
    account = db.query(Account).filter(Account.id == voucher.account_id).with_for_update().first()
    subscription = db.query(Subscription).filter(Subscription.id == voucher.subscription_id).with_for_update().first()
    transaction = db.query(PaymentTransaction).filter(PaymentTransaction.id == voucher.payment_transaction_id).with_for_update().first()
    if not account or not subscription or not transaction:
        raise HTTPException(status_code=409, detail="Voucher payment records are incomplete.")

    now = _now()
    voucher.admin_reviewed = True
    voucher.reviewed_by_admin_id = admin.id
    voucher.reviewed_at = now
    voucher.admin_notes = (notes or "").strip()[:2000] or None

    if valid:
        voucher.redemption_status = "successful"
        voucher.redemption_state = "redeemed"
        voucher.failure_code = None
        voucher.failure_message = None
        defer_creator_benefit_for_paid_subscription(db, transaction.account_id, subscription)
        accrue_creator_commission(db, transaction)
        _audit(db, admin.id, "onevoucher.voucher_approved", {
            "entry_uuid": str(voucher.entry_uuid), "account_id": str(account.id),
        })
    else:
        voucher.redemption_status = "invalidated"
        voucher.redemption_state = "unredeemed"
        voucher.failure_code = "ADMIN_INVALIDATED"
        voucher.failure_message = "Administrator determined that the submitted voucher was invalid."
        subscription.status = "cancelled"
        subscription.cancelled_at = now
        transaction.status = "failed"
        transaction.failure_code = "ONEVOUCHER_INVALIDATED"
        transaction.failure_message = "Voucher invalidated by administrator."
        if not voucher.strike_applied:
            account.onevoucher_strikes += 1
            voucher.strike_applied = True
            voucher.strike_reversed = False
        if account.onevoucher_strikes >= 3:
            account.status = "terminated"
            account.terminated_at = now
            sessions = db.query(AuthSession).filter(
                AuthSession.account_id == account.id,
                AuthSession.revoked_at.is_(None),
            ).all()
            for session in sessions:
                session.revoked_at = now
                session.revoked_reason = "onevoucher_three_strikes"
        _audit(db, admin.id, "onevoucher.voucher_invalidated", {
            "entry_uuid": str(voucher.entry_uuid), "account_id": str(account.id),
            "strike_count": account.onevoucher_strikes, "account_status": account.status,
        })

    db.commit()
    return {
        "success": True, "entry_uuid": str(voucher.entry_uuid),
        "account_id": str(account.id), "voucher_status": voucher.redemption_status,
        "subscription_status": subscription.status, "account_strikes": account.onevoucher_strikes,
        "account_status": account.status, "terminated": account.status == "terminated",
    }


def reverse_onevoucher_strike(db: Session, auth_context: dict, entry_uuid: UUID, reason: str) -> dict:
    admin = _require_privileged_admin(auth_context)
    if not reason or not reason.strip():
        raise HTTPException(status_code=422, detail="A reason is required to reverse a strike.")
    voucher = db.query(OneVoucherPayment).filter(OneVoucherPayment.entry_uuid == entry_uuid).with_for_update().first()
    if not voucher or not voucher.strike_applied:
        raise HTTPException(status_code=404, detail="No strike is associated with this voucher.")
    if voucher.strike_reversed:
        raise HTTPException(status_code=409, detail="This voucher strike has already been reversed.")
    account = db.query(Account).filter(Account.id == voucher.account_id).with_for_update().first()
    subscription = db.query(Subscription).filter(Subscription.id == voucher.subscription_id).with_for_update().first()
    transaction = db.query(PaymentTransaction).filter(PaymentTransaction.id == voucher.payment_transaction_id).with_for_update().first()
    if not account:
        raise HTTPException(status_code=404, detail="Customer account not found.")

    account.onevoucher_strikes = max(0, account.onevoucher_strikes - 1)
    voucher.strike_reversed = True
    voucher.admin_notes = ((voucher.admin_notes or "") + "\nStrike reversed: " + reason.strip())[:2000]
    if subscription and subscription.status == "cancelled" and voucher.redemption_status == "invalidated":
        # Reversal restores access only if the original subscription period has not expired.
        if subscription.current_period_end and subscription.current_period_end > _now():
            subscription.status = "active"
            subscription.cancelled_at = None
            if transaction:
                transaction.status = "completed"
                transaction.failure_code = None
                transaction.failure_message = None
    _audit(db, admin.id, "onevoucher.strike_reversed", {
        "entry_uuid": str(voucher.entry_uuid), "account_id": str(account.id),
        "reason": reason.strip()[:1000], "remaining_strikes": account.onevoucher_strikes,
    })
    db.commit()
    return {
        "success": True, "entry_uuid": str(voucher.entry_uuid),
        "account_id": str(account.id), "account_strikes": account.onevoucher_strikes,
        "account_status": account.status,
        "subscription_status": subscription.status if subscription else None,
        "note": "Strike reversed. If the account was terminated, use the reinstatement endpoint to restore access.",
    }


def reinstate_onevoucher_account(db: Session, auth_context: dict, account_id: UUID, reset_strikes: bool, reason: str) -> dict:
    admin = _require_privileged_admin(auth_context)
    if not reason or not reason.strip():
        raise HTTPException(status_code=422, detail="A reason is required to reinstate an account.")
    account = db.query(Account).filter(Account.id == account_id).with_for_update().first()
    if not account:
        raise HTTPException(status_code=404, detail="Customer account not found.")
    previous_status = account.status
    account.status = "active"
    account.terminated_at = None
    if reset_strikes:
        account.onevoucher_strikes = 0
    _audit(db, admin.id, "onevoucher.account_reinstated", {
        "account_id": str(account.id), "previous_status": previous_status,
        "reset_strikes": reset_strikes, "reason": reason.strip()[:1000],
    })
    db.commit()
    return {
        "success": True, "account_id": str(account.id), "account_status": account.status,
        "account_strikes": account.onevoucher_strikes, "strikes_reset": reset_strikes,
        "message": "Account reinstated. The customer must sign in again.",
    }
