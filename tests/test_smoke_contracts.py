from uuid import uuid4

from app.schemas.platform import PlatformCreate, SliderCreate


def test_platform_create_contract():
    platform = PlatformCreate(
        name="Example Streaming",
        slug="example-streaming",
    )
    assert platform.name == "Example Streaming"
    assert platform.supports_movies is True
    assert platform.supports_live_tv is False


def test_slider_create_contract():
    slider = SliderCreate(
        platform_id=uuid4(),
        key="trending_now",
        title="Trending Now",
        strategy="trending",
    )
    assert slider.media_scope == "mixed"
    assert slider.page_size == 25
    assert slider.enabled is True
