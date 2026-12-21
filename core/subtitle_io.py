from __future__ import annotations

import re
from pathlib import Path

from core.models import Segment, SubtitleDocument

_SRT_TIME_RE = re.compile(
    r"(\d{1,2}):(\d{2}):(\d{2})[,.](\d{3})\s*-->\s*(\d{1,2}):(\d{2}):(\d{2})[,.](\d{3})"
)
_ASS_TIME_RE = re.compile(r"(\d+):(\d{2}):(\d{2})\.(\d{2})")
_SPEAKER_PREFIX_RE = re.compile(r"^\s*(?:\[([^\]]+)\]|([A-Za-zÀ-ỹ0-9_ -]{1,24}))\s*:\s*(.+)$")


def ms_to_srt_time(ms: int) -> str:
    ms = max(0, int(ms))
    hours, rem = divmod(ms, 3_600_000)
    minutes, rem = divmod(rem, 60_000)
    seconds, millis = divmod(rem, 1_000)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d},{millis:03d}"


def ms_to_ass_time(ms: int) -> str:
    ms = max(0, int(ms))
    hours, rem = divmod(ms, 3_600_000)
    minutes, rem = divmod(rem, 60_000)
    seconds, millis = divmod(rem, 1_000)
    centis = millis // 10
    return f"{hours}:{minutes:02d}:{seconds:02d}.{centis:02d}"


def _parse_ass_time(raw: str) -> int:
    m = _ASS_TIME_RE.match(raw.strip())
    if not m:
        return 0
    h, mi, s, cs = (int(x) for x in m.groups())
    return ((h * 3600 + mi * 60 + s) * 1000) + cs * 10


def _detect_speaker(text: str, default_speaker: str = "NV1") -> tuple[str, str]:
    m = _SPEAKER_PREFIX_RE.match(text)
    if m:
        speaker = (m.group(1) or m.group(2) or default_speaker).strip()
        body = m.group(3).strip()
        if speaker and body and not speaker.lower().startswith("http"):
            return speaker, body
    return default_speaker, text


def parse_srt(content: str, source_path: str = "") -> SubtitleDocument:
    cleaned = content.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    blocks = re.split(r"\n{2,}", cleaned.strip())
    segments: list[Segment] = []
    idx = 1
    for block in blocks:
        lines = [line for line in block.split("\n") if line.strip() != ""]
        if not lines:
            continue
        time_line_idx = -1
        match = None
        for i, line in enumerate(lines):
            m = _SRT_TIME_RE.search(line)
            if m:
                time_line_idx = i
                match = m
                break
        if match is None:
            continue
        h1, m1, s1, ms1, h2, m2, s2, ms2 = (int(x) for x in match.groups())
        start_ms = ((h1 * 3600 + m1 * 60 + s1) * 1000) + ms1
        end_ms = ((h2 * 3600 + m2 * 60 + s2) * 1000) + ms2
        text_lines = lines[time_line_idx + 1 :]
        raw_text = "\n".join(text_lines).strip()
        speaker, _ = _detect_speaker(raw_text)
        segments.append(
            Segment(
                index=idx,
                start_ms=start_ms,
                end_ms=end_ms,
                speaker_id=speaker,
                source_text=raw_text,
            )
        )
        idx += 1
    return SubtitleDocument(format="srt", source_path=source_path, segments=segments)


def serialize_srt(doc: SubtitleDocument, use_translated: bool = True) -> str:
    parts: list[str] = []
    for i, seg in enumerate(doc.segments, start=1):
        text = (seg.translated_text if use_translated and seg.translated_text else seg.source_text).strip()
        parts.append(f"{i}\n{ms_to_srt_time(seg.start_ms)} --> {ms_to_srt_time(seg.end_ms)}\n{text}")
    return "\n\n".join(parts) + ("\n" if parts else "")


def parse_ass(content: str, source_path: str = "") -> SubtitleDocument:
    cleaned = content.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    lines = cleaned.split("\n")
    header_lines: list[str] = []
    segments: list[Segment] = []
    in_events = False
    field_order: list[str] = []
    idx = 1

    for line in lines:
        stripped = line.strip()
        if stripped.lower() == "[events]":
            in_events = True
            header_lines.append(line)
            continue
        if in_events and stripped.lower().startswith("format:"):
            header_lines.append(line)
            field_order = [f.strip().lower() for f in stripped[7:].split(",")]
            continue
        if in_events and stripped.startswith("Dialogue:"):
            body = line.split(":", 1)[1].lstrip()
            num_fields = len(field_order) if field_order else 10
            parts = body.split(",", num_fields - 1)
            if len(parts) < num_fields:
                continue
            keys = field_order if field_order else [
                "layer", "start", "end", "style", "name", "marginl", "marginr", "marginv", "effect", "text"
            ]
            meta = dict(zip(keys, parts))
            start_ms = _parse_ass_time(meta.get("start", "0:00:00.00"))
            end_ms = _parse_ass_time(meta.get("end", "0:00:00.00"))
            raw_text = meta.pop("text", "").replace("\\N", "\n")
            speaker = meta.get("name", "").strip() or meta.get("style", "").strip() or "NV1"
            segments.append(
                Segment(
                    index=idx,
                    start_ms=start_ms,
                    end_ms=end_ms,
                    speaker_id=speaker,
                    source_text=raw_text,
                    ass_meta=meta,
                )
            )
            idx += 1
        else:
            header_lines.append(line)

    return SubtitleDocument(
        format="ass",
        source_path=source_path,
        segments=segments,
        ass_header="\n".join(header_lines).rstrip() + "\n",
    )


def serialize_ass(doc: SubtitleDocument, use_translated: bool = True) -> str:
    header = doc.ass_header or (
        "[Script Info]\nScriptType: v4.00+\n\n"
        "[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    )
    out_lines = [header.rstrip("\n")]
    for seg in doc.segments:
        meta = seg.ass_meta or {}
        text = (seg.translated_text if use_translated and seg.translated_text else seg.source_text).replace("\n", "\\N")
        layer = meta.get("layer", "0")
        start = meta.get("start", ms_to_ass_time(seg.start_ms))
        end = meta.get("end", ms_to_ass_time(seg.end_ms))
        style = meta.get("style", "Default")
        name = meta.get("name", seg.speaker_id)
        ml = meta.get("marginl", "0")
        mr = meta.get("marginr", "0")
        mv = meta.get("marginv", "0")
        eff = meta.get("effect", "")
        out_lines.append(f"Dialogue: {layer},{start},{end},{style},{name},{ml},{mr},{mv},{eff},{text}")
    return "\n".join(out_lines) + "\n"


def parse_txt_script(content: str, source_path: str = "", default_line_ms: int = 2500) -> SubtitleDocument:
    cleaned = content.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    segments: list[Segment] = []
    idx = 1
    for raw_line in cleaned.split("\n"):
        line = raw_line.strip()
        if not line:
            continue
        speaker, body = _detect_speaker(line, default_speaker="NV1")
        has_explicit_speaker = (body != line)
        start_ms = (idx - 1) * default_line_ms
        end_ms = idx * default_line_ms
        segments.append(
            Segment(
                index=idx,
                start_ms=start_ms,
                end_ms=end_ms,
                speaker_id=speaker,
                source_text=body if has_explicit_speaker else line,
                ass_meta={"txt_has_speaker": "1" if has_explicit_speaker else "0"},
            )
        )
        idx += 1
    return SubtitleDocument(format="txt", source_path=source_path, segments=segments)


def serialize_txt_script(doc: SubtitleDocument, use_translated: bool = True) -> str:
    lines: list[str] = []
    for seg in doc.segments:
        text = (seg.translated_text if use_translated and seg.translated_text else seg.source_text).strip()
        if seg.ass_meta.get("txt_has_speaker") == "1":
            lines.append(f"{seg.speaker_id}: {text}")
        else:
            lines.append(text)
    return "\n".join(lines) + ("\n" if lines else "")


def load_subtitle(path: Path) -> SubtitleDocument:
    p = Path(path)
    content = p.read_text(encoding="utf-8-sig")
    ext = p.suffix.lower()
    if ext == ".srt":
        return parse_srt(content, str(p))
    if ext == ".ass":
        return parse_ass(content, str(p))
    if ext == ".txt":
        return parse_txt_script(content, str(p))
    raise ValueError(f"Định dạng chưa hỗ trợ: {ext} (chỉ hỗ trợ .srt, .ass, .txt)")


def export_subtitle(doc: SubtitleDocument, out_path: Path, use_translated: bool = True) -> Path:
    p = Path(out_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    ext = p.suffix.lower().lstrip(".") or doc.format
    if ext == "srt":
        data = serialize_srt(doc, use_translated=use_translated)
    elif ext == "ass":
        data = serialize_ass(doc, use_translated=use_translated)
    elif ext == "txt":
        data = serialize_txt_script(doc, use_translated=use_translated)
    else:
        raise ValueError(f"Định dạng xuất chưa hỗ trợ: .{ext}")
    p.write_text(data, encoding="utf-8")
    return p
