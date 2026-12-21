from __future__ import annotations

import pytest

from core.models import (
    ConnectionCheckResult,
    ConnectionStatus,
    GlossaryEntry,
    ModelInfo,
    PronounRule,
    ProviderSpec,
    Segment,
    TranslateContext,
)
from core.task_queue import TaskCancelledError, TaskControl
from core.translate_pipeline import BatchLineCountMismatchError, TranslatePipeline
from providers.translate.base import TranslateProvider
from providers.translate.mock_translate import MockTranslateProvider


class _FlakyTranslateProvider(TranslateProvider):
    """Giả lập lỗi lệch số dòng ở lần gọi đầu tiên, đúng ở lần thử lại."""

    def __init__(self, fail_times: int = 1) -> None:
        super().__init__(ProviderSpec(id="flaky", name="Flaky", kind="translate", adapter="", implemented=True))
        self.fail_times = fail_times
        self.calls = 0
        self.seen_contexts: list[TranslateContext] = []

    def check_connection(self) -> ConnectionCheckResult:
        return ConnectionCheckResult(True, ConnectionStatus.CONNECTED, "ok")

    def list_models(self) -> list[ModelInfo]:
        return [ModelInfo("m1", "M1")]

    def translate(
        self,
        segments: list[Segment],
        context: TranslateContext,
        glossary: list[GlossaryEntry],
    ) -> list[str]:
        self.calls += 1
        self.seen_contexts.append(context)
        if self.calls <= self.fail_times:
            return ["thiếu dòng"]  # Cố tình trả sai số lượng
        return [f"OK:{s.source_text}" for s in segments]


def test_translate_pipeline_batches_context_and_glossary() -> None:
    spec = ProviderSpec(id="mock_translate", name="Mock", kind="translate", adapter="", implemented=True)
    provider = MockTranslateProvider(spec=spec)
    segments = [
        Segment(index=i, start_ms=(i - 1) * 1000, end_ms=i * 1000, source_text=f"Hello Hikari {i}")
        for i in range(1, 6)
    ]
    glossary = [GlossaryEntry(source_term="Hikari", target_term="Ánh Sáng")]
    pronouns = [PronounRule(speaker="A", listener="B", self_pronoun="anh", other_pronoun="em")]

    pipe = TranslatePipeline(batch_size=2, context_window=1, max_retries=1)
    pipe.translate_segments(provider, segments, glossary=glossary, pronouns=pronouns, model="mock-vi-fast")

    assert all("Ánh Sáng" in s.translated_text for s in segments)
    assert len([s for s in segments if s.translated_text]) == 5


def test_translate_pipeline_retries_on_line_count_mismatch() -> None:
    flaky = _FlakyTranslateProvider(fail_times=1)
    segments = [
        Segment(index=1, start_ms=0, end_ms=1000, source_text="A"),
        Segment(index=2, start_ms=1000, end_ms=2000, source_text="B"),
        Segment(index=3, start_ms=2000, end_ms=3000, source_text="C"),
    ]
    pipe = TranslatePipeline(batch_size=3, context_window=1, max_retries=2)
    pipe.translate_segments(flaky, segments)
    assert flaky.calls == 2
    assert [s.translated_text for s in segments] == ["OK:A", "OK:B", "OK:C"]


def test_translate_pipeline_raises_when_mismatch_persists() -> None:
    flaky = _FlakyTranslateProvider(fail_times=5)
    segments = [
        Segment(index=1, start_ms=0, end_ms=1000, source_text="A"),
        Segment(index=2, start_ms=1000, end_ms=2000, source_text="B"),
    ]
    pipe = TranslatePipeline(batch_size=2, context_window=0, max_retries=1)
    with pytest.raises(BatchLineCountMismatchError):
        pipe.translate_segments(flaky, segments)


def test_translate_pipeline_respects_cancel() -> None:
    spec = ProviderSpec(id="mock_translate", name="Mock", kind="translate", adapter="", implemented=True)
    provider = MockTranslateProvider(spec=spec)
    segments = [Segment(index=1, start_ms=0, end_ms=1000, source_text="A")]
    control = TaskControl()
    control.cancel()
    pipe = TranslatePipeline(batch_size=1)
    with pytest.raises(TaskCancelledError):
        pipe.translate_segments(provider, segments, control=control)
