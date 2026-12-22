from __future__ import annotations

import json
import os
import zipfile
from pathlib import Path

from core.audio_engine import AudioEngine
from core.config_manager import ConfigManager
from core.model_hub import ModelHubManager
from core.resource_manager import (
    RESOURCE_BADGES,
    ResourceUpdateManager,
    detect_hardware_profile,
    recommend_for_hardware,
)


def test_hardware_detection_and_heavy_model_warning():
    hw = detect_hardware_profile()
    assert hw.cpu_cores >= 1
    assert hw.os_name
    # Model requiring 99 GB VRAM must always produce a warning
    lvl, note = recommend_for_hardware(hw, min_ram_gb=8, min_vram_gb=99.0, est_size_mb=5000, profile_mode="balanced")
    assert lvl == "warning"
    assert "VRAM" in note


def test_real_project_inventory_and_seven_badges():
    assert len(RESOURCE_BADGES) == 7
    for k in ("installed", "downloading", "update_available", "checking", "error", "not_installed", "restart_required"):
        assert k in RESOURCE_BADGES

    cfg = ConfigManager()
    hub = ModelHubManager(cfg)
    mgr = ResourceUpdateManager(cfg, hub, audio_engine=AudioEngine())
    snap = mgr.scan_inventory()

    assert snap.app_version == "2.4.0"
    assert snap.source_files_count >= 30
    assert snap.config_files_count >= 4
    assert snap.total_models_detected >= 15
    assert snap.installed_models_count >= 0


def test_zip_update_preserves_user_data_and_supports_auto_and_manual_rollback(tmp_path: Path):
    # Create an isolated mini workspace for safe ZIP update + rollback testing
    ws = tmp_path / "app_root"
    (ws / "config").mkdir(parents=True)
    (ws / "data").mkdir(parents=True)
    (ws / "models").mkdir(parents=True)
    (ws / "config" / "version.json").write_text(json.dumps({"version": "2.4.0"}), encoding="utf-8")
    (ws / "config" / "providers.json").write_text(json.dumps({"translate": [], "tts": []}), encoding="utf-8")
    (ws / "config" / "models.json").write_text(json.dumps({"models": []}), encoding="utf-8")
    (ws / "module_a.py").write_text("VALUE = 1\n", encoding="utf-8")
    (ws / "data" / "user_secret_keep.txt").write_text("KEEP_ME", encoding="utf-8")

    cfg = ConfigManager(root_dir=ws)
    hub = ModelHubManager(cfg, models_root=ws / "models")
    mgr = ResourceUpdateManager(cfg, hub, audio_engine=AudioEngine())

    # 1. Busy guard refuses update while translating/exporting
    good_zip = tmp_path / "update_good.zip"
    with zipfile.ZipFile(good_zip, "w") as zf:
        zf.writestr("module_a.py", "VALUE = 2\n")
        zf.writestr("config/version.json", json.dumps({"version": "2.5.0"}))
        zf.writestr("data/user_secret_keep.txt", "SHOULD_NOT_OVERWRITE")

    ok_busy, msg_busy = mgr.apply_zip_update(good_zip, is_busy_fn=lambda: True)
    assert ok_busy is False and "Không thể cập nhật" in msg_busy

    # 2. Good ZIP update succeeds & preserves data/user_secret_keep.txt
    ok_upd, _ = mgr.apply_zip_update(good_zip, is_busy_fn=lambda: False)
    assert ok_upd is True
    assert "VALUE = 2" in (ws / "module_a.py").read_text(encoding="utf-8")
    assert (ws / "data" / "user_secret_keep.txt").read_text(encoding="utf-8") == "KEEP_ME"
    assert mgr.get_version_info()["version"] == "2.5.0"

    # 3. Bad ZIP with syntax error automatically rolls back to v2.5.0
    bad_zip = tmp_path / "update_bad.zip"
    with zipfile.ZipFile(bad_zip, "w") as zf:
        zf.writestr("module_a.py", "def broken(:\n")
        zf.writestr("config/version.json", json.dumps({"version": "2.6.0"}))

    ok_bad, msg_bad = mgr.apply_zip_update(bad_zip, is_busy_fn=lambda: False)
    assert ok_bad is False and "Rollback" in msg_bad
    assert "VALUE = 2" in (ws / "module_a.py").read_text(encoding="utf-8")
    assert mgr.get_version_info()["version"] == "2.5.0"

    # 4. Manual rollback restores v2.4.0
    ok_rb, _ = mgr.rollback_last_update()
    assert ok_rb is True


def test_auto_repair_and_9_tab_update_center_ui():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    from ui.main_window import HVSubMainWindow

    app = QApplication.instance() or QApplication([])
    win = HVSubMainWindow()
    try:
        assert "v2.4.0" in win.windowTitle()
        mv = win.models_view
        tab_names = [mv.tabs.tabText(i) for i in range(mv.tabs.count())]
        assert tab_names == [
            "Tổng quan",
            "Phần mềm",
            "Model AI",
            "Dịch thuật",
            "Lồng tiếng",
            "Kho giọng",
            "Thư viện",
            "Tài nguyên",
            "Lịch sử cập nhật",
        ]
        assert len(mv._action_buttons) == 10

        rep = mv.manager.run_auto_repair()
        assert rep.checked_count == 10
        assert rep.ok is True
        assert Path(rep.log_path).is_file()
    finally:
        win.close()
        app.processEvents()
