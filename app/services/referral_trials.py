import re
from datetime import timedelta

from app.core.timezone import now_sast
from sqlalchemy.orm import Session

from app.models.creator_program import CreatorReferralCode, CreatorProfile
from app.models.referral_trial import CampaignReferralPass, ReferralTrial
from app.services.creator_program import create_referral_attribution


DEFAULT_TRIAL_DAYS = 3


def _normalize_code(value: str | None) -> str:
    return re.sub(r"[^A-Z0-9]", "", (value or "").strip().upper())


def apply_registration_referral(db: Session, account, referral_code: str | None):
    """
    Record optional marketing/creator attribution and always create the
    standard three-day registration trial. Promo codes do not change the
    default trial duration.
    """
    code = _normalize_code(referral_code)
    now = now_sast()
    source_identifier = None
    accepted_code = None

    if code:
        campaign = db.query(CampaignReferralPass).filter(
            CampaignReferralPass.pass_code == code
        ).with_for_update().first()

        if campaign:
            if (
                campaign.is_active
                and not (campaign.expires_at and campaign.expires_at <= now)
                and (campaign.max_uses is None or campaign.uses_count < campaign.max_uses)
            ):
                campaign.uses_count += 1
                accepted_code = code
                source_identifier = campaign.source_identifier
        else:
            # Existing creator referral codes retain permanent creator attribution.
            creator_code = db.query(CreatorReferralCode).join(
                CreatorProfile, CreatorProfile.id == CreatorReferralCode.creator_id
            ).filter(
                CreatorReferralCode.code == code,
                CreatorReferralCode.is_active.is_(True),
                CreatorProfile.status == "approved",
            ).first()
            if creator_code:
                create_referral_attribution(db, account, code)
                accepted_code = code
                source_identifier = f"creator:{code}"

    account.referral_code_used = accepted_code
    account.campaign_source_identifier = source_identifier

    # Every new account gets the same three-day trial. A missing, invalid,
    # expired, exhausted, or valid promo code never removes the default trial.
    trial = ReferralTrial(
        account_id=account.id,
        referral_code_used=accepted_code,
        campaign_source_identifier=source_identifier,
        trial_days=DEFAULT_TRIAL_DAYS,
        status="pending",
    )
    db.add(trial)
    return trial


def activate_registration_trial(db: Session, account_id):
    """Start the default registration trial only after email verification succeeds."""
    trial = db.query(ReferralTrial).filter(
        ReferralTrial.account_id == account_id,
        ReferralTrial.status == "pending",
    ).with_for_update().first()
    if not trial:
        return None
    now = now_sast()
    trial.started_at = now
    trial.expires_at = now + timedelta(days=trial.trial_days)
    trial.status = "active"
    return trial
