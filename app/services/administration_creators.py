import html
import logging
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.models.administration import AdminAuditLog
from app.models.identity import Account
from app.models.creator_program import (
    CreatorApplication,
    CreatorApplicationMarketingChannel,
    CreatorProfile,
    CreatorReferralCode,
    CreatorPayoutProfile,
)
from app.services.mailing_system.email_service import send_email
from app.services.creator_program import (
    approve_creator_application,
    reject_creator_application,
    normalize_code,
    creator_payout_details_data,
)

logger = logging.getLogger(__name__)


def _application_data(application: CreatorApplication, account: Account, channels: list) -> dict:
    return {
        "id": application.id,
        "account_id": account.id,
        "account_email": account.email,
        "account_phone_number": account.phone_number,
        "display_name": application.display_name,
        "promotion_description": application.promotion_description,
        "status": application.status,
        "created_at": application.created_at,
        "reviewed_at": application.reviewed_at,
        "review_notes": application.review_notes,
        "marketing_channels": [
            {
                "platform": channel.platform,
                "platform_username": channel.platform_username,
                "followers": channel.followers,
            }
            for channel in channels
        ],
    }


def list_creator_applications(
    db: Session,
    status: str = "pending",
    limit: int = 50,
    offset: int = 0,
) -> dict:
    query = (
        db.query(CreatorApplication, Account)
        .join(Account, Account.id == CreatorApplication.account_id)
        .filter(CreatorApplication.status == status)
    )
    total = query.count()
    rows = (
        query.order_by(CreatorApplication.created_at.desc())
        .offset(offset)
        .limit(limit)
        .all()
    )
    application_ids = [application.id for application, _ in rows]
    channels = []
    if application_ids:
        channels = (
            db.query(CreatorApplicationMarketingChannel)
            .filter(CreatorApplicationMarketingChannel.application_id.in_(application_ids))
            .order_by(CreatorApplicationMarketingChannel.platform.asc())
            .all()
        )

    channels_by_application = {}
    for channel in channels:
        channels_by_application.setdefault(channel.application_id, []).append(channel)

    return {
        "total": total,
        "items": [
            _application_data(
                application,
                account,
                channels_by_application.get(application.id, []),
            )
            for application, account in rows
        ],
    }


def get_creator_application(db: Session, application_id: UUID) -> dict:
    row = (
        db.query(CreatorApplication, Account)
        .join(Account, Account.id == CreatorApplication.account_id)
        .filter(CreatorApplication.id == application_id)
        .first()
    )
    if not row:
        raise HTTPException(status_code=404, detail="Creator application was not found.")

    application, account = row
    channels = (
        db.query(CreatorApplicationMarketingChannel)
        .filter(CreatorApplicationMarketingChannel.application_id == application.id)
        .order_by(CreatorApplicationMarketingChannel.platform.asc())
        .all()
    )
    return _application_data(application, account, channels)


def list_affiliates(
    db: Session,
    status: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> dict:
    count_query = db.query(CreatorProfile.id)
    if status:
        count_query = count_query.filter(CreatorProfile.status == status)
    total = count_query.count()

    creator_query = db.query(CreatorProfile.id)
    if status:
        creator_query = creator_query.filter(CreatorProfile.status == status)
    creator_ids = [
        row[0]
        for row in (
            creator_query
            .order_by(CreatorProfile.approved_at.desc())
            .offset(offset)
            .limit(limit)
            .all()
        )
    ]
    if not creator_ids:
        return {"total": total, "items": []}

    rows = (
        db.query(CreatorProfile, Account, CreatorReferralCode, CreatorPayoutProfile)
        .join(Account, Account.id == CreatorProfile.account_id)
        .outerjoin(CreatorReferralCode, CreatorReferralCode.creator_id == CreatorProfile.id)
        .outerjoin(CreatorPayoutProfile, CreatorPayoutProfile.creator_id == CreatorProfile.id)
        .filter(CreatorProfile.id.in_(creator_ids))
        .order_by(CreatorProfile.approved_at.desc(), CreatorReferralCode.created_at.asc())
        .all()
    )

    affiliates_by_id = {}
    for creator, account, referral_code, payout_profile in rows:
        item = affiliates_by_id.setdefault(
            creator.id,
            {
                "id": creator.id,
                "account_id": account.id,
                "account_email": account.email,
                "account_phone_number": account.phone_number,
                "status": creator.status,
                "approved_at": creator.approved_at,
                "created_at": creator.created_at,
                "referral_codes": [],
                "payout": creator_payout_details_data(payout_profile),
            },
        )
        if referral_code:
            item["referral_codes"].append(
                {
                    "id": referral_code.id,
                    "code": referral_code.code,
                    "is_active": referral_code.is_active,
                    "created_at": referral_code.created_at,
                    "deactivated_at": referral_code.deactivated_at,
                }
            )

    return {"total": total, "items": list(affiliates_by_id.values())}


def approve_admin_creator_application(
    db: Session,
    application_id: UUID,
    admin_account_id: UUID,
) -> dict:
    try:
        # The creator service's reviewer_account_id references customer accounts,
        # not admin_accounts. Keep that field NULL and record the real admin actor
        # in the separate administrator audit log below.
        creator = approve_creator_application(
            db=db,
            application_id=application_id,
            reviewer_account_id=None,
        )
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail=str(exc))

    referral_row = (
        db.query(CreatorReferralCode.code)
        .filter(CreatorReferralCode.creator_id == creator.id)
        .order_by(CreatorReferralCode.created_at.desc())
        .first()
    )
    if not referral_row:
        db.rollback()
        raise HTTPException(status_code=500, detail="Affiliate referral code was not created.")

    generated_code = referral_row[0]
    db.add(AdminAuditLog(
        admin_account_id=admin_account_id,
        action="admin.creator_application.approved",
        details={
            "application_id": str(application_id),
            "creator_profile_id": str(creator.id),
            "creator_account_id": str(creator.account_id),
            "referral_code": generated_code,
        },
    ))
    db.commit()

    return {
        "application_id": application_id,
        "creator_profile_id": creator.id,
        "referral_code": generated_code,
    }


def reject_admin_creator_application(
    db: Session,
    application_id: UUID,
    review_notes: str,
    admin_account_id: UUID,
) -> None:
    try:
        # As above, this legacy reviewer column is a customer-account FK.
        reject_creator_application(
            db=db,
            application_id=application_id,
            reviewer_account_id=None,
            review_notes=review_notes,
        )
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail=str(exc))

    db.add(AdminAuditLog(
        admin_account_id=admin_account_id,
        action="admin.creator_application.rejected",
        details={
            "application_id": str(application_id),
            "review_notes": review_notes.strip(),
        },
    ))
    db.commit()

    # Notify the applicant only after the rejection has been committed. Email
    # delivery failures must never undo or obscure the administrator's decision.
    application = db.get(CreatorApplication, application_id)
    account = db.get(Account, application.account_id) if application else None
    if account and account.email:
        display_name = application.display_name or "there"
        reason_text = review_notes.strip()
        safe_name = html.escape(display_name)
        safe_reason = html.escape(reason_text)

        text_body = (
            f"Hi {display_name},\n\n"
            "Thank you for applying to the Lumina Creator Programme. "
            "After reviewing your application, we are unable to approve it at this time.\n\n"
            f"Review notes: {reason_text}\n\n"
            "If you have questions about this decision, please contact Lumina Support.\n\n"
            "Thank you,\nLumina"
        )
        html_body = (
            f"<p>Hi {safe_name},</p>"
            "<p>Thank you for applying to the Lumina Creator Programme. "
            "After reviewing your application, we are unable to approve it at this time.</p>"
            f"<p><strong>Review notes:</strong> {safe_reason}</p>"
            "<p>If you have questions about this decision, please contact Lumina Support.</p>"
            "<p>Thank you,<br>Lumina</p>"
        )
        try:
            send_email(
                recipient=account.email,
                subject="Update on your Lumina Creator Programme application",
                html_body=html_body,
                text_body=text_body,
            )
        except Exception:
            logger.exception(
                "Creator rejection email could not be sent for application %s",
                application_id,
            )
