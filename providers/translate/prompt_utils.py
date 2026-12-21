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
            {"index": s.index, "speaker": s.speaker_id, "text": s.source_text}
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
    """Tách mảng translations từ phản hồi JSON của LLM (chịu được markdown code fence nếu có)."""
    cleaned = raw_text.strip()
    fence_match = re.search(r"```(?:json)?\s*([\s\S]*?)```", cleaned, flags=re.IGNORECASE)
    if fence_match:
        cleaned = fence_match.group(1).strip()

    data = json.loads(cleaned)
    if isinstance(data, dict) and isinstance(data.get("translations"), list):
        return [str(item) for item in data["translations"]]
    if isinstance(data, list):
        return [str(item) for item in data]
    raise ValueError("Phản hồi JSON không chứa mảng 'translations' hợp lệ.")
