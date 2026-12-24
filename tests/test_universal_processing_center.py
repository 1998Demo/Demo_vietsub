from __future__ import annotations

import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from core.processing_center import (
    JOB_TYPE_PROFILES,
    ProcessingController,
    sanitize_log_text,
)


def test_processing_controller_13_profiles_weights_and_stale_callback_guard() -> None:
    ctrl = ProcessingController()
    assert len(JOB_TYPE_PROFILES) >= 13
    for jt, prof in JOB_TYPE_PROFILES.items():
        assert len(prof.stages) >= 4
        assert sum(s.weight for s in prof.stages) == pytest.approx(100.0)

    # Bắt đầu job 1
    st1 = ctrl.start_job(
        job_type="video_dubbing",
        filename="S01E008.mp4",
        queue_index=1,
        queue_total=5,
        model="VieNeu-TTS",
        device="Local",
    )
    assert st1.status == "initializing"
    assert st1.total_progress == 0

    # Cập nhật bước 3 (Lồng tiếng 60%) -> tổng = 20 + 20 + 35*0.6 = 61%
    u = ctrl.update_stage(
        st1.job_id,
        stage_index=2,
        stage_status="running",
        stage_progress=60,
        completed_items=180,
        total_items=300,
        stage_title="Đang tạo giọng đọc",
        log_message="Đã tạo 180/300 câu thoại",
    )
    assert u is not None
    assert u.total_progress == 61
    assert u.status == "running"

    # Không bao giờ đạt 100% trước khi gọi completed
    u99 = ctrl.update_stage(st1.job_id, stage_index=4, stage_status="running", stage_progress=100)
    assert u99 is not None and u99.total_progress == 99

    # Tạm dừng & tiếp tục & hoàn thành
    p = ctrl.set_status(st1.job_id, "paused", message="Tạm dừng")
    assert p is not None and p.status == "paused"
    r = ctrl.set_status(st1.job_id, "running", message="Tiếp tục")
    assert r is not None and r.status == "running"
    c = ctrl.set_status(st1.job_id, "completed", message="Xong", output_path="exports/S01E008_dub.mp4")
    assert c is not None and c.total_progress == 100 and c.status == "completed"

    # Bắt đầu job 2 -> callback cũ của job 1 PHẢI bị bỏ qua
    st2 = ctrl.start_job(job_type="translate_srt", filename="S01E009.srt")
    assert ctrl.update_stage(st1.job_id, stage_index=0, stage_progress=50) is None
    assert ctrl.current_state is not None and ctrl.current_state.job_id == st2.job_id


def test_log_sanitization_masks_secrets() -> None:
    raw = "api_key=AIzaSyDummyKey12345678901234567890 Bearer sk-abcdef12345678901234 password=mysecret"
    clean = sanitize_log_text(raw)
    assert "AIzaSy" not in clean
    assert "sk-abcdef" not in clean
    assert "mysecret" not in clean


def test_universal_processing_dialog_7_states_and_mini_widget_offscreen() -> None:
    from PySide6.QtWidgets import QApplication

    from ui.widgets.pipeline_progress_dialog import ProcessingDialog

    app = QApplication.instance() or QApplication([])
    dlg = ProcessingDialog(
        video_title="S01E008.mp4",
        job_type="video_dubbing",
        model="VieNeu-TTS",
        device="Local",
        duration_text="12:48",
    )
    assert dlg.chk_shutdown.isChecked() is False

    # Kiểm thử đủ 7 trạng thái: INITIALIZING -> RUNNING -> PAUSED -> RETRYING -> FAILED -> CANCELLED -> COMPLETED
    for st_name in ("initializing", "running", "paused", "retrying", "failed", "cancelled", "completed"):
        updated = dlg.controller.set_status(dlg._job_id, st_name, message=f"Trạng thái {st_name}")
        assert updated is not None
        dlg.apply_state(updated)
        app.processEvents()

    # Thu nhỏ sang MiniProcessingWidget và khôi phục không mất tiến trình
    dlg.minimize_to_mini()
    assert dlg._mini_widget is not None and dlg._mini_widget.isVisible()
    dlg.restore_from_mini()
    assert dlg.isVisible()
    dlg.close()
