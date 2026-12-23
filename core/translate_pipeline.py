from __future__ import annotations

import time
from collections.abc import Callable

from core.models import GlossaryEntry, PronounRule, Segment, TranslateContext
from core.task_queue import TaskControl
from providers.translate.base import TranslateProvider


class BatchLineCountMismatchError(RuntimeError):
    """Báo lỗi khi nhà cung cấp dịch trả sai số dòng sau khi đã dịch lại đủ số lần thử."""


class TranslatePipeline:
    """Pipeline dịch theo lô kèm ngữ cảnh trước/sau, từ điển khóa, bảng xưng hô, tự lưu từng lô & tiếp tục khi gặp lỗi."""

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
        skip_completed: bool = False,
        control: TaskControl | None = None,
        on_progress: Callable[[int, int, str], None] | None = None,
        on_batch_saved: Callable[[list[Segment]], None] | None = None,
        on_segment_translated: Callable[[Segment], None] | None = None,
    ) -> list[Segment]:
        glossary_list = glossary or []
        pronoun_list = pronouns or []

        if indices is not None:
            selected_positions = sorted({i for i in indices if 0 <= i < len(segments)})
        else:
            selected_positions = list(range(len(segments)))
            if skip_completed:
                selected_positions = [i for i in selected_positions if not (segments[i].translated_text or "").strip()]

        total = len(selected_positions)
        if total == 0:
            if on_progress:
                on_progress(1, 1, "Tất cả các dòng đã có bản dịch.")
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
                try:
                    candidate = provider.translate(batch_segments, context, glossary_list)
                except Exception as exc:
                    # Phân loại lỗi: KHÔNG retry 401 (hết phiên) hoặc 403 (Permission Denied)!
                    http_status = int(getattr(exc, "http_status", 0) or 0)
                    retryable = getattr(exc, "retryable", None)
                    if http_status in (401, 403) or retryable is False:
                        raise
                    if http_status == 429 and attempt < self.max_retries:
                        wait_s = min(60.0, max(3.0, float(getattr(exc, "retry_after_sec", 15.0) or 15.0)))
                        if on_progress:
                            on_progress(done, total, f"Đạt giới hạn (429), tạm chờ {int(wait_s)}s trước khi thử lại...")
                        end_t = time.monotonic() + wait_s
                        while time.monotonic() < end_t:
                            if control:
                                control.check_point()
                            time.sleep(0.4)
                        continue
                    if retryable is True and attempt < self.max_retries:
                        time.sleep(1.5)
                        continue
                    raise

                last_len = len(candidate)
                if last_len == len(batch_segments):
                    # Không chấp nhận bản dịch trống toàn bộ
                    non_empty = sum(1 for t in candidate if (t or "").strip())
                    if non_empty == 0:
                        if attempt < self.max_retries:
                            time.sleep(1.0)
                            continue
                        raise RuntimeError(
                            f"Kết quả dịch ở lô {batch_segments[0].index}–{batch_segments[-1].index} bị trống hoàn toàn."
                        )
                    translated_batch = candidate
                    break

            if translated_batch is None:
                raise BatchLineCountMismatchError(
                    f"Lệch số dòng ở lô {batch_segments[0].index}–{batch_segments[-1].index}: "
                    f"cần {len(batch_segments)} dòng nhưng nhận {last_len} dòng sau {self.max_retries + 1} lần thử."
                )

            from core.offline_translate_manager import strip_reasoning_tags

            saved_segs: list[Segment] = []
            for pos, text in zip(batch_positions, translated_batch):
                cleaned = strip_reasoning_tags(text or "").strip()
                segments[pos].translated_text = cleaned
                # Duration-Aware check: ước lượng tốc độ nói tiếng Việt (~5.8 từ/giây tối đa để khớp thời lượng)
                dur_sec = max(0.3, (segments[pos].end_ms - segments[pos].start_ms) / 1000.0)
                word_cnt = len(cleaned.split())
                if not cleaned:
                    segments[pos].duration_warning = "LỖI: Bản dịch trống"
                elif word_cnt > max(6, int(round(dur_sec * 6.2))):
                    segments[pos].duration_warning = f"Dài so với thời lượng ({word_cnt} từ / {dur_sec:.1f}s)"
                else:
                    if not (segments[pos].duration_warning or "").startswith("LỖI"):
                        segments[pos].duration_warning = ""
                saved_segs.append(segments[pos])
                if on_segment_translated:
                    on_segment_translated(segments[pos])

            # Tự động lưu ngay từng lô dịch thành công để không mất dữ liệu nếu lô sau gặp lỗi
            if on_batch_saved:
                on_batch_saved(saved_segs)

            done += len(batch_positions)
            if on_progress:
                on_progress(done, total, f"Đã dịch và lưu {done}/{total} dòng.")

        return segments
