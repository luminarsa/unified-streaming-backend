
import os
import hmac
import hashlib
import secrets
from datetime import timedelta, timezone
from datetime import timedelta
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import select, func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from fastapi import HTTPException, status
from app.models.identity import (
    Account,
    AuthSession,
    Profile,
    RegisteredDevice,
)
from app.models.email_verification import EmailVerification
from app.models.commercial import (
    Subscription,
    Plan,
)
from app.models.referral_trial import ReferralTrial
from app.core.timezone import SAST, now_sast

from app.utils.auth import (
    hash_password,
    hash_token,
    issue_access_token,
    verify_password,
    decode_access_token,
)

from app.services.mailing_system.email_service import send_email
from app.services.mailing_system.email_templates import registration_verification_email
from app.services.referral_trials import apply_registration_referral, activate_registration_trial
from app.services.mailing_system.account_notifications import send_trial_started_notification

# -------------------------------------------------
# EMAIL VERIFICATION SETTINGS
# -------------------------------------------------

VERIFICATION_CODE_LENGTH = 6
VERIFICATION_EXPIRY_MINUTES = 10
VERIFICATION_MAX_ATTEMPTS = 5
VERIFICATION_RESEND_COOLDOWN_SECONDS = 60

VERIFICATION_PURPOSE = "registration"

# -------------------------------------------------
# SOUTH AFRICAN TIMEZONE
# -------------------------------------------------


# -------------------------------------------------
# PASSWORD RESET SETTINGS
# -------------------------------------------------

PASSWORD_RESET_PURPOSE = "password_reset"

PASSWORD_RESET_CODE_LENGTH = 6
PASSWORD_RESET_EXPIRY_MINUTES = 10
PASSWORD_RESET_MAX_ATTEMPTS = 5
PASSWORD_RESET_RESEND_COOLDOWN_SECONDS = 60


# -------------------------------------------------
# VERIFICATION HELPERS
# -------------------------------------------------

def generate_verification_code() -> str:
    """Generate a cryptographically secure six-digit code."""

    return f"{secrets.randbelow(1000000):06d}"


def hash_verification_code(
    account_id: UUID,
    code: str,
    purpose: str = VERIFICATION_PURPOSE,
) -> str:
    """
    Hash a verification code using HMAC-SHA256.

    A dedicated secret is required because six-digit codes
    have a relatively small number of possible combinations.
    """

    secret = os.getenv("EMAIL_VERIFICATION_SECRET")

    if not secret:
        raise RuntimeError(
            "EMAIL_VERIFICATION_SECRET is not configured."
        )

    message = f"{account_id}:{purpose}:{code}"

    return hmac.new(
        secret.encode("utf-8"),
        message.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()



def send_registration_verification_email(
    email: str,
    code: str,
) -> None:
    """Build and send the registration verification email."""

    email_content = registration_verification_email(
        verification_code=code,
        platform_name="Lumina RSA",
        expiry_minutes=VERIFICATION_EXPIRY_MINUTES,
    )

    send_email(
        recipient=email,
        subject=email_content["subject"],
        html_body=email_content["html"],
        text_body=email_content["text"],
    )

# -------------------------------------------------
# PASSWORD RESET EMAIL
# -------------------------------------------------

def send_password_reset_email(
    email: str,
    code: str,
) -> None:
    """Send the password reset PIN to the account email."""

    subject = "Reset Your Lumina Password"

    html_body = f"""
    <html>
        <body style="font-family: Arial, sans-serif; color: #222;">
            <h2>Password Reset Request</h2>

            <p>
                We received a request to reset your Lumina password.
            </p>

            <p>Your password reset code is:</p>

            <h1 style="letter-spacing: 8px; color: #6C63FF;">
                {code}
            </h1>

            <p>
                This code expires in
                {PASSWORD_RESET_EXPIRY_MINUTES} minutes.
            </p>

            <p>
                If you did not request a password reset,
                you can safely ignore this email.
            </p>

            <p>Regards,<br> The Lumina RSA Team</p>
        </body>
    </html>
    """

    text_body = f"""
    Password Reset Request

    We received a request to reset your Lumina password.

    Your password reset code is: {code}

    This code expires in {PASSWORD_RESET_EXPIRY_MINUTES} minutes.

    If you did not request a password reset, ignore this email.

    The Lumina RSA Team
    """

    send_email(
        recipient=email,
        subject=subject,
        html_body=html_body,
        text_body=text_body,
    )

def create_registration_verification(
    db: Session,
    account: Account,
) -> str:
    """
    Create and store a new registration verification code.

    Returns the raw code only so it can be sent by email.
    """

    code = generate_verification_code()

    verification = EmailVerification(
        account_id=account.id,
        purpose=VERIFICATION_PURPOSE,
        code_hash=hash_verification_code(
            account_id=account.id,
            code=code,
        ),
        expires_at=now_sast() + timedelta(
            minutes=VERIFICATION_EXPIRY_MINUTES
        ),
        attempts=0,
    )

    db.add(verification)

    return code


# -------------------------------------------------
# ACCOUNT REGISTRATION
# -------------------------------------------------

def register_account(
    db: Session,
    email: str,
    password: str,
    phone_number: str,
    profile_name: str,
    avatar_key: str | None = None,
    is_kids_profile: bool = False,
    referral_code: str | None = None,
) -> dict:
    """
    Create a pending account and its primary profile.

    The account is NOT activated until email verification.
    """

    email = email.strip().lower()
    profile_name = profile_name.strip()

    if not profile_name:
        raise HTTPException(
            status_code=422,
            detail="Primary profile name is required.",
        )

    existing_account = db.scalar(
        select(Account).where(Account.email == email)
    )

    if existing_account:
        raise HTTPException(
            status_code=409,
            detail="Email is already registered.",
        )

    try:
        # -----------------------------------------
        # 1. Create pending account
        # -----------------------------------------

        account = Account(
            email=email,
            password_hash=hash_password(password),
            phone_number=phone_number,
            status="pending_verification",
            email_verified=False,
            email_verified_at=None,
            referral_code_used=referral_code,
        )

        db.add(account)
        db.flush()

        # Permanently bind the referral source and create a pending trial
        # only when the registration pass grants trial days.
        apply_registration_referral(
            db=db,
            account=account,
            referral_code=referral_code,
        )

        # -----------------------------------------
        # 2. Create primary profile
        # -----------------------------------------

        profile = Profile(
            account_id=account.id,
            name=profile_name,
            avatar_key=avatar_key,
            is_kids_profile=is_kids_profile,
        )

        db.add(profile)

        # -----------------------------------------
        # 3. Create verification record
        # -----------------------------------------

        verification_code = create_registration_verification(
            db=db,
            account=account,
        )

        # Persist account, profile and verification
        # before attempting external email delivery.

        db.commit()

    except IntegrityError:
        db.rollback()

        raise HTTPException(
            status_code=409,
            detail="An account with these details already exists.",
        )

    except Exception:
        db.rollback()
        raise

    # ---------------------------------------------
    # 4. Send verification email
    # ---------------------------------------------

    try:
        send_registration_verification_email(
            email=account.email,
            code=verification_code,
        )

    except Exception as exc:
        import traceback

        print("\n========== REGISTRATION EMAIL ERROR ==========")
        print("Error type:", type(exc).__name__)
        print("Error message:", str(exc))
        traceback.print_exc()
        print("==============================================\n")

        raise HTTPException(
            status_code=503,
            detail=(
                "Your account was created, but we could not "
                "send the verification email. Please request "
                "a new verification code."
            ),
        ) from exc

    return {
        "success": True,
        "message": "Registration successful. Please verify your email.",
        "email": account.email,
        "verification_required": True,
        "expires_in_minutes": VERIFICATION_EXPIRY_MINUTES,
    }


# -------------------------------------------------
# VERIFY REGISTRATION EMAIL
# -------------------------------------------------

def verify_registration_code(
    db: Session,
    email: str,
    verification_code: str,
) -> dict:
    """
    Verify the registration code and activate the account.

    Issues an ACCOUNT-LEVEL token only.
    No profile_id is included in the token.
    """

    email = email.strip().lower()
    current_time = now_sast()

    # ---------------------------------------------
    # 1. Find account
    # ---------------------------------------------

    account = db.scalar(
        select(Account).where(Account.email == email)
    )

    if account is None:
        raise HTTPException(
            status_code=404,
            detail="Account not found.",
        )

    if account.email_verified or account.status == "active":
        raise HTTPException(
            status_code=409,
            detail="This email address has already been verified.",
        )

    if account.status != "pending_verification":
        raise HTTPException(
            status_code=400,
            detail="This account cannot be verified.",
        )

    # ---------------------------------------------
    # 2. Find latest unused verification code
    # ---------------------------------------------

    verification = db.scalar(
        select(EmailVerification)
        .where(
            EmailVerification.account_id == account.id,
            EmailVerification.purpose == VERIFICATION_PURPOSE,
            EmailVerification.used_at.is_(None),
        )
        .order_by(EmailVerification.created_at.desc())
    )

    if verification is None:
        raise HTTPException(
            status_code=400,
            detail="No active verification code was found. Request a new code.",
        )

    # ---------------------------------------------
    # 3. Check expiration
    # ---------------------------------------------

    if verification.expires_at <= current_time:
        verification.used_at = current_time
        db.commit()

        raise HTTPException(
            status_code=400,
            detail="Verification code has expired. Request a new code.",
        )

    # ---------------------------------------------
    # 4. Check maximum attempts
    # ---------------------------------------------

    if verification.attempts >= VERIFICATION_MAX_ATTEMPTS:
        verification.used_at = current_time
        db.commit()

        raise HTTPException(
            status_code=429,
            detail="Maximum verification attempts exceeded. Request a new code.",
        )

    # Count this attempt before checking the code.
    verification.attempts += 1

    submitted_hash = hash_verification_code(
        account_id=account.id,
        code=verification_code,
    )

    if not hmac.compare_digest(
        submitted_hash,
        verification.code_hash,
    ):
        if verification.attempts >= VERIFICATION_MAX_ATTEMPTS:
            verification.used_at = current_time

        db.commit()

        raise HTTPException(
            status_code=400,
            detail="Invalid verification code.",
        )

    try:
        # -----------------------------------------
        # 5. Activate account
        # -----------------------------------------

        account.email_verified = True
        account.email_verified_at = current_time
        account.status = "active"

        # The trial clock begins only after successful email verification.
        activate_registration_trial(db, account.id)

        # Mark verification code as used.
        verification.used_at = current_time

        # -----------------------------------------
        # 6. Issue account-level access token
        # -----------------------------------------

        raw_token, token_hash_value, expires_at = issue_access_token(
            account_id=account.id,
        )

        session = AuthSession(
            account_id=account.id,
            token_hash=token_hash_value,
            active_profile_id=None,
            expires_at=expires_at,
            last_seen_at=current_time,
        )

        db.add(session)
        db.commit()

        # Trial notification is sent only after account verification and trial activation commit.
        send_trial_started_notification(db, account.id)

        return {
            "success": True,
            "message": "Email verified successfully. Your account is now active.",
            "access_token": raw_token,
            "token_type": "bearer",
            "expires_at": expires_at.isoformat(),
            "account_id": str(account.id),
            "profile_selection_required": True,
        }

    except Exception:
        db.rollback()
        raise


# -------------------------------------------------
# RESEND REGISTRATION VERIFICATION CODE
# -------------------------------------------------

def resend_registration_code(
    db: Session,
    email: str,
) -> dict:
    """Invalidate the previous code and send a new one."""

    email = email.strip().lower()
    current_time = now_sast()

    # ---------------------------------------------
    # 1. Find pending account
    # ---------------------------------------------

    account = db.scalar(
        select(Account).where(Account.email == email)
    )

    if account is None:
        raise HTTPException(
            status_code=404,
            detail="Account not found.",
        )

    if account.email_verified or account.status == "active":
        raise HTTPException(
            status_code=409,
            detail="This account has already been verified.",
        )

    if account.status != "pending_verification":
        raise HTTPException(
            status_code=400,
            detail="This account cannot request verification.",
        )

    # ---------------------------------------------
    # 2. Find previous unused code
    # ---------------------------------------------

    previous_verification = db.scalar(
        select(EmailVerification)
        .where(
            EmailVerification.account_id == account.id,
            EmailVerification.purpose == VERIFICATION_PURPOSE,
            EmailVerification.used_at.is_(None),
        )
        .order_by(EmailVerification.created_at.desc())
    )

    # ---------------------------------------------
    # 3. Enforce resend cooldown
    # ---------------------------------------------

    if previous_verification is not None:
        cooldown_end = (
            previous_verification.created_at.astimezone(SAST)
            + timedelta(seconds=VERIFICATION_RESEND_COOLDOWN_SECONDS)
        )

        if current_time < cooldown_end:
            remaining_seconds = int(
                (cooldown_end - current_time).total_seconds()
            )

            raise HTTPException(
                status_code=429,
                detail=f"Please wait {remaining_seconds} seconds before requesting another code.",
            )

    try:
        # -----------------------------------------
        # 4. Invalidate previous code
        # -----------------------------------------

        if previous_verification is not None:
            previous_verification.used_at = current_time

        # -----------------------------------------
        # 5. Create replacement code
        # -----------------------------------------

        new_code = create_registration_verification(
            db=db,
            account=account,
        )

        db.commit()

    except Exception:
        db.rollback()
        raise

    # ---------------------------------------------
    # 6. Send replacement email
    # ---------------------------------------------

    try:
        send_registration_verification_email(
            email=account.email,
            code=new_code,
        )

    except Exception as exc:
        import traceback

        print("\n========== RESEND EMAIL ERROR ==========")
        print("Error type:", type(exc).__name__)
        print("Error message:", str(exc))
        traceback.print_exc()
        print("========================================\n")

        raise HTTPException(
            status_code=503,
            detail="Could not send the verification email. Please try again later.",
        ) from exc

    return {
        "success": True,
        "message": "A new verification code has been sent to your email.",
        "expires_in_minutes": VERIFICATION_EXPIRY_MINUTES,
    }


# -------------------------------------------------
# LOGIN
# -------------------------------------------------

def login_account(
    db: Session,
    email: str,
    password: str,
) -> dict:

    email = email.strip().lower()

    account = db.scalar(
        select(Account).where(Account.email == email)
    )

    if (
        account is None
        or account.status != "active"
        or not account.email_verified
        or not verify_password(password, account.password_hash)
    ):
        raise HTTPException(
            status_code=401,
            detail="Invalid email or password.",
        )

    try:
        raw_token, token_hash_value, expires_at = issue_access_token(
            account_id=account.id,
        )

        session = AuthSession(
            account_id=account.id,
            token_hash=token_hash_value,
            active_profile_id=None,
            expires_at=expires_at,
            last_seen_at=now_sast(),
        )

        db.add(session)
        db.commit()

        return {
            "access_token": raw_token,
            "token_type": "bearer",
            "expires_at": expires_at.isoformat(),
        }

    except Exception:
        db.rollback()
        raise

# -------------------------------------------------
# REQUEST PASSWORD RESET
# -------------------------------------------------

def request_password_reset(
    db: Session,
    email: str,
) -> dict:
    """
    Generate and email a password reset PIN.

    Does not reveal whether an email address
    is registered with Lumina.
    """

    email = email.strip().lower()
    current_time = now_sast()

    # ---------------------------------------------
    # 1. Find account
    # ---------------------------------------------

    account = db.scalar(
        select(Account).where(
            Account.email == email
        )
    )

    # Return the same response for unknown,
    # inactive and unverified accounts.

    generic_response = {
        "success": True,
        "message": (
            "If an eligible account exists with that email, "
            "a password reset code will be sent."
        ),
        "expires_in_minutes": PASSWORD_RESET_EXPIRY_MINUTES,
    }

    if (
        account is None
        or account.status != "active"
        or not account.email_verified
    ):
        return generic_response

    # ---------------------------------------------
    # 2. Find previous password reset code
    # ---------------------------------------------

    previous_verification = db.scalar(
        select(EmailVerification)
        .where(
            EmailVerification.account_id == account.id,
            EmailVerification.purpose == PASSWORD_RESET_PURPOSE,
        )
        .order_by(
            EmailVerification.created_at.desc()
        )
    )

    # ---------------------------------------------
    # 3. Enforce resend cooldown
    # ---------------------------------------------

    if previous_verification is not None:

        cooldown_end = (
            previous_verification.created_at.astimezone(SAST)
            + timedelta(
                seconds=PASSWORD_RESET_RESEND_COOLDOWN_SECONDS
            )
        )

        if current_time < cooldown_end:
            return generic_response

    try:
        # -----------------------------------------
        # 4. Invalidate previous unused codes
        # -----------------------------------------

        previous_codes = db.scalars(
            select(EmailVerification).where(
                EmailVerification.account_id == account.id,
                EmailVerification.purpose == PASSWORD_RESET_PURPOSE,
                EmailVerification.used_at.is_(None),
            )
        ).all()

        for verification in previous_codes:
            verification.used_at = current_time.astimezone(SAST)

        # -----------------------------------------
        # 5. Generate new PIN
        # -----------------------------------------

        code = generate_verification_code()

        verification = EmailVerification(
            account_id=account.id,
            purpose=PASSWORD_RESET_PURPOSE,
            code_hash=hash_verification_code(
                account_id=account.id,
                code=code,
                purpose=PASSWORD_RESET_PURPOSE,
            ),
            expires_at=current_time.astimezone(SAST) + timedelta(
                minutes=PASSWORD_RESET_EXPIRY_MINUTES
            ),
            attempts=0,
        )

        db.add(verification)
        db.commit()

    except Exception:
        db.rollback()
        raise

    # ---------------------------------------------
    # 6. Send password reset email
    # ---------------------------------------------

    try:
        send_password_reset_email(
            email=account.email,
            code=code,
        )

    except Exception as exc:
        import traceback

        print("\n========== PASSWORD RESET EMAIL ERROR ==========")
        print("Error type:", type(exc).__name__)
        print("Error message:", str(exc))
        traceback.print_exc()
        print("================================================\n")

        raise HTTPException(
            status_code=503,
            detail="Could not send the password reset email. Please try again later.",
        ) from exc

    return generic_response


# -------------------------------------------------
# RESET ACCOUNT PASSWORD
# -------------------------------------------------

def reset_account_password(
    db: Session,
    email: str,
    verification_code: str,
    new_password: str,
) -> dict:

    email = email.strip().lower()
    verification_code = verification_code.strip()
    current_time = now_sast()

    try:
        # 1. Find account
        account = db.scalar(
            select(Account)
            .where(func.lower(Account.email) == email)
            .execution_options(populate_existing=True)
        )

        if (
            account is None
            or account.status != "active"
            or not account.email_verified
        ):
            raise HTTPException(
                status_code=400,
                detail="Invalid or expired password reset code.",
            )

        # 2. Find the newest unused reset code
        verification = db.scalar(
            select(EmailVerification)
            .where(
                EmailVerification.account_id == account.id,
                EmailVerification.purpose == PASSWORD_RESET_PURPOSE,
                EmailVerification.used_at.is_(None),
            )
            .order_by(EmailVerification.created_at.desc())
            .execution_options(populate_existing=True)
        )

        if verification is None:
            raise HTTPException(
                status_code=400,
                detail="Invalid or expired password reset code.",
            )

        # 3. Check expiry
        expires_at = verification.expires_at

        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=timezone.utc)

        if expires_at <= current_time:
            verification.used_at = current_time
            db.commit()

            raise HTTPException(
                status_code=400,
                detail="Password reset code has expired. Request a new code.",
            )

        # 4. Check maximum attempts
        if verification.attempts >= PASSWORD_RESET_MAX_ATTEMPTS:
            verification.used_at = current_time
            db.commit()

            raise HTTPException(
                status_code=429,
                detail="Maximum password reset attempts exceeded. Request a new code.",
            )

        # 5. Verify PIN
        verification.attempts += 1

        submitted_hash = hash_verification_code(
            account_id=account.id,
            code=verification_code,
            purpose=PASSWORD_RESET_PURPOSE,
        )

        if not hmac.compare_digest(
            submitted_hash,
            verification.code_hash,
        ):
            if verification.attempts >= PASSWORD_RESET_MAX_ATTEMPTS:
                verification.used_at = current_time

            db.commit()

            raise HTTPException(
                status_code=400,
                detail="Invalid password reset code.",
            )

        # 6. Hash and update password
        account.password_hash = hash_password(new_password)

        # 7. Mark PIN as used
        verification.used_at = current_time

        # 8. Revoke existing sessions
        active_sessions = db.scalars(
            select(AuthSession).where(
                AuthSession.account_id == account.id,
                AuthSession.revoked_at.is_(None),
            )
        ).all()

        for session in active_sessions:
            session.revoked_at = current_time
            session.revoked_reason = "password_reset"

        # 9. Save everything
        db.commit()

        return {
            "success": True,
            "message": (
                "Your password has been reset successfully. "
                "Please sign in using your new password."
            ),
        }

    except HTTPException:
        raise

    except Exception:
        db.rollback()
        raise

def create_profile(
    db: Session,
    raw_token: str,
    name: str,
    avatar_url: str | None = None,
    is_kids_profile: bool = False,
) -> dict:
    """
    Create an additional profile for an authenticated account.

    Profile limits:
    - Minimum allowance: 5 profiles.
    - Plans allowing 5 or more simultaneous streams:
      profile limit matches simultaneous stream allowance.

    Requires an active subscription.
    """

    # ---------------------------------------------
    # 1. VALIDATE ACCESS TOKEN
    # ---------------------------------------------

    token_data = decode_access_token(
        db=db,
        raw_token=raw_token,
    )

    account_id = UUID(str(token_data["account_id"]))

    # ---------------------------------------------
    # 2. VALIDATE AUTHENTICATION SESSION
    # ---------------------------------------------

    current_time = now_sast()

    session = db.scalar(
        select(AuthSession).where(
            AuthSession.token_hash == hash_token(raw_token),
            AuthSession.account_id == account_id,
        )
    )

    if (
        session is None
        or session.revoked_at is not None
        or session.expires_at <= current_time
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Your session is no longer valid. Please sign in again.",
        )

    # ---------------------------------------------
    # 3. LOCK ACCOUNT TO PREVENT RACE CONDITIONS
    # ---------------------------------------------

    account = db.scalar(
        select(Account)
        .where(Account.id == account_id)
        .with_for_update()
    )

    if account is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Account not found.",
        )

    if account.status != "active":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Your account is not active.",
        )

    try:

        # -----------------------------------------
        # 4. FIND ACTIVE SUBSCRIPTION AND PLAN
        # -----------------------------------------

        active_trial = db.scalar(
            select(ReferralTrial).where(
                ReferralTrial.account_id == account_id,
                ReferralTrial.status == "active",
                ReferralTrial.started_at <= current_time,
                ReferralTrial.expires_at > current_time,
            )
        )

        subscription_data = db.execute(
            select(Subscription, Plan)
            .join(
                Plan,
                Plan.id == Subscription.plan_id,
            )
            .where(
                Subscription.account_id == account_id,
                Subscription.status == "active",
                (Subscription.current_period_start.is_(None)
                 | (Subscription.current_period_start <= current_time)),
                (Subscription.current_period_end.is_(None)
                 | (Subscription.current_period_end > current_time)),
                Plan.is_active.is_(True),
            )
            .order_by(
                Subscription.created_at.desc()
            )
        ).first()

        if subscription_data is None and active_trial is None:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={
                    "code": "ACTIVE_SUBSCRIPTION_REQUIRED",
                    "message": "An active subscription or free trial is required to create additional profiles.",
                },
            )

        # -----------------------------------------
        # 5. CALCULATE PROFILE LIMIT
        # -----------------------------------------

        if subscription_data is not None:
            subscription, plan = subscription_data
            max_profiles = max(
                5,
                plan.max_simultaneous_streams,
            )
        else:
            # Trial access retains the standard five-profile allowance.
            # Device registration independently enforces the one-device trial limit.
            max_profiles = 5

        # -----------------------------------------
        # 6. COUNT EXISTING PROFILES
        # -----------------------------------------

        current_profiles = db.scalar(
            select(func.count(Profile.id)).where(
                Profile.account_id == account_id,
            )
        ) or 0

        if current_profiles >= max_profiles:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={
                    "code": "PROFILE_LIMIT_REACHED",
                    "message": "You have reached the maximum number of profiles allowed by your subscription.",
                    "current_profiles": current_profiles,
                    "max_profiles": max_profiles,
                    "plan": plan.name,
                },
            )

        # -----------------------------------------
        # 7. CREATE PROFILE
        # -----------------------------------------

        profile = Profile(
            account_id=account_id,
            name=name,
            avatar_key=avatar_url,
            is_kids_profile=is_kids_profile,
            preferences={},
        )

        db.add(profile)
        db.commit()
        db.refresh(profile)

        # -----------------------------------------
        # 8. RETURN PROFILE INFORMATION
        # -----------------------------------------

        return {
            "success": True,
            "message": "Profile created successfully.",
            "data": {
                "id": profile.id,
                "account_id": profile.account_id,
                "name": profile.name,
                "avatar_url": profile.avatar_key,
                "is_kids_profile": profile.is_kids_profile,
                "created_at": profile.created_at,
            },
        }

    except HTTPException:
        db.rollback()
        raise

    except Exception:
        db.rollback()
        raise


# -------------------------------------------------
# PROFILE SELECTION
# -------------------------------------------------

def select_profile(
    db: Session,
    raw_token: str,
    profile_id: UUID,
    device_installation_id: UUID,
) -> dict:
    """
    Select a profile for the authenticated account.

    The installation must be registered to the account.

    If the device has a profile lock, only its assigned
    profile can be selected.
    """

    # ---------------------------------------------
    # 1. Validate account-level access token
    # ---------------------------------------------

    token_data = decode_access_token(
        db=db,
        raw_token=raw_token,
    )

    account_id = UUID(str(token_data["account_id"]))

    # ---------------------------------------------
    # 2. Validate the existing account session
    # ---------------------------------------------

    old_session = db.scalar(
        select(AuthSession).where(
            AuthSession.token_hash == hash_token(raw_token),
            AuthSession.account_id == account_id,
        )
    )

    if old_session is None or old_session.revoked_at is not None:
        raise HTTPException(
            status_code=401,
            detail="Your session is no longer valid.",
        )

    # ---------------------------------------------
    # 3. Find registered device
    # ---------------------------------------------

    device = db.scalar(
        select(RegisteredDevice).where(
            RegisteredDevice.account_id == account_id,
            RegisteredDevice.device_installation_id == device_installation_id,
        )
    )

    if device is None:
        raise HTTPException(
            status_code=404,
            detail={
                "code": "DEVICE_NOT_REGISTERED",
                "message": (
                    "This device is not registered to your account. "
                    "Register the device using POST /api/v1/devices/register "
                    "before selecting a profile."
                ),
                "action": "REGISTER_DEVICE",
            },
        )

    if not device.is_name_confirmed:
        raise HTTPException(
            status_code=403,
            detail={
                "code": "DEVICE_NAME_REQUIRED",
                "message": "Please provide a name for this device before selecting a profile.",
                "device_id": str(device.id),
            },
        )

    # ---------------------------------------------
    # 4. Enforce device profile lock
    # ---------------------------------------------

    if (
        device.locked_profile_id is not None
        and device.locked_profile_id != profile_id
    ):
        raise HTTPException(
            status_code=403,
            detail={
                "code": "DEVICE_PROFILE_LOCKED",
                "message": "This device is locked to another profile.",
                "locked_profile_id": str(device.locked_profile_id),
            },
        )

    # ---------------------------------------------
    # 5. Verify profile belongs to account
    # ---------------------------------------------

    profile = db.scalar(
        select(Profile).where(
            Profile.id == profile_id,
            Profile.account_id == account_id,
        )
    )

    if profile is None:
        raise HTTPException(
            status_code=404,
            detail="Profile not found for this account.",
        )

    try:
        # -----------------------------------------
        # 6. Issue profile-specific access token
        # -----------------------------------------

        new_token, new_token_hash, expires_at = issue_access_token(
            account_id=account_id,
            profile_id=profile.id,
        )

        new_session = AuthSession(
            account_id=account_id,
            token_hash=new_token_hash,
            active_profile_id=profile.id,
            expires_at=expires_at,
            last_seen_at=now_sast(),
        )

        # -----------------------------------------
        # 7. Revoke previous account-level session
        # -----------------------------------------

        old_session.revoked_at = now_sast()
        old_session.revoked_reason = "profile_selected"

        db.add(new_session)
        db.commit()

        return {
            "access_token": new_token,
            "token_type": "bearer",
            "expires_at": expires_at.isoformat(),
            "account_id": str(account_id),
            "profile_id": str(profile.id),
        }

    except Exception:
        db.rollback()
        raise
