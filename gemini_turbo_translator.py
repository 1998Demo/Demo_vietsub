"""DM Tun VN • Gemini Turbo Cinematic Translation Engine (Adaptive Batching + Live Per-Batch Status + Telemetry + Auto-Repair).

Upgrades:
- Adaptive Translation Batching (§03):
  * 1–50 cues (within char budget): 1 single batch (full context, 0 duplicate system prompts, 1 API call!)
  * 51–100 cues: 2 parallel batches (~25–50 cues/batch)
  * 101–300 cues: 35–50 cues/batch across 3–6 workers
  * 301–1000+ cues: token-budgeted batches with bounded concurrency & adaptive 429 backoff
- Context-Safe Cache & Safe Deduplication (§13–§14):
  * Cache key includes provider, model, src_lang, dst_lang, prompt_version, style, speaker, context.
  * Never mechanically merges short ambiguous utterances (e.g. "好", "嗯") across different speakers/contexts.
- Live Per-Batch Progress Telemetry (§02, §17):
  * Monotonic timing per stage & per batch (batch_id, cues, chars, tokens, thinking_tokens, elapsed_ms, http_status, retries).
  * Exposes live `batch_states` so the UI shows real per-batch wait time (eliminating static "stuck at 22%"!).
- Strict Anti-JSON & Completeness Auto-Repair Pass (§14, §16):
  * Guarantees all source cueIds are mapped, repairs ONLY missing or residual-CJK cues."""
from concurrent.futures import ThreadPoolExecutor, as_completed
import hashlib
import re
import threading
import time

PROMPT_VERSION = 'v2026.2-compact'
_CJK_RE = re.compile(r'[\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af]')
_FAST_MODEL_HINTS = ('flash-lite', 'flash', 'helium', 'lite')


def is_fast_gemini_model(model_id):
    low = (model_id or '').strip().lower()
    return any(h in low for h in _FAST_MODEL_HINTS)


def recommend_batch_profile(model_id, total_cues, total_chars=0, user_workers='Auto', user_batch_sz=0):
    """Adaptive Translation Batching (§03, §10) based on cue count, char budget, and model family."""
    if user_batch_sz and int(user_batch_sz) > 0:
        batch_sz = max(5, min(120, int(user_batch_sz)))
    else:
        fast = is_fast_gemini_model(model_id)
        if total_cues <= 50 and (total_chars == 0 or total_chars <= 2600):
            # 1–50 cues within budget -> 1 single full-context request (0 boundary split, 1/3 prompt tokens!)
            batch_sz = max(1, total_cues)
        elif total_cues <= 100:
            batch_sz = (total_cues + 1) // 2
        elif total_cues <= 300:
            batch_sz = 45 if fast else 35
        else:
            batch_sz = 50 if fast else 40

    est_batches = max(1, (total_cues + batch_sz - 1) // batch_sz)
    if str(user_workers).isdigit():
        workers = max(1, min(8, int(user_workers)))
    else:
        fast = is_fast_gemini_model(model_id)
        if est_batches <= 1:
            workers = 1
        elif fast:
            workers = min(6, est_batches)
        else:
            workers = min(3, est_batches)
    return batch_sz, workers


def has_untranslated_cjk(text, target_lang='Tiếng Việt'):
    t_low = (target_lang or '').lower()
    if any(k in t_low for k in ('trung', 'chinese', 'nhật', 'japanese', 'hàn', 'korean')):
        return False
    return bool(_CJK_RE.search(text or ''))


def is_corrupt_json_text(text):
    s = (text or '').strip()
    if not s:
        return True
    return s.startswith('{') or s.startswith('[') or '"cueId"' in s or '"items"' in s or '"translated_text"' in s or '```' in s


def extract_auto_glossary(all_src, confirmed_samples=None):
    roles = []
    seen_r = set()
    for c in all_src:
        r = (c.get('role') or '').strip()
        if r and r not in seen_r:
            seen_r.add(r)
            roles.append(r)
    out = {}
    if roles:
        out['speakers'] = roles[:16]
    if confirmed_samples:
        out['confirmed'] = confirmed_samples[:8]
    return out


class GeminiTurboTranslator:
    """High-speed, high-accuracy orchestrator for Google Gemini subtitle translation."""

    def __init__(self, provider, cache_dict, cache_lock, save_cache_fn=None):
        self.provider = provider
        self.cache = cache_dict
        self.cache_lock = cache_lock
        self.save_cache_fn = save_cache_fn
        self.batch_states = {}  # batch_id -> dict(status, total, done, started_t, elapsed_s, retries, error)
        self._state_lock = threading.Lock()

    def get_live_batch_summary(self):
        """Return thread-safe snapshot of per-batch states for live UI ticker (§17)."""
        now = time.monotonic()
        rows = []
        with self._state_lock:
            for bid in sorted(self.batch_states.keys()):
                st = dict(self.batch_states[bid])
                if st['status'] == 'waiting':
                    st['elapsed_s'] = round(now - st['started_t'], 1)
                rows.append(st)
        return rows

    def translate_targets(
        self,
        targets,
        all_src,
        *,
        model_id='gemini-helium',
        src_lang='Auto',
        dst_lang='Tiếng Việt',
        style='Hội thoại tự nhiên',
        full_ctx='',
        ctx_win=3,
        confirmed_samples=None,
        cancel_ev=None,
        on_progress=None,
        auto_repair=True,
        use_cache=True,
        speed_mode='Cân bằng',
        user_workers='Auto',
        user_batch_sz=0,
    ):
        t_all0 = time.perf_counter()
        timings = {}
        batch_telemetry = []
        total = len(targets)
        translated_map = {}
        failed_ids = []
        if total == 0:
            return {
                'translated_map': {}, 'failed_ids': [],
                'stats': {'elapsed': 0.0, 'cache_hits': 0, 'dedup_hits': 0, 'repaired': 0, 'api_batches': 0, 'timings': timings, 'batches': []},
            }

        t_prep0 = time.perf_counter()
        idx_map = {x['id']: i for i, x in enumerate(all_src)}
        glossary = extract_auto_glossary(all_src, confirmed_samples)
        timings['context_glossary_ms'] = round((time.perf_counter() - t_prep0) * 1000.0, 2)

        # Phase 1: Context-Aware Cache Lookup + Safe Deduplication (§13–§14)
        t_c0 = time.perf_counter()
        cache_hits = 0
        dedup_hits = 0
        pending_unique = []
        dup_followers = {}
        seen_pending_dedup = {}

        for c in targets:
            src_txt = (c.get('text') or '').strip()
            role = (c.get('role') or 'NV1').strip()
            ci = idx_map.get(c['id'], -1)
            prev_txt = (all_src[ci - 1].get('text', '') if ci > 0 else '')[:40]
            ckey = hashlib.sha256(
                f"Google Gemini|{model_id}|{PROMPT_VERSION}|{src_lang}|{dst_lang}|{style}|{role}|{full_ctx}|{prev_txt}|{src_txt}".encode('utf-8')
            ).hexdigest()

            if use_cache:
                with self.cache_lock:
                    hit = self.cache.get(ckey)
                if hit is not None and not is_corrupt_json_text(hit.get('translatedText', '')) and not has_untranslated_cjk(hit.get('translatedText', ''), dst_lang):
                    translated_map[c['id']] = dict(hit)
                    cache_hits += 1
                    continue

            # Only deduplicate non-ambiguous phrases (>= 4 chars) with same speaker & style (§13)
            dedup_key = (role, src_txt) if len(src_txt) >= 4 else None
            if dedup_key is not None and dedup_key in seen_pending_dedup:
                dup_followers.setdefault(seen_pending_dedup[dedup_key], []).append((c, ckey))
                dedup_hits += 1
            else:
                if dedup_key is not None:
                    seen_pending_dedup[dedup_key] = ckey
                pending_unique.append((c, ckey))

        timings['cache_dedup_ms'] = round((time.perf_counter() - t_c0) * 1000.0, 2)

        total_chars = sum(len((c.get('text') or '')) for c, _ck in pending_unique)
        batch_sz, max_workers = recommend_batch_profile(
            model_id, len(pending_unique), total_chars=total_chars,
            user_workers=user_workers, user_batch_sz=user_batch_sz,
        )

        batches = []
        for b_idx, pos in enumerate(range(0, len(pending_unique), batch_sz)):
            batches.append((b_idx + 1, pos, pending_unique[pos:pos + batch_sz]))

        with self._state_lock:
            self.batch_states.clear()
            for bid, _pos, pairs in batches:
                self.batch_states[bid] = {
                    'batch_id': bid, 'status': 'queued', 'total': len(pairs),
                    'done': 0, 'started_t': time.monotonic(), 'elapsed_s': 0.0, 'retries': 0,
                }

        if on_progress:
            if batches:
                on_progress(
                    18,
                    f'03. Đang gửi {len(pending_unique)} câu tới {model_id} ({len(batches)} lô × {min(max_workers, len(batches))} luồng)…',
                    f'Cache: {cache_hits} • Khử trùng hợp lệ: {dedup_hits} • Gửi API: {len(pending_unique)} câu ({len(batches)} lô, {total_chars} ký tự, chế độ {speed_mode})',
                    len(translated_map),
                )
            elif cache_hits:
                on_progress(
                    72,
                    f'03. Nạp toàn bộ {cache_hits}/{total} câu từ bộ nhớ đệm (0 lượt gọi API)',
                    f'Cache hit 100% ({cache_hits} câu) — không cần gọi Gemini API.',
                    len(translated_map),
                )

        map_lock = threading.Lock()
        rate_lock = threading.Lock()
        throttle_until = [0.0]
        fatal_err = []
        api_batches = [0]
        t_api0 = time.perf_counter()

        def _build_window(batch_pairs):
            # If translating ALL cues in 1 single batch, no redundant prev/next overlap needed (§05)!
            if len(batches) <= 1 or ctx_win <= 0:
                return [], []
            first_c = batch_pairs[0][0]
            last_c = batch_pairs[-1][0]
            fi = idx_map.get(first_c['id'], 0)
            li = idx_map.get(last_c['id'], fi)
            prev_ctx = [
                {'s': x.get('role', 'NV1'), 't': x.get('text', '')}
                for x in all_src[max(0, fi - ctx_win):fi]
            ]
            next_ctx = [
                {'s': x.get('role', 'NV1'), 't': x.get('text', '')}
                for x in all_src[li + 1:li + 1 + ctx_win]
            ]
            return prev_ctx, next_ctx

        def _run_batch(batch_tuple):
            bid, pos, pairs = batch_tuple
            if (cancel_ev and cancel_ev.is_set()) or fatal_err:
                return
            with rate_lock:
                wait_s = throttle_until[0] - time.monotonic()
            if wait_s > 0:
                time.sleep(min(4.0, wait_s))

            b_start = time.monotonic()
            with self._state_lock:
                self.batch_states[bid].update(status='waiting', started_t=b_start)

            prev_ctx, next_ctx = _build_window(pairs)
            req_cues = [
                {
                    'cueId': c['id'],
                    'speakerId': c.get('role', 'NV1'),
                    'durationMs': max(200, int(c.get('b', 0) - c.get('a', 0))),
                    'sourceText': c.get('text', ''),
                }
                for c, _ck in pairs
            ]
            b_chars = sum(len(q['sourceText']) for q in req_cues)
            prev_retry_cb = getattr(self.provider, 'on_retry', None)

            def _on_provider_retry(att, max_att, code, delay_s):
                if code in (503, 429):
                    with rate_lock:
                        throttle_until[0] = max(throttle_until[0], time.monotonic() + min(8.0, delay_s))
                msg = f'⏳ Máy chủ Gemini quá tải tạm thời (HTTP {code}) — tự động thử lại lần {att}/{max_att} sau {delay_s:.1f}s…'
                if on_log:
                    on_log(msg)
                if on_progress:
                    on_progress(min(70, 22 + att * 4), msg)

            self.provider.on_retry = _on_provider_retry
            try:
                res = None
                for batch_try in range(2):
                    try:
                        res = self.provider.translate(
                            req_cues,
                            model_id=model_id,
                            context=full_ctx,
                            style_hint=style,
                            target_lang=dst_lang,
                            prev_context=prev_ctx,
                            next_context=next_ctx,
                            glossary=glossary,
                            fast_mode=(speed_mode in ('Siêu nhanh', 'Cân bằng') and is_fast_gemini_model(model_id)),
                            speed_mode=speed_mode,
                            read_timeout=55 if is_fast_gemini_model(model_id) else 75,
                        )
                        break
                    except Exception as exc:
                        code = getattr(exc, 'status_code', 0)
                        if code in (429, 503, 500, 502, 504):
                            with rate_lock:
                                ra = float(getattr(exc, 'retry_after', 0.0) or (4.0 if code == 503 else 1.8))
                                throttle_until[0] = max(throttle_until[0], time.monotonic() + min(8.0, ra))
                            if batch_try == 0 and not cancel_ev.is_set():
                                msg = f'⏳ Lô #{bid + 1} gặp quá tải Gemini (HTTP {code}) — chờ 4.0s rồi thử lại lô…'
                                if on_log:
                                    on_log(msg)
                                for _ in range(26):
                                    if cancel_ev.is_set():
                                        raise
                                    time.sleep(0.15)
                                continue
                        with self._state_lock:
                            self.batch_states[bid].update(status='error', elapsed_s=round(time.monotonic() - b_start, 1))
                        raise
            finally:
                self.provider.on_retry = prev_retry_cb

            b_elapsed_s = round(time.monotonic() - b_start, 2)
            meta = res.get('meta') or {}
            valid_cnt = 0
            miss_cnt = 0

            with map_lock:
                api_batches[0] += 1
                for c, ckey in pairs:
                    item = res['valid'].get(c['id'])
                    if item and not is_corrupt_json_text(item.get('translatedText', '')):
                        valid_cnt += 1
                        with self.cache_lock:
                            self.cache[ckey] = dict(item)
                            for dup_c, dup_ck in dup_followers.get(ckey, ()):
                                self.cache[dup_ck] = dict(item)
                        translated_map[c['id']] = dict(item)
                        for dup_c, _dup_ck in dup_followers.get(ckey, ()):
                            translated_map[dup_c['id']] = dict(item)
                    else:
                        miss_cnt += 1
                        failed_ids.append(c['id'])

                with self._state_lock:
                    self.batch_states[bid].update(
                        status='done', done=valid_cnt, elapsed_s=b_elapsed_s, retries=meta.get('retries', 0),
                    )
                batch_telemetry.append({
                    'batch_id': bid, 'cues': len(pairs), 'chars': b_chars, 'model': model_id,
                    'elapsed_ms': round(b_elapsed_s * 1000.0, 1),
                    'http_status': meta.get('http_status', 200), 'retries': meta.get('retries', 0),
                    'input_tokens': meta.get('input_tokens', 0), 'output_tokens': meta.get('output_tokens', 0),
                    'thinking_tokens': meta.get('thinking_tokens', 0),
                    'valid': valid_cnt, 'missing': miss_cnt,
                })

                done_now = len(translated_map) + len(failed_ids)
                if on_progress:
                    pct = 20 + int(52 * (done_now / max(1, total)))
                    tok_info = ''
                    if meta.get('output_tokens'):
                        tok_info = f" • {meta.get('input_tokens', 0)}→{meta.get('output_tokens', 0)} tok"
                        if meta.get('thinking_tokens'):
                            tok_info += f" (suy luận: {meta['thinking_tokens']})"
                    on_progress(
                        pct,
                        f'04. Đã xác minh {len(translated_map)}/{total} câu (Lô {bid}: {valid_cnt}/{len(pairs)} câu trong {b_elapsed_s:.1f}s)',
                        f'Lô {bid}: Nhận {valid_cnt}/{len(pairs)} câu · {b_elapsed_s:.1f}s{tok_info}',
                        len(translated_map),
                    )

        if batches:
            n_workers = min(max_workers, len(batches))
            if n_workers <= 1:
                _run_batch(batches[0])
            else:
                with ThreadPoolExecutor(max_workers=n_workers, thread_name_prefix='dm_gem_turbo') as pool:
                    futs = [pool.submit(_run_batch, b) for b in batches]
                    for fut in as_completed(futs):
                        try:
                            fut.result()
                        except Exception as exc:
                            fatal_err.append(exc)
            if fatal_err and not translated_map:
                raise fatal_err[0]

        timings['api_total_ms'] = round((time.perf_counter() - t_api0) * 1000.0, 1)

        # Phase 2: Automatic Precision Repair Pass (ONLY missing IDs, corrupt JSON, or residual CJK!)
        repaired_cnt = 0
        if auto_repair and not (cancel_ev and cancel_ev.is_set()):
            repair_pairs = []
            for c, ckey in pending_unique:
                item = translated_map.get(c['id'])
                if item is None or is_corrupt_json_text(item.get('translatedText', '')) or has_untranslated_cjk(item.get('translatedText', ''), dst_lang):
                    repair_pairs.append((c, ckey))

            if repair_pairs:
                if on_progress:
                    on_progress(
                        74,
                        f'04b. Dịch bổ sung {len(repair_pairs)} câu thiếu / còn sót chữ gốc…',
                        f'Tự động gửi lại riêng {len(repair_pairs)} câu lỗi (không dịch lại các câu đã đạt)…',
                        len(translated_map),
                    )
                for r_pos in range(0, len(repair_pairs), 20):
                    sub = repair_pairs[r_pos:r_pos + 20]
                    req_r = [
                        {
                            'cueId': c['id'],
                            'speakerId': c.get('role', 'NV1'),
                            'durationMs': max(200, int(c.get('b', 0) - c.get('a', 0))),
                            'sourceText': c.get('text', ''),
                        }
                        for c, _ck in sub
                    ]
                    try:
                        res_r = self.provider.translate(
                            req_r,
                            model_id=model_id,
                            context=(
                                f'{full_ctx} [SỬA LỖI BẮT BUỘC: Dịch 100% sang {dst_lang}, '
                                'tuyệt đối KHÔNG giữ lại chữ Trung/Hán tự nguyên gốc và KHÔNG bỏ sót cueId.]'
                            ).strip(),
                            style_hint=style,
                            target_lang=dst_lang,
                            glossary=glossary,
                            fast_mode=False,
                            speed_mode='Cân bằng',
                        )
                        api_batches[0] += 1
                        for c, ckey in sub:
                            fixed = res_r['valid'].get(c['id'])
                            if fixed and not is_corrupt_json_text(fixed.get('translatedText', '')) and not has_untranslated_cjk(fixed.get('translatedText', ''), dst_lang):
                                with self.cache_lock:
                                    self.cache[ckey] = dict(fixed)
                                    for dup_c, dup_ck in dup_followers.get(ckey, ()):
                                        self.cache[dup_ck] = dict(fixed)
                                translated_map[c['id']] = dict(fixed)
                                for dup_c, _dup_ck in dup_followers.get(ckey, ()):
                                    translated_map[dup_c['id']] = dict(fixed)
                                if c['id'] in failed_ids:
                                    failed_ids.remove(c['id'])
                                repaired_cnt += 1
                    except Exception:
                        pass

        for c in targets:
            if c['id'] not in translated_map and c['id'] not in failed_ids:
                failed_ids.append(c['id'])

        if self.save_cache_fn and (pending_unique or repaired_cnt):
            self.save_cache_fn()

        elapsed = time.perf_counter() - t_all0
        timings['total_ms'] = round(elapsed * 1000.0, 1)
        return {
            'translated_map': translated_map,
            'failed_ids': failed_ids,
            'stats': {
                'elapsed': round(elapsed, 3),
                'cache_hits': cache_hits,
                'dedup_hits': dedup_hits,
                'repaired': repaired_cnt,
                'api_batches': api_batches[0],
                'batch_sz': batch_sz,
                'workers': max_workers,
                'timings': timings,
                'batches': batch_telemetry,
            },
        }
