from fastapi import APIRouter

from app.api.v1.auth import router as auth_router
from app.api.v1 import devices
from app.api.v1.account import router as account_router
from app.api.v1.platforms_administration import router as platforms_administration_router
from app.api.v1.platform_management_admin import router as platform_management_admin_router
from app.api.v1.platform_content import router as platform_content_router
from app.api.v1.platforms import router as platforms_router
from app.api.v1.telemetry import router as telemetry_router
from app.api.v1.subscriptions import router as subscriptions_router
from app.api.v1.recommendations import router as recommendations_router
from app.api.v1.cache_refresh import router as cache_refresh_router
from app.api.v1.slider_configuration import router as slider_configuration_router
from app.api.v1.card2crypto import router as card2crypto_router
from app.api.v1.onevoucher import router as onevoucher_router
from app.api.v1.creators import router as creators_router
from app.api.v1.administration_auth import router as administration_auth_router
from app.api.v1.administration_dashboard import router as administration_dashboard_router
from app.api.v1.administration_creators import router as administration_creators_router
from app.api.v1.administration_accounts import router as administration_accounts_router
from app.api.v1.administration_affiliate_management import router as administration_affiliate_management_router
from app.api.v1.administration_onevoucher import router as administration_onevoucher_router
from app.api.v1.administration_plans import router as administration_plans_router
from app.api.v1.administration_email import router as administration_email_router
from app.api.v1.administration_referral_passes import router as administration_referral_passes_router
from app.api.v1.administration_campaigns import router as administration_campaigns_router

api_router = APIRouter()

api_router.include_router(platform_content_router)
api_router.include_router(platforms_administration_router)
api_router.include_router(slider_configuration_router)
api_router.include_router(platform_management_admin_router)
api_router.include_router(platforms_router)
api_router.include_router(auth_router)
api_router.include_router(administration_auth_router)
api_router.include_router(administration_dashboard_router)
api_router.include_router(administration_creators_router)
api_router.include_router(administration_accounts_router)
api_router.include_router(administration_affiliate_management_router)
api_router.include_router(administration_onevoucher_router)
api_router.include_router(administration_plans_router)
api_router.include_router(administration_email_router)
api_router.include_router(administration_referral_passes_router)
api_router.include_router(administration_campaigns_router)
api_router.include_router(account_router)
api_router.include_router(
    devices.router,
    prefix="/devices",
    tags=["Devices"],
)
api_router.include_router(telemetry_router)
api_router.include_router(recommendations_router)
api_router.include_router(subscriptions_router)
api_router.include_router(card2crypto_router)
api_router.include_router(onevoucher_router)
api_router.include_router(cache_refresh_router)
api_router.include_router(creators_router)
