from __future__ import annotations

import json
from pathlib import Path

from core.audio_engine import AudioEngine
from core.models import ConnectionCheckResult, ConnectionStatus, ModelInfo, ProviderSpec, Segment
from core.review_pipeline import ReviewPhimPipeline
from providers.translate.base import TranslateProvider
from providers.translate.mock_translate import MockTranslateProvider


class _FakeReviewLLM(TranslateProvider):
    def __init__(self) -> None:
        super().__init__(ProviderSpec(id="gemini", name="Gemini", kind="translate", adapter="", implemented=True))

    def check_connection(self) -> ConnectionCheckResult:
        return ConnectionCheckResult(True, ConnectionStatus.CONNECTED, "ok")

    def list_models(self) -> list[ModelInfo]:
        return [ModelInfo("gemini-2.5-flash", "Gemini 2.5 Flash")]

    def translate(self, segments, context, glossary) -> list[str]:
        return [
            json.dumps(
                {
                    "title": "Review Tập 9: Đại gia giả nghèo vào tù!",
                    "hook": "Bạn có tin một người bị bắt vào tù chỉ vì quá đẹp trai không?",
                    "scenes": [
                        {
                            "start_ms": 2000,
                            "end_ms": 10000,
                            "beat_title": "Mở màn gây sốc",
                            "narration": "Ngay đầu tập phim, nam chính khiến bạn thân ngã ngửa vì lý do đi tù có một không hai.",
                        },
                        {
                            "start_ms": 12000,
                            "end_ms": 25000,
                            "beat_title": "Cú twist công chúa",
                            "narration": "Hóa ra anh chàng tự xin vào trại chỉ để trốn dàn công chúa châu Âu theo đuổi.",
                        },
                    ],
                },
                ensure_ascii=False,
            )
        ]


def test_review_pipeline_with_llm_json_and_exports(tmp_path: Path) -> None:
    pipe = ReviewPhimPipeline(AudioEngine())
    segs = [
        Segment(1, 2000, 5000, "Line 1", "Tôi nghi anh đi tù vì đua xe"),
        Segment(2, 6000, 12000, "Line 2", "Không phải, tại đẹp trai quá"),
    ]
    script = pipe.generate_review_script(_FakeReviewLLM(), segs, style="youtube_hook", target_minutes=2, movie_title="S01E009")
    assert "Đại gia" in script.title
    assert len(script.scenes) == 2

    tts_segs = script.to_segments()
    assert len(tts_segs) == 3  # Hook + 2 scenes
    assert tts_segs[0].speaker_id == "ReviewMC"

    txt_out = pipe.export_script_txt(script, tmp_path / "review.txt")
    srt_out = pipe.export_script_srt(script, tmp_path / "review.srt")
    assert "HOOK 3 GIÂY" in txt_out.read_text(encoding="utf-8")
    assert "-->" in srt_out.read_text(encoding="utf-8")


def test_review_pipeline_fallback_without_llm_key() -> None:
    pipe = ReviewPhimPipeline(AudioEngine())
    mock_prov = MockTranslateProvider(
        ProviderSpec(id="mock_translate", name="Mock", kind="translate", adapter="", implemented=True)
    )
    segs = [Segment(i, (i - 1) * 2000, i * 2000, f"Câu {i}", f"Lời thoại {i}") for i in range(1, 7)]
    script = pipe.generate_review_script(mock_prov, segs, style="funny", target_minutes=2, movie_title="Tập 9")
    assert len(script.scenes) >= 2
    assert "Tập 9" in script.title


def test_review_queue_natural_sort_1_to_9() -> None:
    from ui.views.review_view import natural_sort_key

    names = ["Tap_10.mp4", "Tap_2.mp4", "Tap_1.mp4", "Tap_9.mp4"]
    ordered = sorted(names, key=natural_sort_key)
    assert ordered == ["Tap_1.mp4", "Tap_2.mp4", "Tap_9.mp4", "Tap_10.mp4"]


def test_review_render_filter_chain() -> None:
    from core.review_pipeline import ReviewRenderOptions, build_video_filter_chain

    opts = ReviewRenderOptions(
        aspect_ratio="9:16",
        resolution="1080p",
        fps=60,
        video_speed=1.25,
        flip_horizontal=True,
        che_sub_enabled=True,
        filter_vivid=True,
    )
    vf = build_video_filter_chain(opts)
    joined = ",".join(vf)
    assert "setpts=0.8000*PTS" in joined
    assert "hflip" in joined
    assert "drawbox=" in joined
    assert "scale=1080:1920" in joined
