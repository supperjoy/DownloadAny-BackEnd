import pytest

from downloadany_backend.database import SessionLocal
from downloadany_backend.models import DesktopRelease, utcnow


pytestmark = pytest.mark.asyncio


async def test_desktop_update_returns_tauri_payload(client, monkeypatch):
    from downloadany_backend.config import get_settings

    monkeypatch.setattr(get_settings(), "update_cdn_base_url", "https://cdn.example.com/downloadany")
    with SessionLocal() as db:
        db.add(DesktopRelease(
            version="0.2.0",
            channel="stable",
            target="windows",
            arch="x86_64",
            artifact_path="desktop/0.2.0/setup.exe",
            signature="signed-value",
            notes="test release",
            rollout_percent=100,
            active=True,
            published_at=utcnow(),
        ))
        db.commit()

    response = await client.get(
        "/api/updates/desktop/windows/x86_64/0.1.0",
        headers={"X-DownloadAny-Device-Id": "device-a"},
    )
    # tauri-plugin-updater 的 server/dynamic 格式：端点已按 {target}/{arch} 解析平台，
    # 直接返回扁平的 url+signature
    assert response.status_code == 200
    payload = response.json()
    assert payload["version"] == "0.2.0"
    assert payload["url"] == "https://cdn.example.com/downloadany/desktop/0.2.0/setup.exe"
    assert payload["signature"] == "signed-value"
    assert payload["notes"] == "test release"


async def test_desktop_update_maps_darwin_alias(client, monkeypatch):
    # 登记侧用 target=macos，但插件 URL 里 {{target}} 发的是 darwin：
    # 不做别名映射则 `WHERE target='darwin'` 匹配不到 macos 记录，Mac 永远收不到更新
    from downloadany_backend.config import get_settings

    monkeypatch.setattr(get_settings(), "update_cdn_base_url", "https://cdn.example.com/downloadany")
    with SessionLocal() as db:
        db.add(DesktopRelease(
            version="0.2.0",
            channel="stable",
            target="macos",
            arch="aarch64",
            artifact_path="desktop/0.2.0/app.tar.gz",
            signature="mac-sig",
            rollout_percent=100,
            active=True,
            published_at=utcnow(),
        ))
        db.commit()

    response = await client.get("/api/updates/desktop/darwin/aarch64/0.1.0")
    assert response.status_code == 200
    assert response.json()["url"] == "https://cdn.example.com/downloadany/desktop/0.2.0/app.tar.gz"
    assert response.json()["signature"] == "mac-sig"


async def test_rollout_is_stable_and_minimum_version_bypasses_it(client, monkeypatch):
    from downloadany_backend.config import get_settings

    monkeypatch.setattr(get_settings(), "update_cdn_base_url", "https://cdn.example.com")
    with SessionLocal() as db:
        db.add(DesktopRelease(
            version="2.0.0",
            channel="stable",
            target="windows",
            arch="x86_64",
            artifact_path="setup.exe",
            signature="sig",
            rollout_percent=0,
            minimum_version="1.0.0",
            active=True,
            published_at=utcnow(),
        ))
        db.commit()

    old = await client.get("/api/updates/desktop/windows/x86_64/0.9.0")
    supported = await client.get("/api/updates/desktop/windows/x86_64/1.1.0")
    assert old.status_code == 200
    assert supported.status_code == 204


async def test_beta_channel_can_receive_beta_release(client, monkeypatch):
    from downloadany_backend.config import get_settings

    monkeypatch.setattr(get_settings(), "update_cdn_base_url", "https://cdn.example.com")
    with SessionLocal() as db:
        db.add(DesktopRelease(
            version="0.3.0b1",
            channel="beta",
            target="windows",
            arch="x86_64",
            artifact_path="beta.exe",
            signature="sig",
            rollout_percent=100,
            active=True,
            published_at=utcnow(),
        ))
        db.commit()

    stable = await client.get("/api/updates/desktop/windows/x86_64/0.2.0")
    beta = await client.get(
        "/api/updates/desktop/windows/x86_64/0.2.0",
        headers={"X-DownloadAny-Channel": "beta"},
    )
    assert stable.status_code == 204
    assert beta.status_code == 200


async def test_desktop_update_reports_forced_flag(client, monkeypatch):
    from downloadany_backend.config import get_settings

    monkeypatch.setattr(get_settings(), "update_cdn_base_url", "https://cdn.example.com")
    with SessionLocal() as db:
        db.add(DesktopRelease(
            version="0.4.0",
            channel="stable",
            target="windows",
            arch="x86_64",
            artifact_path="setup.exe",
            signature="sig",
            notes="security fix",
            rollout_percent=100,
            forced=True,
            active=True,
            published_at=utcnow(),
        ))
        db.commit()

    response = await client.get("/api/updates/desktop/windows/x86_64/0.3.0")
    assert response.status_code == 200
    assert response.json()["forced"] is True


async def test_desktop_update_forced_defaults_false(client, monkeypatch):
    from downloadany_backend.config import get_settings

    monkeypatch.setattr(get_settings(), "update_cdn_base_url", "https://cdn.example.com")
    with SessionLocal() as db:
        db.add(DesktopRelease(
            version="0.5.0",
            channel="stable",
            target="windows",
            arch="x86_64",
            artifact_path="setup.exe",
            signature="sig",
            rollout_percent=100,
            active=True,
            published_at=utcnow(),
        ))
        db.commit()

    response = await client.get("/api/updates/desktop/windows/x86_64/0.4.0")
    assert response.status_code == 200
    assert response.json()["forced"] is False


async def test_desktop_forced_toggled_via_admin_patch(client, monkeypatch):
    from downloadany_backend.config import get_settings

    monkeypatch.setattr(get_settings(), "update_cdn_base_url", "https://cdn.example.com")
    monkeypatch.setattr(get_settings(), "update_admin_token", "admin-secret-token")
    headers = {"Authorization": "Bearer admin-secret-token"}
    with SessionLocal() as db:
        release = DesktopRelease(
            version="0.6.0",
            channel="stable",
            target="windows",
            arch="x86_64",
            artifact_path="setup.exe",
            signature="sig",
            rollout_percent=100,
            forced=False,
            active=True,
            published_at=utcnow(),
        )
        db.add(release)
        db.commit()
        release_id = release.id

    # 先非强制
    before = await client.get("/api/updates/desktop/windows/x86_64/0.5.0")
    assert before.json()["forced"] is False

    # PATCH 打开强制
    patched = await client.patch(
        f"/api/updates/admin/desktop/{release_id}",
        json={"forced": True},
        headers=headers,
    )
    assert patched.status_code == 200
    assert patched.json()["forced"] is True

    after = await client.get("/api/updates/desktop/windows/x86_64/0.5.0")
    assert after.json()["forced"] is True
