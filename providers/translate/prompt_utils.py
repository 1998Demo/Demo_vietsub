from __future__ import annotations

import json
import re

from core.models import GlossaryEntry, Segment, TranslateContext


def build_translation_system_prompt(context: TranslateContext, glossary: list[GlossaryEntry]) -> str:
    lines = [
        "Bạn là biên dịch viên phụ đề phim chuyên nghiệp.",
        f"Hãy dịch các câu thoại sang ngôn ngữ đích '{context.target_lang}' tự nhiên, giàu cảm xúc, đúng ngữ cảnh.",
        "QUY TẮC BẮT BUỘC:",
        "1. Trả về DUY NHẤT một JSON object có dạng: {\"translations\": [\"...\", \"...\"]}.",
        "2. Mảng 'translations' PHẢI có số phần tử BẰNG ĐÚNG số câu đầu vào và đúng thứ tự 1-1.",
        "3. Không gộp dòng, không tách dòng, không thêm lời giải thích ngoài JSON.",
        "4. PHÂN TÍCH NHÂN VẬT & XƯNG HÔ: Đọc toàn bộ ngữ cảnh để xác định vai vế/mối quan hệ nhân vật (vợ chồng, bạn thân, ông cháu, cấp trên/cấp dưới...) và giữ cách xưng hô tiếng Việt thật nhất quán, sát nghĩa.",
        "5. KHỚP THỜI LƯỢNG LỒNG TIẾNG: Mỗi câu có trường 'duration_sec' và 'max_words' (số từ tiếng Việt tối đa để đọc tự nhiên ~3.9 từ/giây vừa khớp khung phụ đề). Dịch súc tích, không lê thê vượt quá 'max_words' để giọng đọc và phụ đề khớp chặt thời gian.",
        "6. Nếu phát hiện lỗi nhận dạng âm thanh (ASR sai chữ đồng âm tên riêng/từ lóng), hãy tự hiệu đính theo đúng ngữ cảnh trước khi dịch.",
    ]
    if glossary:
        lines.append("\nTỪ ĐIỂN KHÓA (bắt buộc giữ đúng bản dịch):")
        for g in glossary:
            note = f" ({g.note})" if g.note else ""
            lines.append(f"- {g.source_term} => {g.target_term}{note}")

    if context.pronouns:
        lines.append("\nBẢNG XƯNG HÔ NHÂN VẬT:")
        for p in context.pronouns:
            note = f" ({p.note})" if p.note else ""
            lines.append(
                f"- {p.speaker} nói với {p.listener}: tự xưng '{p.self_pronoun}', gọi '{p.other_pronoun}'{note}"
            )
    return "\n".join(lines)


def build_translation_user_prompt(segments: list[Segment], context: TranslateContext) -> str:
    payload = {
        "before_context": [
            {"index": s.index, "speaker": s.speaker_id, "text": s.translated_text or s.source_text}
            for s in context.before_segments
        ],
        "lines_to_translate": [
            {
                "index": s.index,
                "speaker": s.speaker_id,
                "duration_sec": round(max(0.3, (s.end_ms - s.start_ms) / 1000.0), 2),
                "max_words": max(2, int(round(max(0.4, (s.end_ms - s.start_ms) / 1000.0) * 3.9))),
                "text": s.source_text,
            }
            for s in segments
        ],
        "after_context": [
            {"index": s.index, "speaker": s.speaker_id, "text": s.source_text}
            for s in context.after_segments
        ],
    }
    return (
        f"Hãy dịch đúng {len(segments)} câu trong mảng 'lines_to_translate' "
        "(chỉ dịch 'lines_to_translate', KHÔNG dịch phần context trước/sau).\n"
        f"Trả về JSON {{\"translations\": [...]}} với đúng {len(segments)} phần tử:\n"
        + json.dumps(payload, ensure_ascii=False, indent=2)
    )


def parse_translations_json(raw_text: str) -> list[str]:
    """Tách mảng translations từ phản hồi JSON hoặc văn bản đánh số của LLM (chịu được markdown & object)."""
    cleaned = (raw_text or "").strip()
    cleaned = re.sub(r"<think>[\s\S]*?</think>", "", cleaned, flags=re.IGNORECASE).strip()
    fence_match = re.search(r"```(?:json)?\s*([\s\S]*?)```", cleaned, flags=re.IGNORECASE)
    if fence_match:
        cleaned = fence_match.group(1).strip()

    def _extract_item(it: object) -> str:
        if isinstance(it, dict):
            val = it.get("text") or it.get("translation") or it.get("translated") or it.get("vi") or ""
            return str(val).strip()
        return str(it).strip()

    try:
        data = json.loads(cleaned)
    except Exception:
        m_obj = re.search(r"\{[\s\S]*\}", cleaned)
        m_arr = re.search(r"\[[\s\S]*\]", cleaned)
        cand = m_obj.group(0) if (m_obj and (not m_arr or m_obj.start() < m_arr.start())) else (m_arr.group(0) if m_arr else "")
        data = json.loads(cand) if cand else None

    if isinstance(data, dict) and isinstance(data.get("translations"), list):
        return [_extract_item(item) for item in data["translations"]]
    if isinstance(data, list):
        return [_extract_item(item) for item in data]
    if isinstance(data, dict) and all(str(k).isdigit() for k in data.keys()):
        return [_extract_item(data[k]) for k in sorted(data.keys(), key=lambda x: int(x))]

    # Dự phòng: nếu LLM trả danh sách đánh số `1| ...` hoặc `1. ...`
    numbered: list[tuple[int, str]] = []
    for ln in cleaned.splitlines():
        m = re.match(r"^\s*\[?(\d+)\]?\s*[\|｜\.\):]\s*(.+)$", ln.strip())
        if m:
            numbered.append((int(m.group(1)), m.group(2).strip()))
    if numbered:
        numbered.sort(key=lambda x: x[0])
        return [t for _, t in numbered]

    raise ValueError("Phản hồi JSON không chứa mảng 'translations' hợp lệ.")
