from __future__ import annotations

from core.models import GlossaryEntry, ProviderSpec, Segment, TranslateContext
from core.translate_pipeline import TranslatePipeline
from providers.translate.base import TranslateProvider
from providers.translate.gemini_web_adapter import GeminiWebTranslateProvider
from providers.translate.prompt_utils import parse_translations_json


class _FlakyLargeBatchProvider(TranslateProvider):
    """Giả lập model bị lệch số dòng khi lô > 4 câu (giống lỗi thực tế 'cần 15 dòng nhưng nhận 1 dòng')."""

    def __init__(self) -> None:
        super().__init__(ProviderSpec(id="flaky_llm", name="Flaky LLM", kind="translate", adapter="x", implemented=True))
        self.calls: list[int] = []

    def check_connection(self):  # pragma: no cover
        raise NotImplementedError

    def list_models(self):  # pragma: no cover
        return []

    def translate(self, segments: list[Segment], context: TranslateContext, glossary: list[GlossaryEntry]) -> list[str]:
        self.calls.append(len(segments))
        if len(segments) > 4:
            # Lỗi lệch dòng: trả về 1 dòng gộp thay vì N dòng
            return ["Dòng gộp lỗi"]
        return [f"VI_{s.index}_{s.source_text}" for s in segments]


def test_adaptive_binary_split_recovers_line_count_mismatch_100_percent() -> None:
    segs = [Segment(index=i, start_ms=(i - 1) * 1000, end_ms=i * 1000, source_text=f"SRC_{i}") for i in range(1, 16)]
    prov = _FlakyLargeBatchProvider()
    pipe = TranslatePipeline(batch_size=15, context_window=2, max_retries=2)

    out = pipe.translate_segments(prov, segs)
    assert len(out) == 15
    for i, s in enumerate(out, start=1):
        assert s.index == i
        assert s.translated_text == f"VI_{i}_SRC_{i}"
        assert s.start_ms == (i - 1) * 1000 and s.end_ms == i * 1000
    # Xác nhận đã tự chia nhỏ lô (15 -> 7+8 -> 3+4 + 4+4)
    assert any(n <= 4 for n in prov.calls)


def test_gemini_web_parser_handles_markdown_chatter_and_json_variants() -> None:
    p = GeminiWebTranslateProvider._parse_batch_response

    # 1. Markdown bold + thinking tag + lời chào đầu
    raw1 = "<think>suy nghĩ</think>\nDưới đây là bản dịch:\n**1|** Xin chào\n**2|** Tạm biệt\n**3|** Hẹn gặp lại"
    assert p(raw1, 3) == ["Xin chào", "Tạm biệt", "Hẹn gặp lại"]

    # 2. JSON object có key translations
    raw2 = '```json\n{"translations": [{"id": 1, "text": "Câu một"}, {"id": 2, "text": "Câu hai"}]}\n```'
    assert p(raw2, 2) == ["Câu một", "Câu hai"]

    # 3. Định dạng [1] ... [2] ...
    raw3 = "[1] Đi thôi\n[2] Chờ tôi với"
    assert p(raw3, 2) == ["Đi thôi", "Chờ tôi với"]


def test_prompt_utils_parse_translations_json_resilient() -> None:
    assert parse_translations_json('{"1": "Một", "2": "Hai"}') == ["Một", "Hai"]
    assert parse_translations_json('[{"text": "A"}, {"translation": "B"}]') == ["A", "B"]
    assert parse_translations_json("1| Dòng 1\n2| Dòng 2") == ["Dòng 1", "Dòng 2"]
