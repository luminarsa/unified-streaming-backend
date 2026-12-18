import os
import secrets

from datetime import timedelta
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import select, func
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.core.timezone import now_sast

from app.models.commercial import Subscription
from app.models.referral_trial import ReferralTrial
from app.models.identity import (
    Account,
    Profile,
    RegisteredDevice,
    ProfileLockAuthorizationGrant,
)
from app.models.creator_program import (
    CreatorProfile,
    ReferralAttribution,
    CreatorCommissionLedger,
    CreatorAuditLog,
)
from app.services.profile_lock_pin_crypto import (
    encrypt_profile_lock_pin,
)
from app.utils.auth import (
    hash_password,
    verify_password,
    hash_token,
)


# =========================================================
# CONFIGURATION
# =========================================================

PROFILE_LOCK_GRANT_EXPIRY_MINUTES = 2
PROFILE_LOCK_OPERATION = "set_profile_lock"


def get_profile_lock_pin_pepper() -> str:
    """
    Get the secret pepper used when hashing profile-lock PINs.

    This must be configured in the environment.
    """

    pepper = os.getenv("PROFILE_LOCK_PIN_PEPPER")

    if not pepper:
        raise RuntimeError(
            "PROFILE_LOCK_PIN_PEPPER is missing from the environment."
        )

    return pepper


def hash_profile_lock_pin(pin: str) -> str:
    pepper = get_profile_lock_pin_pepper()
    return hash_password(f"{pepper}:{pin}")


def verify_profile_lock_pin_hash(pin: str, encoded_hash: str) -> bool:
    pepper = get_profile_lock_pin_pepper()
    return verify_password(f"{pepper}:{pin}", encoded_hash)


# =========================================================
# INTERNAL HELPERS
# =========================================================

def get_account_or_404(db: Session, account_id: UUID) -> Account:
    account = db.get(Account, account_id)

    if account is None:
        raise HTTPException(
            status_code=404,
            detail="Account not found.",
        )

    return account


def get_device_or_404(
    db: Session,
    account_id: UUID,
    device_id: UUID,
) -> RegisteredDevice:

    device = db.execute(
        select(RegisteredDevice).where(
            RegisteredDevice.id == device_id,
            RegisteredDevice.account_id == account_id,
        )
    ).scalar_one_or_none()

    if device is None:
        raise HTTPException(
            status_code=404,
            detail="Registered device not found.",
        )

    return device



# =========================================================
# DEVICE REGISTRATION
# =========================================================

def register_device(
    db: Session,
    account_id: UUID,
    device_installation_id: UUID,
    device_type: str,
) -> RegisteredDevice:
    """
    Register or identify a device installation.

    Trial-only accounts may register one device installation. The same
    installation can reconnect normally; a second installation is rejected.
    Paid subscription accounts retain their existing device allowance.
    """
    current_time = now_sast()

    # Lock the account row so concurrent registration requests cannot both
    # pass the one-device trial check.
    account = db.scalar(
        select(Account).where(Account.id == account_id).with_for_update()
    )
    if account is None:
        raise HTTPException(status_code=404, detail="Account not found.")

    active_trial = db.scalar(
        select(ReferralTrial).where(
            ReferralTrial.account_id == account_id,
            ReferralTrial.status == "active",
            ReferralTrial.started_at <= current_time,
            ReferralTrial.expires_at > current_time,
        )
    )

    active_paid_subscription = db.scalar(
        select(Subscription.id).where(
            Subscription.account_id == account_id,
            Subscription.status.in_(["active", "scheduled"]),
            (Subscription.current_period_start.is_(None)
             | (Subscription.current_period_start <= current_time)),
            (Subscription.current_period_end.is_(None)
             | (Subscription.current_period_end > current_time)),
        ).limit(1)
    )

    existing_device = db.scalar(
        select(RegisteredDevice).where(
            RegisteredDevice.account_id == account_id,
            RegisteredDevice.device_installation_id == device_installation_id,
        )
    )

    if active_trial and not active_paid_subscription and existing_device is None:
        registered_count = db.scalar(
            select(func.count(RegisteredDevice.id)).where(
                RegisteredDevice.account_id == account_id
            )
        ) or 0
        if registered_count >= 1:
            raise HTTPException(
                status_code=403,
                detail={
                    "code": "TRIAL_DEVICE_LIMIT_REACHED",
                    "message": (
                        "Your free trial allows one registered device. "
                        "Continue using your registered device or subscribe "
                        "to a paid plan to continue under your plan's access rules."
                    ),
                    "max_devices": 1,
                    "registered_devices": registered_count,
                    "action": "USE_REGISTERED_DEVICE_OR_SUBSCRIBE",
                },
            )

    statement = (
        insert(RegisteredDevice)
        .values(
            account_id=account_id,
            device_installation_id=device_installation_id,
            device_name="New device",
            device_type=device_type,
            is_name_confirmed=False,
            last_seen_at=current_time,
        )
        .on_conflict_do_update(
            index_elements=[
                RegisteredDevice.account_id,
                RegisteredDevice.device_installation_id,
            ],
            set_={
                "last_seen_at": current_time,
                "device_type": device_type,
                "updated_at": current_time,
            },
        )
        .returning(RegisteredDevice)
    )

    device = db.execute(statement).scalar_one()

    # A creator and a directly referred account registering the same installation
    # is a risk signal, not automatic proof of abuse. Check both sign-in orders.
    attributions_to_flag = []

    referred_attribution = db.query(ReferralAttribution).filter(
        ReferralAttribution.referred_account_id == account_id
    ).first()
    if referred_attribution:
        referring_creator = db.query(CreatorProfile).filter(
            CreatorProfile.id == referred_attribution.creator_id
        ).first()
        if referring_creator:
            creator_has_device = db.query(RegisteredDevice.id).filter(
                RegisteredDevice.account_id == referring_creator.account_id,
                RegisteredDevice.device_installation_id == device_installation_id,
            ).first()
            if creator_has_device:
                attributions_to_flag.append(referred_attribution)

    current_creator = db.query(CreatorProfile).filter(
        CreatorProfile.account_id == account_id
    ).first()
    if current_creator:
        creator_referrals = db.query(ReferralAttribution).filter(
            ReferralAttribution.creator_id == current_creator.id
        ).all()
        for referral in creator_referrals:
            referred_has_device = db.query(RegisteredDevice.id).filter(
                RegisteredDevice.account_id == referral.referred_account_id,
                RegisteredDevice.device_installation_id == device_installation_id,
            ).first()
            if referred_has_device:
                attributions_to_flag.append(referral)

    for flagged_attribution in attributions_to_flag:
        flagged_attribution.risk_flag = True
        flagged_attribution.risk_reason = "shared_creator_device"
        held_entries = db.query(CreatorCommissionLedger).filter(
            CreatorCommissionLedger.referred_account_id == flagged_attribution.referred_account_id,
            CreatorCommissionLedger.status == "available",
        ).all()
        for entry in held_entries:
            entry.status = "pending"

        db.add(CreatorAuditLog(
            creator_id=flagged_attribution.creator_id,
            account_id=flagged_attribution.referred_account_id,
            action="referral_shared_device_flagged",
            details={"referred_account_id": str(flagged_attribution.referred_account_id), "device_id": str(device.id)},
        ))

    db.commit()
    db.refresh(device)

    return device


# =========================================================
# LIST REGISTERED DEVICES
# =========================================================

def list_registered_devices(
    db: Session,
    account_id: UUID,
) -> list[RegisteredDevice]:

    devices = db.execute(
        select(RegisteredDevice)
        .where(RegisteredDevice.account_id == account_id)
        .order_by(RegisteredDevice.last_seen_at.desc())
    ).scalars().all()

    return list(devices)



# =========================================================
# RENAME DEVICE
# =========================================================

def rename_registered_device(
    db: Session,
    account_id: UUID,
    device_id: UUID,
    device_name: str,
) -> RegisteredDevice:

    device = get_device_or_404(
        db=db,
        account_id=account_id,
        device_id=device_id,
    )

    device_name = device_name.strip()

    if not device_name:
        raise HTTPException(
            status_code=422,
            detail="Device name cannot be empty.",
        )

    device.device_name = device_name
    device.is_name_confirmed = True
    device.updated_at = now_sast()

    db.commit()
    db.refresh(device)

    return device


# =========================================================
# DELETE DEVICE REGISTRATION
# =========================================================

def delete_registered_device(
    db: Session,
    account_id: UUID,
    device_id: UUID,
) -> None:

    device = get_device_or_404(
        db=db,
        account_id=account_id,
        device_id=device_id,
    )

    db.delete(device)
    db.commit()


# =========================================================
# CREATE PROFILE LOCK PIN
# =========================================================
def create_profile_lock_pin(
    db: Session,
    account_id: UUID,
    pin: str,
) -> Account:
    """
    Create the account-level Profile Lock PIN.

    Stores both:
    - A one-way hash for PIN verification.
    - An encrypted PIN for account-owner retrieval.
    """

    account = get_account_or_404(db, account_id)

    if account.profile_lock_pin_hash:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A Profile Lock PIN already exists. Use the change PIN operation.",
        )

    try:
        account.profile_lock_pin_hash = hash_profile_lock_pin(pin)

        account.profile_lock_pin_encrypted = encrypt_profile_lock_pin(pin)

        account.profile_lock_pin_updated_at = now_sast()

        db.commit()
        db.refresh(account)

        return account

    except Exception:
        db.rollback()
        raise


# =========================================================
# CHANGE PROFILE LOCK PIN
# =========================================================

def change_profile_lock_pin(
    db: Session,
    account_id: UUID,
    current_pin: str,
    new_pin: str,
) -> Account:

    account = get_account_or_404(db, account_id)

    if not account.profile_lock_pin_hash:
        raise HTTPException(
            status_code=409,
            detail="No Profile Lock PIN has been configured.",
        )

    if not verify_profile_lock_pin_hash(
        current_pin,
        account.profile_lock_pin_hash,
    ):
        raise HTTPException(
            status_code=401,
            detail="The current Profile Lock PIN is incorrect.",
        )

    account.profile_lock_pin_hash = hash_profile_lock_pin(new_pin)
    account.profile_lock_pin_updated_at = now_sast()

    db.commit()
    db.refresh(account)

    return account


# =========================================================
# VERIFY PROFILE LOCK PIN
# =========================================================

def verify_profile_lock_pin(
    db: Session,
    account_id: UUID,
    pin: str,
    device_id: UUID,
    operation: str,
) -> dict:
    """
    Verify the account PIN and issue a short-lived,
    single-use authorization grant for a specific device.
    """

    if operation != PROFILE_LOCK_OPERATION:
        raise HTTPException(
            status_code=400,
            detail="Unsupported Profile Lock operation.",
        )

    account = get_account_or_404(db, account_id)

    if not account.profile_lock_pin_hash:
        raise HTTPException(
            status_code=409,
            detail="A Profile Lock PIN has not been configured.",
        )

    device = get_device_or_404(
        db=db,
        account_id=account_id,
        device_id=device_id,
    )

    if not verify_profile_lock_pin_hash(
        pin,
        account.profile_lock_pin_hash,
    ):
        raise HTTPException(
            status_code=401,
            detail="Incorrect Profile Lock PIN.",
        )

    raw_grant = secrets.token_urlsafe(32)

    grant = ProfileLockAuthorizationGrant(
        account_id=account_id,
        device_id=device.id,
        grant_hash=hash_token(raw_grant),
        operation=operation,
        expires_at=now_sast() + timedelta(
            minutes=PROFILE_LOCK_GRANT_EXPIRY_MINUTES
        ),
    )

    db.add(grant)
    db.commit()

    return {
        "authorization_grant": raw_grant,
        "expires_in_seconds": (
            PROFILE_LOCK_GRANT_EXPIRY_MINUTES * 60
        ),
    }


# =========================================================
# SET OR REMOVE DEVICE PROFILE LOCK
# =========================================================

def set_device_profile_lock(
    db: Session,
    account_id: UUID,
    device_id: UUID,
    profile_id: UUID | None,
    authorization_grant: str,
) -> RegisteredDevice:
    """
    Set or remove a device's assigned profile.

    A valid authorization grant is required for both operations.

    The grant is locked and consumed in the same transaction
    that updates the device.
    """

    try:
        device = get_device_or_404(
            db=db,
            account_id=account_id,
            device_id=device_id,
        )

        grant = db.execute(
            select(ProfileLockAuthorizationGrant)
            .where(
                ProfileLockAuthorizationGrant.account_id == account_id,
                ProfileLockAuthorizationGrant.device_id == device_id,
                ProfileLockAuthorizationGrant.grant_hash == hash_token(
                    authorization_grant
                ),
                ProfileLockAuthorizationGrant.operation == PROFILE_LOCK_OPERATION,
                ProfileLockAuthorizationGrant.used_at.is_(None),
                ProfileLockAuthorizationGrant.expires_at > now_sast(),
            )
            .with_for_update()
        ).scalar_one_or_none()

        if grant is None:
            raise HTTPException(
                status_code=403,
                detail="Invalid, expired, or already-used authorization grant.",
            )

        if profile_id is not None:
            profile = db.execute(
                select(Profile).where(
                    Profile.id == profile_id,
                    Profile.account_id == account_id,
                )
            ).scalar_one_or_none()

            if profile is None:
                raise HTTPException(
                    status_code=404,
                    detail="The selected profile does not belong to this account.",
                )

        grant.used_at = now_sast()
        device.locked_profile_id = profile_id
        device.updated_at = now_sast()

        db.commit()
        db.refresh(device)

        return device

    except Exception:
        db.rollback()
        raise
