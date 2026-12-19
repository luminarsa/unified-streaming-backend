from datetime import timedelta
from app.core.timezone import now_sast
from decimal import Decimal
from uuid import UUID

from sqlalchemy import String, cast, func, or_
from sqlalchemy.orm import Session

from app.models.identity import Account, Profile
from app.models.administration import AdminAuditLog
from app.models.commercial import Card2CryptoPayment, Plan, Subscription
from app.models.referral_trial import ReferralTrial
from app.models.payment_transaction import PaymentTransaction
from app.services.mailing_system.account_notifications import send_trial_started_notification


def _profile_items(db: Session, account_id) -> list[dict]:
    profiles = db.query(Profile).filter(
        Profile.account_id == account_id
    ).order_by(Profile.created_at.asc()).all()
    return [
        {
            "id": str(profile.id),
            "name": profile.name,
            "is_kids_profile": profile.is_kids_profile,
            "created_at": profile.created_at.isoformat() if profile.created_at else None,
        }
        for profile in profiles
    ]


def _spend_summary(db: Session, account_id) -> dict:
    rows = db.query(
        PaymentTransaction.currency,
        func.coalesce(func.sum(func.coalesce(
            Card2CryptoPayment.value_coin, PaymentTransaction.amount
        )), 0),
        func.count(PaymentTransaction.id),
    ).outerjoin(
        Card2CryptoPayment,
        Card2CryptoPayment.payment_transaction_id == PaymentTransaction.id,
    ).filter(
        PaymentTransaction.account_id == account_id,
        PaymentTransaction.status == "completed",
        PaymentTransaction.transaction_type.in_(("initial", "renewal", "plan_change")),
    ).group_by(PaymentTransaction.currency).all()

    by_currency = {
        currency: {
            "amount": str(amount or 0),
            "transactions": int(count or 0),
        }
        for currency, amount, count in rows
    }
    return {
        "by_currency": by_currency,
        "total_transactions": sum(item["transactions"] for item in by_currency.values()),
    }


def _trial_data(db: Session, account_id, now) -> dict:
    trial = db.query(ReferralTrial).filter(ReferralTrial.account_id == account_id).first()
    if trial is None:
        return {"exists": False, "status": "not_started", "is_active": False, "trial_days": None, "started_at": None, "expires_at": None, "referral_code_used": None, "campaign_source_identifier": None}
    effective_status = trial.status
    if trial.status == "active" and trial.expires_at and trial.expires_at <= now:
        effective_status = "expired"
    return {"exists": True, "status": effective_status, "is_active": effective_status == "active", "trial_days": trial.trial_days, "started_at": trial.started_at.isoformat() if trial.started_at else None, "expires_at": trial.expires_at.isoformat() if trial.expires_at else None, "referral_code_used": trial.referral_code_used, "campaign_source_identifier": trial.campaign_source_identifier}

def list_admin_accounts(
    db: Session,
    search: str | None = None,
    status: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> dict:
    query = db.query(Account)
    if status:
        query = query.filter(Account.status == status)
    if search and search.strip():
        term = f"%{search.strip()}%"
        query = query.filter(or_(
            Account.email.ilike(term),
            Account.phone_number.ilike(term),
            cast(Account.id, String).ilike(term),
        ))

    total = query.count()
    accounts = query.order_by(Account.created_at.desc()).offset(offset).limit(limit).all()
    now = now_sast()
    items = []
    for account in accounts:
        active_count = db.query(func.count(Subscription.id)).filter(
            Subscription.account_id == account.id,
            Subscription.status == "active",
            or_(Subscription.current_period_end.is_(None), Subscription.current_period_end > now),
        ).scalar() or 0
        items.append({
            "id": str(account.id),
            "email": account.email,
            "phone_number": account.phone_number,
            "status": account.status,
            "email_verified": account.email_verified,
            "created_at": account.created_at.isoformat() if account.created_at else None,
            "profiles": _profile_items(db, account.id),
            "active_subscriptions_count": int(active_count),
            "trial": _trial_data(db, account.id, now),
            "total_spend": _spend_summary(db, account.id),
        })

    return {"total": total, "items": items}


def get_admin_account_detail(db: Session, account_id: UUID) -> dict | None:
    account = db.query(Account).filter(Account.id == account_id).first()
    if not account:
        return None

    now = now_sast()
    rows = db.query(Subscription, Plan).join(
        Plan, Plan.id == Subscription.plan_id
    ).filter(
        Subscription.account_id == account.id
    ).order_by(
        Subscription.current_period_start.desc().nullslast(),
        Subscription.created_at.desc(),
    ).all()

    active_subscriptions = []
    pending_subscriptions = []
    past_subscriptions = []
    for subscription, plan in rows:
        item = {
            "id": str(subscription.id),
            "plan_id": str(plan.id),
            "plan_code": plan.code,
            "plan_name": plan.name,
            "plan_amount_zar": str((Decimal(str(plan.price_minor or 0)) / Decimal("1000")).quantize(Decimal("0.01")) ),
            "plan_currency": "ZAR",
            "status": subscription.status,
            "provider": subscription.provider,
            "start_date": subscription.current_period_start.isoformat() if subscription.current_period_start else None,
            "end_date": subscription.current_period_end.isoformat() if subscription.current_period_end else None,
            "next_billing_at": subscription.next_billing_at.isoformat() if subscription.next_billing_at else None,
            "created_at": subscription.created_at.isoformat() if subscription.created_at else None,
            "voucher_id": subscription.voucher_id,
        }
        if subscription.status == "active" and (
            subscription.current_period_end is None or subscription.current_period_end > now
        ):
            active_subscriptions.append(item)
        elif subscription.status == "pending":
            pending_subscriptions.append(item)
        else:
            past_subscriptions.append(item)

    transactions = db.query(PaymentTransaction, Card2CryptoPayment).outerjoin(
        Card2CryptoPayment,
        Card2CryptoPayment.payment_transaction_id == PaymentTransaction.id,
    ).filter(
        PaymentTransaction.account_id == account.id,
        PaymentTransaction.status == "completed",
        PaymentTransaction.transaction_type.in_(("initial", "renewal", "plan_change")),
    ).order_by(PaymentTransaction.completed_at.desc().nullslast()).all()

    return {
        "success": True,
        "account": {
            "id": str(account.id),
            "email": account.email,
            "phone_number": account.phone_number,
            "status": account.status,
            "email_verified": account.email_verified,
            "email_verified_at": account.email_verified_at.isoformat() if account.email_verified_at else None,
            "onevoucher_strikes": account.onevoucher_strikes,
            "created_at": account.created_at.isoformat() if account.created_at else None,
            "updated_at": account.updated_at.isoformat() if account.updated_at else None,
            "profiles": _profile_items(db, account.id),
        },
        "trial": _trial_data(db, account.id, now),
        "subscriptions": {
            "currently_active": active_subscriptions,
            "pending": pending_subscriptions,
            "past": past_subscriptions,
            "total": len(rows),
        },
        "spending": _spend_summary(db, account.id),
        "completed_payments": [
            {
                "id": str(tx.id),
                "subscription_id": str(tx.subscription_id) if tx.subscription_id else None,
                "transaction_type": tx.transaction_type,
                "amount": str(
                    card_payment.value_coin
                    if card_payment and card_payment.value_coin is not None
                    else tx.amount
                ),
                "currency": tx.currency,
                "provider": tx.provider,
                "completed_at": tx.completed_at.isoformat() if tx.completed_at else None,
            }
            for tx, card_payment in transactions
        ],
    }

def admin_create_account_trial(db: Session, account_id: UUID, admin_id: UUID, trial_days: int = 3) -> dict:
    """Immediately grant or renew a trial for an existing customer account."""
    from fastapi import HTTPException
    if trial_days < 1 or trial_days > 90:
        raise HTTPException(status_code=422, detail="trial_days must be between 1 and 90.")
    account = db.query(Account).filter(Account.id == account_id).with_for_update().first()
    if account is None:
        raise HTTPException(status_code=404, detail="Customer account was not found.")
    if account.status != "active":
        raise HTTPException(status_code=400, detail="Cannot grant a trial to an inactive account.")
    now = now_sast()
    paid_subscription = db.query(Subscription).filter(Subscription.account_id == account_id, Subscription.status.in_(("active", "scheduled")), or_(Subscription.current_period_start.is_(None), Subscription.current_period_start <= now), or_(Subscription.current_period_end.is_(None), Subscription.current_period_end > now)).first()
    if paid_subscription:
        raise HTTPException(status_code=409, detail="This account already has an active subscription. End or resolve it before granting a trial.")
    trial = db.query(ReferralTrial).filter(ReferralTrial.account_id == account_id).with_for_update().first()
    if trial and trial.status == "active" and trial.expires_at and trial.expires_at > now:
        raise HTTPException(status_code=409, detail="This account already has an active free trial.")
    expires_at = now + timedelta(days=trial_days)
    if trial is None:
        trial = ReferralTrial(account_id=account_id, trial_days=trial_days, status="active", started_at=now, expires_at=expires_at)
        db.add(trial)
        db.flush()
    else:
        trial.trial_days = trial_days
        trial.started_at = now
        trial.expires_at = expires_at
        trial.status = "active"
    db.add(AdminAuditLog(admin_account_id=admin_id, action="account_trial_granted", details={"account_id": str(account_id), "trial_id": str(trial.id), "trial_days": trial_days, "expires_at": expires_at.isoformat()}))
    try:
        db.commit()
        db.refresh(trial)
    except Exception:
        db.rollback()
        raise
    send_trial_started_notification(db, account_id)
    return {"id": str(trial.id), "account_id": str(trial.account_id), "status": trial.status, "trial_days": trial.trial_days, "started_at": trial.started_at.isoformat() if trial.started_at else None, "expires_at": trial.expires_at.isoformat() if trial.expires_at else None, "referral_code_used": trial.referral_code_used, "campaign_source_identifier": trial.campaign_source_identifier}
