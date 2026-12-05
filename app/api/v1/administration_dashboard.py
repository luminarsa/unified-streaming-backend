from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.api.v1.administration_dependencies import get_current_admin
from app.db.session import get_db
from app.schemas.administration_dashboard import AdminDashboardHomeResponse
from app.services.administration_dashboard import get_admin_dashboard_home


router = APIRouter(
    prefix="/admin/dashboard",
    tags=["Administrator Dashboard"],
)


@router.get("/home", response_model=AdminDashboardHomeResponse)
def admin_dashboard_home(
    limit: int = Query(default=10, ge=1, le=50),
    _auth_context: dict = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    return {
        "success": True,
        **get_admin_dashboard_home(db=db, limit=limit),
    }
