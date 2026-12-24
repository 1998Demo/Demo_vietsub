from __future__ import annotations

from pathlib import Path

from core.config_manager import ConfigManager


def test_config_manager_defaults_performance_modes_and_presets(tmp_path: Path) -> None:
    cfg = ConfigManager(root_dir=Path(r"d:\Demo98_Vietsub"))
    # Redirect user settings to tmp_path so we never touch user's real settings.json
    cfg.data_root = tmp_path
    cfg.user_settings_path = tmp_path / "data" / "settings.json"
    cfg.reload()

    assert cfg.get("ui_language") == "vi"
    assert cfg.get("source_language") == "auto"
    assert cfg.get("target_language") == "vi"
    assert cfg.get("performance_mode") == "balanced"
    assert cfg.get("audio_sample_rate") == 48000
    assert cfg.get("audio_bitrate") == "192k"
    assert cfg.get("auto_shutdown") is False
    assert cfg.get("auto_download_large_models") is False

    # 3 chế độ hiệu suất
    cfg.apply_performance_mode("fast")
    assert cfg.get("performance_mode") == "fast" and cfg.get("asr_model") == "small"
    cfg.apply_performance_mode("high_quality")
    assert cfg.get("performance_mode") == "high_quality" and cfg.get("asr_model") == "large-v3"

    # Xuất / Nhập & Lưu preset cá nhân
    saved = cfg.save_user_preset("PhimCoTrang")
    assert saved.is_file()
    assert "PhimCoTrang" in cfg.list_user_presets()

    # Khôi phục mặc định
    cfg.reset_to_defaults()
    assert cfg.get("performance_mode") == "balanced"

    # Nhập lại preset đã lưu
    cfg.import_preset(saved)
    assert cfg.get("performance_mode") == "high_quality"
