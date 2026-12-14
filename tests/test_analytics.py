from uuid import uuid4
from types import SimpleNamespace

import pytest
from sqlalchemy import func, select

from conftest import ADMIN_HEADERS
from downloadany_backend.models import AnalyticsEvent


pytestmark = pytest.mark.asyncio


@pytest.fixture(autouse=True)
def clear_web_limits():
    from downloadany_backend.analytics_routes import _web_hits
    _web_hits.clear()
    yield
    _web_hits.clear()


def event_payload(event_type: str = "app_open") -> dict:
    return {
        "event_id": str(uuid4()),
        "event_type": event_type,
        "device_id": str(uuid4()),
        "client_session_id": str(uuid4()),
        "app_version": "0.1.0",
        "platform": "Win32",
    }


async def test_anonymous_event_is_recorded_and_duplicate_is_idempotent(client, db):
    payload = event_payload("download_started") | {
        "media_id": "abc123",
        "media_title": "Example video",
        "media_url": "https://www.youtube.com/watch?v=abc123",
        "format_id": "__video_1080p__",
        "format_label": "1080p",
    }

    first = await client.post("/api/analytics/events", json=payload)
    duplicate = await client.post("/api/analytics/events", json=payload)

    assert first.status_code == 202
    assert duplicate.status_code == 202
    assert db.scalar(select(func.count()).select_from(AnalyticsEvent)) == 1
    row = db.scalar(select(AnalyticsEvent))
    assert row.user_id is None
    assert row.media_site == "www.youtube.com"
    assert row.media_title == "Example video"


async def test_event_rejects_unknown_type_and_invalid_media_url(client):
    unknown = event_payload("unknown")
    assert (await client.post("/api/analytics/events", json=unknown)).status_code == 422

    invalid_url = event_payload("parse_requested") | {"media_url": "file:///secret"}
    assert (await client.post("/api/analytics/events", json=invalid_url)).status_code == 422


async def test_analytics_overview_aggregates_events_without_sensitive_fields(client, db, admin_token):
    device_id = str(uuid4())
    session_id = str(uuid4())
    for event_type in ["app_open", "parse_requested", "download_started", "download_completed"]:
        payload = event_payload(event_type) | {
            "device_id": device_id,
            "client_session_id": session_id,
            "media_url": "https://www.youtube.com/watch?v=abc123",
        }
        assert (await client.post("/api/analytics/events", json=payload)).status_code == 202

    response = await client.get("/api/analytics/overview?days=7", headers=ADMIN_HEADERS)
    assert response.status_code == 200
    data = response.json()
    assert data["active_devices"]["value"] == 1
    assert data["parse_requests"]["value"] == 1
    assert data["downloads_completed"]["value"] == 1
    assert data["download_success_rate"]["value"] == 100.0
    assert len(data["daily"]) == 7
    assert len(data["recent_events"]) == 4
    assert "media_url" not in data["recent_events"][0]
    assert "ip_address" not in data["recent_events"][0]


async def test_analytics_overview_clamps_date_range(client, db, admin_token):
    response = await client.get("/api/analytics/overview?days=999", headers=ADMIN_HEADERS)
    assert response.status_code == 200
    assert response.json()["days"] == 90
    assert len(response.json()["daily"]) == 90


@pytest.mark.parametrize("event_type", [
    "page_view", "parse_client_only", "parse_blocked", "parse_cancelled",
    "download_clicked", "desktop_guide_viewed", "desktop_guide_clicked",
    "desktop_download_clicked", "login_succeeded", "signup_succeeded", "feedback_submitted",
])
async def test_web_events_preserve_source_and_strip_sensitive_media_data(client, db, admin_token, event_type):
    payload = event_payload(event_type) | {
        "platform": "web",
        "media_url": "https://www.xiaohongshu.com/explore/private?xsec_token=secret#fragment",
        "media_title": "private title",
    }
    assert (await client.post("/api/analytics/events", json=payload)).status_code == 202
    assert (await client.post("/api/analytics/events", json=payload)).status_code == 202
    assert db.scalar(select(func.count()).select_from(AnalyticsEvent)) == 1
    row = db.scalar(select(AnalyticsEvent))
    assert row.platform == "web"
    assert row.media_url == "https://www.xiaohongshu.com/"
    assert row.media_title is None
    overview = (await client.get("/api/analytics/overview", headers=ADMIN_HEADERS)).json()
    assert overview["recent_events"][0]["event_type"] == event_type
    assert overview["downloads_completed"]["value"] == 0


async def test_web_event_limit_rejects_before_database_insert_and_recovers(client, db, monkeypatch):
    from downloadany_backend import analytics_routes
    monkeypatch.setattr(analytics_routes, "WEB_EVENT_LIMIT", 2)
    clock = [100.0]
    monkeypatch.setattr(analytics_routes, "monotonic_time", SimpleNamespace(monotonic=lambda: clock[0]))
    for _ in range(2):
        assert (await client.post("/api/analytics/events", json=event_payload("page_view") | {"platform": "web"})).status_code == 202
    blocked = await client.post("/api/analytics/events", json=event_payload("page_view") | {"platform": "web"})
    assert blocked.status_code == 429
    assert db.scalar(select(func.count()).select_from(AnalyticsEvent)) == 2
    clock[0] += 60
    assert (await client.post("/api/analytics/events", json=event_payload("page_view") | {"platform": "web"})).status_code == 202


@pytest.mark.parametrize("event_type", [
    "screen_view", "dialog_opened", "setting_changed", "download_cancel_requested",
    "download_enqueue_failed", "login_succeeded", "signup_succeeded", "feedback_submitted", "parse_blocked",
    "convert_files_added",
    "convert_target_changed",
    "convert_batch_started",
    "convert_started",
    "convert_completed",
    "convert_failed",
    "convert_cancel_requested",
    "convert_cancelled",
    "convert_batch_finished",
    "compress_selected",
    "compress_quality_changed",
    "compress_preview_ready",
    "compress_preview_failed",
    "compress_save_started",
    "compress_completed",
    "compress_failed",
])
async def test_desktop_behavior_events_are_recorded_without_counting_download_completion(client, db, admin_token, event_type):
    payload = event_payload(event_type) | {"format_id": "history"}
    assert (await client.post("/api/analytics/events", json=payload)).status_code == 202
    assert (await client.post("/api/analytics/events", json=payload)).status_code == 202
    row = db.scalar(select(AnalyticsEvent))
    assert row.platform == "Win32"
    assert row.event_type == event_type
    assert row.format_id == "history"
    assert db.scalar(select(func.count()).select_from(AnalyticsEvent)) == 1
    overview = (await client.get("/api/analytics/overview", headers=ADMIN_HEADERS)).json()
    assert overview["downloads_completed"]["value"] == 0
