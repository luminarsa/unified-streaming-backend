from datetime import datetime, timezone
from app.core.timezone import now_sast
from decimal import Decimal
from uuid import UUID

from sqlalchemy import String, cast, func, or_
from sqlalchemy.orm import Session

from app.models.identity import Account, Profile
from app.models.commercial import Card2CryptoPayment, Plan, Subscription
from app.models.payment_transaction import PaymentTransaction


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
            "total_spend": _spend_summary(db, account.id),
        })

    return {"total": total, "items": items}


def get_admin_account_detail(db: Session, account_id: UUID) -> dict | None:
    account = db.query(Account).filter(Account.id == account_id).first()
    if not account:
        return None

    now = datetime.now(timezone.utc)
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
