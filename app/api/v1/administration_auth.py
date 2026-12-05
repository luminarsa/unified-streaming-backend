from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.schemas.administration import (
    AdminLoginRequest,
    AdminLoginResponse,
    AdminMeResponse,
    AdminLogoutResponse,
)
from app.services.administration_auth import login_admin, logout_admin
from app.api.v1.administration_dependencies import get_current_admin


router = APIRouter(
    prefix="/admin/auth",
    tags=["Administrator Authentication"],
)


def _request_ip(request: Request) -> str | None:
    return request.client.host if request.client else None


@router.post("/login", response_model=AdminLoginResponse)
def admin_login(
    payload: AdminLoginRequest,
    request: Request,
    db: Session = Depends(get_db),
):
    return login_admin(
        db=db,
        email=str(payload.email),
        password=payload.password,
        ip_address=_request_ip(request),
        user_agent=request.headers.get("user-agent"),
    )


@router.get("/me", response_model=AdminMeResponse)
def admin_me(
    auth_context: dict = Depends(get_current_admin),
):
    return {"admin": auth_context["admin"]}


@router.post("/logout", response_model=AdminLogoutResponse)
def admin_logout(
    request: Request,
    auth_context: dict = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    logout_admin(
        db=db,
        auth_context=auth_context,
        ip_address=_request_ip(request),
        user_agent=request.headers.get("user-agent"),
    )
    return {"success": True, "message": "Administrator session revoked."}
