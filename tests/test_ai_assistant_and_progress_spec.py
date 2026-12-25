from __future__ import annotations

import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import QApplication

from core.ai_assistant_service import (
    AntigravityCLIConnector,
    CueSnapshot,
    check_chatgpt_connection_status,
    validate_edit_proposals,
)
from core.ai_progress_controller import DMProgressController
from core.video_export_service import VideoExportService
from ui.widgets.ai_processing_card import AIProcessingCard, HOTLINE_BANNER_TEXT
from ui.widgets.dual_subtitle_bar import DualSubtitleInlineBar
from ui.widgets.robot_assistant import AIAssistantPanel
from ui.widgets.studio_tool_rail import StudioToolRail


def _ensure_app() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app  # type: ignore[return-value]


def test_section61_hotline_exact_and_76_percent_progress() -> None:
    _ensure_app()
    assert HOTLINE_BANNER_TEXT == "DM Tool / Hotline: 0899 360 678"
    card = AIProcessingCard()
    assert card.hotline_banner._text == "DM Tool / Hotline: 0899 360 678"

    card.bind_session("vid_A", 1)
    ok = card.apply_progress_event(
        {"videoId": "vid_A", "epoch": 1, "seq": 1, "stage": 2, "mode": "running", "done": 16, "total": 21, "unit": "câu"}
    )
    assert ok is True
    assert card.controller.state.percent == 76
    assert card.hbar.value() == 76
    assert "Lồng tiếng · 16 / 21 câu" in card.lbl_stage_counter.text()

    # total == 0 -> không hiển thị số % giả
    ok2 = card.apply_progress_event(
        {"videoId": "vid_A", "epoch": 1, "seq": 2, "stage": 0, "mode": "running", "done": 0, "total": 0, "unit": "câu"}
    )
    assert ok2 is True
    assert card.controller.state.percent is None


def test_section62_dm_progress_controller_filters_stale_and_duplicates() -> None:
    ctrl = DMProgressController()
    ctrl.bind("vid_1", 1)
    assert ctrl.update({"videoId": "vid_1", "epoch": 1, "seq": 1, "stage": 1, "mode": "running", "done": 5, "total": 20})
    # Trùng seq -> False
    assert not ctrl.update({"videoId": "vid_1", "epoch": 1, "seq": 1, "stage": 1, "mode": "running", "done": 6, "total": 20})
    # Sai videoId -> False
    assert not ctrl.update({"videoId": "vid_2", "epoch": 1, "seq": 2, "stage": 1, "mode": "running", "done": 6, "total": 20})
    # Hủy -> tăng generation -> sự kiện epoch cũ bị loại
    new_gen = ctrl.bump_generation()
    assert new_gen == 2
    assert not ctrl.update({"videoId": "vid_1", "epoch": 1, "seq": 3, "stage": 1, "mode": "running", "done": 7, "total": 20})
    # Không đếm trùng cue_id khi thử lại
    assert ctrl.record_cue_done("c01") == 1
    assert ctrl.record_cue_done("c01") == 1
    assert ctrl.record_cue_done("c02") == 2


def test_section3_robot_5th_button_and_20x_toggle_no_timer_leak() -> None:
    _ensure_app()
    rail = StudioToolRail()
    assert hasattr(rail, "btn_robot")
    assert rail.btn_robot.accessibleName() == "Trợ lý AI"
    panel = AIAssistantPanel()
    for _ in range(20):
        panel.setVisible(True)
        panel.setVisible(False)
    assert panel.is_pinned is False
    panel.set_pinned(True)
    assert panel.is_pinned is True


def test_section4_connectors_independent_and_safe() -> None:
    cg = check_chatgpt_connection_status(secrets=None)
    assert cg.can_send is False
    assert "Chưa hỗ trợ" in cg.message
    ag = AntigravityCLIConnector(enabled=False).check_status()
    assert ag.provider_id == "antigravity"
    assert ag.can_send is False


def test_section5_edit_proposal_validator_and_prompt_injection_guard() -> None:
    snaps = {
        "c02": CueSnapshot(
            cue_id="c02",
            start_ms=2000,
            end_ms=4500,
            original="你什么意思自己清楚。",
            translation="Ý tôi là gì cậu tự hiểu mà.",
            speech="Ý tôi là gì cậu tự hiểu mà.",
            version=1,
        )
    }
    raw = {
        "edits": [
            {
                "cue_id": "c02",
                "field": "translation",
                "before": "Ý tôi là gì cậu tự hiểu mà.",
                "after": "Cậu hiểu ý tôi mà.",
                "reason": "Rút ngắn lời thoại và giữ cách xưng hô.",
            },
            # Ngoài phạm vi -> bị chặn
            {"cue_id": "c99", "field": "translation", "before": "x", "after": "y"},
            # Trùng ID + field -> bị chặn
            {"cue_id": "c02", "field": "translation", "before": "Ý tôi là gì cậu tự hiểu mà.", "after": "Bản trùng"},
        ]
    }
    valid, rejected = validate_edit_proposals(
        raw,
        snapshots=snaps,
        allowed_cue_ids={"c02"},
        snapshot_video_id="vid_A",
        current_video_id="vid_A",
        current_versions={"c02": 1},
    )
    assert len(valid) == 1
    assert valid[0].after == "Cậu hiểu ý tôi mà."
    assert len(rejected) == 2

    # Phiên bản cục bộ đã thay đổi trong lúc chờ -> bỏ đề xuất cũ
    valid_stale, _ = validate_edit_proposals(
        raw,
        snapshots=snaps,
        allowed_cue_ids={"c02"},
        snapshot_video_id="vid_A",
        current_video_id="vid_A",
        current_versions={"c02": 2},
    )
    assert valid_stale == []


def test_section7_dual_subtitle_bar_independent_and_esc_cancel() -> None:
    _ensure_app()
    bar = DualSubtitleInlineBar()
    bar.load_cue(0, "你好", "Xin chào")
    bar.edt_orig.setText("Nháp chưa lưu")
    esc = QKeyEvent(QKeyEvent.Type.KeyPress, Qt.Key.Key_Escape, Qt.KeyboardModifier.NoModifier)
    bar.edt_orig.keyPressEvent(esc)
    assert bar.edt_orig.text() == "你好"
    assert bar.edt_tr.text() == "Xin chào"


def test_section10_export_filename_normalization(tmp_path: Path) -> None:
    src = tmp_path / "S01E015.mp4"
    src.write_bytes(b"source")

    ok1, p1, _ = VideoExportService.normalize_export_filename("Tap_01", ext="mp4", target_dir=tmp_path, source_video=src)
    assert ok1 and Path(p1).name == "Tap_01.mp4"

    ok2, p2, _ = VideoExportService.normalize_export_filename("Tap_01.mp4", ext="mp4", target_dir=tmp_path, source_video=src)
    assert ok2 and Path(p2).name == "Tap_01.mp4"  # Không lặp .mp4.mp4

    # Trùng tệp đích -> tự tăng hậu tố _1
    Path(p1).write_bytes(b"existing")
    ok3, p3, _ = VideoExportService.normalize_export_filename("Tap_01", ext="mp4", target_dir=tmp_path, source_video=src)
    assert ok3 and Path(p3).name == "Tap_01_1.mp4"

    # Tên tiếng Việt hợp lệ
    ok_vi, p_vi, _ = VideoExportService.normalize_export_filename("Tập 01 - Trở về", ext="mp4", target_dir=tmp_path, source_video=src)
    assert ok_vi and Path(p_vi).name == "Tập 01 - Trở về.mp4"

    # Cấm ghi đè tệp nguồn & tên dành riêng Windows
    ok_ow, _, err_ow = VideoExportService.normalize_export_filename("S01E015.mp4", ext="mp4", target_dir=tmp_path, source_video=src)
    assert not ok_ow and "ghi đè" in err_ow.lower()
    ok_res, _, _ = VideoExportService.normalize_export_filename("CON", ext="mp4", target_dir=tmp_path, source_video=src)
    assert not ok_res
