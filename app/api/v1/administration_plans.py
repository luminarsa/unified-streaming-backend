from uuid import UUID

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.api.v1.administration_dependencies import get_current_admin
from app.db.session import get_db
from app.schemas.admin_plans import (
    AdminPlanStatusRequest,
    AdminPlanUpdateRequest,
)
from app.schemas.plans import PlanCreateRequest
from app.services.subscriptions import create_plan
from app.services.administration_plans import (
    get_admin_plan,
    list_admin_plans,
    set_admin_plan_status,
    update_admin_plan,
)


router = APIRouter(
    prefix="/admin/plans",
    tags=["Administrator - Plan Management"],
)


@router.get("")
def admin_list_plans(
    _auth_context: dict = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    plans = list_admin_plans(db)
    return {"success": True, "count": len(plans), "data": plans}


@router.get("/{plan_id}")
def admin_get_plan(
    plan_id: UUID,
    _auth_context: dict = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    return {"success": True, "data": get_admin_plan(db, plan_id)}


@router.post("", status_code=201)
def admin_create_plan(
    payload: PlanCreateRequest,
    _auth_context: dict = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    plan = create_plan(db=db, payload=payload)
    return {"success": True, "message": "Plan created successfully.", "data": plan}


@router.patch("/{plan_id}")
def admin_update_plan(
    plan_id: UUID,
    payload: AdminPlanUpdateRequest,
    _auth_context: dict = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    plan = update_admin_plan(db=db, plan_id=plan_id, payload=payload)
    return {"success": True, "message": "Plan updated successfully.", "data": plan}


@router.patch("/{plan_id}/status")
def admin_update_plan_status(
    plan_id: UUID,
    payload: AdminPlanStatusRequest,
    _auth_context: dict = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    plan = set_admin_plan_status(
        db=db, plan_id=plan_id, is_active=payload.is_active
    )
    return {
        "success": True,
        "message": "Plan activated successfully." if payload.is_active else "Plan deactivated successfully.",
        "data": plan,
    }
