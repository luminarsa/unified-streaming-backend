import logging

from fastapi import APIRouter, Depends, HTTPException, Request, status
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
