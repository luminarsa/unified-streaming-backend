import re
from app.core.timezone import now_sast
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.models.creator_program import CreatorReferralCode, CreatorProfile
from app.models.referral_trial import CampaignReferralPass, ReferralTrial
from app.services.creator_program import create_referral_attribution


def _normalize_code(value: str | None) -> str:
    return re.sub(r"[^A-Z0-9]", "", (value or "").strip().upper())


def apply_registration_referral(db: Session, account, referral_code: str | None):
    """Bind referral attribution at registration and create a pending trial if the code grants one."""
    code = _normalize_code(referral_code)
    if not code:
        account.referral_code_used = None
        return None

    now = now_sast()
    campaign = db.query(CampaignReferralPass).filter(
        CampaignReferralPass.pass_code == code
    ).with_for_update().first()

    trial_days = 0
    source_identifier = None
    if campaign:
        if not campaign.is_active or (campaign.expires_at and campaign.expires_at <= now):
            account.referral_code_used = None
            return None
        if campaign.max_uses is not None and campaign.uses_count >= campaign.max_uses:
            account.referral_code_used = None
            return None
        campaign.uses_count += 1
        account.referral_code_used = code
        trial_days = campaign.trial_days
        source_identifier = campaign.source_identifier
        account.campaign_source_identifier = source_identifier
    else:
        # Existing creator referral codes retain their permanent creator attribution.
        creator_code = db.query(CreatorReferralCode).join(
            CreatorProfile, CreatorProfile.id == CreatorReferralCode.creator_id
        ).filter(
            CreatorReferralCode.code == code,
            CreatorReferralCode.is_active.is_(True),
            CreatorProfile.status == "approved",
        ).first()
        if not creator_code:
            account.referral_code_used = None
            return None
        attribution = create_referral_attribution(db, account, code)
        account.referral_code_used = code
        trial_days = int(getattr(creator_code, "trial_days", 3) or 0)
        source_identifier = f"creator:{code}"
        account.campaign_source_identifier = source_identifier

    if trial_days > 0:
        db.add(ReferralTrial(
            account_id=account.id,
            referral_code_used=code,
            campaign_source_identifier=source_identifier,
            trial_days=trial_days,
            status="pending",
        ))
    return campaign


def activate_registration_trial(db: Session, account_id):
    """Start the referral trial only after email verification succeeds."""
    trial = db.query(ReferralTrial).filter(
        ReferralTrial.account_id == account_id,
        ReferralTrial.status == "pending",
    ).with_for_update().first()
    if not trial:
        return None
    now = datetime.now(timezone.utc)
    trial.started_at = now
    trial.expires_at = now + timedelta(days=trial.trial_days)
    trial.status = "active"
    return trial
