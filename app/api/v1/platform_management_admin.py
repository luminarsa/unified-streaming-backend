from datetime import date, datetime
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.v1.administration_dependencies import get_current_admin
from app.db.session import get_db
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
    SliderCuratedTitle,
    SliderKeyword,
    SliderCollection,
    SliderCompany,
    SliderNetwork,
    SliderExcludedTitle,
)


router = APIRouter(
    prefix="/admin/platform-management",
    tags=["Admin Platform Management"],
    dependencies=[Depends(get_current_admin)],
)


def _json_value(value):
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    return value


def _serialize(record):
    return {
        column.name: _json_value(getattr(record, column.name))
        for column in record.__table__.columns
    }


def _platform_or_404(db: Session, platform_id: UUID):
    platform = db.get(StreamingPlatform, platform_id)
    if platform is None:
        raise HTTPException(status_code=404, detail="Platform not found.")
    return platform


# The legacy /platforms routes remain supported. This endpoint gives the
# dashboard one request for the complete configuration overview.
@router.get("/platforms/{platform_id}/overview")
def get_platform_management_overview(
    platform_id: UUID,
    db: Session = Depends(get_db),
):
    platform = _platform_or_404(db, platform_id)

    def rows(model, *conditions, order_by=None):
        query = select(model).where(*conditions)
        if order_by is not None:
            query = query.order_by(*order_by)
        return [_serialize(item) for item in db.scalars(query).all()]

    profile = db.scalar(
        select(PlatformProfile).where(PlatformProfile.platform_id == platform_id)
    )
    return {
        "platform": _serialize(platform),
        "profile": _serialize(profile) if profile else None,
        "providers": rows(
            PlatformProvider,
            PlatformProvider.platform_id == platform_id,
            order_by=(PlatformProvider.provider_kind, PlatformProvider.region_code),
        ),
        "companies": rows(
            PlatformCompany,
            PlatformCompany.platform_id == platform_id,
            order_by=(PlatformCompany.company_name,),
        ),
        "networks": rows(
            PlatformNetwork,
            PlatformNetwork.platform_id == platform_id,
            order_by=(PlatformNetwork.network_name,),
        ),
        "original_sources": rows(
            PlatformOriginalSource,
            PlatformOriginalSource.platform_id == platform_id,
            order_by=(PlatformOriginalSource.source_type, PlatformOriginalSource.name),
        ),
        "sliders": rows(
            SliderDefinition,
            SliderDefinition.platform_id == platform_id,
            order_by=(SliderDefinition.display_order, SliderDefinition.key),
        ),
        "navigation": rows(
            PlatformNavigationItem,
            PlatformNavigationItem.platform_id == platform_id,
            order_by=(PlatformNavigationItem.display_order, PlatformNavigationItem.key),
        ),
        "channels": rows(
            PlatformLiveChannel,
            PlatformLiveChannel.platform_id == platform_id,
            order_by=(PlatformLiveChannel.display_order, PlatformLiveChannel.name),
        ),
    }


# Strict field allow-lists keep generic admin CRUD from accepting arbitrary
# model attributes or changing ownership IDs.
RESOURCES = {
    "providers": {
        "model": PlatformProvider,
        "required": {"provider_kind", "external_id"},
        "fields": {"provider_kind", "external_id", "region_code", "is_primary", "source"},
    },
    "companies": {
        "model": PlatformCompany,
        "required": {"tmdb_company_id", "company_name"},
        "fields": {"tmdb_company_id", "company_name", "relation_type", "include_in_discovery", "confidence"},
    },
    "networks": {
        "model": PlatformNetwork,
        "required": {"tmdb_network_id", "network_name"},
        "fields": {"tmdb_network_id", "network_name", "include_in_discovery"},
    },
    "original-sources": {
        "model": PlatformOriginalSource,
        "required": {"source_type", "tmdb_id", "name"},
        "fields": {"source_type", "tmdb_id", "name", "media_type", "include_in_discovery", "confidence"},
    },
    "sliders": {
        "model": SliderDefinition,
        "required": {"key", "title", "strategy"},
        "fields": {"key", "title", "strategy", "media_scope", "genre_ids", "query_overrides", "display_order", "page_size", "enabled"},
    },
    "navigation": {
        "model": PlatformNavigationItem,
        "required": {"key", "label", "route"},
        "fields": {"key", "label", "route", "display_order", "enabled", "requires_feature"},
    },
    "channels": {
        "model": PlatformLiveChannel,
        "required": {"channel_key", "name"},
        "fields": {"channel_key", "name", "logo_url", "stream_url", "channel_number", "display_order", "category", "is_news_channel", "is_active", "metadata_json"},
    },
}


def _resource(resource: str):
    config = RESOURCES.get(resource)
    if config is None:
        raise HTTPException(status_code=404, detail="Unknown platform resource.")
    return config


def _validate_payload(config, payload: dict, *, creating: bool):
    if not isinstance(payload, dict):
        raise HTTPException(status_code=422, detail="A JSON object is required.")
    unknown = set(payload) - config["fields"]
    if unknown:
        raise HTTPException(
            status_code=422,
            detail=f"Unsupported fields: {', '.join(sorted(unknown))}.",
        )
    if creating:
        missing = config["required"] - set(payload)
        if missing:
            raise HTTPException(
                status_code=422,
                detail=f"Missing required fields: {', '.join(sorted(missing))}.",
            )
    if not creating and not payload:
        raise HTTPException(status_code=422, detail="At least one field must be supplied.")


@router.get("/platforms/{platform_id}/{resource}")
def list_platform_resource(
    platform_id: UUID,
    resource: str,
    db: Session = Depends(get_db),
):
    _platform_or_404(db, platform_id)
    config = _resource(resource)
    model = config["model"]
    query = select(model).where(model.platform_id == platform_id)
    if resource == "sliders":
        query = query.order_by(model.display_order, model.key)
    elif resource == "channels":
        query = query.order_by(model.display_order, model.name)
    elif resource == "companies":
        query = query.order_by(model.company_name)
    elif resource == "networks":
        query = query.order_by(model.network_name)
    elif resource == "original-sources":
        query = query.order_by(model.source_type, model.name)
    else:
        query = query.order_by(model.id)
    return [_serialize(item) for item in db.scalars(query).all()]


@router.post(
    "/platforms/{platform_id}/{resource}",
    status_code=status.HTTP_201_CREATED,
)
def create_platform_resource(
    platform_id: UUID,
    resource: str,
    payload: dict,
    db: Session = Depends(get_db),
):
    platform = _platform_or_404(db, platform_id)
    config = _resource(resource)
    _validate_payload(config, payload, creating=True)

    if resource == "channels" and not platform.supports_live_tv:
        raise HTTPException(status_code=400, detail="Live TV is not enabled for this platform.")
    if resource == "navigation" and payload.get("requires_feature") == "live_tv" and not platform.supports_live_tv:
        raise HTTPException(status_code=400, detail="This platform does not support Live TV.")
    if resource == "sliders" and payload.get("key") == "hero":
        existing = db.scalar(select(SliderDefinition).where(
            SliderDefinition.platform_id == platform_id,
            SliderDefinition.key == "hero",
        ))
        if existing is not None:
            raise HTTPException(status_code=409, detail="This platform already has a HERO slider.")

    values = dict(payload)
    values["platform_id"] = platform_id
    if resource in {"providers", "companies", "networks"}:
        values["platform_name"] = platform.name

    record = config["model"](**values)
    db.add(record)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="A matching configuration record already exists.")
    db.refresh(record)
    return _serialize(record)


@router.patch("/platforms/{platform_id}/{resource}/{record_id}")
def update_platform_resource(
    platform_id: UUID,
    resource: str,
    record_id: UUID,
    payload: dict,
    db: Session = Depends(get_db),
):
    platform = _platform_or_404(db, platform_id)
    config = _resource(resource)
    _validate_payload(config, payload, creating=False)
    model = config["model"]
    record = db.scalar(select(model).where(
        model.id == record_id,
        model.platform_id == platform_id,
    ))
    if record is None:
        raise HTTPException(status_code=404, detail="Platform configuration record not found.")

    if resource == "channels" and not platform.supports_live_tv:
        raise HTTPException(status_code=400, detail="Live TV is not enabled for this platform.")
    if resource == "navigation" and payload.get("requires_feature") == "live_tv" and not platform.supports_live_tv:
        raise HTTPException(status_code=400, detail="This platform does not support Live TV.")

    for field, value in payload.items():
        setattr(record, field, value)
    if resource in {"providers", "companies", "networks"}:
        record.platform_name = platform.name
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="A matching configuration record already exists.")
    db.refresh(record)
    return _serialize(record)


@router.delete("/platforms/{platform_id}/{resource}/{record_id}")
def delete_platform_resource(
    platform_id: UUID,
    resource: str,
    record_id: UUID,
    db: Session = Depends(get_db),
):
    _platform_or_404(db, platform_id)
    config = _resource(resource)
    model = config["model"]
    record = db.scalar(select(model).where(
        model.id == record_id,
        model.platform_id == platform_id,
    ))
    if record is None:
        raise HTTPException(status_code=404, detail="Platform configuration record not found.")
    db.delete(record)
    db.commit()
    return {"message": "Platform configuration record deleted.", "id": str(record_id)}


@router.patch("/sliders/{slider_id}/reorder")
def reorder_platform_slider(
    slider_id: UUID,
    payload: dict,
    db: Session = Depends(get_db),
):
    if set(payload) != {"display_order"} or not isinstance(payload["display_order"], int):
        raise HTTPException(status_code=422, detail="Supply an integer display_order.")
    slider = db.get(SliderDefinition, slider_id)
    if slider is None:
        raise HTTPException(status_code=404, detail="Slider not found.")
    slider.display_order = payload["display_order"]
    db.commit()
    db.refresh(slider)
    return _serialize(slider)


@router.patch("/platforms/{platform_id}")
def update_platform_management_details(
    platform_id: UUID,
    payload: dict,
    db: Session = Depends(get_db),
):
    platform = _platform_or_404(db, platform_id)
    allowed = {
        "name", "slug", "description", "logo_url", "icon",
        "supports_movies", "supports_tv_shows", "supports_live_tv",
        "display_order",
    }
    unknown = set(payload) - allowed
    if unknown or not payload:
        raise HTTPException(
            status_code=422,
            detail="Supply one or more supported platform fields only.",
        )
    for field, value in payload.items():
        setattr(platform, field, value)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="A platform with this name or slug already exists.")
    db.refresh(platform)
    return _serialize(platform)


@router.patch("/platforms/{platform_id}/status")
def set_platform_management_status(
    platform_id: UUID,
    payload: dict,
    db: Session = Depends(get_db),
):
    if set(payload) != {"is_active"} or not isinstance(payload["is_active"], bool):
        raise HTTPException(status_code=422, detail="Supply is_active as true or false.")
    platform = _platform_or_404(db, platform_id)
    platform.is_active = payload["is_active"]
    db.commit()
    db.refresh(platform)
    return _serialize(platform)


@router.get("/sliders/{slider_id}/configuration")
def get_complete_slider_configuration(
    slider_id: UUID,
    db: Session = Depends(get_db),
):
    slider = db.get(SliderDefinition, slider_id)
    if slider is None:
        raise HTTPException(status_code=404, detail="Slider not found.")

    def child_rows(model):
        query = select(model).where(model.slider_id == slider_id)
        if hasattr(model, "priority"):
            query = query.order_by(model.priority, model.created_at)
        else:
            query = query.order_by(model.created_at)
        return [_serialize(item) for item in db.scalars(query).all()]

    return {
        "slider": _serialize(slider),
        "curated_titles": child_rows(SliderCuratedTitle),
        "keywords": child_rows(SliderKeyword),
        "collections": child_rows(SliderCollection),
        "companies": child_rows(SliderCompany),
        "networks": child_rows(SliderNetwork),
        "excluded_titles": child_rows(SliderExcludedTitle),
    }


@router.delete("/sliders/{slider_id}")
def delete_platform_slider(
    slider_id: UUID,
    db: Session = Depends(get_db),
):
    slider = db.get(SliderDefinition, slider_id)
    if slider is None:
        raise HTTPException(status_code=404, detail="Slider not found.")
    slider_id_text = str(slider.id)
    db.delete(slider)
    db.commit()
    return {"message": "Slider and its slider-specific configuration deleted.", "slider_id": slider_id_text}
