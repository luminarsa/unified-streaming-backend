from collections import defaultdict
from app.core.timezone import SAST, now_sast
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
import re
import uuid

from fastapi import HTTPException
from sqlalchemy import case, func, or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.administration import AdminAuditLog
from app.models.creator_program import CreatorReferralCode
from app.models.identity import Account
from app.models.payment_transaction import PaymentTransaction
from app.models.referral_trial import CampaignReferralPass, ReferralTrial
from app.services.referral_trials import DEFAULT_TRIAL_DAYS


def _sast_bounds(date_from: date | None, date_to: date | None):
    start = datetime.combine(date_from, time.min, tzinfo=SAST) if date_from else None
    end = datetime.combine(date_to + timedelta(days=1), time.min, tzinfo=SAST) if date_to else None
    if start and end and end <= start:
        raise HTTPException(status_code=422, detail="date_to must be on or after date_from.")
    return start, end


def _clean_code(value: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", (value or "").strip().upper())


def _audit(db: Session, admin_id, action: str, details: dict):
    db.add(AdminAuditLog(
        admin_account_id=admin_id,
        action=action,
        details=details,
    ))


def _metrics_for_sources(db: Session, sources: list[str], date_from=None, date_to=None) -> dict:
    if not sources:
        return {}
    start, end = _sast_bounds(date_from, date_to)
    account_filters = [Account.campaign_source_identifier.in_(sources)]
    if start:
        account_filters.append(Account.created_at >= start)
    if end:
        account_filters.append(Account.created_at < end)

    registrations = db.query(
        Account.campaign_source_identifier,
        func.count(Account.id),
        func.count(case((Account.email_verified.is_(True), 1))),
    ).filter(*account_filters).group_by(Account.campaign_source_identifier).all()

    trials = db.query(
        Account.campaign_source_identifier,
        func.count(ReferralTrial.id),
        func.count(case((ReferralTrial.status == "active", 1))),
    ).join(ReferralTrial, ReferralTrial.account_id == Account.id).filter(
        *account_filters
    ).group_by(Account.campaign_source_identifier).all()

    paid_filters = [
        *account_filters,
        PaymentTransaction.status == "completed",
        PaymentTransaction.transaction_type == "initial",
        PaymentTransaction.subscription_id.isnot(None),
    ]
    paid = db.query(
        Account.campaign_source_identifier,
        func.count(func.distinct(Account.id)),
    ).join(PaymentTransaction, PaymentTransaction.account_id == Account.id).filter(
        *paid_filters
    ).group_by(Account.campaign_source_identifier).all()

    trial_paid = db.query(
        Account.campaign_source_identifier,
        func.count(func.distinct(Account.id)),
    ).join(ReferralTrial, ReferralTrial.account_id == Account.id).join(
        PaymentTransaction, PaymentTransaction.account_id == Account.id
    ).filter(
        *account_filters,
        PaymentTransaction.status == "completed",
        PaymentTransaction.transaction_type == "initial",
        PaymentTransaction.subscription_id.isnot(None),
    ).group_by(Account.campaign_source_identifier).all()

    revenue_filters = [
        Account.campaign_source_identifier.in_(sources),
        PaymentTransaction.status == "completed",
        PaymentTransaction.subscription_id.isnot(None),
        PaymentTransaction.transaction_type.in_(("initial", "renewal", "plan_change")),
    ]
    if start:
        revenue_filters.append(PaymentTransaction.completed_at >= start)
    if end:
        revenue_filters.append(PaymentTransaction.completed_at < end)
    revenue_rows = db.query(
        Account.campaign_source_identifier,
        PaymentTransaction.currency,
        func.coalesce(func.sum(PaymentTransaction.amount), 0),
    ).join(PaymentTransaction, PaymentTransaction.account_id == Account.id).filter(
        *revenue_filters
    ).group_by(Account.campaign_source_identifier, PaymentTransaction.currency).all()

    result = defaultdict(lambda: {
        "registrations": 0,
        "verified_signups": 0,
        "trials_issued": 0,
        "active_trials": 0,
        "paid_conversions": 0,
        "trial_paid_conversions": 0,
        "revenue_by_currency": {},
    })
    for source, total, verified in registrations:
        result[source]["registrations"] = int(total or 0)
        result[source]["verified_signups"] = int(verified or 0)
    for source, total, active in trials:
        result[source]["trials_issued"] = int(total or 0)
        result[source]["active_trials"] = int(active or 0)
    for source, total in paid:
        result[source]["paid_conversions"] = int(total or 0)
    for source, total in trial_paid:
        result[source]["trial_paid_conversions"] = int(total or 0)
    for source, currency, amount in revenue_rows:
        result[source]["revenue_by_currency"][currency] = str(amount or Decimal("0"))
    for source, values in result.items():
        registrations_count = values["registrations"]
        values["signup_to_paid_conversion_percent"] = (
            round(values["paid_conversions"] * 100 / registrations_count, 2)
            if registrations_count else 0
        )
        values["trial_to_paid_conversion_percent"] = (
            round(values["trial_paid_conversions"] * 100 / values["trials_issued"], 2)
            if values["trials_issued"] else 0
        )
    return dict(result)


def _campaign_data(row: CampaignReferralPass, metrics: dict | None = None) -> dict:
    metrics = metrics or {}
    now = now_sast()
    if not row.is_active:
        campaign_status = "paused"
    elif row.expires_at is not None and row.expires_at <= now:
        campaign_status = "expired"
    elif row.max_uses is not None and row.uses_count >= row.max_uses:
        campaign_status = "exhausted"
    else:
        campaign_status = "active"
    return {
        "id": str(row.id),
        "campaign_name": row.campaign_name,
        "pass_code": row.pass_code,
        "source_identifier": row.source_identifier,
        "trial_days": DEFAULT_TRIAL_DAYS,
        "is_active": row.is_active,
        "status": campaign_status,
        "max_uses": row.max_uses,
        "uses_count": row.uses_count,
        "remaining_uses": max(row.max_uses - row.uses_count, 0) if row.max_uses is not None else None,
        "expires_at": row.expires_at,
        "created_at": row.created_at,
        "updated_at": row.updated_at,
        "registrations": metrics.get("registrations", 0),
        "verified_signups": metrics.get("verified_signups", 0),
        "trials_issued": metrics.get("trials_issued", 0),
        "active_trials": metrics.get("active_trials", 0),
        "paid_conversions": metrics.get("paid_conversions", 0),
        "trial_paid_conversions": metrics.get("trial_paid_conversions", 0),
        "signup_to_paid_conversion_percent": metrics.get("signup_to_paid_conversion_percent", 0),
        "trial_to_paid_conversion_percent": metrics.get("trial_to_paid_conversion_percent", 0),
        "revenue_by_currency": metrics.get("revenue_by_currency", {}),
    }


def create_campaign(db: Session, payload, admin_id) -> dict:
    name = payload.campaign_name.strip()
    code = _clean_code(payload.pass_code)
    source = payload.source_identifier.strip()
    if not name or not code or not source:
        raise HTTPException(status_code=422, detail="Campaign name, pass code and source identifier are required.")
    if not 3 <= len(code) <= 30:
        raise HTTPException(status_code=422, detail="Pass code must contain between 3 and 30 letters or numbers.")
    if len(source) > 100:
        raise HTTPException(status_code=422, detail="Source identifier cannot exceed 100 characters.")
    if db.query(CreatorReferralCode.id).filter(func.upper(CreatorReferralCode.code) == code).first():
        raise HTTPException(status_code=409, detail="This pass code is already assigned to a creator.")
    row = CampaignReferralPass(
        id=uuid.uuid4(),
        campaign_name=name[:120],
        pass_code=code,
        source_identifier=source,
        trial_days=DEFAULT_TRIAL_DAYS,
        max_uses=payload.max_uses,
        expires_at=payload.expires_at,
        is_active=True,
    )
    db.add(row)
    _audit(db, admin_id, "admin.campaign.created", {
        "campaign_name": name[:120], "pass_code": code, "source_identifier": source,
    })
    try:
        db.commit()
        db.refresh(row)
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="The pass code or source identifier is already in use.")
    return _campaign_data(row)


def list_campaigns(db: Session, search: str | None, status: str | None,
                   date_from: date | None, date_to: date | None,
                   limit: int, offset: int) -> dict:
    _sast_bounds(date_from, date_to)
    query = db.query(CampaignReferralPass)
    if search:
        term = f"%{search.strip()}%"
        query = query.filter(
            CampaignReferralPass.campaign_name.ilike(term)
            | CampaignReferralPass.pass_code.ilike(term)
            | CampaignReferralPass.source_identifier.ilike(term)
        )
    now = now_sast()
    if status == "active":
        query = query.filter(
            CampaignReferralPass.is_active.is_(True),
            or_(CampaignReferralPass.expires_at.is_(None), CampaignReferralPass.expires_at > now),
            or_(CampaignReferralPass.max_uses.is_(None), CampaignReferralPass.uses_count < CampaignReferralPass.max_uses),
        )
    elif status == "paused":
        query = query.filter(CampaignReferralPass.is_active.is_(False))
    elif status == "expired":
        query = query.filter(
            CampaignReferralPass.is_active.is_(True),
            CampaignReferralPass.expires_at.isnot(None),
            CampaignReferralPass.expires_at <= now,
        )
    elif status == "exhausted":
        query = query.filter(
            CampaignReferralPass.is_active.is_(True),
            or_(CampaignReferralPass.expires_at.is_(None), CampaignReferralPass.expires_at > now),
            CampaignReferralPass.max_uses.isnot(None),
            CampaignReferralPass.uses_count >= CampaignReferralPass.max_uses,
        )
    total = query.count()
    rows = query.order_by(CampaignReferralPass.created_at.desc()).offset(offset).limit(limit).all()
    metrics = _metrics_for_sources(db, [row.source_identifier for row in rows], date_from, date_to)
    return {
        "total": total,
        "limit": limit,
        "offset": offset,
        "items": [_campaign_data(row, metrics.get(row.source_identifier)) for row in rows],
    }


def get_campaign(db: Session, campaign_id: uuid.UUID, date_from=None, date_to=None) -> dict:
    row = db.query(CampaignReferralPass).filter(CampaignReferralPass.id == campaign_id).first()
    if not row:
        raise HTTPException(status_code=404, detail="Campaign was not found.")
    metrics = _metrics_for_sources(db, [row.source_identifier], date_from, date_to).get(row.source_identifier, {})
    return {"campaign": _campaign_data(row, metrics), "metrics": metrics}


def update_campaign(db: Session, campaign_id: uuid.UUID, payload, admin_id) -> dict:
    row = db.query(CampaignReferralPass).filter(CampaignReferralPass.id == campaign_id).with_for_update().first()
    if not row:
        raise HTTPException(status_code=404, detail="Campaign was not found.")
    changes = {}
    if payload.campaign_name is not None:
        name = payload.campaign_name.strip()
        if not name:
            raise HTTPException(status_code=422, detail="campaign_name cannot be empty.")
        row.campaign_name = name[:120]
        changes["campaign_name"] = row.campaign_name
    if payload.trial_days is not None:
        # Kept in the request schema for older dashboard clients; trial
        # duration is fixed globally and promo passes are attribution-only.
        row.trial_days = DEFAULT_TRIAL_DAYS
        changes["trial_days"] = DEFAULT_TRIAL_DAYS
    if payload.max_uses is not None or payload.clear_max_uses:
        if payload.max_uses is not None and payload.max_uses < row.uses_count:
            raise HTTPException(status_code=422, detail="max_uses cannot be lower than uses_count.")
        row.max_uses = payload.max_uses
        changes["max_uses"] = row.max_uses
    if payload.expires_at is not None or payload.clear_expires_at:
        row.expires_at = payload.expires_at
        changes["expires_at"] = row.expires_at.isoformat() if row.expires_at else None
    _audit(db, admin_id, "admin.campaign.updated", {"campaign_id": str(row.id), "changes": changes})
    db.commit()
    db.refresh(row)
    return _campaign_data(row)


def set_campaign_status(db: Session, campaign_id: uuid.UUID, is_active: bool, admin_id) -> dict:
    row = db.query(CampaignReferralPass).filter(CampaignReferralPass.id == campaign_id).with_for_update().first()
    if not row:
        raise HTTPException(status_code=404, detail="Campaign was not found.")
    row.is_active = is_active
    _audit(db, admin_id, "admin.campaign.status_changed", {
        "campaign_id": str(row.id), "is_active": is_active,
    })
    db.commit()
    db.refresh(row)
    return _campaign_data(row)


def list_campaign_registrations(db: Session, campaign_id: uuid.UUID,
                                date_from: date | None, date_to: date | None,
                                limit: int, offset: int) -> dict:
    row = db.query(CampaignReferralPass).filter(CampaignReferralPass.id == campaign_id).first()
    if not row:
        raise HTTPException(status_code=404, detail="Campaign was not found.")
    start, end = _sast_bounds(date_from, date_to)
    paid_subquery = db.query(
        PaymentTransaction.account_id.label("account_id"),
        func.min(PaymentTransaction.completed_at).label("first_paid_at"),
        func.count(PaymentTransaction.id).label("paid_transactions"),
    ).filter(
        PaymentTransaction.status == "completed",
        PaymentTransaction.transaction_type == "initial",
        PaymentTransaction.subscription_id.isnot(None),
    ).group_by(PaymentTransaction.account_id).subquery()

    query = db.query(Account, ReferralTrial, paid_subquery.c.first_paid_at, paid_subquery.c.paid_transactions).outerjoin(
        ReferralTrial, ReferralTrial.account_id == Account.id
    ).outerjoin(paid_subquery, paid_subquery.c.account_id == Account.id).filter(
        Account.campaign_source_identifier == row.source_identifier
    )
    if start:
        query = query.filter(Account.created_at >= start)
    if end:
        query = query.filter(Account.created_at < end)
    total = query.count()
    rows = query.order_by(Account.created_at.desc()).offset(offset).limit(limit).all()
    items = [{
        "account_id": str(account.id),
        "email": account.email,
        "phone_number": account.phone_number,
        "account_status": account.status,
        "email_verified": account.email_verified,
        "registered_at": account.created_at,
        "trial": {
            "status": trial.status,
            "trial_days": trial.trial_days,
            "started_at": trial.started_at,
            "expires_at": trial.expires_at,
        } if trial else None,
        "has_paid_subscription": first_paid_at is not None,
        "first_paid_at": first_paid_at,
        "completed_initial_payments": int(paid_transactions or 0),
    } for account, trial, first_paid_at, paid_transactions in rows]
    return {"campaign_id": str(row.id), "total": total, "limit": limit, "offset": offset, "items": items}


def get_campaign_performance(db: Session, campaign_id: uuid.UUID,
                             date_from: date, date_to: date) -> dict:
    row = db.query(CampaignReferralPass).filter(CampaignReferralPass.id == campaign_id).first()
    if not row:
        raise HTTPException(status_code=404, detail="Campaign was not found.")
    if (date_to - date_from).days > 365:
        raise HTTPException(status_code=422, detail="Performance date range cannot exceed 366 days.")
    start, end = _sast_bounds(date_from, date_to)
    daily = defaultdict(lambda: {"registrations": 0, "trials_issued": 0, "paid_conversions": 0})
    registrations = db.query(
        func.date_trunc("day", Account.created_at), func.count(Account.id)
    ).filter(
        Account.campaign_source_identifier == row.source_identifier,
        Account.created_at >= start, Account.created_at < end,
    ).group_by(func.date_trunc("day", Account.created_at)).all()
    trials = db.query(
        func.date_trunc("day", ReferralTrial.created_at), func.count(ReferralTrial.id)
    ).join(Account, Account.id == ReferralTrial.account_id).filter(
        Account.campaign_source_identifier == row.source_identifier,
        ReferralTrial.created_at >= start, ReferralTrial.created_at < end,
    ).group_by(func.date_trunc("day", ReferralTrial.created_at)).all()
    first_paid_subquery = db.query(
        PaymentTransaction.account_id.label("account_id"),
        func.min(PaymentTransaction.completed_at).label("first_paid_at"),
    ).filter(
        PaymentTransaction.status == "completed",
        PaymentTransaction.transaction_type == "initial",
        PaymentTransaction.subscription_id.isnot(None),
    ).group_by(PaymentTransaction.account_id).subquery()
    paid = db.query(
        func.date_trunc("day", first_paid_subquery.c.first_paid_at),
        func.count(first_paid_subquery.c.account_id),
    ).join(Account, Account.id == first_paid_subquery.c.account_id).filter(
        Account.campaign_source_identifier == row.source_identifier,
        first_paid_subquery.c.first_paid_at >= start,
        first_paid_subquery.c.first_paid_at < end,
    ).group_by(func.date_trunc("day", first_paid_subquery.c.first_paid_at)).all()
    for day, count in registrations:
        daily[day.date().isoformat()]["registrations"] = int(count)
    for day, count in trials:
        daily[day.date().isoformat()]["trials_issued"] = int(count)
    for day, count in paid:
        daily[day.date().isoformat()]["paid_conversions"] = int(count)
    points = []
    cursor = date_from
    while cursor <= date_to:
        key = cursor.isoformat()
        points.append({"date": key, **daily[key]})
        cursor += timedelta(days=1)
    return {"campaign_id": str(row.id), "date_from": date_from, "date_to": date_to, "daily": points}


def get_campaign_overview(db: Session) -> dict:
    rows = db.query(CampaignReferralPass).order_by(CampaignReferralPass.created_at.desc()).all()
    metrics = _metrics_for_sources(db, [row.source_identifier for row in rows])
    revenue = defaultdict(lambda: Decimal("0"))
    totals = {
        "campaigns_total": len(rows),
        "campaigns_active": sum(1 for row in rows if _campaign_data(row)["status"] == "active"),
        "campaigns_paused": sum(1 for row in rows if _campaign_data(row)["status"] == "paused"),
        "campaigns_expired": sum(1 for row in rows if _campaign_data(row)["status"] == "expired"),
        "campaigns_exhausted": sum(1 for row in rows if _campaign_data(row)["status"] == "exhausted"),
        "registrations": 0,
        "verified_signups": 0,
        "trials_issued": 0,
        "active_trials": 0,
        "paid_conversions": 0,
        "trial_paid_conversions": 0,
    }
    for row in rows:
        item = metrics.get(row.source_identifier, {})
        for key in ("registrations", "verified_signups", "trials_issued", "active_trials", "paid_conversions", "trial_paid_conversions"):
            totals[key] += int(item.get(key, 0))
        for currency, amount in item.get("revenue_by_currency", {}).items():
            revenue[currency] += Decimal(amount)
    totals["signup_to_paid_conversion_percent"] = (
        round(totals["paid_conversions"] * 100 / totals["registrations"], 2)
        if totals["registrations"] else 0
    )
    totals["trial_to_paid_conversion_percent"] = (
        round(totals["trial_paid_conversions"] * 100 / totals["trials_issued"], 2)
        if totals["trials_issued"] else 0
    )
    return {
        "totals": totals,
        "revenue_by_currency": {currency: str(amount) for currency, amount in revenue.items()},
    }
