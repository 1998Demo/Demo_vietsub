from __future__ import annotations

import os
import subprocess
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication

from core.audio_engine import AudioEngine
from core.config_manager import ConfigManager
from core.gpu_manager import GPUManager
from core.secret_store import SecretStore
from core.video_queue import STATUS_META, VideoQueueStore, extract_smart_thumbnail
from providers.registry import ProviderRegistry
from ui.views.review_view import ReviewView
from ui.widgets.video_queue_panel import VideoQueuePanel


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def _make_mp4(ffmpeg: Path, out: Path, duration_s: float = 1.2) -> Path:
    cmd = [
        str(ffmpeg),
        "-y",
        "-f",
        "lavfi",
        "-i",
        f"testsrc2=size=320x180:rate=24:duration={duration_s}",
        "-f",
        "lavfi",
        "-i",
        f"sine=frequency=440:duration={duration_s}",
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-shortest",
        str(out),
    ]
    res = subprocess.run(cmd, capture_output=True, check=False)
    assert res.returncode == 0 and out.exists()
    return out


def test_smart_thumbnail_extraction_and_disk_cache(tmp_path: Path):
    eng = AudioEngine()
    ffmpeg = Path(eng._resolve_ffmpeg())
    mp4 = _make_mp4(ffmpeg, tmp_path / "S01E010.mp4", duration_s=1.2)
    cache_dir = tmp_path / "thumbs"

    thumb1, dur1 = extract_smart_thumbnail(mp4, cache_root=cache_dir, audio_engine=eng)
    assert thumb1 is not None and thumb1.exists() and thumb1.stat().st_size > 200
    assert dur1 >= 900

    # Lần 2 đọc ngay từ disk cache
    thumb2, dur2 = extract_smart_thumbnail(mp4, cache_root=cache_dir, audio_engine=eng)
    assert thumb2 == thumb1 and dur2 == dur1


def test_queue_store_sort_reorder_copy_paste_and_persistence(tmp_path: Path):
    storage = tmp_path / "queue.json"
    store = VideoQueueStore(storage_path=storage)

    p10 = tmp_path / "Tap 10.mp4"
    p2 = tmp_path / "Tap 2.mp4"
    p1 = tmp_path / "Tap 1.mp4"
    for p in (p10, p2, p1):
        p.write_bytes(b"fake")

    added = store.add_videos([p10, p2, p1])
    assert len(added) == 3

    # Sắp xếp số tự nhiên 1→9
    store.sort_natural()
    assert [it.display_name for it in store.items] == ["Tap 1.mp4", "Tap 2.mp4", "Tap 10.mp4"]

    # Di chuyển Lên / Xuống / Đầu / Cuối
    id_last = store.items[2].item_id
    assert store.move_top(id_last) is True
    assert store.items[0].display_name == "Tap 10.mp4"
    assert store.move_down(id_last) is True
    assert store.items[1].display_name == "Tap 10.mp4"
    assert store.move_up(id_last) is True
    assert store.items[0].display_name == "Tap 10.mp4"
    assert store.move_bottom(id_last) is True
    assert store.items[-1].display_name == "Tap 10.mp4"

    # Sao chép / Dán / Áp dụng cho tất cả
    store.items[0].config.video_speed = 1.35
    store.items[0].config.resolution = "2K"
    assert store.copy_config(store.items[0].item_id) is True
    assert store.paste_config(store.items[1].item_id) is True
    assert store.items[1].config.video_speed == 1.35 and store.items[1].config_saved is True
    assert store.apply_config_to_all(store.items[0].item_id) == 2
    assert store.items[2].config.resolution == "2K"

    # Khôi phục từ JSON & xác nhận xóa khỏi hàng đợi KHÔNG xóa file gốc
    store2 = VideoQueueStore(storage_path=storage)
    restored = store2.load()
    assert len(restored) == 3
    store2.remove_item(restored[0].item_id)
    assert p1.exists()


def test_queue_panel_statuses_and_review_per_video_sync(qapp, tmp_path: Path):
    assert len(STATUS_META) == 8

    cfg = ConfigManager(root_dir=tmp_path)
    reg = ProviderRegistry(cfg, SecretStore(), GPUManager())
    noop = lambda *a, **kw: None
    view = ReviewView(
        registry=reg,
        on_generate_review=noop,
        on_send_to_tts=noop,
        on_export_script=noop,
        on_render_video=noop,
        config=cfg,
    )

    v1 = tmp_path / "S01E001.mp4"
    v2 = tmp_path / "S01E002.mp4"
    v1.write_bytes(b"mp4")
    v2.write_bytes(b"mp4")

    added = view.video_queue_panel.add_video_paths([v1, v2])
    assert len(added) == 2
    assert view.video_queue_panel.lbl_count_badge.text() == "2 video"

    # Thiết lập cấu hình riêng cho Video 1
    view.video_queue_panel.select_item(added[0].item_id)
    view.vid_speed_slider.setValue(145)
    view.voice_speed_slider.setValue(150)
    view.text_studio_panel.add_layer("Chữ riêng Video 1", name="Lớp V1")
    view._capture_item_config(added[0].item_id, mark_saved=True)
    assert view.video_queue_panel.store.get(added[0].item_id).config_saved is True

    # Chuyển sang Video 2 -> cấu hình độc lập khác hẳn
    view.video_queue_panel.select_item(added[1].item_id)
    qapp.processEvents()
    assert view.vid_speed_slider.value() == 100
    assert len(view.text_studio_panel.layers()) == 0
    view.vid_speed_slider.setValue(85)
    view.text_studio_panel.add_layer("Chữ riêng Video 2", name="Lớp V2")

    # Quay lại Video 1 -> tự khôi phục đúng tốc độ 145%, giọng 150% và Text Layer Video 1!
    view.video_queue_panel.select_item(added[0].item_id)
    qapp.processEvents()
    assert view.vid_speed_slider.value() == 145
    assert view.voice_speed_slider.value() == 150
    assert len(view.text_studio_panel.layers()) == 1
    assert view.text_studio_panel.layers()[0].text == "Chữ riêng Video 1"

    # Cập nhật trạng thái xử lý & kiểm tra tổng tiến trình lô
    view.video_queue_panel.update_item_status(added[0].item_id, "done", 100)
    view.video_queue_panel.update_item_status(added[1].item_id, "processing", 50)
    assert view.video_queue_panel.lbl_batch_summary.text() == "Hoàn thành: 1/2 video"
    assert view.video_queue_panel.batch_progress.value() == 75
