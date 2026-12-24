from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from core.timeline_controller import TIMELINE_PURPLE_THEME, TRACK_COLORS
from ui.widgets.ai_processing_card import AIProcessingCard
from ui.widgets.studio_tool_rail import DMTextEffectQuickPanel, StudioToolRail


def _ensure_app() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app  # type: ignore[return-value]


def test_ai_processing_card_live_progress_and_controls() -> None:
    _ensure_app()
    card = AIProcessingCard()
    run_hits: list[bool] = []
    pause_hits: list[bool] = []
    stop_hits: list[bool] = []

    card.run_requested.connect(lambda: run_hits.append(True))
    card.pause_toggled.connect(lambda p: pause_hits.append(p))
    card.stop_requested.connect(lambda: stop_hits.append(True))

    # Idle -> click primary triggers run_requested
    card.btn_primary.click()
    assert run_hits == [True]

    # Live progress through 4 steps
    card.start_pipeline(total_cues=35)
    card.update_live_progress(step_key="tts", percent=74.0, done_items=26, total_items=35, detail="Đang tạo giọng AI")
    assert card._step_states["stt"] == "done"
    assert card._step_states["translate"] == "done"
    assert card._step_states["tts"] == "active"
    assert card._step_states["render"] == "pending"
    assert "26 / 35 câu" in card.lbl_count.text()

    # Running -> click primary toggles pause, stop triggers stop_requested
    card.btn_primary.click()
    assert pause_hits == [True]
    card.btn_stop.click()
    assert stop_hits == [True]

    card.finish_pipeline(ok=True)
    assert all(st == "done" for st in card._step_states.values())


def test_studio_tool_rail_and_text_quick_panel() -> None:
    _ensure_app()
    rail = StudioToolRail()
    selected: list[str] = []
    rail.tool_selected.connect(selected.append)

    rail.toggle_tool("text")
    assert selected[-1] == "text"
    rail.toggle_tool("text")
    assert selected[-1] == ""  # collapse on second click

    panel = DMTextEffectQuickPanel(text_studio_panel=None)
    applied: list[dict] = []
    panel.effect_applied.connect(applied.append)
    panel.edt_text.setText("Tập 15")
    panel._select_preset("neon")
    panel.sl_intensity.setValue(70)
    panel.btn_apply.click()
    assert applied and applied[-1]["text"] == "Tập 15"
    assert applied[-1]["preset"] == "neon"
    assert applied[-1]["intensity"] == 70


def test_timeline_crimson_palette_tokens() -> None:
    assert TIMELINE_PURPLE_THEME["playhead"] == "#EF233C"
    assert TRACK_COLORS["T"] == "#1D6FE2"
    assert TRACK_COLORS["S"] == "#8B35D6"
    assert TRACK_COLORS["A1"] == "#10B981"
