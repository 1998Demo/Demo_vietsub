from __future__ import annotations

import json
import re

from core.models import GlossaryEntry, Segment, TranslateContext


def build_translation_system_prompt(context: TranslateContext, glossary: list[GlossaryEntry]) -> str:
    from core.openai_translation_engine import CINEMATIC_TRANSLATION_SYSTEM_PROMPT, FILM_GENRE_GUIDES

    lines = [
        CINEMATIC_TRANSLATION_SYSTEM_PROMPT,
        f"\nNGÔN NGỮ ĐÍCH: '{context.target_lang}'.",
        "ĐỊNH DẠNG ĐẦU RA BẮT BUỘC:",
        "Trả về DUY NHẤT một JSON object dạng: {\"items\": [{\"id\": \"<exact_id>\", \"translated_text\": \"...\", \"dubbing_text\": \"...\"}]}.",
        "Mỗi phần tử PHẢI giữ ĐÚNG trường 'id' của câu đầu vào. Không gộp dòng, không bỏ sót ID, không trả về chữ Trung trong bản dịch tiếng Việt.",
    ]
    if getattr(context, "genre", "") in FILM_GENRE_GUIDES:
        lines.append(f"\nTHỂ LOẠI PHIM:\n{FILM_GENRE_GUIDES[context.genre]}")
    tr_style = str(getattr(context, "translation_style", "") or "").strip()
    if tr_style and tr_style.lower() not in ("none", "không sử dụng"):
        lines.append(f"\nPHONG CÁCH DỊCH NGƯỜI DÙNG CHỌN: {tr_style}")
    adv = getattr(context, "advanced_options", None) or {}
    if isinstance(adv, dict) and adv:
        adv_rules: list[str] = []
        if adv.get("optimize_cps"):
            adv_rules.append("- Tối ưu độ dài câu theo CPS (khoảng 15–18 ký tự/giây) để dễ đọc và khớp hình.")
        if adv.get("detect_characters"):
            adv_rules.append("- Phân biệt rõ giọng điệu, vai vế từng nhân vật nói.")
        if adv.get("smart_pronouns"):
            adv_rules.append("- Xưng hô tiếng Việt tự nhiên, nhất quán theo quan hệ nhân vật.")
        if adv.get("keep_proper_nouns"):
            adv_rules.append("- Giữ chính xác tên riêng, chức danh, địa danh, số liệu.")
        if adv.get("keep_timestamps"):
            adv_rules.append("- Giữ đúng ranh giới nội dung từng câu theo timestamp gốc, không dồn ý sang câu khác.")
        if adv.get("optimize_tts"):
            adv_rules.append("- Tối ưu trường dubbing_text tự nhiên, thuận miệng để đọc lồng tiếng TTS.")
        if adv_rules:
            lines.append("\nTÙY CHỌN NÂNG CAO BẮT BUỘC:\n" + "\n".join(adv_rules))
    custom_p = str(getattr(context, "custom_prompt", "") or "").strip()
    if custom_p:
        lines.append(f"\nPROMPT BỔ SUNG TỪ NGƯỜI DÙNG (ƯU TIÊN TUÂN THỦ):\n{custom_p}")
    if getattr(context, "character_memory_text", ""):
        lines.append(f"\n{context.character_memory_text}")
    if glossary:
        lines.append("\nTỪ ĐIỂN KHÓA (bắt buộc giữ đúng 100%):")
        for g in glossary:
            note = f" ({g.note})" if g.note else ""
            lines.append(f"- {g.source_term} => {g.target_term}{note}")

    if context.pronouns:
        lines.append("\nBẢNG XƯNG HÔ NHÂN VẬT (ƯU TIÊN CAO NHẤT):")
        for p in context.pronouns:
            note = f" ({p.note})" if p.note else ""
            lines.append(
                f"- {p.speaker} nói với {p.listener}: tự xưng '{p.self_pronoun}', gọi '{p.other_pronoun}'{note}"
            )
    return "\n".join(lines)


def build_translation_user_prompt(segments: list[Segment], context: TranslateContext) -> str:
    payload = {
        "before_context": [
            {"id": s.stable_id, "index": s.index, "speaker": s.speaker_id, "text": s.translated_text or s.source_text}
            for s in context.before_segments
        ],
        "lines_to_translate": [
            {
                "id": s.stable_id,
                "index": s.index,
                "speaker": s.speaker_id,
                "duration_sec": round(max(0.25, (s.end_ms - s.start_ms) / 1000.0), 2),
                "target_words": max(1, int(round(max(0.3, (s.end_ms - s.start_ms) / 1000.0) * 3.9))),
                "text": s.source_text,
            }
            for s in segments
        ],
        "after_context": [
            {"id": s.stable_id, "index": s.index, "speaker": s.speaker_id, "text": s.source_text}
            for s in context.after_segments
        ],
    }
    return (
        f"Hãy dịch ĐÚNG {len(segments)} câu trong 'lines_to_translate' (KHÔNG dịch context trước/sau).\n"
        f"Trả về JSON {{\"items\": [{{\"id\": \"...\", \"translated_text\": \"...\", \"dubbing_text\": \"...\"}}]}} với đủ {len(segments)} ID khớp 1-1:\n"
        + json.dumps(payload, ensure_ascii=False, indent=2)
    )


def sanitize_subtitle_text(text: str) -> str:
    """Làm sạch tuyệt đối văn bản phụ đề để KHÔNG BAO GIỜ lọt JSON thô, tên trường kỹ thuật hay Cue ID lên video (§05)."""
    s = str(text or "").strip()
    if not s:
        return ""
    # Loại bỏ markdown code fence nếu có
    s = re.sub(r"```(?:json)?", "", s, flags=re.IGNORECASE).replace("```", "").strip()
    # Nếu một câu bị lọt dạng JSON object đơn lẻ -> bóc trường text/translated_text
    if s.startswith("{") and s.endswith("}"):
        try:
            obj = json.loads(s)
            if isinstance(obj, dict):
                for k in ("translated_text", "translation", "dubbing_text", "text", "vi"):
                    v = obj.get(k)
                    if isinstance(v, str) and v.strip():
                        s = v.strip()
                        break
                else:
                    return ""
        except Exception:
            pass
    # Loại bỏ các tiền tố kỹ thuật bị lọt như [cue_idx_00001], "translated_text": "...", "dubbing_text": "..."
    for _ in range(3):
        prev = s
        s = re.sub(r'^\s*\[?\s*cue_(?:idx_)?\d+\s*\]?\s*[:|\-]?\s*', "", s, flags=re.IGNORECASE).strip()
        s = re.sub(r'^\s*"?(?:translated_text|dubbing_text|source_text|cue_id|id)"?\s*[:=]\s*', "", s, flags=re.IGNORECASE).strip()
        if s.startswith('"') and s.endswith('"') and len(s) >= 2:
            s = s[1:-1].strip()
        if s == prev:
            break
    # Nếu vẫn còn dấu hiệu JSON cấu trúc nguyên khối không phải thoại thật -> chặn
    if re.search(r'"\s*(?:translated_text|dubbing_text|items)\s*"\s*:', s):
        m = re.search(r'"translated_text"\s*:\s*"([^"]+)"', s)
        if m:
            s = m.group(1).strip()
        else:
            return ""
    return s.strip()


def parse_translations_by_id(raw_text: str, expected_segments: list[Segment]) -> tuple[list[str], list[str]]:
    """Phân tích phản hồi JSON theo ID ổn định (chống lệch dòng). Trả về (translated_list, dubbing_list)."""
    cleaned = (raw_text or "").strip()
    cleaned = re.sub(r"<think>[\s\S]*?</think>", "", cleaned, flags=re.IGNORECASE).strip()
    fence_match = re.search(r"```(?:json)?\s*([\s\S]*?)```", cleaned, flags=re.IGNORECASE)
    if fence_match:
        cleaned = fence_match.group(1).strip()

    data = None
    try:
        data = json.loads(cleaned)
    except Exception:
        m_obj = re.search(r"\{[\s\S]*\}", cleaned)
        if m_obj:
            try:
                data = json.loads(m_obj.group(0))
            except Exception:
                data = None

    if isinstance(data, dict) and isinstance(data.get("items"), list):
        by_id: dict[str, tuple[str, str]] = {}
        for it in data["items"]:
            if not isinstance(it, dict):
                continue
            cid = str(it.get("id") or "").strip()
            tr = str(it.get("translated_text") or it.get("translation") or it.get("text") or "").strip()
            dub = str(it.get("dubbing_text") or tr).strip()
            if cid:
                by_id[cid] = (tr, dub)
        if by_id and all(s.stable_id in by_id for s in expected_segments):
            trs = [sanitize_subtitle_text(by_id[s.stable_id][0]) for s in expected_segments]
            dubs = [sanitize_subtitle_text(by_id[s.stable_id][1]) or sanitize_subtitle_text(by_id[s.stable_id][0]) for s in expected_segments]
            return trs, dubs

    # Fallback tương thích ngược cho các provider khác trả {"translations": [...]}
    trs = [sanitize_subtitle_text(t) for t in parse_translations_json(raw_text)]
    return trs, list(trs)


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
