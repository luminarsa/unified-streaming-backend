from decimal import Decimal, ROUND_HALF_UP
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.commercial import Plan, PlanEntitlement, PlanFeature
from app.models.platform_config import StreamingPlatform
from app.schemas.admin_plans import AdminPlanUpdateRequest


def _plan_response(db: Session, plan: Plan) -> dict:
    display_price = (
        Decimal(str(plan.price_minor)) / Decimal("1000")
    ).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

    platforms = db.scalars(
        select(StreamingPlatform)
        .join(PlanEntitlement, PlanEntitlement.platform_id == StreamingPlatform.id)
        .where(PlanEntitlement.plan_id == plan.id)
        .order_by(StreamingPlatform.display_order, StreamingPlatform.name)
    ).all()

    features = db.scalars(
        select(PlanFeature)
        .where(PlanFeature.plan_id == plan.id)
        .order_by(PlanFeature.feature_code)
    ).all()

    return {
        "id": str(plan.id),
        "category": plan.category,
        "code": plan.code,
        "name": plan.name,
        "price_minor": str(plan.price_minor),
        "price_zar": f"R{display_price:.2f}",
        "currency": plan.currency,
        "paypal_price": str(plan.paypal_price) if plan.paypal_price is not None else None,
        "paypal_currency": plan.paypal_currency,
        "billing_interval": plan.billing_interval,
        "max_simultaneous_streams": plan.max_simultaneous_streams,
        "is_active": plan.is_active,
        "created_at": plan.created_at.isoformat() if plan.created_at else None,
        "platforms": [
            {
                "id": str(item.id),
                "name": item.name,
                "slug": item.slug,
                "logo": item.logo_url,
                "supports_movies": item.supports_movies,
                "supports_tv_shows": item.supports_tv_shows,
                "supports_live_tv": item.supports_live_tv,
            }
            for item in platforms
        ],
        "features": [
            {"feature_code": item.feature_code, "is_enabled": item.is_enabled}
            for item in features
        ],
    }


def list_admin_plans(db: Session) -> list[dict]:
    plans = db.scalars(
        select(Plan).order_by(Plan.created_at.desc(), Plan.name)
    ).all()
    return [_plan_response(db, plan) for plan in plans]


def get_admin_plan(db: Session, plan_id: UUID) -> dict:
    plan = db.get(Plan, plan_id)
    if plan is None:
        raise HTTPException(status_code=404, detail="Plan not found.")
    return _plan_response(db, plan)


def update_admin_plan(
    db: Session, plan_id: UUID, payload: AdminPlanUpdateRequest
) -> dict:
    plan = db.get(Plan, plan_id)
    if plan is None:
        raise HTTPException(status_code=404, detail="Plan not found.")

    changes = payload.model_dump(exclude_unset=True)
    entitlements = changes.pop("entitlements", None)

    # Required database fields cannot be cleared with null.
    required_fields = {
        "code", "name", "price_minor", "currency",
        "billing_interval", "max_simultaneous_streams",
    }
    for field in required_fields:
        if field in changes and changes[field] is None:
            raise HTTPException(
                status_code=422,
                detail=f"{field} cannot be null.",
            )

    if "code" in changes:
        changes["code"] = changes["code"].strip().upper()
        duplicate = db.scalar(
            select(Plan).where(
                Plan.code == changes["code"],
                Plan.id != plan.id,
            )
        )
        if duplicate:
            raise HTTPException(
                status_code=409,
                detail=f"A plan with code '{changes['code']}' already exists.",
            )

    if "name" in changes and changes["name"] is not None:
        changes["name"] = changes["name"].strip()
        if not changes["name"]:
            raise HTTPException(status_code=422, detail="Plan name cannot be empty.")

    if "category" in changes and changes["category"] is not None:
        changes["category"] = changes["category"].strip() or None

    if "currency" in changes and changes["currency"] is not None:
        changes["currency"] = changes["currency"].strip().upper()
        if changes["currency"] != "ZAR":
            raise HTTPException(status_code=422, detail="Plan currency must be ZAR.")

    if "paypal_currency" in changes and changes["paypal_currency"] is not None:
        changes["paypal_currency"] = changes["paypal_currency"].strip().upper()

    if entitlements is not None:
        if entitlements:
            platforms = db.scalars(
                select(StreamingPlatform).where(
                    StreamingPlatform.id.in_(entitlements),
                    StreamingPlatform.is_active.is_(True),
                )
            ).all()
            found_ids = {item.id for item in platforms}
            missing_ids = set(entitlements) - found_ids
            if missing_ids:
                raise HTTPException(
                    status_code=422,
                    detail={
                        "message": "Some platform IDs do not exist or are inactive.",
                        "platform_ids": [str(item) for item in missing_ids],
                    },
                )
        else:
            platforms = []

    try:
        for field, value in changes.items():
            setattr(plan, field, value)

        if entitlements is not None:
            db.query(PlanEntitlement).filter(
                PlanEntitlement.plan_id == plan.id
            ).delete(synchronize_session=False)
            for platform in platforms:
                db.add(
                    PlanEntitlement(
                        plan_id=plan.id,
                        platform_id=platform.id,
                    )
                )

        db.commit()
        db.refresh(plan)
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail="The plan could not be updated because of a database constraint.",
        ) from exc
    except Exception:
        db.rollback()
        raise

    return _plan_response(db, plan)


def set_admin_plan_status(db: Session, plan_id: UUID, is_active: bool) -> dict:
    plan = db.get(Plan, plan_id)
    if plan is None:
        raise HTTPException(status_code=404, detail="Plan not found.")

    plan.is_active = is_active
    try:
        db.commit()
        db.refresh(plan)
    except Exception:
        db.rollback()
        raise

    return _plan_response(db, plan)
