from datetime import datetime, timezone
from app.core.timezone import SAST, now_sast
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.models.administration import AdminAuditLog
from app.models.commercial import Plan, Subscription
from app.models.identity import Account, AuthSession
from app.models.onevoucher_payment import OneVoucherPayment
from app.models.payment_transaction import PaymentTransaction
from app.services.onevoucher import _decrypt_voucher_pin
from app.services.creator_program import accrue_creator_commission, defer_creator_benefit_for_paid_subscription
from app.services.subscription_periods import calculate_queued_subscription_period
from app.services.mailing_system.account_notifications import send_subscription_confirmation_notification


def _now():
    return now_sast()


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
        OneVoucherPayment.admin_reviewed.is_(False),
        OneVoucherPayment.voucher_pin_encrypted.isnot(None),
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
    if valid:
        send_subscription_confirmation_notification(db, subscription.id)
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
        transaction.status = "completed"
        transaction.provider_payment_date = now
        transaction.completed_at = now
        voucher.failure_code = None
        voucher.failure_message = None

        # A voucher in the administrator queue is not yet a completed paid
        # subscription. Only approval schedules or activates its entitlement.
        plan = db.query(Plan).filter(Plan.id == subscription.plan_id).first()
        if not plan:
            raise HTTPException(status_code=409, detail="The voucher subscription plan was not found.")
        period_start, period_end = calculate_queued_subscription_period(
            db=db,
            account_id=account.id,
            subscription_id=subscription.id,
            requested_start=now,
            billing_interval=plan.billing_interval or "monthly",
        )
        subscription.current_period_start = period_start
        subscription.current_period_end = period_end
        subscription.next_billing_at = period_end
        subscription.status = "scheduled" if period_start > now else "active"
        transaction.billing_period_start = period_start
        transaction.billing_period_end = period_end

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
    if not account:
        raise HTTPException(status_code=404, detail="Customer account not found.")

    account.onevoucher_strikes = max(0, account.onevoucher_strikes - 1)
    voucher.strike_reversed = True
    voucher.admin_notes = ((voucher.admin_notes or "") + "\nStrike reversed: " + reason.strip())[:2000]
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
        "note": "Strike reversed. A cancelled subscription is not automatically restored; the customer must submit a corrected voucher through a new checkout. If the account was terminated, use the reinstatement endpoint to restore account access.",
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


def search_onevoucher_admin_history(
    db: Session,
    auth_context: dict,
    search: str | None = None,
    status: str = "all",
    start_date=None,
    end_date=None,
    page: int = 1,
    limit: int = 25,
) -> dict:
    """Search reviewed OneVoucher submissions without exposing stored PIN data."""
    from datetime import date, time, timedelta
    from sqlalchemy import String, cast, or_

    _require_privileged_admin(auth_context)

    allowed_statuses = ("all", "approved", "rejected", "reversed")
    if status not in allowed_statuses:
        raise HTTPException(
            status_code=422,
            detail=f"Invalid status. Choose one of: {', '.join(allowed_statuses)}.",
        )
    if start_date and end_date and start_date > end_date:
        raise HTTPException(status_code=422, detail="start_date cannot be later than end_date.")

    query = db.query(
        OneVoucherPayment, Account, Subscription, PaymentTransaction
    ).join(
        Account, Account.id == OneVoucherPayment.account_id
    ).join(
        Subscription, Subscription.id == OneVoucherPayment.subscription_id
    ).join(
        PaymentTransaction, PaymentTransaction.id == OneVoucherPayment.payment_transaction_id
    ).filter(
        OneVoucherPayment.admin_reviewed.is_(True),
        OneVoucherPayment.reviewed_at.isnot(None),
    )

    if status == "approved":
        query = query.filter(OneVoucherPayment.redemption_status == "successful")
    elif status == "rejected":
        query = query.filter(
            OneVoucherPayment.redemption_status == "invalidated",
            OneVoucherPayment.strike_reversed.is_(False),
        )
    elif status == "reversed":
        query = query.filter(
            OneVoucherPayment.redemption_status == "invalidated",
            OneVoucherPayment.strike_reversed.is_(True),
        )

    if search and search.strip():
        term = f"%{search.strip()}%"
        query = query.filter(or_(
            Account.email.ilike(term),
            cast(Account.id, String).ilike(term),
            cast(OneVoucherPayment.entry_uuid, String).ilike(term),
            cast(PaymentTransaction.id, String).ilike(term),
        ))

    if start_date:
        start_at = datetime.combine(start_date, time.min, tzinfo=SAST)
        query = query.filter(OneVoucherPayment.reviewed_at >= start_at)
    if end_date:
        end_exclusive = datetime.combine(
            end_date + timedelta(days=1), time.min, tzinfo=SAST
        )
        query = query.filter(OneVoucherPayment.reviewed_at < end_exclusive)

    total = query.order_by(None).count()
    rows = query.order_by(
        OneVoucherPayment.reviewed_at.desc(),
        OneVoucherPayment.created_at.desc(),
    ).offset((page - 1) * limit).limit(limit).all()

    items = []
    for voucher, account, subscription, transaction in rows:
        if voucher.strike_reversed:
            history_status = "reversed"
        elif voucher.redemption_status == "successful":
            history_status = "approved"
        else:
            history_status = "rejected"

        items.append({
            "entry_uuid": str(voucher.entry_uuid),
            "account_id": str(account.id),
            "account_email": account.email,
            "account_status": account.status,
            "account_strikes": account.onevoucher_strikes,
            "subscription_id": str(subscription.id),
            "subscription_status": subscription.status,
            "transaction_id": str(transaction.id),
            "amount": str(transaction.amount),
            "currency": transaction.currency,
            "history_status": history_status,
            "decision_status": (
                "rejected" if voucher.redemption_status == "invalidated" else "approved"
            ),
            "redemption_status": voucher.redemption_status,
            "redemption_state": voucher.redemption_state,
            "strike_applied": voucher.strike_applied,
            "strike_reversed": voucher.strike_reversed,
            "admin_notes": voucher.admin_notes,
            "reviewed_by_admin_id": (
                str(voucher.reviewed_by_admin_id) if voucher.reviewed_by_admin_id else None
            ),
            "reviewed_at": voucher.reviewed_at.isoformat() if voucher.reviewed_at else None,
            "created_at": voucher.created_at.isoformat() if voucher.created_at else None,
        })

    return {
        "success": True,
        "items": items,
        "pagination": {
            "page": page,
            "limit": limit,
            "total": total,
            "total_pages": (total + limit - 1) // limit,
            "has_next": page * limit < total,
            "has_previous": page > 1,
        },
        "filters": {
            "search": search,
            "status": status,
            "start_date": start_date.isoformat() if start_date else None,
            "end_date": end_date.isoformat() if end_date else None,
        },
    }
