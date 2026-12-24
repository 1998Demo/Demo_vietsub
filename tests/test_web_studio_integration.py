from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from core.web_studio_server import StudioBackendContext, create_web_studio_app


def test_web_studio_backend_api_and_static_bundle(tmp_path: Path) -> None:
    root = Path(r"d:\Demo98_Vietsub")
    dist_dir = root / "web_studio" / "dist"
    assert (dist_dir / "index.html").is_file(), "Web Studio chưa được build (thiếu web_studio/dist/index.html)"

    ctx = StudioBackendContext(root_dir=root)
    app = create_web_studio_app(ctx, dist_dir=dist_dir)
    client = TestClient(app)

    # 1. Health + Brand + Hardware Telemetry
    r_health = client.get("/api/health")
    assert r_health.status_code == 200
    h = r_health.json()
    assert h["ok"] is True
    assert "Demo98" in h["brand"]
    assert "Hikari" not in h["brand"]
    assert "hardware" in h and "cpu_cores" in h["hardware"]

    # 2. Projects & Checkpoints
    r_proj = client.get("/api/projects")
    assert r_proj.status_code == 200
    assert isinstance(r_proj.json()["projects"], list)

    r_cp = client.get("/api/pipeline/checkpoints")
    assert r_cp.status_code == 200
    assert isinstance(r_cp.json()["checkpoints"], list)

    # 3. Models + Vocabulary status
    r_mod = client.get("/api/models")
    assert r_mod.status_code == 200
    assert isinstance(r_mod.json()["models"], list)

    # 4. AI Status (NO raw API keys exposed!)
    r_ai = client.get("/api/ai/status")
    assert r_ai.status_code == 200
    ai_json = r_ai.json()
    assert "has_api_key" in ai_json
    assert "api_key" not in ai_json  # Bảo mật tuyệt đối: không bao giờ lộ raw API Key sang frontend!

    # 5. SPA index.html served cleanly & branded Demo98 VietSub
    r_idx = client.get("/")
    assert r_idx.status_code == 200
    assert "Demo98 VietSub" in r_idx.text
    assert "Hikari Tsukimi" not in r_idx.text

    # 6. WebSocket real-time sync
    with client.websocket_connect("/ws/studio") as ws:
        init_msg = ws.receive_json()
        assert init_msg["type"] == "pipeline_update"
        assert len(init_msg["data"]["stages"]) == 5
        ws.send_text("ping")
        pong = ws.receive_json()
        assert pong["type"] == "pong"
        assert "cpu_cores" in pong["data"]
