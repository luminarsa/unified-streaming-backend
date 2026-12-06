from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.api.v1.administration_dependencies import get_current_admin
from app.db.session import get_db
from app.schemas.administration_creators import (
    AdminAffiliateListResponse,
    AdminApproveCreatorApplicationRequest,
    AdminCreatorApplicationItem,
    AdminCreatorApplicationListResponse,
    AdminCreatorApplicationReviewResponse,
    AdminRejectCreatorApplicationRequest,
)
from app.services.administration_creators import (
    approve_admin_creator_application,
    get_creator_application,
    list_affiliates,
    list_creator_applications,
    reject_admin_creator_application,
)


router = APIRouter(
    prefix="/admin/affiliates",
    tags=["Administrator - Affiliates"],
)


@router.get("", response_model=AdminAffiliateListResponse | AdminCreatorApplicationListResponse)
def admin_list_affiliates(
    status: Literal["pending", "approved", "suspended", "terminated"] | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    _auth_context: dict = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    # Pending applicants live in creator_applications, not creator_profiles.
    # Return one record type per request; never merge applicants with affiliates.
    if status == "pending":
        result = list_creator_applications(
            db=db, status="pending", limit=limit, offset=offset
        )
    else:
        result = list_affiliates(db=db, status=status, limit=limit, offset=offset)

    return {
        "success": True,
        "total": result["total"],
        "limit": limit,
        "offset": offset,
        "items": result["items"],
    }


@router.get("/applications", response_model=AdminCreatorApplicationListResponse)
def admin_list_creator_applications(
    status: Literal["pending", "approved", "rejected", "withdrawn"] = Query(default="pending"),
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    _auth_context: dict = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    result = list_creator_applications(db=db, status=status, limit=limit, offset=offset)
    return {
        "success": True,
        "total": result["total"],
        "limit": limit,
        "offset": offset,
        "items": result["items"],
    }


@router.get("/applications/{application_id}", response_model=AdminCreatorApplicationItem)
def admin_get_creator_application(
    application_id: UUID,
    _auth_context: dict = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    return get_creator_application(db=db, application_id=application_id)


@router.post(
    "/applications/{application_id}/approve",
    response_model=AdminCreatorApplicationReviewResponse,
)
def admin_approve_creator_application(
    application_id: UUID,
    payload: AdminApproveCreatorApplicationRequest,
    auth_context: dict = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    result = approve_admin_creator_application(
        db=db,
        application_id=application_id,
        referral_code=payload.referral_code,
        admin_account_id=auth_context["admin"].id,
    )
    return {
        "success": True,
        "message": "Creator application approved and the affiliate has been provisioned.",
        "application_id": application_id,
        "status": "approved",
        **result,
    }


@router.post(
    "/applications/{application_id}/reject",
    response_model=AdminCreatorApplicationReviewResponse,
)
def admin_reject_creator_application(
    application_id: UUID,
    payload: AdminRejectCreatorApplicationRequest,
    auth_context: dict = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    reject_admin_creator_application(
        db=db,
        application_id=application_id,
        review_notes=payload.review_notes,
        admin_account_id=auth_context["admin"].id,
    )
    return {
        "success": True,
        "message": "Creator application rejected.",
        "application_id": application_id,
        "status": "rejected",
    }
