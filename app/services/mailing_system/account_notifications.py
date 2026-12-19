import logging
from html import escape

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models.commercial import Plan, PlanEntitlement, Subscription
from app.models.identity import Account
from app.models.referral_trial import ReferralTrial
from app.services.mailing_system.email_service import send_email

logger = logging.getLogger(__name__)


def _format_date(value):
    if value is None:
        return 'Not available'
    return value.strftime('%d %B %Y, %H:%M SAST')


def send_trial_started_notification(db: Session, account_id) -> bool:
    account = db.query(Account).filter(Account.id == account_id).first()
    trial = db.query(ReferralTrial).filter(ReferralTrial.account_id == account_id, ReferralTrial.status == 'active').first()
    if not account or not account.email or not trial:
        logger.warning('Trial email skipped: account or active trial not found.')
        return False
    days = int(trial.trial_days or 3)
    start = _format_date(trial.started_at)
    expiry = _format_date(trial.expires_at)
    subject = 'Your ' + str(days) + '-Day Lumina TV Free Trial Has Started'
    html = '''<!doctype html><html><body style="margin:0;background:#f4f5f7;font-family:Arial,sans-serif;color:#20242c;padding:28px 14px;">
    <div style="max-width:560px;margin:auto;background:#fff;border:1px solid #e5e7eb;border-radius:14px;overflow:hidden;">
      <div style="background:#111827;color:#fff;padding:26px;text-align:center;"><h1 style="margin:0;">Welcome to Lumina TV</h1></div>
      <div style="padding:28px;"><h2>Your free trial is now active!</h2>
        <p>Thank you for joining Lumina TV. Your TRIAL_DAYS-day free trial has started, giving you time to explore Lumina and enjoy the streaming platforms included with your trial.</p>
        <p><strong>Trial started:</strong> TRIAL_START<br><strong>Trial expires:</strong> TRIAL_END<br><strong>Duration:</strong> TRIAL_DAYS days</p>
        <p>Sign in to Lumina TV and start exploring. We hope you enjoy your experience.</p><p>Welcome aboard,<br><strong>The Lumina TV Team</strong></p></div>
      <div style="padding:16px;text-align:center;background:#f9fafb;color:#6b7280;font-size:12px;">Automated account notification from Lumina TV.</div>
    </div></body></html>'''
    html = html.replace('TRIAL_DAYS', str(days)).replace('TRIAL_START', escape(start)).replace('TRIAL_END', escape(expiry))
    text_body = 'Welcome to Lumina TV! Your ' + str(days) + '-day free trial has started.\n\nTrial started: ' + start + '\nTrial expires: ' + expiry + '\nDuration: ' + str(days) + ' days\n\nSign in to Lumina TV and start exploring.\nThe Lumina TV Team'
    try:
        return send_email(account.email, subject, html, text_body)
    except Exception:
        logger.exception('Unable to send trial-started email to account %s.', account_id)
        return False


def send_subscription_confirmation_notification(db: Session, subscription_id) -> bool:
    row = db.query(Subscription, Account, Plan).join(Account, Account.id == Subscription.account_id).join(Plan, Plan.id == Subscription.plan_id).filter(Subscription.id == subscription_id).first()
    if not row:
        logger.warning('Subscription confirmation skipped: subscription not found.')
        return False
    subscription, account, plan = row
    platform_count = db.query(func.count(PlanEntitlement.platform_id)).filter(PlanEntitlement.plan_id == plan.id).scalar() or 0
    streams = int(plan.max_simultaneous_streams or 1)
    start = _format_date(subscription.current_period_start)
    expiry = _format_date(subscription.current_period_end)
    subject = 'Your Lumina TV Subscription Is Confirmed'
    plan_name = escape(plan.name or plan.code or 'Lumina subscription')
    html = '''<!doctype html><html><body style="margin:0;background:#f4f5f7;font-family:Arial,sans-serif;color:#20242c;padding:28px 14px;">
    <div style="max-width:560px;margin:auto;background:#fff;border:1px solid #e5e7eb;border-radius:14px;overflow:hidden;">
      <div style="background:#111827;color:#fff;padding:26px;text-align:center;"><h1 style="margin:0;">Lumina TV</h1></div>
      <div style="padding:28px;"><h2>Your subscription is confirmed!</h2>
        <p>Thank you for choosing Lumina TV. Your payment has been confirmed and your subscription details are below.</p>
        <div style="padding:18px;background:#f3f4f6;border-radius:10px;"><p><strong>Plan:</strong> PLAN_NAME<br><strong>Streaming platforms included:</strong> PLATFORM_COUNT<br><strong>Subscription starts:</strong> PERIOD_START<br><strong>Subscription expires:</strong> PERIOD_END<br><strong>Maximum simultaneous streams/devices:</strong> STREAM_COUNT</p></div>
        <p>You can sign in to Lumina TV to start enjoying your subscription.</p><p>Thank you,<br><strong>The Lumina TV Team</strong></p></div>
      <div style="padding:16px;text-align:center;background:#f9fafb;color:#6b7280;font-size:12px;">Automated account notification from Lumina TV.</div>
    </div></body></html>'''
    html = html.replace('PLAN_NAME', plan_name).replace('PLATFORM_COUNT', str(int(platform_count))).replace('PERIOD_START', escape(start)).replace('PERIOD_END', escape(expiry)).replace('STREAM_COUNT', str(streams))
    text_body = 'Your Lumina TV subscription is confirmed!\n\nPlan: ' + str(plan.name or plan.code) + '\nStreaming platforms included: ' + str(int(platform_count)) + '\nSubscription starts: ' + start + '\nSubscription expires: ' + expiry + '\nMaximum simultaneous streams/devices: ' + str(streams) + '\n\nThank you for choosing Lumina TV.'
    try:
        return send_email(account.email, subject, html, text_body)
    except Exception:
        logger.exception('Unable to send subscription confirmation for subscription %s.', subscription_id)
        return False
