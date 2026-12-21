from __future__ import annotations

from collections.abc import Callable

from core.models import GlossaryEntry, PronounRule, Segment, TranslateContext
from core.task_queue import TaskControl
from providers.translate.base import TranslateProvider


class BatchLineCountMismatchError(RuntimeError):
    """Báo lỗi khi nhà cung cấp dịch trả sai số dòng sau khi đã dịch lại đủ số lần thử."""


class TranslatePipeline:
    """Pipeline dịch theo lô kèm ngữ cảnh trước/sau, từ điển khóa, bảng xưng hô và tự dịch lại khi lệch số dòng."""

    def __init__(
        self,
        batch_size: int = 15,
        context_window: int = 3,
        max_retries: int = 2,
    ) -> None:
        self.batch_size = max(1, int(batch_size))
        self.context_window = max(0, int(context_window))
        self.max_retries = max(0, int(max_retries))

    def translate_segments(
        self,
        provider: TranslateProvider,
        segments: list[Segment],
        glossary: list[GlossaryEntry] | None = None,
        pronouns: list[PronounRule] | None = None,
        model: str = "",
        source_lang: str = "auto",
        target_lang: str = "vi",
        indices: list[int] | None = None,
        control: TaskControl | None = None,
        on_progress: Callable[[int, int, str], None] | None = None,
    ) -> list[Segment]:
        glossary_list = glossary or []
        pronoun_list = pronouns or []

        if indices is not None:
            selected_positions = sorted({i for i in indices if 0 <= i < len(segments)})
        else:
            selected_positions = list(range(len(segments)))

        total = len(selected_positions)
        if total == 0:
            return segments

        done = 0
        for start in range(0, total, self.batch_size):
            if control:
                control.check_point()

            batch_positions = selected_positions[start : start + self.batch_size]
            batch_segments = [segments[pos] for pos in batch_positions]
            first_pos = batch_positions[0]
            last_pos = batch_positions[-1]

            before_segs = segments[max(0, first_pos - self.context_window) : first_pos]
            after_segs = segments[last_pos + 1 : min(len(segments), last_pos + 1 + self.context_window)]

            context = TranslateContext(
                before_segments=before_segs,
                after_segments=after_segs,
                pronouns=pronoun_list,
                source_lang=source_lang,
                target_lang=target_lang,
                model=model,
            )

            translated_batch: list[str] | None = None
            last_len = -1
            for attempt in range(self.max_retries + 1):
                if control:
                    control.check_point()
                if on_progress:
                    retry_note = f" (thử lại lần {attempt})" if attempt > 0 else ""
                    on_progress(
                        done,
                        total,
                        f"Đang dịch lô dòng {batch_segments[0].index}–{batch_segments[-1].index}{retry_note}...",
                    )
                candidate = provider.translate(batch_segments, context, glossary_list)
                last_len = len(candidate)
                if last_len == len(batch_segments):
                    translated_batch = candidate
                    break

            if translated_batch is None:
                raise BatchLineCountMismatchError(
                    f"Lệch số dòng ở lô {batch_segments[0].index}–{batch_segments[-1].index}: "
                    f"cần {len(batch_segments)} dòng nhưng nhận {last_len} dòng sau {self.max_retries + 1} lần thử."
                )

            for pos, text in zip(batch_positions, translated_batch):
                segments[pos].translated_text = text

            done += len(batch_positions)
            if on_progress:
                on_progress(done, total, f"Đã dịch {done}/{total} dòng.")

        return segments
