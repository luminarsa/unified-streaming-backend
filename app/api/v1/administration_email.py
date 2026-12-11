import logging

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy.orm import Session

from app.api.v1.administration_dependencies import get_current_admin
from app.db.session import get_db
from app.models.administration import AdminAuditLog
from app.schemas.administration_email import AdminSendEmailRequest
from app.services.mailing_system.email_service import (
    EmailDeliveryError,
    list_email_senders,
    send_email,
)

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/admin/email",
    tags=["Administrator - Email"],
)


@router.get("/senders")
def admin_list_email_senders(
    _auth_context: dict = Depends(get_current_admin),
):
    """List approved sender identities without exposing provider secrets."""
    return {
        "success": True,
        "items": list_email_senders(),
    }


@router.post("/send", status_code=status.HTTP_200_OK)
def admin_send_email(
    payload: AdminSendEmailRequest,
    request: Request,
    auth_context: dict = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    """Send one administrator-composed email through the configured Resend account."""

    sender = next(
        (
            item for item in list_email_senders()
            if item["handle"] == payload.sender_handle
        ),
        None,
    )
    if sender is None:
        raise HTTPException(status_code=422, detail="Unsupported sender identity.")
    if not sender["configured"]:
        raise HTTPException(
            status_code=503,
            detail=f"The {sender['label']} sender is not configured.",
        )

    try:
        send_email(
            recipient=payload.recipient,
            subject=payload.subject,
            html_body=payload.html_body,
            text_body=payload.text_body,
            sender_handle=payload.sender_handle,
        )
    except EmailDeliveryError as exc:
        logger.warning(
            "Admin email send failed for sender %s and recipient %s: %s",
            payload.sender_handle,
            payload.recipient,
            str(exc),
        )
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    lead_details = {
        "name": payload.lead_name,
        "social_platform": payload.social_platform,
        "social_handle": payload.social_handle,
        "follower_count": payload.follower_count,
        "notes": payload.lead_notes,
    }
    admin = auth_context["admin"]
    db.add(
        AdminAuditLog(
            admin_account_id=admin.id,
            action="admin.email.sent",
            ip_address=request.client.host if request.client else None,
            user_agent=request.headers.get("user-agent"),
            details={
                "sender_handle": payload.sender_handle,
                "sender_email": sender["email"],
                "recipient": payload.recipient,
                "subject": payload.subject,
                "lead": lead_details if any(value is not None for value in lead_details.values()) else None,
            },
        )
    )
    db.commit()

    return {
        "success": True,
        "message": "Email accepted by Resend.",
        "sender_handle": payload.sender_handle,
        "sender_email": sender["email"],
        "recipient": payload.recipient,
    }


@router.get("/history")
def admin_list_email_history(
    sender_handle: str | None = Query(default=None, max_length=40),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    _auth_context: dict = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    """Return send metadata only; message bodies and provider credentials are never stored."""

    query = db.query(AdminAuditLog).filter(
        AdminAuditLog.action == "admin.email.sent"
    )
    if sender_handle:
        allowed_handles = {
            "verification", "marketing", "creator_partnerships", "finance"
        }
        if sender_handle not in allowed_handles:
            raise HTTPException(status_code=422, detail="Unsupported sender handle.")
        query = query.filter(
            AdminAuditLog.details["sender_handle"].as_string() == sender_handle
        )

    total = query.count()
    rows = (
        query.order_by(AdminAuditLog.created_at.desc())
        .offset(offset)
        .limit(limit)
        .all()
    )

    return {
        "success": True,
        "total": total,
        "limit": limit,
        "offset": offset,
        "items": [
            {
                "id": row.id,
                "recipient": row.details.get("recipient"),
                "subject": row.details.get("subject"),
                "sender_handle": row.details.get("sender_handle"),
                "sender_email": row.details.get("sender_email"),
                "lead": row.details.get("lead"),
                "sent_at": row.created_at,
                "admin_account_id": row.admin_account_id,
            }
            for row in rows
        ],
    }
