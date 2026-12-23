from __future__ import annotations

import os
from pathlib import Path

from PySide6.QtWidgets import QApplication

from core.config_manager import ConfigManager
from core.model_hub import ModelHubManager
from core.models import Project, Segment
from providers.registry import ProviderRegistry
from ui.views.models_view import ModelsView
from ui.views.projects_view import ProjectsView
from ui.views.translate_view import TranslateView
from ui.widgets.premium_ui_kit import (
    AnimatedToggleSwitch,
    DonutProgressChart,
    GradientProgressBar,
    LiveSparklineWidget,
    SlideOverDrawer,
    set_reduced_motion,
)


def _app() -> QApplication:
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    return QApplication.instance() or QApplication([])


def test_1_premium_ui_kit_components():
    app = _app()
    spark = LiveSparklineWidget("#459BFF")
    spark.resize(220, 48)
    for v in (10, 25, 40, 35, 68, 52):
        spark.push_value(v)
    assert spark.grab().width() == 220

    donut = DonutProgressChart()
    donut.set_stats(installed=4, updates=1, total=10)
    assert donut.grab().width() == 136

    bar = GradientProgressBar("#FF003C", "#FF365D")
    bar.resize(200, 8)
    bar.set_value(65.0)
    assert bar.grab().width() == 200

    sw = AnimatedToggleSwitch(checked=False)
    sw.setChecked(True, animate=False)
    assert sw.isChecked() is True

    set_reduced_motion(False)
    app.processEvents()


def test_2_models_view_dashboard_responsive_and_drawer(tmp_path: Path):
    app = _app()
    cfg = ConfigManager(tmp_path)
    hub = ModelHubManager(cfg)
    mv = ModelsView(hub=hub, on_download_asset=lambda _a: None)
    mv.resize(1366, 768)
    mv.show()
    app.processEvents()

    # Thanh ngữ cảnh ẩn khi chưa chọn model và không bận
    assert mv.context_bar.isVisible() is False
    assert mv.tabs.count() == 9
    assert mv._stat_cards_4col is True

    # Responsive: thu nhỏ cửa sổ -> tự chuyển từ 4 cột sang 2 cột
    mv.resize(900, 720)
    app.processEvents()
    assert mv._stat_cards_4col is False

    # Chuyển sang tab Model AI, kiểm tra lọc & Slide-Over Drawer
    mv.tabs.setCurrentIndex(2)
    app.processEvents()
    mv._set_model_filter("installed")
    mv._set_model_filter("all")
    if mv._model_ai_filtered_items:
        mv._open_model_detail_drawer(mv._model_ai_filtered_items[0])
        app.processEvents()
        assert mv.detail_drawer.isVisible() is True
        mv.detail_drawer.close_drawer()
        app.processEvents()

    mv.close()
    app.processEvents()


def test_3_projects_view_65_35_layout():
    app = _app()
    pv = ProjectsView(
        on_import_file=lambda _p: None,
        on_extract_video_srt=lambda: None,
        on_open_project=lambda _id: None,
        on_delete_project=lambda _id: None,
        on_export_subtitle=lambda _p: None,
    )
    pv.resize(1366, 768)
    pv.set_projects([
        Project(id=1, name="Tap_01_Demo98", source_format="srt", source_path="D:/Videos/Tap01.srt", updated_at="2026-12-23T16:00:00")
    ])
    pv.show()
    app.processEvents()
    assert pv.table.rowCount() == 1
    assert pv.adv_box.isVisible() is False
    pv._toggle_advanced()
    assert pv.adv_box.isVisible() is True
    pv.close()
    app.processEvents()


def test_4_translate_view_two_synced_columns_and_undo_redo(tmp_path: Path):
    app = _app()

    class _DummyReg:
        def list_specs(self, kind: str = "translate"):
            return []

    edited: list[tuple[int, str]] = []
    tv = TranslateView(
        registry=_DummyReg(),  # type: ignore[arg-type]
        on_translate_all=lambda _p, _m: None,
        on_translate_selected=lambda _p, _m, _r: None,
        on_open_glossary=lambda: None,
        on_segment_edited=lambda r, txt: edited.append((r, txt)),
    )
    tv.resize(1366, 768)
    segs = [
        Segment(index=1, start_ms=0, end_ms=2500, speaker_id="NV1", source_text="你好世界", translated_text="Xin chào thế giới"),
        Segment(index=2, start_ms=2600, end_ms=5200, speaker_id="NV2", source_text="再见", translated_text="Tạm biệt"),
    ]
    tv.set_segments(segs)
    tv.show()
    app.processEvents()

    assert tv.src_table.rowCount() == 2
    assert tv.table.rowCount() == 2

    # Tìm và thay thế + Undo / Redo (giữ nguyên timestamp & thứ tự)
    tv.edt_find.setText("thế giới")
    tv.edt_replace.setText("Demo98")
    tv._replace_in_translations()
    assert tv.table.item(0, 1).text() == "Xin chào Demo98"

    tv._undo_edit()
    assert tv.table.item(0, 1).text() == "Xin chào thế giới"
    tv._redo_edit()
    assert tv.table.item(0, 1).text() == "Xin chào Demo98"

    tv.close()
    app.processEvents()
