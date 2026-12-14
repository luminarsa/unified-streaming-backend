from datetime import datetime, timedelta, timezone
from app.core.timezone import now_sast

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models.identity import Account, Profile, AuthSession, RegisteredDevice
from app.models.commercial import Plan, PlanEntitlement, Subscription
from app.models.payment_transaction import PaymentTransaction
from app.models.creator_program import (
    CreatorApplication,
    CreatorApplicationMarketingChannel,
    CreatorProfile,
    CreatorReferralCode,
    CreatorCommissionLedger,
    CreatorPayoutBatch,
)
from app.models.administration import AdminAccount, AdminSession, AdminAuditLog
from app.models.platform_config import (
    StreamingPlatform,
    PlatformProfile,
    PlatformProvider,
    PlatformCompany,
    PlatformNetwork,
    PlatformOriginalSource,
    SliderDefinition,
    PlatformNavigationItem,
    PlatformLiveChannel,
)
from app.models.telemetry import (
    ViewingSession,
    ViewingEvent,
    WatchList,
    WatchProgress,
)


def _count(db: Session, model, *filters) -> int:
    query = db.query(func.count()).select_from(model)
    if filters:
        query = query.filter(*filters)
    return int(query.scalar() or 0)


def _distinct_count(db: Session, column, *filters) -> int:
    query = db.query(func.count(func.distinct(column)))
    if filters:
        query = query.filter(*filters)
    return int(query.scalar() or 0)


def get_admin_dashboard_home(db: Session, limit: int = 10) -> dict:
    """Return a platform-wide snapshot plus a small set of recent records."""
    now = now_sast()
    today_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    thirty_days_ago = now - timedelta(days=30)

    completed_revenue_usd = (
        db.query(func.coalesce(func.sum(PaymentTransaction.amount), 0))
        .filter(
            PaymentTransaction.status == "completed",
            PaymentTransaction.currency == "USD",
            PaymentTransaction.completed_at >= month_start,
        )
        .scalar()
    )
    lifetime_revenue_usd = (
        db.query(func.coalesce(func.sum(PaymentTransaction.amount), 0))
        .filter(
            PaymentTransaction.status == "completed",
            PaymentTransaction.currency == "USD",
        )
        .scalar()
    )
    available_commission_zar = (
        db.query(func.coalesce(func.sum(CreatorCommissionLedger.commission_amount_zar), 0))
        .filter(CreatorCommissionLedger.status == "available")
        .scalar()
    )

    active_platforms = StreamingPlatform.is_active.is_(True)
    enabled_original_sources = PlatformOriginalSource.include_in_discovery.is_(True)

    overview = {
        "accounts": {
            "total": _count(db, Account),
            "active": _count(db, Account, Account.status == "active"),
            "email_verified": _count(db, Account, Account.email_verified.is_(True)),
            "profiles": _count(db, Profile),
            "registered_devices": _count(db, RegisteredDevice),
            "recently_active_devices": _count(
                db, RegisteredDevice, RegisteredDevice.last_seen_at >= thirty_days_ago
            ),
            "active_customer_sessions": _count(
                db,
                AuthSession,
                AuthSession.revoked_at.is_(None),
                AuthSession.expires_at > now,
            ),
        },
        "platforms": {
            "total": _count(db, StreamingPlatform),
            "active": _count(db, StreamingPlatform, active_platforms),
            "inactive": _count(db, StreamingPlatform, StreamingPlatform.is_active.is_(False)),
            "enabled_platform_profiles": _count(
                db, PlatformProfile, PlatformProfile.enabled.is_(True)
            ),
            "disabled_platform_profiles": _count(
                db, PlatformProfile, PlatformProfile.enabled.is_(False)
            ),
            "sliders_total": _count(db, SliderDefinition),
            "sliders_enabled": _count(
                db, SliderDefinition, SliderDefinition.enabled.is_(True)
            ),
            "sliders_disabled": _count(
                db, SliderDefinition, SliderDefinition.enabled.is_(False)
            ),
            "provider_mappings": _count(db, PlatformProvider),
            "production_company_mappings": _count(db, PlatformCompany),
            "tv_network_mappings": _count(db, PlatformNetwork),
            "original_sources": _count(db, PlatformOriginalSource),
            "enabled_original_sources": _count(
                db, PlatformOriginalSource, enabled_original_sources
            ),
            "navigation_items": _count(db, PlatformNavigationItem),
            "live_channels": _count(db, PlatformLiveChannel),
            "active_live_channels": _count(
                db, PlatformLiveChannel, PlatformLiveChannel.is_active.is_(True)
            ),
        },
        "commercial": {
            "plans_total": _count(db, Plan),
            "plans_active": _count(db, Plan, Plan.is_active.is_(True)),
            "plans_inactive": _count(db, Plan, Plan.is_active.is_(False)),
            "platform_entitlements": _count(db, PlanEntitlement),
        },
        "subscriptions": {
            "total": _count(db, Subscription),
            "active": _count(db, Subscription, Subscription.status == "active"),
            "pending": _count(db, Subscription, Subscription.status == "pending"),
            "cancelled": _count(db, Subscription, Subscription.status == "cancelled"),
            "other_status": _count(
                db, Subscription, Subscription.status.notin_(("active", "pending", "cancelled"))
            ),
            "active_subscriber_accounts": _distinct_count(
                db, Subscription.account_id, Subscription.status == "active"
            ),
        },
        "payments": {
            "total_transactions": _count(db, PaymentTransaction),
            "pending": _count(db, PaymentTransaction, PaymentTransaction.status == "pending"),
            "processing": _count(db, PaymentTransaction, PaymentTransaction.status == "processing"),
            "failed": _count(db, PaymentTransaction, PaymentTransaction.status == "failed"),
            "completed_this_month": _count(
                db,
                PaymentTransaction,
                PaymentTransaction.status == "completed",
                PaymentTransaction.completed_at >= month_start,
            ),
            "revenue_usd_this_month": str(completed_revenue_usd or 0),
            "lifetime_revenue_usd": str(lifetime_revenue_usd or 0),
        },
        "usage": {
            "active_viewing_sessions": _count(
                db, ViewingSession, ViewingSession.status == "active"
            ),
            "viewing_sessions_today": _count(
                db, ViewingSession, ViewingSession.started_at >= today_start
            ),
            "viewing_events_today": _count(
                db, ViewingEvent, ViewingEvent.received_at >= today_start
            ),
            "watchlist_items": _count(db, WatchList),
            "watch_progress_records": _count(db, WatchProgress),
        },
        "administration": {
            "admin_accounts_total": _count(db, AdminAccount),
            "admin_accounts_active": _count(
                db, AdminAccount, AdminAccount.status == "active"
            ),
            "active_admin_sessions": _count(
                db,
                AdminSession,
                AdminSession.revoked_at.is_(None),
                AdminSession.expires_at > now,
            ),
        },
        "creators": {
            "applications_pending": _count(
                db, CreatorApplication, CreatorApplication.status == "pending"
            ),
            "applications_approved": _count(
                db, CreatorApplication, CreatorApplication.status == "approved"
            ),
            "approved": _count(db, CreatorProfile, CreatorProfile.status == "approved"),
            "suspended": _count(db, CreatorProfile, CreatorProfile.status == "suspended"),
            "active_referral_codes": _count(
                db, CreatorReferralCode, CreatorReferralCode.is_active.is_(True)
            ),
            "available_commission_zar": str(available_commission_zar or 0),
            "payout_batches_in_progress": _count(
                db, CreatorPayoutBatch, CreatorPayoutBatch.status.in_(("prepared", "exported"))
            ),
        },
    }

    recent_accounts = (
        db.query(Account)
        .order_by(Account.created_at.desc())
        .limit(limit)
        .all()
    )
    recent_accounts_data = [
        {
            "id": str(account.id),
            "email": account.email,
            "phone_number": account.phone_number,
            "status": account.status,
            "email_verified": account.email_verified,
            "created_at": account.created_at,
        }
        for account in recent_accounts
    ]

    recent_subscriptions = (
        db.query(Subscription, Account, Plan)
        .join(Account, Account.id == Subscription.account_id)
        .join(Plan, Plan.id == Subscription.plan_id)
        .order_by(Subscription.created_at.desc())
        .limit(limit)
        .all()
    )
    recent_subscriptions_data = [
        {
            "id": str(subscription.id),
            "account_id": str(account.id),
            "account_email": account.email,
            "plan_id": str(plan.id),
            "plan_code": plan.code,
            "plan_name": plan.name,
            "status": subscription.status,
            "provider": subscription.provider,
            "current_period_start": subscription.current_period_start,
            "current_period_end": subscription.current_period_end,
            "created_at": subscription.created_at,
        }
        for subscription, account, plan in recent_subscriptions
    ]

    recent_payments = (
        db.query(PaymentTransaction, Account)
        .join(Account, Account.id == PaymentTransaction.account_id)
        .order_by(PaymentTransaction.created_at.desc())
        .limit(limit)
        .all()
    )
    recent_payments_data = [
        {
            "id": str(payment.id),
            "account_id": str(account.id),
            "account_email": account.email,
            "provider": payment.provider,
            "transaction_type": payment.transaction_type,
            "amount": str(payment.amount),
            "currency": payment.currency,
            "status": payment.status,
            "created_at": payment.created_at,
            "completed_at": payment.completed_at,
        }
        for payment, account in recent_payments
    ]

    pending_applications = (
        db.query(CreatorApplication, Account)
        .join(Account, Account.id == CreatorApplication.account_id)
        .filter(CreatorApplication.status == "pending")
        .order_by(CreatorApplication.created_at.asc())
        .limit(limit)
        .all()
    )
    application_ids = [application.id for application, _ in pending_applications]
    channel_rows = []
    if application_ids:
        channel_rows = (
            db.query(CreatorApplicationMarketingChannel)
            .filter(CreatorApplicationMarketingChannel.application_id.in_(application_ids))
            .order_by(CreatorApplicationMarketingChannel.platform.asc())
            .all()
        )

    channels_by_application = {}
    for channel in channel_rows:
        channels_by_application.setdefault(str(channel.application_id), []).append(
            {
                "platform": channel.platform,
                "platform_username": channel.platform_username,
                "followers": channel.followers,
            }
        )

    pending_applications_data = [
        {
            "id": str(application.id),
            "account_id": str(account.id),
            "account_email": account.email,
            "display_name": application.display_name,
            "promotion_description": application.promotion_description,
            "status": application.status,
            "created_at": application.created_at,
            "marketing_channels": channels_by_application.get(str(application.id), []),
        }
        for application, account in pending_applications
    ]

    recent_admin_activity = (
        db.query(AdminAuditLog)
        .order_by(AdminAuditLog.created_at.desc())
        .limit(limit)
        .all()
    )
    recent_admin_activity_data = [
        {
            "id": str(entry.id),
            "admin_account_id": str(entry.admin_account_id) if entry.admin_account_id else None,
            "action": entry.action,
            "details": entry.details or {},
            "created_at": entry.created_at,
        }
        for entry in recent_admin_activity
    ]

    return {
        "generated_at": now,
        "overview": overview,
        "recent_accounts": recent_accounts_data,
        "recent_subscriptions": recent_subscriptions_data,
        "recent_payments": recent_payments_data,
        "pending_creator_applications": pending_applications_data,
        "recent_admin_activity": recent_admin_activity_data,
    }
