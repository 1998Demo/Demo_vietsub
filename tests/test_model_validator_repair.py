from __future__ import annotations

import json
import os
from pathlib import Path

from PySide6.QtWidgets import QApplication

from core.model_validator import (
    AutoRepairModel,
    ModelIntegrityError,
    ModelValidationReport,
    ModelValidator,
    resolve_hf_snapshot_dir,
)
from ui.dialogs.model_error_dialog import ModelErrorDialog


def _make_valid_whisper_dir(d: Path, use_json_vocab: bool = False) -> Path:
    d.mkdir(parents=True, exist_ok=True)
    (d / "model.bin").write_bytes(b"CT2_BIN" * 100000)  # ~700 KB
    (d / "config.json").write_text(json.dumps({"model_type": "whisper"}), encoding="utf-8")
    (d / "tokenizer.json").write_text(json.dumps({"version": "1.0"}), encoding="utf-8")
    if use_json_vocab:
        (d / "vocabulary.json").write_text(json.dumps({"a": 0, "b": 1}), encoding="utf-8")
    else:
        (d / "vocabulary.txt").write_text("<|endoftext|>\nhello\n", encoding="utf-8")
    return d


def test_1_valid_model_passes_validator(tmp_path: Path):
    v = ModelValidator(logs_dir=tmp_path / "logs")
    d1 = _make_valid_whisper_dir(tmp_path / "faster-whisper-small", use_json_vocab=False)
    rep1 = v.validate_whisper_dir(d1)
    assert rep1.valid is True
    assert rep1.missing_files == []

    d2 = _make_valid_whisper_dir(tmp_path / "faster-whisper-large-v3", use_json_vocab=True)
    rep2 = v.validate_whisper_dir(d2)
    assert rep2.valid is True


def test_2_missing_vocabulary_detected_accurately(tmp_path: Path):
    v = ModelValidator(logs_dir=tmp_path / "logs")
    d = _make_valid_whisper_dir(tmp_path / "faster-whisper-base")
    (d / "vocabulary.txt").unlink()
    rep = v.validate_whisper_dir(d)
    assert rep.valid is False
    assert "vocabulary.txt" in rep.missing_files
    assert rep.repo_id == "Systran/faster-whisper-base"


def test_3_empty_file_and_html_404_detected(tmp_path: Path):
    v = ModelValidator(logs_dir=tmp_path / "logs")
    d = _make_valid_whisper_dir(tmp_path / "faster-whisper-tiny")
    (d / "vocabulary.txt").write_bytes(b"")
    (d / "config.json").write_text("<!DOCTYPE html><html>404 Not Found</html>", encoding="utf-8")
    rep = v.validate_whisper_dir(d)
    assert rep.valid is False
    assert any("vocabulary.txt" in c for c in rep.corrupted_files)
    assert any("config.json" in c for c in rep.corrupted_files)


def test_4_incomplete_part_file_and_wrong_path(tmp_path: Path):
    v = ModelValidator(logs_dir=tmp_path / "logs")
    d = _make_valid_whisper_dir(tmp_path / "faster-whisper-medium")
    (d / "model.bin.part").write_bytes(b"partial")
    rep = v.validate_whisper_dir(d)
    assert rep.valid is False
    assert "model.bin.part" in rep.partial_files

    rep_missing = v.validate_whisper_dir(tmp_path / "khong_ton_tai")
    assert rep_missing.valid is False


def test_5_hf_snapshot_resolution_and_vietnamese_unicode_path(tmp_path: Path):
    # Đường dẫn Windows có dấu tiếng Việt và khoảng trắng + cấu trúc Hugging Face cache
    hf_root = tmp_path / "Thư mục Model Tiếng Việt" / "models--Systran--faster-whisper-small"
    snap = hf_root / "snapshots" / "abc123rev"
    _make_valid_whisper_dir(snap, use_json_vocab=False)
    (hf_root / "refs").mkdir(parents=True, exist_ok=True)
    (hf_root / "refs" / "main").write_text("abc123rev", encoding="utf-8")

    resolved = resolve_hf_snapshot_dir(hf_root)
    assert resolved == snap
    rep = ModelValidator(logs_dir=tmp_path / "logs").validate_whisper_dir(hf_root)
    assert rep.valid is True
    assert rep.resolved_dir == str(snap)


def test_6_offline_repair_handles_network_failure_cleanly(tmp_path: Path, monkeypatch):
    import urllib.request

    def _fail_open(*args, **kwargs):
        raise OSError("Network unreachable")

    monkeypatch.setattr(urllib.request, "urlopen", _fail_open)
    d = _make_valid_whisper_dir(tmp_path / "faster-whisper-tiny")
    (d / "vocabulary.txt").unlink()
    rep = ModelValidator(logs_dir=tmp_path / "logs").validate_whisper_dir(d)
    ok, msg, _ = AutoRepairModel(logs_dir=tmp_path / "logs").repair_whisper_model(rep, verify_load=False)
    assert ok is False
    assert "Lỗi mạng" in msg


def test_7_real_whisper_model_loads_cleanly_after_repair():
    """Kiểm thử nạp thực tế Faster-Whisper trên model đã sửa trên ổ đĩa — xác nhận hết lỗi vocabulary!"""
    tiny_dir = Path("d:/Demo98_Vietsub/models/stt_whisper/faster-whisper-tiny")
    if not tiny_dir.exists():
        return
    rep = ModelValidator().validate_whisper_dir(tiny_dir)
    assert rep.valid is True, f"faster-whisper-tiny chưa hợp lệ: {rep.reason}"

    from faster_whisper import WhisperModel

    m = WhisperModel(str(tiny_dir), device="cpu", compute_type="int8")
    assert m is not None
    del m


def test_8_model_error_dialog_ui_and_6_buttons():
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    app = QApplication.instance() or QApplication([])
    rep = ModelValidationReport(
        valid=False,
        model_name="faster-whisper-small",
        model_dir="D:/Demo98_Vietsub/models/stt_whisper/faster-whisper-small",
        repo_id="Systran/faster-whisper-small",
        missing_files=["vocabulary.txt", "config.json"],
        reason="Thiếu tệp từ vựng vocabulary.txt",
        suggested_fix="Nhấn Tự động sửa lỗi",
    )
    dlg = ModelErrorDialog(rep, operation="Tách phụ đề AI (Faster-Whisper)")
    dlg.show()
    app.processEvents()
    assert dlg.btn_auto_fix.isVisible() is True
    assert dlg.btn_redownload.isVisible() is True
    assert dlg.btn_retry.isVisible() is True
    assert dlg.btn_open_dir.isVisible() is True
    assert dlg.btn_view_logs.isVisible() is True
    assert dlg.btn_close.isVisible() is True
    dlg.close()
    app.processEvents()
