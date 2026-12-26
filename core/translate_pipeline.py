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

    def _call_provider_with_retry(
        self,
        provider: TranslateProvider,
        batch_segments: list[Segment],
        context: TranslateContext,
        glossary_list: list[GlossaryEntry],
        *,
        done: int,
        total: int,
        control: TaskControl | None,
        on_progress: Callable[[int, int, str], None] | None,
    ) -> list[str]:
        """Gọi provider có phân loại lỗi HTTP (không retry 401/403, chờ Retry-After với 429)."""
        last_len = -1
        # Nếu lô > 1 dòng và lệch số dòng thì chỉ thử lại nguyên lô tối đa 1 lần trước khi chia đôi thông minh
        mismatch_retries = min(1, self.max_retries) if len(batch_segments) > 1 else self.max_retries
        attempt = 0
        while True:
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
                http_status = int(getattr(exc, "http_status", 0) or 0)
                retryable = getattr(exc, "retryable", None)
                if http_status in (401, 403) or retryable is False:
                    raise
                if http_status is None and hasattr(exc, "response") and getattr(exc, "response", None) is not None:
                    http_status = getattr(exc.response, "status_code", None)
                if http_status in (429, 500, 502, 503, 504) and attempt < self.max_retries:
                    default_wait = 15.0 if http_status == 429 else min(10.0, 2.0 * (attempt + 1))
                    wait_s = min(60.0, max(2.0, float(getattr(exc, "retry_after_sec", default_wait) or default_wait)))
                    if on_progress:
                        on_progress(done, total, f"Máy chủ AI tạm bận ({http_status}), tự động chờ {int(wait_s)}s và thử lại...")
                    end_t = time.monotonic() + wait_s
                    while time.monotonic() < end_t:
                        if control:
                            control.check_point()
                        time.sleep(0.4)
                    attempt += 1
                    continue
                if (retryable is True or "timeout" in str(exc).lower() or "503" in str(exc)) and attempt < self.max_retries:
                    time.sleep(1.5)
                    attempt += 1
                    continue
                raise

            last_len = len(candidate)
            if last_len == len(batch_segments):
                non_empty = sum(1 for t in candidate if (t or "").strip())
                if non_empty > 0:
                    return candidate
                if attempt < self.max_retries:
                    time.sleep(1.0)
                    attempt += 1
                    continue
                raise RuntimeError(
                    f"Kết quả dịch ở lô {batch_segments[0].index}–{batch_segments[-1].index} bị trống hoàn toàn."
                )

            # Lô chỉ còn 1 dòng mà model trả về nhiều dòng -> gộp sạch thành 1 dòng duy nhất cho đúng câu đó
            if len(batch_segments) == 1 and last_len > 1:
                merged = " ".join((t or "").strip() for t in candidate if (t or "").strip()).strip()
                if merged:
                    return [merged]

            if attempt < mismatch_retries:
                attempt += 1
                time.sleep(0.6)
                continue

            raise BatchLineCountMismatchError(
                f"Lệch số dòng ở lô {batch_segments[0].index}–{batch_segments[-1].index}: "
                f"cần {len(batch_segments)} dòng nhưng nhận {last_len} dòng."
            )

    def _translate_exact_batch(
        self,
        provider: TranslateProvider,
        batch_segments: list[Segment],
        context: TranslateContext,
        glossary_list: list[GlossaryEntry],
        *,
        done: int,
        total: int,
        control: TaskControl | None,
        on_progress: Callable[[int, int, str], None] | None,
    ) -> list[str]:
        """Dịch đảm bảo khớp 1-1 số dòng: nếu lô lớn bị lệch dòng, tự động chia đôi (Adaptive Binary Split)."""
        try:
            return self._call_provider_with_retry(
                provider,
                batch_segments,
                context,
                glossary_list,
                done=done,
                total=total,
                control=control,
                on_progress=on_progress,
            )
        except BatchLineCountMismatchError:
            if len(batch_segments) <= 1:
                raise
            mid = len(batch_segments) // 2
            left_segs = batch_segments[:mid]
            right_segs = batch_segments[mid:]
            if on_progress:
                on_progress(
                    done,
                    total,
                    f"Phát hiện lệch dòng ở lô {batch_segments[0].index}–{batch_segments[-1].index} → tự động chia nhỏ ({len(left_segs)} + {len(right_segs)} câu) để khớp 100%...",
                )
            left_ctx = TranslateContext(
                before_segments=context.before_segments,
                after_segments=right_segs[: self.context_window],
                pronouns=context.pronouns,
                source_lang=context.source_lang,
                target_lang=context.target_lang,
                model=context.model,
            )
            left_res = self._translate_exact_batch(
                provider,
                left_segs,
                left_ctx,
                glossary_list,
                done=done,
                total=total,
                control=control,
                on_progress=on_progress,
            )
            right_ctx = TranslateContext(
                before_segments=left_segs[-self.context_window :] if self.context_window > 0 else [],
                after_segments=context.after_segments,
                pronouns=context.pronouns,
                source_lang=context.source_lang,
                target_lang=context.target_lang,
                model=context.model,
            )
            right_res = self._translate_exact_batch(
                provider,
                right_segs,
                right_ctx,
                glossary_list,
                done=done + len(left_segs),
                total=total,
                control=control,
                on_progress=on_progress,
            )
            return left_res + right_res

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
        quality_mode: str = "high",
        role_models: Any | None = None,
        video_path: Any | None = None,
        enable_vision: bool | None = None,
        context_memory: Any | None = None,
        control: TaskControl | None = None,
        on_progress: Callable[[int, int, str], None] | None = None,
        on_batch_saved: Callable[[list[Segment]], None] | None = None,
        on_segment_translated: Callable[[Segment], None] | None = None,
        skip_review: bool = False,
    ) -> list[Segment]:
        glossary_list = glossary or []
        pronoun_list = pronouns or []
        self.last_multipass_report = None

        if indices is not None:
            selected_positions = sorted({i for i in indices if 0 <= i < len(segments)})
        else:
            selected_positions = list(range(len(segments)))
            if skip_completed:
                selected_positions = [i for i in selected_positions if not (segments[i].translated_text or "").strip()]

        # Bảo vệ câu người dùng đã chỉnh sửa thủ công khi chạy dịch toàn bộ
        if indices is None:
            selected_positions = [i for i in selected_positions if not getattr(segments[i], "manual_edited", False)]

        total = len(selected_positions)
        if total == 0:
            if on_progress:
                on_progress(1, 1, "Tất cả các dòng đã có bản dịch.")
            return segments

        # Kích hoạt hệ thống dịch điện ảnh 5 lượt (Context -> Dịch ID -> Biên tập -> Kiểm duyệt -> Lời đọc)
        # cho OpenAI API & các provider hỗ trợ Structured Outputs!
        if bool(getattr(provider, "SUPPORTS_STRUCTURED_OUTPUTS", False)) and hasattr(provider, "call_structured_json"):
            from core.openai_translation_engine import (
                OpenAICinematicTranslationEngine,
                OpenAIRoleModelConfig,
            )

            rm = role_models
            if rm is None:
                cfg = getattr(provider, "config", None)
                rm = OpenAIRoleModelConfig.from_config(cfg)
                if (model or "").strip():
                    rm.translation_model = model.strip()
            engine = OpenAICinematicTranslationEngine(
                provider=provider,
                role_models=rm,
                quality_mode=quality_mode or "high",
                batch_size=min(self.batch_size, 12),
                context_window=max(self.context_window, 4),
                max_attempts=3,
            )
            self.last_multipass_report = engine.translate_all(
                segments,
                glossary=glossary_list,
                pronouns=pronoun_list,
                indices=selected_positions,
                target_lang=target_lang,
                video_path=video_path,
                enable_vision=enable_vision,
                memory=context_memory,
                control=control,
                on_progress=on_progress,
                on_batch_saved=on_batch_saved,
                on_segment_translated=on_segment_translated,
                skip_review=skip_review,
            )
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
                quality_mode=quality_mode or "high",
            )

            translated_batch = self._translate_exact_batch(
                provider,
                batch_segments,
                context,
                glossary_list,
                done=done,
                total=total,
                control=control,
                on_progress=on_progress,
            )

            from core.offline_translate_manager import strip_reasoning_tags
            from core.openai_translation_engine import contains_chinese_chars

            saved_segs: list[Segment] = []
            for pos, text in zip(batch_positions, translated_batch):
                cleaned = strip_reasoning_tags(text or "").strip()
                segments[pos].translated_text = cleaned
                if not (segments[pos].dubbing_text or "").strip():
                    segments[pos].dubbing_text = cleaned
                dur_sec = max(0.3, (segments[pos].end_ms - segments[pos].start_ms) / 1000.0)
                word_cnt = len(cleaned.split())
                flags: list[str] = []
                if not cleaned:
                    flags.append("EMPTY_TRANSLATION")
                    segments[pos].translate_status = "error"
                    segments[pos].duration_warning = "LỖI: Bản dịch trống"
                elif target_lang.lower().startswith("vi") and contains_chinese_chars(cleaned):
                    flags.append("CHINESE_REMAINING")
                    segments[pos].translate_status = "error"
                    segments[pos].duration_warning = "LỖI: Còn sót chữ Trung chưa dịch"
                else:
                    segments[pos].translate_status = "ok"
                    if word_cnt > max(6, int(round(dur_sec * 6.2))):
                        segments[pos].duration_warning = f"Dài so với thời lượng ({word_cnt} từ / {dur_sec:.1f}s)"
                    elif not (segments[pos].duration_warning or "").startswith("LỖI"):
                        segments[pos].duration_warning = ""
                segments[pos].quality_flags = flags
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
