from decimal import Decimal
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import String, cast, func, or_
from sqlalchemy.orm import Session

from app.models.identity import Account, Profile
from app.models.commercial import Card2CryptoPayment, Plan, Subscription
from app.models.payment_transaction import PaymentTransaction
from app.models.creator_program import (
    CreatorProfile,
    CreatorReferralCode,
    ReferralAttribution,
    CreatorCommissionLedger,
    CreatorMilestoneBonus,
    CreatorPayoutItem,
    CreatorPayoutProfile,
)


MILESTONES = (
    (50, Decimal("500.00")),
    (200, Decimal("2500.00")),
    (500, Decimal("7500.00")),
)


def _account_name(db: Session, account_id) -> dict:
    profile = db.query(Profile).filter(
        Profile.account_id == account_id
    ).order_by(Profile.created_at.asc()).first()
    full_name = (profile.name or "").strip() if profile else ""
    parts = full_name.split()
    return {
        "name": parts[0] if parts else None,
        "last_name": " ".join(parts[1:]) if len(parts) > 1 else None,
        "full_name": full_name or None,
    }


def list_managed_affiliates(
    db: Session,
    search: str | None = None,
    status: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> dict:
    query = db.query(CreatorProfile, Account).join(
        Account, Account.id == CreatorProfile.account_id
    )
    if status:
        query = query.filter(CreatorProfile.status == status)
    if search and search.strip():
        term = f"%{search.strip()}%"
        query = query.outerjoin(
            CreatorReferralCode, CreatorReferralCode.creator_id == CreatorProfile.id
        ).filter(or_(
            Account.email.ilike(term),
            Account.phone_number.ilike(term),
            cast(Account.id, String).ilike(term),
            cast(CreatorProfile.id, String).ilike(term),
            CreatorReferralCode.code.ilike(term),
        )).distinct()

    total = query.count()
    rows = query.order_by(
        CreatorProfile.approved_at.desc()
    ).offset(offset).limit(limit).all()

    items = []
    for creator, account in rows:
        codes = db.query(CreatorReferralCode).filter(
            CreatorReferralCode.creator_id == creator.id
        ).order_by(CreatorReferralCode.created_at.asc()).all()
        referral_count = db.query(func.count(ReferralAttribution.id)).filter(
            ReferralAttribution.creator_id == creator.id
        ).scalar() or 0
        payout_profile = db.query(CreatorPayoutProfile).filter(
            CreatorPayoutProfile.creator_id == creator.id
        ).first()
        items.append({
            "affiliate_id": str(creator.id),
            "account": {
                "id": str(account.id),
                "email": account.email,
                "phone_number": account.phone_number,
                "status": account.status,
                "email_verified": account.email_verified,
                "created_at": account.created_at.isoformat() if account.created_at else None,
                **_account_name(db, account.id),
            },
            "affiliate_status": creator.status,
            "approved_at": creator.approved_at.isoformat() if creator.approved_at else None,
            "referral_codes": [
                {
                    "id": str(code.id),
                    "code": code.code,
                    "is_active": code.is_active,
                }
                for code in codes
            ],
            "number_of_referrals": int(referral_count),
            "payout_details_configured": payout_profile is not None,
            "payout_method": payout_profile.payout_method if payout_profile else None,
        })
    return {"total": total, "items": items}


def get_managed_affiliate_detail(
    db: Session,
    creator_id: UUID,
    referrals_limit: int = 100,
    referrals_offset: int = 0,
    subscriptions_limit: int = 100,
    subscriptions_offset: int = 0,
) -> dict:
    row = db.query(CreatorProfile, Account).join(
        Account, Account.id == CreatorProfile.account_id
    ).filter(CreatorProfile.id == creator_id).first()
    if not row:
        raise HTTPException(status_code=404, detail="Affiliate was not found.")
    creator, account = row

    attributions = db.query(ReferralAttribution).filter(
        ReferralAttribution.creator_id == creator.id
    )
    referral_count = attributions.count()

    referred_rows = db.query(ReferralAttribution, Account).join(
        Account, Account.id == ReferralAttribution.referred_account_id
    ).filter(
        ReferralAttribution.creator_id == creator.id
    ).order_by(
        ReferralAttribution.attributed_at.desc()
    ).offset(referrals_offset).limit(referrals_limit).all()

    referred_accounts = []
    for attribution, referred in referred_rows:
        referred_accounts.append({
            "id": str(referred.id),
            **_account_name(db, referred.id),
            "email": referred.email,
            "phone_number": referred.phone_number,
            "status": referred.status,
            "referred_at": attribution.attributed_at.isoformat() if attribution.attributed_at else None,
            "risk_flag": attribution.risk_flag,
            "risk_reason": attribution.risk_reason,
        })

    referred_subscription_rows = db.query(
        Subscription, Plan, Account
    ).join(
        ReferralAttribution,
        ReferralAttribution.referred_account_id == Subscription.account_id,
    ).join(
        Plan, Plan.id == Subscription.plan_id
    ).join(
        Account, Account.id == Subscription.account_id
    ).filter(
        ReferralAttribution.creator_id == creator.id
    ).order_by(
        Subscription.current_period_start.desc().nullslast(),
        Subscription.created_at.desc(),
    ).offset(subscriptions_offset).limit(subscriptions_limit).all()

    referred_subscriptions = []
    for subscription, plan, referred in referred_subscription_rows:
        amount_zar = (
            Decimal(str(plan.price_minor or 0)) / Decimal("1000")
        ).quantize(Decimal("0.01"))
        referred_subscriptions.append({
            "id": str(subscription.id),
            "account_id": str(referred.id),
            "account_email": referred.email,
            "plan_id": str(plan.id),
            "plan_name": plan.name,
            "amount": str(amount_zar),
            "currency": "ZAR",
            "status": subscription.status,
            "start_date": subscription.current_period_start.isoformat() if subscription.current_period_start else None,
            "end_date": subscription.current_period_end.isoformat() if subscription.current_period_end else None,
        })

    revenue_rows = db.query(
        PaymentTransaction.currency,
        func.coalesce(func.sum(func.coalesce(
            Card2CryptoPayment.value_coin, PaymentTransaction.amount
        )), 0),
    ).join(
        ReferralAttribution,
        ReferralAttribution.referred_account_id == PaymentTransaction.account_id,
    ).outerjoin(
        Card2CryptoPayment,
        Card2CryptoPayment.payment_transaction_id == PaymentTransaction.id,
    ).filter(
        ReferralAttribution.creator_id == creator.id,
        PaymentTransaction.status == "completed",
        PaymentTransaction.subscription_id.isnot(None),
        PaymentTransaction.transaction_type.in_(("initial", "renewal", "plan_change")),
    ).group_by(PaymentTransaction.currency).all()
    revenue_by_currency = {
        currency: str(amount or 0) for currency, amount in revenue_rows
    }

    commission_rows = db.query(
        CreatorCommissionLedger.currency,
        func.coalesce(func.sum(CreatorCommissionLedger.commission_amount), 0),
    ).filter(
        CreatorCommissionLedger.creator_id == creator.id,
        CreatorCommissionLedger.status != "reversed",
    ).group_by(CreatorCommissionLedger.currency).all()
    commission_by_currency = {
        currency: str(amount or 0) for currency, amount in commission_rows
    }

    bonuses = db.query(CreatorMilestoneBonus).filter(
        CreatorMilestoneBonus.creator_id == creator.id
    ).order_by(CreatorMilestoneBonus.milestone_count.asc()).all()
    bonus_by_milestone = {bonus.milestone_count: bonus for bonus in bonuses}
    bonuses_earned_zar = sum(
        (Decimal(str(bonus.amount_zar)) for bonus in bonuses if bonus.status in ("available", "reserved", "paid", "offset")),
        Decimal("0.00"),
    )
    unclaimed_bonuses_zar = sum(
        (Decimal(str(bonus.amount_zar)) for bonus in bonuses if bonus.status == "unclaimed"),
        Decimal("0.00"),
    )
    available_bonuses_zar = sum(
        (Decimal(str(bonus.amount_zar)) for bonus in bonuses if bonus.status == "available"),
        Decimal("0.00"),
    )
    withdrawn_zar = db.query(
        func.coalesce(func.sum(CreatorPayoutItem.amount), 0)
    ).filter(
        CreatorPayoutItem.creator_id == creator.id,
        CreatorPayoutItem.status == "paid",
        CreatorPayoutItem.currency == "ZAR",
    ).scalar() or 0

    paid_referrals = db.query(
        func.count(func.distinct(ReferralAttribution.referred_account_id))
    ).join(
        PaymentTransaction,
        PaymentTransaction.account_id == ReferralAttribution.referred_account_id,
    ).filter(
        ReferralAttribution.creator_id == creator.id,
        PaymentTransaction.status == "completed",
        PaymentTransaction.transaction_type == "initial",
        PaymentTransaction.subscription_id.isnot(None),
    ).scalar() or 0

    codes = db.query(CreatorReferralCode).filter(
        CreatorReferralCode.creator_id == creator.id
    ).order_by(CreatorReferralCode.created_at.asc()).all()
    payout_profile = db.query(CreatorPayoutProfile).filter(
        CreatorPayoutProfile.creator_id == creator.id
    ).first()

    return {
        "success": True,
        "affiliate": {
            "id": str(creator.id),
            "status": creator.status,
            "approved_at": creator.approved_at.isoformat() if creator.approved_at else None,
            "created_at": creator.created_at.isoformat() if creator.created_at else None,
            "account": {
                "id": str(account.id),
                "email": account.email,
                "phone_number": account.phone_number,
                "status": account.status,
                "email_verified": account.email_verified,
                "created_at": account.created_at.isoformat() if account.created_at else None,
                **_account_name(db, account.id),
            },
            "referral_codes": [
                {
                    "id": str(code.id),
                    "code": code.code,
                    "is_active": code.is_active,
                    "created_at": code.created_at.isoformat() if code.created_at else None,
                }
                for code in codes
            ],
            "payout": {
                "details_configured": payout_profile is not None,
                "method": payout_profile.payout_method if payout_profile else None,
            },
        },
        "account_summary": {
            "number_of_referrals": int(referral_count),
            "paid_referrals": int(paid_referrals),
            "revenue_earned": {
                "by_currency": revenue_by_currency,
            },
            "commission_earned": {
                "by_currency": commission_by_currency,
            },
            "bonuses_earned": {
                "amount": str(bonuses_earned_zar.quantize(Decimal("0.01"))),
                "currency": "ZAR",
            },
            "unclaimed_bonuses": {
                "amount": str(unclaimed_bonuses_zar.quantize(Decimal("0.01"))),
                "currency": "ZAR",
            },
            "available_bonuses": {
                "amount": str(available_bonuses_zar.quantize(Decimal("0.01"))),
                "currency": "ZAR",
            },
            "total_withdrawn": {
                "amount": str(Decimal(str(withdrawn_zar)).quantize(Decimal("0.01"))),
                "currency": "ZAR",
            },
        },
        "milestone_bonuses": [
            {
                "milestone_count": milestone_count,
                "amount_zar": str(amount_zar),
                "reached": int(paid_referrals) >= milestone_count,
                "awarded": milestone_count in bonus_by_milestone,
                "status": bonus_by_milestone[milestone_count].status if milestone_count in bonus_by_milestone else None,
                "claimable": milestone_count in bonus_by_milestone and bonus_by_milestone[milestone_count].status == "unclaimed",
                "claimed_at": bonus_by_milestone[milestone_count].claimed_at.isoformat()
                    if milestone_count in bonus_by_milestone and bonus_by_milestone[milestone_count].claimed_at else None,
                "awarded_at": bonus_by_milestone[milestone_count].created_at.isoformat()
                    if milestone_count in bonus_by_milestone and bonus_by_milestone[milestone_count].created_at else None,
            }
            for milestone_count, amount_zar in MILESTONES
        ],
        "referred_accounts": {
            "total": int(referral_count),
            "limit": referrals_limit,
            "offset": referrals_offset,
            "items": referred_accounts,
        },
        "referred_subscriptions": {
            "total": db.query(func.count(Subscription.id)).join(
                ReferralAttribution,
                ReferralAttribution.referred_account_id == Subscription.account_id,
            ).filter(ReferralAttribution.creator_id == creator.id).scalar() or 0,
            "limit": subscriptions_limit,
            "offset": subscriptions_offset,
            "items": referred_subscriptions,
        },
    }
