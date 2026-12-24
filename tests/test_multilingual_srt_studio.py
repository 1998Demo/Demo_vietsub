from __future__ import annotations

import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from core.models import GlossaryEntry, Segment, SubtitleDocument
from core.srt_batch_studio import (
    PromptTemplate,
    PromptTemplateManager,
    SRTBatchEngine,
    build_non_overwriting_output_path,
    run_translation_qc,
    validate_srt_segments,
    verify_timestamp_integrity,
)
from core.subtitle_io import export_subtitle, load_subtitle
from core.task_queue import TaskControl
from core.translate_pipeline import TranslatePipeline


class _DummyProvider:
    def __init__(self, fail_once: bool = False) -> None:
        self.fail_once = fail_once
        self.calls = 0

    def translate(self, segments, context, glossary) -> list[str]:
        self.calls += 1
        if self.fail_once and self.calls == 1:
            raise RuntimeError("Mất kết nối API tạm thời")
        return [f"[{context.target_lang}] {s.source_text}" for s in segments]


def test_utf8_utf16_vtt_and_1200_cues_with_formatting_tags(tmp_path: Path) -> None:
    # UTF-8 BOM + formatting tags + special Vietnamese chars
    utf8_srt = tmp_path / "ep01_utf8.srt"
    utf8_srt.write_bytes(
        "\ufeff1\r\n00:00:01,200 --> 00:00:03,500\r\n<i>你好，你叫什么名字？</i>\r\n\r\n"
        "2\r\n00:00:04,000 --> 00:00:06,200\r\nTiếng Việt: Đắc Nhân Tâm — 100%!\r\n".encode("utf-8")
    )
    doc8 = load_subtitle(utf8_srt)
    assert len(doc8.segments) == 2
    assert "<i>你好" in doc8.segments[0].source_text
    assert "Đắc Nhân Tâm" in doc8.segments[1].source_text

    # UTF-16 LE with BOM
    utf16_srt = tmp_path / "ep02_utf16.srt"
    utf16_srt.write_bytes(
        "1\r\n00:00:02,000 --> 00:00:04,500\r\nHello UTF-16 World\r\n".encode("utf-16")
    )
    doc16 = load_subtitle(utf16_srt)
    assert len(doc16.segments) == 1
    assert doc16.segments[0].source_text == "Hello UTF-16 World"

    # WebVTT
    vtt = tmp_path / "ep03.vtt"
    vtt.write_text("WEBVTT\n\n00:00:01.000 --> 00:00:03.250\nLine VTT 1\n", encoding="utf-8")
    doc_vtt = load_subtitle(vtt)
    assert len(doc_vtt.segments) == 1 and doc_vtt.segments[0].end_ms == 3250

    # Large file > 1,000 cues (1,200 cues)
    big_segs = [
        Segment(index=i, start_ms=(i - 1) * 2000, end_ms=(i - 1) * 2000 + 1800, source_text=f"Line #{i}")
        for i in range(1, 1201)
    ]
    big_srt = tmp_path / "big_1200.srt"
    export_subtitle(SubtitleDocument(format="srt", source_path=str(big_srt), segments=big_segs), big_srt, use_translated=False)
    loaded_big = load_subtitle(big_srt)
    assert len(loaded_big.segments) == 1200
    rep = validate_srt_segments(loaded_big.segments)
    assert rep.error_count == 0 and rep.valid_cues == 1200


def test_srt_validator_ai_qc_and_prompt_manager(tmp_path: Path) -> None:
    bad_segs = [
        Segment(index=1, start_ms=2000, end_ms=1000, source_text="Reversed"),
        Segment(index=1, start_ms=3000, end_ms=4000, source_text=""),
        Segment(index=3, start_ms=3500, end_ms=5000, source_text="张伟 là ai?", translated_text="Dưới đây là bản dịch: Truong Vi"),
    ]
    vrep = validate_srt_segments(bad_segs)
    codes = {i.code for i in vrep.issues}
    assert "REVERSED_TIME" in codes
    assert "DUPLICATE_INDEX" in codes
    assert "EMPTY_TEXT" in codes
    assert "OVERLAP_TIME" in codes

    qc = run_translation_qc(
        bad_segs,
        glossary=[GlossaryEntry(source_term="张伟", target_term="Trương Vĩ")],
    )
    qc_codes = {q.code for q in qc}
    assert "UNTRANSLATED" in qc_codes
    assert "AI_META_LEAK" in qc_codes
    assert "GLOSSARY_MISMATCH" in qc_codes

    # Prompt Manager persistence & dynamic variables
    pm = PromptTemplateManager(tmp_path / "prompts.json")
    custom = PromptTemplate(id="user_test", name="Custom Test", instructions="Dịch {source_language}->{target_language}: {subtitle_content}")
    pm.upsert(custom)
    rendered = pm.render(custom, source_language="zh", target_language="vi", subtitle_content="你好")
    assert rendered == "Dịch zh->vi: 你好"
    pm2 = PromptTemplateManager(tmp_path / "prompts.json")
    assert any(t.id == "user_test" for t in pm2.list_templates())


def test_multifile_multilang_batch_preserves_timestamps_and_never_overwrites_source(tmp_path: Path) -> None:
    f1 = tmp_path / "Video_01.srt"
    f2 = tmp_path / "Video_02.srt"
    for fp, txt in ((f1, "Hello 1"), (f2, "Hello 2")):
        fp.write_text(f"1\n00:00:01,200 --> 00:00:03,500\n{txt}\n", encoding="utf-8")

    # 2 files × 3 languages = 6 isolated jobs
    engine = SRTBatchEngine(TranslatePipeline(batch_size=10, max_retries=2))
    out_dir = tmp_path / "out"
    tasks = engine.plan_tasks(
        [f1, f2],
        ["vi", "en", "ja"],
        provider_id="dummy",
        model_id="auto",
        output_dir=out_dir,
        organize_by_language=True,
    )
    assert len(tasks) == 6
    assert len({tk.job_id for tk in tasks}) == 6
    assert len({tk.output_path for tk in tasks}) == 6

    prov = _DummyProvider(fail_once=True)  # Tự động retry khi mất kết nối tạm thời
    done_tasks = engine.run_batch(
        tasks,
        provider_resolver=lambda _pid: prov,
        bilingual=True,
        checkpoint_dir=tmp_path / "cp",
        control=TaskControl(),
    )
    assert all(tk.status == "done" and tk.progress_pct == 100 for tk in done_tasks)
    # Không ghi đè file gốc & giữ nguyên 100% timestamp
    assert "Hello 1" in f1.read_text(encoding="utf-8")
    for tk in done_tasks:
        assert tk.output_path.is_file()
        assert tk.output_path.resolve() != tk.source_path.resolve()
        reloaded = load_subtitle(tk.output_path)
        orig = load_subtitle(tk.source_path)
        ok_ts, _ = verify_timestamp_integrity(orig.segments, reloaded.segments)
        assert ok_ts is True
        assert f"[{tk.target_lang}]" in reloaded.segments[0].source_text  # Đúng ngôn ngữ đích, không bị lẫn!

    # Không ghi đè nếu gọi build_non_overwriting_output_path lần 2
    p_again = build_non_overwriting_output_path(f1, "vi", output_dir=out_dir, organize_by_language=True, bilingual=True)
    assert p_again != done_tasks[0].output_path
