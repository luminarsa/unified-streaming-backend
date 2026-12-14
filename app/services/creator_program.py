import re
from app.core.timezone import now_sast
import uuid
import logging
import secrets
from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP

from fastapi import HTTPException
from sqlalchemy import and_, func, or_
from sqlalchemy.orm import Session

from app.models.identity import Account
from app.models.commercial import Card2CryptoPayment, Plan, Subscription
from app.models.payment_transaction import PaymentTransaction
from app.services.mailing_system.email_service import send_email

logger = logging.getLogger(__name__)

from app.models.creator_program import (
    CreatorApplication, CreatorProfile, CreatorReferralCode,
    ReferralAttribution, CreatorCommissionLedger, CreatorMilestoneBonus, CreatorBenefitPeriod,
    CreatorAuditLog, CreatorPayoutProfile, CreatorPayoutBatch, CreatorPayoutItem, CreatorPayoutAllocation,
    CreatorApplicationMarketingChannel,
)


def normalize_code(code: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", (code or "").strip().upper())


def generate_creator_referral_code(db: Session, display_name: str) -> str:
    """Create a short, readable, globally unique affiliate referral code."""
    stem = normalize_code(display_name)[:6] or "LUMINA"
    for _ in range(100):
        candidate = f"{stem}{secrets.randbelow(100):02d}"
        exists = db.query(CreatorReferralCode.id).filter(
            CreatorReferralCode.code == candidate
        ).first()
        from app.models.referral_trial import CampaignReferralPass
        campaign_exists = db.query(CampaignReferralPass.id).filter(
            CampaignReferralPass.pass_code == candidate
        ).first()
        if not exists and not campaign_exists:
            return candidate
    raise ValueError("Could not generate a unique referral code. Please try again.")


def validate_referral_code(db: Session, code: str | None):
    if not code or not code.strip():
        return None
    normalized = normalize_code(code)
    if not normalized:
        raise HTTPException(status_code=422, detail="Referral code is invalid.")
    record = (
        db.query(CreatorReferralCode)
        .join(CreatorProfile, CreatorProfile.id == CreatorReferralCode.creator_id)
        .filter(
            CreatorReferralCode.code == normalized,
            CreatorReferralCode.is_active.is_(True),
            CreatorProfile.status == "approved",
        )
        .first()
    )
    if not record:
        raise HTTPException(status_code=422, detail="Referral code is invalid or inactive.")
    return record


def create_referral_attribution(db: Session, referred_account: Account, referral_code: str | None):
    code_record = validate_referral_code(db, referral_code)
    if not code_record:
        return None

    creator = db.query(CreatorProfile).filter(CreatorProfile.id == code_record.creator_id).first()
    creator_account = db.query(Account).filter(Account.id == creator.account_id).first()

    same_email = referred_account.email.strip().lower() == creator_account.email.strip().lower()
    referred_phone = re.sub(r"\D", "", referred_account.phone_number or "")
    creator_phone = re.sub(r"\D", "", creator_account.phone_number or "")
    same_phone = bool(referred_phone and creator_phone and referred_phone == creator_phone)

    if same_email or same_phone:
        raise HTTPException(status_code=422, detail="You cannot use your own referral code.")

    duplicate_phone = False
    if referred_account.phone_number:
        duplicate_phone = db.query(Account.id).filter(
            Account.phone_number == referred_account.phone_number,
            Account.id != referred_account.id,
        ).first() is not None

    attribution = ReferralAttribution(
        referred_account_id=referred_account.id,
        creator_id=creator.id,
        referral_code_id=code_record.id,
        risk_flag=duplicate_phone,
        risk_reason="phone_number_already_used" if duplicate_phone else None,
    )
    db.add(attribution)
    db.flush()

    if duplicate_phone:
        db.add(CreatorAuditLog(
            creator_id=creator.id,
            account_id=referred_account.id,
            action="referral_duplicate_phone_flagged",
            details={"referred_account_id": str(referred_account.id)},
        ))

    return attribution


def get_first_invoice_discount(db: Session, account_id, gross_amount, currency: str):
    """Apply 10% until the referred account's first subscription payment succeeds."""
    attribution = db.query(ReferralAttribution).filter(
        ReferralAttribution.referred_account_id == account_id
    ).first()
    if not attribution:
        return Decimal(str(gross_amount)), Decimal("0.00"), None

    # Serialize referred-account checkouts so concurrent attempts cannot both
    # consume the first-payment discount.
    db.query(Account).filter(Account.id == account_id).with_for_update().first()

    # Creating an invoice or starting a Card2Crypto payment does not consume
    # the discount. Only a successfully completed subscription payment does.
    first_successful_payment = db.query(PaymentTransaction.id).filter(
        PaymentTransaction.account_id == account_id,
        PaymentTransaction.status == "completed",
        PaymentTransaction.transaction_type.in_(("initial", "renewal")),
        PaymentTransaction.subscription_id.isnot(None),
    ).first()
    if first_successful_payment:
        return Decimal(str(gross_amount)), Decimal("0.00"), attribution

    gross = Decimal(str(gross_amount)).quantize(Decimal("0.01"))
    discount = (gross * Decimal("0.10")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return gross - discount, discount, attribution


def apply_for_creator(
    db: Session,
    account_id,
    display_name: str,
    promotion_description: str | None,
    marketing_channels: list[dict],
):
    account = db.query(Account).filter(Account.id == account_id, Account.status == "active").first()
    if not account:
        raise HTTPException(status_code=404, detail="Active account not found.")

    existing_creator = db.query(CreatorProfile).filter(CreatorProfile.account_id == account_id).first()
    if existing_creator:
        raise HTTPException(status_code=409, detail="This account already has a creator profile.")

    pending = db.query(CreatorApplication).filter(
        CreatorApplication.account_id == account_id,
        CreatorApplication.status == "pending",
    ).first()
    if pending:
        raise HTTPException(status_code=409, detail="You already have a pending creator application.")

    allowed_platforms = {"tiktok", "facebook", "instagram", "twitch", "kick"}
    if not marketing_channels:
        raise HTTPException(status_code=422, detail="Select at least one marketing platform.")

    selected_platforms = set()
    for channel in marketing_channels:
        platform = (channel.get("platform") or "").strip().lower()
        username = (channel.get("platform_username") or "").strip()
        followers = channel.get("followers")
        if platform not in allowed_platforms:
            raise HTTPException(status_code=422, detail="One or more marketing platforms are invalid.")
        if platform in selected_platforms:
            raise HTTPException(status_code=422, detail="Each marketing platform can only be submitted once.")
        if not username:
            raise HTTPException(status_code=422, detail="A username is required for every selected platform.")
        if isinstance(followers, bool) or not isinstance(followers, int) or followers < 0:
            raise HTTPException(status_code=422, detail="Follower counts must be whole numbers of zero or more.")
        selected_platforms.add(platform)

    application = CreatorApplication(
        account_id=account_id,
        display_name=display_name.strip(),
        promotion_description=(promotion_description or "").strip() or None,
        status="pending",
    )
    db.add(application)
    db.flush()

    for channel in marketing_channels:
        db.add(CreatorApplicationMarketingChannel(
            application_id=application.id,
            platform=channel["platform"].strip().lower(),
            platform_username=channel["platform_username"].strip(),
            followers=channel["followers"],
        ))

    db.add(CreatorAuditLog(
        account_id=account_id,
        action="creator_application_submitted",
        details={
            "application_id": str(application.id),
            "display_name": display_name.strip(),
            "marketing_platforms": sorted(selected_platforms),
        },
    ))
    db.commit()
    db.refresh(application)
    return application


def approve_creator_application(
    db: Session,
    application_id,
    reviewer_account_id=None,
):
    """Internal service entry point. Do not expose as a public route until admin auth exists."""
    application = db.query(CreatorApplication).filter(
        CreatorApplication.id == application_id
    ).with_for_update().first()
    if not application or application.status != "pending":
        raise ValueError("Pending creator application was not found.")


    plan = db.query(Plan).filter(
        func.upper(Plan.code) == "HOUSEHOLD_PLUS",
        Plan.is_active.is_(True),
    ).first()
    if not plan:
        raise ValueError("Active HOUSEHOLD_PLUS plan was not found.")
    if plan.max_simultaneous_streams != 2:
        raise ValueError("HOUSEHOLD_PLUS must be configured for exactly 2 simultaneous streams.")

    now = now_sast()
    paid_subscription = db.query(Subscription).filter(
        Subscription.account_id == application.account_id,
        Subscription.status == "active",
        Subscription.current_period_end.isnot(None),
        Subscription.current_period_end > now,
        or_(Subscription.provider.is_(None), Subscription.provider != "creator_reward"),
    ).order_by(Subscription.current_period_end.desc()).first()
    benefit_start = paid_subscription.current_period_end if paid_subscription else now
    creator = CreatorProfile(account_id=application.account_id, status="approved", approved_at=now)
    db.add(creator)
    db.flush()

    code = generate_creator_referral_code(db, application.display_name)
    referral = CreatorReferralCode(creator_id=creator.id, code=code, is_active=True)
    db.add(referral)

    benefit_end = benefit_start + timedelta(days=30)
    subscription = Subscription(
        account_id=application.account_id,
        plan_id=plan.id,
        status="active" if benefit_start <= now else "pending",
        provider="creator_reward",
        current_period_start=benefit_start,
        current_period_end=benefit_end,
        next_billing_at=None,
    )
    db.add(subscription)
    db.flush()

    db.add(CreatorBenefitPeriod(
        creator_id=creator.id,
        subscription_id=subscription.id,
        period_start=benefit_start,
        period_end=benefit_end,
    ))

    application.status = "approved"
    application.reviewed_by_account_id = reviewer_account_id
    application.reviewed_at = now

    db.add(CreatorAuditLog(
        creator_id=creator.id,
        account_id=reviewer_account_id,
        action="creator_approved",
        details={"creator_account_id": str(application.account_id), "referral_code": code, "plan_code": "HOUSEHOLD_PLUS", "streams": 2},
    ))
    db.commit()
    db.refresh(creator)

    # Send the creator onboarding kit without ever issuing or emailing a password.
    creator_account = db.query(Account).filter(Account.id == creator.account_id).first()
    if creator_account:
        subject = "Welcome to the Lumina Creator Programme"
        text_body = (
            f"Your Lumina Creator Programme application has been approved.\n\n"
            f"Your referral code: {code}\n"
            f"Your referred customers receive 10% off their first invoice.\n"
            f"Your commission rates are 20% on payment cycle 1, 15% on cycle 2, "
            f"and 10% on cycle 3, calculated from the captured USD payment amount.\n"
            f"Your complimentary HOUSEHOLD_PLUS access includes 2 streams for 30 days. "
            f"It renews for another 30 days when you bring at least 2 new paid customers "
            f"during each benefit period.\n"
            f"Weekly payouts are prepared on Fridays at 17:00 SAST once your available "
            f"balance reaches R100.\n\n"
            f"Sign in using your existing Lumina account. Lumina will never email you a password."
        )
        html_body = (
            "<h2>Welcome to the Lumina Creator Programme</h2>"
            f"<p>Your creator application has been approved.</p>"
            f"<p><strong>Your referral code: {code}</strong></p>"
            "<p>Customers receive 10% off their first invoice. Your commissions are "
            "20% on payment cycle 1, 15% on cycle 2 and 10% on cycle 3.</p>"
            "<p>Your complimentary HOUSEHOLD_PLUS access includes 2 streams for 30 days. "
            "It renews for another 30 days when you bring at least 2 new paid customers "
            "during each benefit period.</p>"
            "<p>Weekly payouts are prepared Fridays at 17:00 SAST once your available "
            "balance reaches R100.</p>"
            "<p>Sign in using your existing Lumina account. We will never email you a password.</p>"
        )
        try:
            send_email(
                recipient=creator_account.email,
                subject=subject,
                html_body=html_body,
                text_body=text_body,
            )
        except Exception:
            logger.exception("Creator approval email could not be sent for creator %s", creator.id)

    return creator


def calculate_creator_commission(captured_amount, cycle_number: int):
    """Return (rate, commission) for the first three successful paid cycles."""
    rates = {
        1: Decimal("0.20"),
        2: Decimal("0.15"),
        3: Decimal("0.10"),
    }
    rate = rates.get(cycle_number)
    if rate is None:
        return None

    try:
        captured = Decimal(str(captured_amount)).quantize(Decimal("0.01"))
    except (ArithmeticError, TypeError, ValueError):
        return None

    if not captured.is_finite() or captured <= 0:
        return None

    commission = (captured * rate).quantize(
        Decimal("0.01"),
        rounding=ROUND_HALF_UP,
    )
    return rate, commission


def award_creator_milestone_bonuses(db: Session, creator: CreatorProfile) -> list:
    """Create the current milestone top-up, so lifetime claimed bonuses never exceed the highest reached tier."""
    milestones = (
        (50, Decimal("500.00")),
        (200, Decimal("2500.00")),
        (500, Decimal("7500.00")),
    )
    paid_referrals = db.query(
        func.count(func.distinct(ReferralAttribution.referred_account_id))
    ).join(
        PaymentTransaction,
        and_(
            PaymentTransaction.account_id == ReferralAttribution.referred_account_id,
            PaymentTransaction.status == "completed",
            PaymentTransaction.transaction_type == "initial",
            PaymentTransaction.subscription_id.isnot(None),
        ),
    ).filter(
        ReferralAttribution.creator_id == creator.id,
    ).scalar() or 0

    reached = [(count, amount) for count, amount in milestones if paid_referrals >= count]
    if not reached:
        return []
    milestone_count, target_total = reached[-1]

    existing = db.query(CreatorMilestoneBonus).filter(
        CreatorMilestoneBonus.creator_id == creator.id,
        CreatorMilestoneBonus.milestone_count == milestone_count,
    ).first()
    if existing:
        return []

    # Only claimed/credited prior milestone amounts count toward the lifetime
    # bonus target. Unclaimed lower tiers are replaced by the higher tier.
    db.query(CreatorMilestoneBonus).filter(
        CreatorMilestoneBonus.creator_id == creator.id,
        CreatorMilestoneBonus.milestone_count < milestone_count,
        CreatorMilestoneBonus.status == "unclaimed",
    ).update({"status": "superseded"}, synchronize_session=False)
    claimed_before = db.query(
        func.coalesce(func.sum(CreatorMilestoneBonus.amount_zar), 0)
    ).filter(
        CreatorMilestoneBonus.creator_id == creator.id,
        CreatorMilestoneBonus.milestone_count < milestone_count,
        CreatorMilestoneBonus.status.in_(("available", "reserved", "paid", "offset")),
    ).scalar() or Decimal('0.00')
    bonus_amount = (target_total - Decimal(str(claimed_before))).quantize(Decimal('0.01'))
    if bonus_amount <= 0:
        return []

    bonus = CreatorMilestoneBonus(
        creator_id=creator.id,
        milestone_count=milestone_count,
        amount_zar=bonus_amount,
        status="unclaimed",
    )
    db.add(bonus)
    db.flush()
    db.add(CreatorAuditLog(
        creator_id=creator.id,
        action="creator_milestone_bonus_awarded",
        details={
            "milestone_count": milestone_count,
            "amount_zar": str(bonus_amount),
            "lifetime_bonus_target_zar": str(target_total),
            "previously_claimed_zar": str(Decimal(str(claimed_before))),
            "paid_referral_count": int(paid_referrals),
        },
    ))
    return [bonus]

def claim_creator_milestone_bonus(db: Session, account_id, bonus_id):
    """Move one eligible milestone reward into the affiliate available ZAR earnings."""
    creator = db.query(CreatorProfile).filter(
        CreatorProfile.account_id == account_id,
    ).with_for_update().first()
    if not creator:
        raise HTTPException(status_code=404, detail="Affiliate profile was not found.")
    if creator.status != "approved":
        raise HTTPException(status_code=403, detail="Affiliate account is not eligible to claim bonuses.")

    bonus = db.query(CreatorMilestoneBonus).filter(
        CreatorMilestoneBonus.id == bonus_id,
        CreatorMilestoneBonus.creator_id == creator.id,
    ).with_for_update().first()
    if not bonus:
        raise HTTPException(status_code=404, detail="Milestone bonus was not found.")
    if bonus.status != "unclaimed":
        raise HTTPException(status_code=409, detail="This milestone bonus has already been claimed or is no longer claimable.")

    bonus.status = "available"
    bonus.claimed_at = datetime.now(timezone.utc)
    db.add(CreatorAuditLog(
        creator_id=creator.id,
        account_id=account_id,
        action="creator_milestone_bonus_claimed",
        details={
            "bonus_id": str(bonus.id),
            "milestone_count": bonus.milestone_count,
            "amount_zar": str(bonus.amount_zar),
        },
    ))
    db.flush()
    return {
        "id": str(bonus.id),
        "milestone_count": bonus.milestone_count,
        "amount_zar": str(Decimal(str(bonus.amount_zar)).quantize(Decimal("0.01"))),
        "currency": "ZAR",
        "status": bonus.status,
        "claimed_at": bonus.claimed_at.isoformat(),
    }

def accrue_creator_commission(db: Session, transaction: PaymentTransaction):
    """Call only after a provider's payment has been verified; caller owns the transaction commit."""
    if (
        transaction.status != "completed"
        or not transaction.subscription_id
        or transaction.transaction_type not in ("initial", "renewal")
    ):
        return None

    # Lumina's session factory disables autoflush; persist the verified completion
    # state inside the current transaction before counting successful cycles.
    db.flush()

    attribution = db.query(ReferralAttribution).filter(
        ReferralAttribution.referred_account_id == transaction.account_id
    ).with_for_update().first()
    if not attribution:
        return None

    creator = db.query(CreatorProfile).filter(
        CreatorProfile.id == attribution.creator_id
    ).with_for_update().first()
    if not creator or creator.status != "approved":
        return None

    # Milestone bonuses are independent of the three-cycle commission cap:
    # every unique referred account's first successful paid subscription counts.
    award_creator_milestone_bonuses(db, creator)

    existing = db.query(CreatorCommissionLedger).filter(
        CreatorCommissionLedger.payment_transaction_id == transaction.id
    ).first()
    if existing:
        return existing

    completed_count = db.query(func.count(PaymentTransaction.id)).filter(
        PaymentTransaction.account_id == transaction.account_id,
        PaymentTransaction.status == "completed",
        PaymentTransaction.transaction_type.in_(("initial", "renewal")),
        PaymentTransaction.subscription_id.isnot(None),
    ).scalar() or 0

    if completed_count < 1 or completed_count > 3:
        return None

    from app.models.commercial import Card2CryptoPayment
    card_payment = db.query(Card2CryptoPayment).filter(
        Card2CryptoPayment.payment_transaction_id == transaction.id
    ).first()

    # Commissions support both USD card/PayPal captures and ZAR OneVoucher
    # captures. Card2Crypto's verified received coin amount is used for USD;
    # OneVoucher and PayPal use the verified transaction amount in its currency.
    currency = (transaction.currency or "").upper()
    if currency not in ("USD", "ZAR"):
        logger.error(
            "Skipping creator commission for unsupported transaction currency %s (%s).",
            transaction.id,
            transaction.currency,
        )
        return None

    captured_value = (
        card_payment.value_coin
        if currency == "USD" and card_payment and card_payment.value_coin is not None
        else transaction.amount
    )
    captured = Decimal(str(captured_value)).quantize(Decimal("0.01"))

    commission_calculation = calculate_creator_commission(
        captured,
        completed_count,
    )
    if commission_calculation is None:
        return None
    rate, commission = commission_calculation

    entry = CreatorCommissionLedger(
        creator_id=creator.id,
        referred_account_id=transaction.account_id,
        referral_attribution_id=attribution.id,
        payment_transaction_id=transaction.id,
        cycle_number=completed_count,
        commission_rate=rate,
        captured_amount=captured,
        commission_amount=commission,
        currency=currency,
        fx_rate_to_zar=Decimal("1.00000000") if currency == "ZAR" else None,
        commission_amount_zar=commission if currency == "ZAR" else None,
        status="pending" if attribution.risk_flag else "available",
        description=f"Referral commission for payment cycle {completed_count}",
    )
    db.add(entry)
    return entry


def defer_creator_benefit_for_paid_subscription(
    db: Session,
    account_id,
    paid_subscription: Subscription,
):
    """Pause the complimentary period while a paid subscription has a later end date."""
    if (
        not paid_subscription
        or paid_subscription.provider == "creator_reward"
        or not paid_subscription.current_period_end
    ):
        return False

    creator = db.query(CreatorProfile).filter(
        CreatorProfile.account_id == account_id,
        CreatorProfile.status == "approved",
    ).first()
    if not creator:
        return False

    period = db.query(CreatorBenefitPeriod).filter(
        CreatorBenefitPeriod.creator_id == creator.id,
        CreatorBenefitPeriod.processed_at.is_(None),
    ).order_by(CreatorBenefitPeriod.period_start.asc()).with_for_update().first()
    if not period or paid_subscription.current_period_end <= period.period_start:
        return False

    new_start = paid_subscription.current_period_end
    new_end = new_start + timedelta(days=30)
    benefit_subscription = db.query(Subscription).filter(
        Subscription.id == period.subscription_id
    ).with_for_update().first() if period.subscription_id else None

    period.period_start = new_start
    period.period_end = new_end
    period.qualifying_referrals = 0
    period.renewed = False

    if benefit_subscription:
        benefit_subscription.status = "pending"
        benefit_subscription.current_period_start = new_start
        benefit_subscription.current_period_end = new_end
        benefit_subscription.next_billing_at = None

    db.add(CreatorAuditLog(
        creator_id=creator.id,
        account_id=account_id,
        action="creator_benefit_deferred_for_paid_subscription",
        details={
            "paid_subscription_id": str(paid_subscription.id),
            "benefit_period_id": str(period.id),
            "new_period_start": new_start.isoformat(),
            "new_period_end": new_end.isoformat(),
        },
    ))
    return True


def process_creator_benefit_renewals(db: Session) -> dict:
    """Process due 30-day creator benefit periods; safe to run repeatedly."""
    now = datetime.now(timezone.utc)

    # Activate queued complimentary subscriptions only when their start date arrives.
    queued = db.query(CreatorBenefitPeriod).filter(
        CreatorBenefitPeriod.period_start <= now,
        CreatorBenefitPeriod.period_end > now,
        CreatorBenefitPeriod.processed_at.is_(None),
    ).all()
    for queued_period in queued:
        queued_creator = db.query(CreatorProfile).filter(
            CreatorProfile.id == queued_period.creator_id,
            CreatorProfile.status == "approved",
        ).first()
        paid_subscription = None
        if queued_creator:
            paid_subscription = db.query(Subscription).filter(
                Subscription.account_id == queued_creator.account_id,
                Subscription.status == "active",
                or_(Subscription.provider.is_(None), Subscription.provider != "creator_reward"),
                Subscription.current_period_end > now,
            ).order_by(Subscription.current_period_end.desc()).first()

        if paid_subscription and defer_creator_benefit_for_paid_subscription(
            db,
            queued_creator.account_id,
            paid_subscription,
        ):
            continue

        queued_subscription = db.query(Subscription).filter(
            Subscription.id == queued_period.subscription_id
        ).first() if queued_period.subscription_id else None
        if queued_subscription and queued_subscription.status == "pending":
            queued_subscription.status = "active"

    due_periods = db.query(CreatorBenefitPeriod).filter(
        CreatorBenefitPeriod.period_end <= now,
        CreatorBenefitPeriod.processed_at.is_(None),
    ).with_for_update(skip_locked=True).all()

    renewed = expired = 0
    for period in due_periods:
        creator = db.query(CreatorProfile).filter(
            CreatorProfile.id == period.creator_id,
            CreatorProfile.status == "approved",
        ).first()
        if not creator:
            period.processed_at = now
            continue

        paid_subscription = db.query(Subscription).filter(
            Subscription.account_id == creator.account_id,
            Subscription.status == "active",
            or_(Subscription.provider.is_(None), Subscription.provider != "creator_reward"),
            Subscription.current_period_end > now,
        ).order_by(Subscription.current_period_end.desc()).first()
        if paid_subscription and defer_creator_benefit_for_paid_subscription(
            db,
            creator.account_id,
            paid_subscription,
        ):
            continue

        first_paid = db.query(
            PaymentTransaction.account_id.label("account_id"),
            func.min(PaymentTransaction.completed_at).label("first_paid_at"),
        ).filter(
            PaymentTransaction.status == "completed",
            PaymentTransaction.completed_at.isnot(None),
            PaymentTransaction.transaction_type == "initial",
        ).group_by(PaymentTransaction.account_id).subquery()

        qualifying = db.query(func.count(ReferralAttribution.id)).join(
            first_paid,
            first_paid.c.account_id == ReferralAttribution.referred_account_id,
        ).filter(
            ReferralAttribution.creator_id == creator.id,
            first_paid.c.first_paid_at >= period.period_start,
            first_paid.c.first_paid_at < period.period_end,
        ).scalar() or 0

        period.qualifying_referrals = qualifying
        period.processed_at = now

        if qualifying >= 2:
            plan = db.query(Plan).filter(func.upper(Plan.code) == "HOUSEHOLD_PLUS", Plan.is_active.is_(True)).first()
            if plan:
                next_start = period.period_end
                next_end = next_start + timedelta(days=30)
                benefit_subscription = db.query(Subscription).filter(
                    Subscription.id == period.subscription_id
                ).first() if period.subscription_id else None

                if benefit_subscription:
                    benefit_subscription.status = "active"
                    benefit_subscription.plan_id = plan.id
                    benefit_subscription.current_period_start = next_start
                    benefit_subscription.current_period_end = next_end
                else:
                    benefit_subscription = Subscription(
                        account_id=db.query(CreatorProfile.account_id).filter(CreatorProfile.id == creator.id).scalar(),
                        plan_id=plan.id,
                        status="active",
                        provider="creator_reward",
                        current_period_start=next_start,
                        current_period_end=next_end,
                    )
                    db.add(benefit_subscription)
                    db.flush()

                db.add(CreatorBenefitPeriod(
                    creator_id=creator.id,
                    subscription_id=benefit_subscription.id,
                    period_start=next_start,
                    period_end=next_end,
                ))
                period.renewed = True
                renewed += 1
            else:
                expired += 1
        else:
            benefit_subscription = db.query(Subscription).filter(
                Subscription.id == period.subscription_id
            ).first() if period.subscription_id else None
            if benefit_subscription and benefit_subscription.status == "active":
                benefit_subscription.status = "expired"
            expired += 1

    db.commit()
    return {"renewed": renewed, "expired": expired, "checked_at": now.isoformat()}


def _empty_creator_dashboard() -> dict:
    """Stable zero-value dashboard returned before an account is approved."""
    return {
        "performance": {
            "total_referrals": 0,
            "paid_referrals": 0,
            "conversion_rate_percent": "0.00",
            "successful_subscription_payments": 0,
        },
        "earnings": {
            "currency": "USD",
            "lifetime_earned_usd": "0.00",
            "pending_commission_usd": "0.00",
            "available_commission_usd": "0.00",
            "reserved_commission_usd": "0.00",
            "projected_commission_usd": "0.00",
            "projected_commission_currency": "USD",
            "reserved_payout_zar": "0.00",
            "paid_out_zar": "0.00",
            "recovery_balance_zar": "0.00",
            "projection_method": (
                "Estimated future cycle 2 and cycle 3 commissions using each "
                "referred customer's latest successful captured USD payment. "
                "Projections are not guaranteed earnings."
            ),
        },
        "referrals": {
            "codes": [],
        },
        "payout": {
            "details_configured": False,
            "method": None,
        },
        "recent_commissions": [],
        "recent_payouts": [],
        "benefit_period": None,
    }


def _project_future_creator_commissions(payment_amounts_by_account: dict) -> Decimal:
    """Estimate only future eligible cycles, using the latest captured amount per customer."""
    rates = {
        2: Decimal("0.15"),
        3: Decimal("0.10"),
    }
    projected = Decimal("0.00")

    for captured_amounts in payment_amounts_by_account.values():
        completed_cycles = len(captured_amounts)
        if completed_cycles < 1 or completed_cycles >= 3:
            continue

        try:
            latest_captured = Decimal(str(captured_amounts[-1])).quantize(Decimal("0.01"))
        except (ArithmeticError, TypeError, ValueError):
            continue

        if not latest_captured.is_finite() or latest_captured <= 0:
            continue

        for future_cycle in range(completed_cycles + 1, 4):
            rate = rates.get(future_cycle)
            if rate is not None:
                projected += (latest_captured * rate).quantize(
                    Decimal("0.01"),
                    rounding=ROUND_HALF_UP,
                )

    return projected.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def creator_payout_details_data(payout_profile: CreatorPayoutProfile | None) -> dict:
    """Return payout details for the authenticated affiliate or an authorized admin."""
    if not payout_profile:
        return {
            "details_configured": False,
            "method": None,
            "payout_method": None,
            "account_holder_name": None,
            "bank_name": None,
            "account_number": None,
            "branch_code": None,
            "payshap_phone": None,
        }

    from app.services.payment_security import decrypt_payment_token

    return {
        "details_configured": True,
        "method": payout_profile.payout_method,
        "payout_method": payout_profile.payout_method,
        "account_holder_name": payout_profile.account_holder_name,
        "bank_name": payout_profile.bank_name,
        "account_number": (
            decrypt_payment_token(payout_profile.account_number_encrypted)
            if payout_profile.account_number_encrypted else None
        ),
        "branch_code": payout_profile.branch_code,
        "payshap_phone": (
            decrypt_payment_token(payout_profile.payshap_phone_encrypted)
            if payout_profile.payshap_phone_encrypted else None
        ),
    }


def creator_dashboard(db: Session, account_id):
    creator = db.query(CreatorProfile).filter(CreatorProfile.account_id == account_id).first()
    if not creator:
        # Only a currently pending application should take the applicant path.
        # Accounts with no pending application are directed to the registration form.
        application = db.query(CreatorApplication).filter(
            CreatorApplication.account_id == account_id,
            CreatorApplication.status == "pending",
        ).order_by(CreatorApplication.created_at.desc()).first()

        if not application:
            return "Register"

        marketing_channels = db.query(CreatorApplicationMarketingChannel).filter(
            CreatorApplicationMarketingChannel.application_id == application.id
        ).order_by(CreatorApplicationMarketingChannel.platform.asc()).all()

        return {
            "creator_status": "pending",
            "application": {
                "id": str(application.id),
                "status": application.status,
                "display_name": application.display_name,
                "promotion_description": application.promotion_description,
                "marketing_channels": [
                    {
                        "platform": channel.platform,
                        "platform_username": channel.platform_username,
                        "followers": channel.followers,
                    }
                    for channel in marketing_channels
                ],
                "submitted_at": application.created_at.isoformat() if application.created_at else None,
                "reviewed_at": application.reviewed_at.isoformat() if application.reviewed_at else None,
            },
            "dashboard": _empty_creator_dashboard(),
        }

    referral_codes = db.query(CreatorReferralCode).filter(
        CreatorReferralCode.creator_id == creator.id,
    ).order_by(CreatorReferralCode.created_at.asc()).all()
    active_code = next((item for item in referral_codes if item.is_active), None)

    available_usd = db.query(
        func.coalesce(func.sum(CreatorCommissionLedger.commission_amount), 0)
    ).filter(
        CreatorCommissionLedger.creator_id == creator.id,
        CreatorCommissionLedger.status == "available",
        CreatorCommissionLedger.currency == "USD",
    ).scalar() or Decimal("0.00")

    pending_usd = db.query(
        func.coalesce(func.sum(CreatorCommissionLedger.commission_amount), 0)
    ).filter(
        CreatorCommissionLedger.creator_id == creator.id,
        CreatorCommissionLedger.status == "pending",
        CreatorCommissionLedger.currency == "USD",
    ).scalar() or Decimal("0.00")

    reserved_usd = db.query(
        func.coalesce(func.sum(CreatorCommissionLedger.commission_amount), 0)
    ).filter(
        CreatorCommissionLedger.creator_id == creator.id,
        CreatorCommissionLedger.status == "reserved",
        CreatorCommissionLedger.currency == "USD",
    ).scalar() or Decimal("0.00")

    lifetime_earned_usd = db.query(
        func.coalesce(func.sum(CreatorCommissionLedger.commission_amount), 0)
    ).filter(
        CreatorCommissionLedger.creator_id == creator.id,
        CreatorCommissionLedger.currency == "USD",
        CreatorCommissionLedger.status.in_(("pending", "available", "reserved", "paid", "offset")),
    ).scalar() or Decimal("0.00")

    reserved_zar = db.query(
        func.coalesce(func.sum(CreatorPayoutAllocation.amount), 0)
    ).join(
        CreatorPayoutItem,
        CreatorPayoutItem.id == CreatorPayoutAllocation.payout_item_id,
    ).filter(
        CreatorPayoutItem.creator_id == creator.id,
        CreatorPayoutItem.status == "reserved",
    ).scalar() or Decimal("0.00")

    paid_zar = db.query(
        func.coalesce(func.sum(CreatorPayoutAllocation.amount), 0)
    ).join(
        CreatorPayoutItem,
        CreatorPayoutItem.id == CreatorPayoutAllocation.payout_item_id,
    ).filter(
        CreatorPayoutItem.creator_id == creator.id,
        CreatorPayoutItem.status == "paid",
    ).scalar() or Decimal("0.00")

    referral_account_ids = [
        row[0]
        for row in db.query(ReferralAttribution.referred_account_id).filter(
            ReferralAttribution.creator_id == creator.id
        ).all()
    ]
    referral_count = len(referral_account_ids)

    payment_amounts_by_account = {}
    successful_payment_count = 0
    if referral_account_ids:
        successful_payments = db.query(
            PaymentTransaction,
            Card2CryptoPayment,
        ).outerjoin(
            Card2CryptoPayment,
            Card2CryptoPayment.payment_transaction_id == PaymentTransaction.id,
        ).filter(
            PaymentTransaction.account_id.in_(referral_account_ids),
            PaymentTransaction.status == "completed",
            PaymentTransaction.currency.in_(("USD", "ZAR")),
            PaymentTransaction.transaction_type.in_(("initial", "renewal")),
        ).order_by(
            PaymentTransaction.account_id.asc(),
            func.coalesce(
                PaymentTransaction.completed_at,
                PaymentTransaction.created_at,
            ).asc(),
            PaymentTransaction.created_at.asc(),
        ).all()

        paid_referral_account_ids = set()
        for transaction, card_payment in successful_payments:
            paid_referral_account_ids.add(transaction.account_id)
            successful_payment_count += 1
            if transaction.currency != "USD":
                continue
            captured_amount = (
                card_payment.value_coin
                if card_payment and card_payment.value_coin is not None
                else transaction.amount
            )
            payment_amounts_by_account.setdefault(transaction.account_id, []).append(
                captured_amount
            )
        paid_referral_count = len(paid_referral_account_ids)
    else:
        paid_referral_count = 0
    conversion_rate = (
        (Decimal(paid_referral_count) / Decimal(referral_count)) * Decimal("100")
        if referral_count
        else Decimal("0.00")
    ).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

    projected_usd = _project_future_creator_commissions(payment_amounts_by_account)

    commissioned_customer_count = db.query(
        func.count(func.distinct(CreatorCommissionLedger.referred_account_id))
    ).filter(
        CreatorCommissionLedger.creator_id == creator.id,
        CreatorCommissionLedger.status != "reversed",
    ).scalar() or 0

    milestone_bonus_rows = db.query(CreatorMilestoneBonus).filter(
        CreatorMilestoneBonus.creator_id == creator.id,
    ).order_by(CreatorMilestoneBonus.milestone_count.asc()).all()
    milestone_bonus_data = [
        {
            "id": str(bonus.id),
            "milestone_count": bonus.milestone_count,
            "amount_zar": str(Decimal(str(bonus.amount_zar)).quantize(Decimal("0.01"))),
            "currency": "ZAR",
            "status": bonus.status,
            "claimable": bonus.status == "unclaimed",
            "claimed_at": bonus.claimed_at.isoformat() if bonus.claimed_at else None,
            "created_at": bonus.created_at.isoformat() if bonus.created_at else None,
        }
        for bonus in milestone_bonus_rows
    ]
    unclaimed_bonus_zar = sum(
        (Decimal(str(bonus.amount_zar)) for bonus in milestone_bonus_rows if bonus.status == "unclaimed"),
        Decimal("0.00"),
    )
    available_bonus_zar = sum(
        (Decimal(str(bonus.amount_zar)) for bonus in milestone_bonus_rows if bonus.status == "available"),
        Decimal("0.00"),
    )


    payout_profile = db.query(CreatorPayoutProfile).filter(
        CreatorPayoutProfile.creator_id == creator.id
    ).first()

    current_benefit = db.query(CreatorBenefitPeriod).filter(
        CreatorBenefitPeriod.creator_id == creator.id,
        CreatorBenefitPeriod.processed_at.is_(None),
    ).order_by(CreatorBenefitPeriod.period_start.desc()).first()

    recent_commissions = db.query(CreatorCommissionLedger).filter(
        CreatorCommissionLedger.creator_id == creator.id
    ).order_by(CreatorCommissionLedger.created_at.desc()).limit(20).all()

    recent_payouts = db.query(CreatorPayoutItem).filter(
        CreatorPayoutItem.creator_id == creator.id
    ).order_by(CreatorPayoutItem.created_at.desc()).limit(10).all()

    recent_commission_data = [
        {
            "id": str(entry.id),
            "cycle": entry.cycle_number,
            "rate": str(entry.commission_rate),
            "captured_amount": str(entry.captured_amount),
            "commission_amount": str(entry.commission_amount),
            "currency": entry.currency,
            "commission_amount_zar": str(entry.commission_amount_zar) if entry.commission_amount_zar is not None else None,
            "status": entry.status,
            "created_at": entry.created_at.isoformat(),
        }
        for entry in recent_commissions
    ]
    recent_payout_data = [
        {
            "id": str(item.id),
            "amount": str(item.amount),
            "currency": item.currency,
            "status": item.status,
            "payout_method": item.payout_method,
            "paid_at": item.paid_at.isoformat() if item.paid_at else None,
        }
        for item in recent_payouts
    ]
    benefit_period_data = {
        "start": current_benefit.period_start.isoformat(),
        "end": current_benefit.period_end.isoformat(),
        "qualifying_referrals": current_benefit.qualifying_referrals,
        "required_referrals": 2,
        "plan": "HOUSEHOLD_PLUS",
        "streams": 2,
    } if current_benefit else None

    payout_data = creator_payout_details_data(payout_profile)

    dashboard = {
        "performance": {
            "total_referrals": referral_count,
            "paid_referrals": paid_referral_count,
            "conversion_rate_percent": str(conversion_rate),
            "successful_subscription_payments": successful_payment_count,
        },
        "earnings": {
            "currency": "USD",
            "lifetime_earned_usd": str(lifetime_earned_usd),
            "pending_commission_usd": str(pending_usd),
            "available_commission_usd": str(available_usd),
            "reserved_commission_usd": str(reserved_usd),
            "projected_commission_usd": str(projected_usd),
            "projected_commission_currency": "USD",
            "reserved_payout_zar": str(reserved_zar),
            "unclaimed_milestone_bonus_zar": str(unclaimed_bonus_zar.quantize(Decimal("0.01"))),
            "available_milestone_bonus_zar": str(available_bonus_zar.quantize(Decimal("0.01"))),
            "paid_out_zar": str(paid_zar),
            "recovery_balance_zar": str(creator.debt_balance_zar or Decimal("0.00")),
            "projection_method": (
                "Estimated future cycle 2 and cycle 3 commissions using each "
                "referred customer's latest successful captured USD payment. "
                "Projections are not guaranteed earnings."
            ),
        },
        "referrals": {
            "codes": [
                {
                    "id": str(item.id),
                    "code": item.code,
                    "is_active": item.is_active,
                    "created_at": item.created_at.isoformat() if item.created_at else None,
                    "deactivated_at": item.deactivated_at.isoformat() if item.deactivated_at else None,
                }
                for item in referral_codes
            ],
        },
        "payout": payout_data,
        "recent_commissions": recent_commission_data,
        "milestone_bonuses": milestone_bonus_data,
        "recent_payouts": recent_payout_data,
        "benefit_period": benefit_period_data,
    }

    return {
        "creator_status": creator.status,
        "referral_code": active_code.code if active_code else None,
        "referral_count": referral_count,
        "commissioned_customer_count": commissioned_customer_count,
        "commission_currency": "USD",
        "available_commission_usd": str(available_usd),
        "pending_commission_usd": str(pending_usd),
        "reserved_commission_zar": str(reserved_zar),
        "paid_commission_zar": str(paid_zar),
        "recovery_balance_zar": str(creator.debt_balance_zar or Decimal("0.00")),
        "payout_details_configured": payout_profile is not None,
        "payout_method": payout_profile.payout_method if payout_profile else None,
        "recent_commissions": recent_commission_data,
        "recent_payouts": recent_payout_data,
        "benefit_period": benefit_period_data,
        "dashboard": dashboard,
    }

def prepare_weekly_payout_batch(
    db: Session,
    batch_key: str,
    period_start,
    period_end,
    usd_to_zar_rate: Decimal,
):
    """Convert USD commissions and include available ZAR milestone bonuses in one payout."""
    from app.models.creator_program import (
        CreatorPayoutBatch,
        CreatorPayoutItem,
        CreatorPayoutAllocation,
    )

    try:
        fx_rate = Decimal(str(usd_to_zar_rate)).quantize(Decimal("0.00000001"))
    except Exception as exc:
        raise ValueError("A valid USD-to-ZAR payout exchange rate is required.") from exc

    if not fx_rate.is_finite() or fx_rate <= 0:
        raise ValueError("The USD-to-ZAR payout exchange rate must be positive.")

    existing = db.query(CreatorPayoutBatch).filter(
        CreatorPayoutBatch.batch_key == batch_key
    ).first()
    if existing:
        return existing

    batch = CreatorPayoutBatch(
        batch_key=batch_key,
        period_start=period_start,
        period_end=period_end,
        status="prepared",
        usd_to_zar_rate=fx_rate,
    )
    db.add(batch)
    db.flush()

    creators = db.query(CreatorProfile).filter(
        CreatorProfile.status == "approved"
    ).all()

    for creator in creators:
        commissions = db.query(CreatorCommissionLedger).filter(
            CreatorCommissionLedger.creator_id == creator.id,
            CreatorCommissionLedger.status == "available",
            CreatorCommissionLedger.currency.in_(("USD", "ZAR")),
        ).with_for_update(skip_locked=True).all()
        bonuses = db.query(CreatorMilestoneBonus).filter(
            CreatorMilestoneBonus.creator_id == creator.id,
            CreatorMilestoneBonus.status == "available",
        ).with_for_update(skip_locked=True).all()

        payout_profile = db.query(CreatorPayoutProfile).filter(
            CreatorPayoutProfile.creator_id == creator.id
        ).first()
        if (not commissions and not bonuses) or not payout_profile:
            continue

        components = []
        total_zar = Decimal("0.00")
        for entry in commissions:
            entry_amount = Decimal(str(entry.commission_amount)).quantize(Decimal("0.01"))
            if entry.currency == "USD":
                entry_zar = (entry_amount * fx_rate).quantize(
                    Decimal("0.01"), rounding=ROUND_HALF_UP
                )
                entry.fx_rate_to_zar = fx_rate
                entry.commission_amount_zar = entry_zar
            else:
                entry_zar = entry_amount
                entry.fx_rate_to_zar = Decimal("1.00000000")
                entry.commission_amount_zar = entry_zar
            components.append(("commission", entry, entry_zar))
            total_zar += entry_zar

        for bonus in bonuses:
            bonus_zar = Decimal(str(bonus.amount_zar)).quantize(Decimal("0.01"))
            components.append(("bonus", bonus, bonus_zar))
            total_zar += bonus_zar

        total_zar = total_zar.quantize(Decimal("0.01"))
        debt = Decimal(str(creator.debt_balance_zar or 0)).quantize(Decimal("0.01"))
        if (total_zar - debt).quantize(Decimal("0.01")) < Decimal("100.00"):
            for entry in commissions:
                entry.fx_rate_to_zar = None
                entry.commission_amount_zar = None
            continue

        remaining_debt = debt
        allocations = []
        for component_type, entry, entry_amount in components:
            if entry_amount <= 0:
                continue
            if remaining_debt >= entry_amount:
                remaining_debt -= entry_amount
                entry.status = "offset"
                continue

            net_allocation = (entry_amount - remaining_debt).quantize(Decimal("0.01"))
            remaining_debt = Decimal("0.00")
            entry.status = "reserved"
            allocations.append((component_type, entry, net_allocation))

        actual_payout_total = sum(
            (amount for _, _, amount in allocations),
            Decimal("0.00"),
        ).quantize(Decimal("0.01"))

        if actual_payout_total < Decimal("100.00"):
            creator.debt_balance_zar = debt
            for entry in commissions:
                entry.status = "available"
                entry.fx_rate_to_zar = None
                entry.commission_amount_zar = None
            for bonus in bonuses:
                bonus.status = "available"
            continue

        creator.debt_balance_zar = remaining_debt
        item = CreatorPayoutItem(
            batch_id=batch.id,
            creator_id=creator.id,
            amount=actual_payout_total,
            currency="ZAR",
            payout_method=payout_profile.payout_method,
            status="reserved",
        )
        db.add(item)
        db.flush()

        for component_type, entry, allocation_amount in allocations:
            db.add(CreatorPayoutAllocation(
                payout_item_id=item.id,
                commission_entry_id=entry.id if component_type == "commission" else None,
                bonus_entry_id=entry.id if component_type == "bonus" else None,
                amount=allocation_amount,
            ))

    db.commit()
    db.refresh(batch)
    return batch


def mark_creator_payout_paid(db: Session, payout_item_id, payout_method: str, payout_reference: str, actor_account_id=None):
    """Internal confirmation function; expose only after administrator authorization exists."""
    from app.models.creator_program import CreatorPayoutItem, CreatorPayoutAllocation

    item = db.query(CreatorPayoutItem).filter(
        CreatorPayoutItem.id == payout_item_id
    ).with_for_update().first()
    if not item or item.status != "reserved":
        raise ValueError("Reserved creator payout item was not found.")

    if payout_method not in ("payshap", "capitec", "eft"):
        raise ValueError("Unsupported creator payout method.")
    if not payout_reference or not payout_reference.strip():
        raise ValueError("A payout reference is required.")

    allocations = db.query(CreatorPayoutAllocation).filter(
        CreatorPayoutAllocation.payout_item_id == item.id
    ).all()
    for allocation in allocations:
        if allocation.commission_entry_id:
            entry = db.query(CreatorCommissionLedger).filter(
                CreatorCommissionLedger.id == allocation.commission_entry_id
            ).with_for_update().first()
            if entry and entry.status == "reserved":
                entry.status = "paid"
        elif allocation.bonus_entry_id:
            bonus = db.query(CreatorMilestoneBonus).filter(
                CreatorMilestoneBonus.id == allocation.bonus_entry_id
            ).with_for_update().first()
            if bonus and bonus.status == "reserved":
                bonus.status = "paid"
                bonus.paid_at = datetime.now(timezone.utc)

    item.status = "paid"
    item.payout_method = payout_method
    item.payout_reference = payout_reference.strip()
    item.paid_at = datetime.now(timezone.utc)

    db.flush()

    db.add(CreatorAuditLog(
        creator_id=item.creator_id,
        account_id=actor_account_id,
        action="creator_payout_paid",
        details={"payout_item_id": str(item.id), "amount": str(item.amount), "currency": item.currency, "method": payout_method, "reference": payout_reference.strip()},
    ))
    batch = db.query(CreatorPayoutBatch).filter(CreatorPayoutBatch.id == item.batch_id).first()
    remaining = db.query(CreatorPayoutItem).filter(
        CreatorPayoutItem.batch_id == item.batch_id,
        CreatorPayoutItem.status == "reserved",
    ).count()
    if batch and remaining == 0:
        batch.status = "completed"
        batch.completed_at = datetime.now(timezone.utc)

    db.flush()
    db.commit()
    return item


def export_creator_payout_batch_csv(db: Session, batch_id) -> str:
    import csv
    import io
    from app.models.creator_program import CreatorPayoutBatch, CreatorPayoutItem

    batch = db.query(CreatorPayoutBatch).filter(CreatorPayoutBatch.id == batch_id).first()
    if not batch:
        raise ValueError("Creator payout batch was not found.")

    rows = db.query(CreatorPayoutItem, CreatorProfile, Account, CreatorPayoutProfile).join(
        CreatorProfile, CreatorProfile.id == CreatorPayoutItem.creator_id
    ).join(
        Account, Account.id == CreatorProfile.account_id
    ).join(
        CreatorPayoutProfile, CreatorPayoutProfile.creator_id == CreatorProfile.id
    ).filter(CreatorPayoutItem.batch_id == batch.id).all()

    from app.services.payment_security import decrypt_payment_token

    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["creator_id", "email", "amount", "currency", "payout_method", "account_holder", "bank_name", "account_number", "branch_code", "payshap_phone", "payout_reference", "status"])
    for item, creator, account, payout_profile in rows:
        account_number = decrypt_payment_token(payout_profile.account_number_encrypted) if payout_profile.account_number_encrypted else ""
        payshap_phone = decrypt_payment_token(payout_profile.payshap_phone_encrypted) if payout_profile.payshap_phone_encrypted else ""
        writer.writerow([
            str(creator.id), account.email, str(item.amount), item.currency,
            item.payout_method or "", payout_profile.account_holder_name,
            payout_profile.bank_name or "", account_number,
            payout_profile.branch_code or "", payshap_phone,
            item.payout_reference or "", item.status
        ])

    if batch.status == "prepared":
        batch.status = "exported"
        batch.exported_at = datetime.now(timezone.utc)
        db.commit()

    return output.getvalue()


def reverse_creator_commission(db: Session, payment_transaction_id, reason: str):
    """Reverse an accrued commission without deleting its financial history."""
    original = db.query(CreatorCommissionLedger).filter(
        CreatorCommissionLedger.payment_transaction_id == payment_transaction_id
    ).with_for_update().first()
    if not original:
        return None
    if original.status == "reversed":
        return original

    # If the commission has not yet been paid, remove it from its reserved payout.
    if original.status == "reserved":
        from app.models.creator_program import CreatorPayoutAllocation, CreatorPayoutItem
        allocation = db.query(CreatorPayoutAllocation).filter(
            CreatorPayoutAllocation.commission_entry_id == original.id
        ).first()
        if allocation:
            item = db.query(CreatorPayoutItem).filter(
                CreatorPayoutItem.id == allocation.payout_item_id
            ).with_for_update().first()
            if item:
                new_amount = Decimal(str(item.amount)) - Decimal(str(allocation.amount))
                db.delete(allocation)
                if new_amount < Decimal("100.00"):
                    item.status = "cancelled"
                    remaining_allocations = db.query(CreatorPayoutAllocation).filter(
                        CreatorPayoutAllocation.payout_item_id == item.id
                    ).all()
                    for other_allocation in remaining_allocations:
                        other_entry = db.query(CreatorCommissionLedger).filter(
                            CreatorCommissionLedger.id == other_allocation.commission_entry_id
                        ).first()
                        if other_entry and other_entry.status == "reserved":
                            other_entry.status = "available"
                        db.delete(other_allocation)
                else:
                    item.amount = new_amount

    if original.status in ("paid", "offset"):
        creator = db.query(CreatorProfile).filter(
            CreatorProfile.id == original.creator_id
        ).with_for_update().first()
        if creator:
            creator.debt_balance_zar = (
                Decimal(str(creator.debt_balance_zar or 0))
                + Decimal(str(original.commission_amount_zar or 0))
            ).quantize(Decimal("0.01"))

    original.status = "reversed"
    reversal = CreatorCommissionLedger(
        creator_id=original.creator_id,
        referred_account_id=original.referred_account_id,
        referral_attribution_id=original.referral_attribution_id,
        payment_transaction_id=None,
        cycle_number=original.cycle_number,
        commission_rate=original.commission_rate,
        captured_amount=original.captured_amount,
        commission_amount=original.commission_amount,
        currency=original.currency,
        fx_rate_to_zar=original.fx_rate_to_zar,
        commission_amount_zar=original.commission_amount_zar,
        status="reversed",
        reversal_of_id=original.id,
        description=("Reversal: " + (reason or "payment refunded/charged back"))[:250],
    )
    db.add(reversal)
    db.add(CreatorAuditLog(
        creator_id=original.creator_id,
        account_id=original.referred_account_id,
        action="creator_commission_reversed",
        details={"original_entry_id": str(original.id), "payment_transaction_id": str(payment_transaction_id), "reason": reason},
    ))
    return reversal


def save_creator_payout_details(
    db: Session,
    account_id,
    payout_method: str,
    account_holder_name: str,
    bank_name: str | None = None,
    account_number: str | None = None,
    branch_code: str | None = None,
    payshap_phone: str | None = None,
):
    creator = db.query(CreatorProfile).filter(
        CreatorProfile.account_id == account_id,
        CreatorProfile.status == "approved",
    ).first()
    if not creator:
        raise HTTPException(status_code=403, detail="Approved creator access is required.")

    if payout_method not in ("payshap", "capitec", "eft"):
        raise HTTPException(status_code=422, detail="Unsupported payout method.")

    if not account_holder_name or not account_holder_name.strip():
        raise HTTPException(status_code=422, detail="Account holder name is required.")

    if payout_method == "payshap" and not payshap_phone:
        raise HTTPException(status_code=422, detail="A PayShap phone number is required.")

    if payout_method in ("capitec", "eft") and (not bank_name or not account_number):
        raise HTTPException(status_code=422, detail="Bank name and account number are required.")

    from app.services.payment_security import encrypt_payment_token

    profile = db.query(CreatorPayoutProfile).filter(
        CreatorPayoutProfile.creator_id == creator.id
    ).first()
    if not profile:
        profile = CreatorPayoutProfile(creator_id=creator.id, payout_method=payout_method, account_holder_name=account_holder_name.strip())
        db.add(profile)

    profile.payout_method = payout_method
    profile.account_holder_name = account_holder_name.strip()
    profile.bank_name = bank_name.strip() if bank_name else None
    profile.account_number_encrypted = encrypt_payment_token(account_number.strip()) if account_number else None
    profile.branch_code = branch_code.strip() if branch_code else None
    profile.payshap_phone_encrypted = encrypt_payment_token(payshap_phone.strip()) if payshap_phone else None

    db.add(CreatorAuditLog(
        creator_id=creator.id,
        account_id=account_id,
        action="creator_payout_details_updated",
        details={"payout_method": payout_method},
    ))
    db.commit()
    return {"saved": True, "payout_method": payout_method}


def reject_creator_application(db: Session, application_id, reviewer_account_id, review_notes: str | None = None):
    """Internal administrator integration point; do not expose before admin authorization exists."""
    application = db.query(CreatorApplication).filter(
        CreatorApplication.id == application_id,
        CreatorApplication.status == "pending",
    ).with_for_update().first()
    if not application:
        raise ValueError("Pending creator application was not found.")

    application.status = "rejected"
    application.reviewed_by_account_id = reviewer_account_id
    application.reviewed_at = datetime.now(timezone.utc)
    application.review_notes = (review_notes or "").strip() or None

    db.add(CreatorAuditLog(
        account_id=reviewer_account_id,
        action="creator_application_rejected",
        details={"application_id": str(application.id), "applicant_account_id": str(application.account_id), "review_notes": application.review_notes},
    ))
    db.commit()
    return application


def suspend_creator(db: Session, creator_id, reason: str, actor_account_id=None):
    """Internal administrator integration point; existing earned ledger history is preserved."""
    creator = db.query(CreatorProfile).filter(
        CreatorProfile.id == creator_id
    ).with_for_update().first()
    if not creator:
        raise ValueError("Creator profile was not found.")

    creator.status = "suspended"
    creator.suspended_at = datetime.now(timezone.utc)

    benefit_subscriptions = db.query(Subscription).filter(
        Subscription.account_id == creator.account_id,
        Subscription.provider == "creator_reward",
        Subscription.status.in_(("active", "pending")),
    ).all()
    for benefit_subscription in benefit_subscriptions:
        benefit_subscription.status = "expired"

    codes = db.query(CreatorReferralCode).filter(
        CreatorReferralCode.creator_id == creator.id,
        CreatorReferralCode.is_active.is_(True),
    ).all()
    for code in codes:
        code.is_active = False
        code.deactivated_at = datetime.now(timezone.utc)

    db.add(CreatorAuditLog(
        creator_id=creator.id,
        account_id=actor_account_id,
        action="creator_suspended",
        details={"creator_account_id": str(creator.account_id), "reason": reason},
    ))
    db.commit()
    return creator


def list_pending_creator_applications(db: Session):
    """Internal administrator integration point."""
    return db.query(CreatorApplication).filter(
        CreatorApplication.status == "pending"
    ).order_by(CreatorApplication.created_at.asc()).all()


def cancel_creator_payout_item(db: Session, payout_item_id, reason: str, actor_account_id=None):
    """Release reserved commissions when a manual bank/PayShap payout fails."""
    item = db.query(CreatorPayoutItem).filter(
        CreatorPayoutItem.id == payout_item_id
    ).with_for_update().first()
    if not item or item.status != "reserved":
        raise ValueError("Reserved creator payout item was not found.")

    allocations = db.query(CreatorPayoutAllocation).filter(
        CreatorPayoutAllocation.payout_item_id == item.id
    ).all()
    for allocation in allocations:
        entry = db.query(CreatorCommissionLedger).filter(
            CreatorCommissionLedger.id == allocation.commission_entry_id
        ).with_for_update().first()
        if entry and entry.status == "reserved":
            entry.status = "available"
            entry.fx_rate_to_zar = None
            entry.commission_amount_zar = None
        db.delete(allocation)

    item.status = "failed"
    item.failure_reason = (reason or "Payout failed")[:2000]
    db.add(CreatorAuditLog(
        creator_id=item.creator_id,
        account_id=actor_account_id,
        action="creator_payout_failed",
        details={"payout_item_id": str(item.id), "reason": item.failure_reason},
    ))
    db.commit()
    return item


def review_creator_commission_risk(db: Session, ledger_entry_id, approved: bool, reviewer_account_id=None, notes: str | None = None):
    """Internal administrator review hook for risk-held referral commissions."""
    entry = db.query(CreatorCommissionLedger).filter(
        CreatorCommissionLedger.id == ledger_entry_id,
        CreatorCommissionLedger.status == "pending",
    ).with_for_update().first()
    if not entry:
        raise ValueError("Pending creator commission was not found.")

    attribution = db.query(ReferralAttribution).filter(
        ReferralAttribution.id == entry.referral_attribution_id
    ).with_for_update().first()

    if approved:
        creator = db.query(CreatorProfile).filter(
            CreatorProfile.id == entry.creator_id,
            CreatorProfile.status == "approved",
        ).first()
        if not creator:
            raise ValueError("The associated creator is not approved.")
        if attribution:
            attribution.risk_flag = False
            attribution.risk_reason = None
        pending_entries = db.query(CreatorCommissionLedger).filter(
            CreatorCommissionLedger.referred_account_id == entry.referred_account_id,
            CreatorCommissionLedger.status == "pending",
        ).all()
        for pending_entry in pending_entries:
            pending_entry.status = "available"
        action = "creator_commission_risk_approved"
    else:
        pending_entries = db.query(CreatorCommissionLedger).filter(
            CreatorCommissionLedger.referred_account_id == entry.referred_account_id,
            CreatorCommissionLedger.status == "pending",
        ).all()
        for pending_entry in pending_entries:
            pending_entry.status = "reversed"
        action = "creator_commission_risk_rejected"

    db.add(CreatorAuditLog(
        creator_id=entry.creator_id,
        account_id=reviewer_account_id,
        action=action,
        details={"ledger_entry_id": str(entry.id), "referred_account_id": str(entry.referred_account_id), "notes": notes},
    ))
    db.commit()
    return entry
