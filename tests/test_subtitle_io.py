from __future__ import annotations

from pathlib import Path

from core.subtitle_io import export_subtitle, load_subtitle, parse_ass, parse_srt, parse_txt_script


def test_srt_roundtrip_preserves_timestamps_and_order(tmp_path: Path) -> None:
    srt_text = (
        "1\n"
        "00:00:01,250 --> 00:00:03,500\n"
        "Hello world!\n\n"
        "2\n"
        "00:00:04,000 --> 00:00:06,750\n"
        "Line one\n"
        "Line two\n"
    )
    src = tmp_path / "sample.srt"
    src.write_text(srt_text, encoding="utf-8")

    doc = load_subtitle(src)
    assert doc.format == "srt"
    assert len(doc.segments) == 2
    assert doc.segments[0].start_ms == 1250
    assert doc.segments[0].end_ms == 3500
    assert doc.segments[1].start_ms == 4000
    assert doc.segments[1].end_ms == 6750

    doc.segments[0].translated_text = "Xin chào thế giới!"
    doc.segments[1].translated_text = "Dòng một\nDòng hai"

    out = export_subtitle(doc, tmp_path / "out.srt", use_translated=True)
    reloaded = load_subtitle(out)
    assert [s.start_ms for s in reloaded.segments] == [1250, 4000]
    assert [s.end_ms for s in reloaded.segments] == [3500, 6750]
    assert [s.source_text for s in reloaded.segments] == ["Xin chào thế giới!", "Dòng một\nDòng hai"]


def test_ass_roundtrip_preserves_header_and_timestamps(tmp_path: Path) -> None:
    ass_text = (
        "[Script Info]\n"
        "Title: Hikari Test\n"
        "ScriptType: v4.00+\n\n"
        "[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
        "Dialogue: 0,0:00:01.00,0:00:03.50,Default,Minh,0,0,0,,Good morning!\\NHow are you?\n"
        "Dialogue: 0,0:00:04.10,0:00:06.00,Default,Lan,0,0,0,,I am fine.\n"
    )
    src = tmp_path / "sample.ass"
    src.write_text(ass_text, encoding="utf-8")

    doc = load_subtitle(src)
    assert doc.format == "ass"
    assert len(doc.segments) == 2
    assert doc.segments[0].speaker_id == "Minh"
    assert doc.segments[1].speaker_id == "Lan"
    assert doc.segments[0].start_ms == 1000
    assert doc.segments[0].end_ms == 3500

    doc.segments[0].translated_text = "Chào buổi sáng!\nBạn khỏe không?"
    doc.segments[1].translated_text = "Mình khỏe."

    out = export_subtitle(doc, tmp_path / "out.ass", use_translated=True)
    exported_text = out.read_text(encoding="utf-8")
    assert "Title: Hikari Test" in exported_text
    assert "0:00:01.00,0:00:03.50,Default,Minh" in exported_text
    assert "Chào buổi sáng!\\NBạn khỏe không?" in exported_text


def test_txt_script_preserves_speaker_and_order(tmp_path: Path) -> None:
    txt = "An: Hello there\nBình: Nice to meet you\nPlain narrator line\n"
    src = tmp_path / "script.txt"
    src.write_text(txt, encoding="utf-8")

    doc = load_subtitle(src)
    assert doc.format == "txt"
    assert [s.speaker_id for s in doc.segments] == ["An", "Bình", "NV1"]

    doc.segments[0].translated_text = "Chào bạn"
    doc.segments[1].translated_text = "Rất vui được gặp bạn"
    doc.segments[2].translated_text = "Dòng dẫn chuyện"

    out = export_subtitle(doc, tmp_path / "out.txt", use_translated=True)
    lines = out.read_text(encoding="utf-8").strip().splitlines()
    assert lines == [
        "An: Chào bạn",
        "Bình: Rất vui được gặp bạn",
        "Dòng dẫn chuyện",
    ]
