from datetime import datetime, timezone
import re
import uuid

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.api.v1.administration_dependencies import get_current_admin
from app.db.session import get_db
from app.models.payment_transaction import PaymentTransaction
from app.models.identity import Account
from app.models.creator_program import CreatorReferralCode
from app.models.referral_trial import CampaignReferralPass, ReferralTrial

DEFAULT_TRIAL_DAYS = 3

router = APIRouter(prefix="/admin/referral-passes", tags=["Administrator - Referral Campaigns"])


def _clean(value: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", (value or "").strip().upper())


@router.post("", status_code=201)
def create_campaign_referral_pass(payload: dict, _auth: dict = Depends(get_current_admin), db: Session = Depends(get_db)):
    campaign_name = str(payload.get("campaign_name") or "").strip()
    pass_code = _clean(payload.get("pass_code"))
    source_identifier = str(payload.get("source_identifier") or "").strip()
    trial_days = DEFAULT_TRIAL_DAYS
    max_uses = payload.get("max_uses")
    if not campaign_name or not pass_code or not source_identifier:
        raise HTTPException(status_code=422, detail="campaign_name, pass_code and source_identifier are required.")
    if len(pass_code) < 3 or len(pass_code) > 30 or len(source_identifier) > 100:
        raise HTTPException(status_code=422, detail="Referral pass or source identifier length is invalid.")
    if isinstance(trial_days, bool) or not isinstance(trial_days, int) or not 0 <= trial_days <= 365:
        raise HTTPException(status_code=422, detail="trial_days must be a whole number between 0 and 365.")
    if max_uses is not None and (isinstance(max_uses, bool) or not isinstance(max_uses, int) or max_uses < 1):
        raise HTTPException(status_code=422, detail="max_uses must be a positive whole number.")
    expires_at = payload.get("expires_at")
    if expires_at:
        try:
            expires_at = datetime.fromisoformat(str(expires_at).replace("Z", "+00:00"))
            if expires_at.tzinfo is None:
                raise ValueError()
        except ValueError:
            raise HTTPException(status_code=422, detail="expires_at must be an ISO-8601 timestamp with timezone.")
    if db.query(CreatorReferralCode.id).filter(CreatorReferralCode.code == pass_code).first():
        raise HTTPException(status_code=409, detail="This pass code is already assigned to a creator.")
    record = CampaignReferralPass(
        id=uuid.uuid4(), pass_code=pass_code, source_identifier=source_identifier,
        campaign_name=campaign_name, trial_days=trial_days, max_uses=max_uses,
        expires_at=expires_at, is_active=True,
    )
    db.add(record)
    try:
        db.commit()
    except Exception:
        db.rollback()
        raise HTTPException(status_code=409, detail="The referral pass code or source identifier already exists.")
    return {"success": True, "data": {
        "id": str(record.id), "pass_code": record.pass_code,
        "source_identifier": record.source_identifier, "campaign_name": record.campaign_name,
        "trial_days": DEFAULT_TRIAL_DAYS, "is_active": record.is_active,
        "max_uses": record.max_uses, "uses_count": record.uses_count,
        "expires_at": record.expires_at.isoformat() if record.expires_at else None,
    }}


@router.get("")
def list_campaign_referral_passes(_auth: dict = Depends(get_current_admin), db: Session = Depends(get_db)):
    rows = db.query(CampaignReferralPass).order_by(CampaignReferralPass.created_at.desc()).all()
    items = []
    for row in rows:
        trial_count = db.query(func.count(ReferralTrial.id)).filter(
            ReferralTrial.campaign_source_identifier == row.source_identifier
        ).scalar() or 0
        registrations = db.query(func.count(Account.id)).filter(
            Account.campaign_source_identifier == row.source_identifier
        ).scalar() or 0
        converted_count = db.query(func.count(func.distinct(Account.id))).join(
            PaymentTransaction, PaymentTransaction.account_id == Account.id
        ).filter(
            Account.campaign_source_identifier == row.source_identifier,
            PaymentTransaction.status == "completed",
            PaymentTransaction.transaction_type.in_(("initial", "renewal")),
            PaymentTransaction.subscription_id.isnot(None),
        ).scalar() or 0
        revenue_rows = db.query(
            PaymentTransaction.currency,
            func.coalesce(func.sum(PaymentTransaction.amount), 0),
        ).join(
            Account, Account.id == PaymentTransaction.account_id
        ).filter(
            Account.campaign_source_identifier == row.source_identifier,
            PaymentTransaction.status == "completed",
            PaymentTransaction.subscription_id.isnot(None),
        ).group_by(PaymentTransaction.currency).all()
        revenue = {currency: str(amount) for currency, amount in revenue_rows}
        items.append({
            "id": str(row.id), "pass_code": row.pass_code,
            "source_identifier": row.source_identifier, "campaign_name": row.campaign_name,
            "trial_days": DEFAULT_TRIAL_DAYS, "is_active": row.is_active,
            "expires_at": row.expires_at.isoformat() if row.expires_at else None,
            "max_uses": row.max_uses, "uses_count": row.uses_count,
            "registrations": registrations, "trials_issued": trial_count, "paid_conversions": converted_count,
            "conversion_rate_percent": round(converted_count * 100 / registrations, 2) if registrations else 0,
            "captured_revenue_by_currency": revenue,
        })
    return {"success": True, "count": len(items), "data": items}


@router.patch("/{pass_id}")
def update_campaign_referral_pass(pass_id: uuid.UUID, payload: dict, _auth: dict = Depends(get_current_admin), db: Session = Depends(get_db)):
    row = db.query(CampaignReferralPass).filter(CampaignReferralPass.id == pass_id).with_for_update().first()
    if not row:
        raise HTTPException(status_code=404, detail="Referral pass not found.")
    if "campaign_name" in payload:
        name = str(payload["campaign_name"]).strip()
        if not name:
            raise HTTPException(status_code=422, detail="campaign_name cannot be empty.")
        row.campaign_name = name[:120]
    if "trial_days" in payload:
        days = payload["trial_days"]
        if isinstance(days, bool) or not isinstance(days, int) or not 0 <= days <= 365:
            raise HTTPException(status_code=422, detail="trial_days must be a whole number between 0 and 365.")
        row.trial_days = DEFAULT_TRIAL_DAYS
    if "max_uses" in payload:
        maximum = payload["max_uses"]
        if maximum is not None and (isinstance(maximum, bool) or not isinstance(maximum, int) or maximum < row.uses_count):
            raise HTTPException(status_code=422, detail="max_uses must be null or a whole number no lower than current uses_count.")
        row.max_uses = maximum
    if "expires_at" in payload:
        value = payload["expires_at"]
        if value is None:
            row.expires_at = None
        else:
            try:
                parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
                if parsed.tzinfo is None:
                    raise ValueError()
                row.expires_at = parsed
            except ValueError:
                raise HTTPException(status_code=422, detail="expires_at must be an ISO-8601 timestamp with timezone.")
    db.commit()
    return {"success": True, "id": str(row.id), "pass_code": row.pass_code, "trial_days": DEFAULT_TRIAL_DAYS, "max_uses": row.max_uses, "expires_at": row.expires_at.isoformat() if row.expires_at else None}


@router.patch("/{pass_id}/status")
def set_campaign_referral_pass_status(pass_id: uuid.UUID, payload: dict, _auth: dict = Depends(get_current_admin), db: Session = Depends(get_db)):
    if not isinstance(payload.get("is_active"), bool):
        raise HTTPException(status_code=422, detail="is_active must be a boolean.")
    row = db.query(CampaignReferralPass).filter(CampaignReferralPass.id == pass_id).with_for_update().first()
    if not row:
        raise HTTPException(status_code=404, detail="Referral pass not found.")
    row.is_active = payload["is_active"]
    db.commit()
    return {"success": True, "id": str(row.id), "is_active": row.is_active}
