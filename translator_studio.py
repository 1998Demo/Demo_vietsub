"""TunVN • Professional Manual Subtitle Translator 2026.
- 6-step real translation pipeline (Check -> Context/Characters -> Batch Translate -> Clean -> Optional AI Review -> Timeline Commit)
- Supports Google Gemini 2026 Catalog (Carbon/Neon/Helium/Hydrogen/3.8/3.6/3.5/3.1) + dynamic Models API refresh + OpenAI
- 17 real translation style presets, 5 demand presets, CPS optimizer, post-clean, manual-edit protection, and single-step Undo/Redo."""
from concurrent.futures import ThreadPoolExecutor, as_completed
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import re
import threading
import time
import tkinter as tk
from tkinter import messagebox as mb, simpledialog, ttk

import ai_runtime_core as AIR
import gemini_provider as GP
import gemini_turbo_translator as GTT
import chatgpt_oauth_provider as CGPT
import chatgpt_account_dialog
import smart_one_line_engine as SOL
import translation_styles as TS
import studio_core as C
from studio_core import E, TEXT, clip, subtitles

TRANS_PREFS_PATH = Path.home() / '.dm_editor' / 'translator_prefs.json'
PROMPT_PRESETS_PATH = Path.home() / '.dm_editor' / 'translator_prompts.json'
TRANS_CACHE_PATH = Path.home() / '.dm_editor' / 'translation_cache.json'
_TRANS_CACHE_LOCK = threading.Lock()
_TRANS_CACHE_WRITER = AIR.DebouncedJsonWriter(TRANS_CACHE_PATH, delay_s=1.5, max_entries=12000)


def _load_trans_cache():
    if TRANS_CACHE_PATH.is_file():
        try:
            d = json.loads(TRANS_CACHE_PATH.read_text(encoding='utf-8'))
            if isinstance(d, dict):
                return d
        except Exception:
            pass
    return {}


def _trans_cache_snapshot():
    with _TRANS_CACHE_LOCK:
        return dict(list(_TRANS_CACHE.items())[-10000:])


def _save_trans_cache(immediate=False):
    if immediate:
        _TRANS_CACHE_WRITER.flush_now(_trans_cache_snapshot)
    else:
        _TRANS_CACHE_WRITER.schedule(_trans_cache_snapshot)


_TRANS_CACHE = _load_trans_cache()  # persistent disk+RAM sha256(provider|model|style|prompt|src) -> dict

STYLE_PRESETS = {
    'Không sử dụng preset': 'Dịch trung lập, chính xác, giữ đúng ý nghĩa nguyên bản.',
    'Dịch sát nghĩa': 'Dịch sát nghĩa nguyên bản, hạn chế thêm bớt từ ngữ, giữ cấu trúc rõ ràng.',
    'Hội thoại tự nhiên': 'Dịch khẩu ngữ tiếng Việt tự nhiên, đời thường, trôi chảy như người Việt giao tiếp.',
    'Điện ảnh chuyên nghiệp': 'Văn phong điện ảnh cô đọng, giàu cảm xúc, nhịp thoại đẹp và giàu hình ảnh.',
    'Phim Trung hiện đại': 'Khẩu ngữ phim đô thị Trung Quốc hiện đại sang tiếng Việt tự nhiên, xưng hô anh/em/cậu/tôi linh hoạt.',
    'Tổng tài': 'Phong thái sắc bén, quyết đoán, đối thoại dứt khoát giữa tổng tài và cấp dưới/nữ chính.',
    'Ngôn tình': 'Ngọt ngào, tinh tế, giàu cảm xúc lãng mạn, xưng hô thân mật đúng tiến triển tình cảm.',
    'Cổ trang': 'Văn phong cổ trang trang trọng, dùng đại từ phù hợp (ta/ngươi, thần/bệ hạ, công tử/tiểu thư), không pha tiếng lóng hiện đại.',
    'Tiên hiệp': 'Thuật ngữ tu tiên chuẩn (linh khí, cảnh giới, tông môn, đạo hữu), khí chất siêu phàm.',
    'Kiếm hiệp': 'Khí khái giang hồ (huynh đài, tại hạ, chưởng môn, võ lâm), lời thoại hào sảng.',
    'Học đường': 'Trẻ trung, gần gũi lứa tuổi học sinh/sinh viên (cậu/tớ, ông/bà, thầy/cô).',
    'Gia đình': 'Ấm áp, gần gũi, xưng hô đúng thứ bậc gia đình Việt (bố/mẹ/con/anh/chị/em).',
    'Hài hước': 'Duyên dáng, dí dỏm, giữ đúng điểm gây cười mà không bịa thêm tình tiết.',
    'Hành động': 'Ngắn gọn, gấp gáp, mạnh mẽ, câu mệnh lệnh dứt khoát.',
    'Tâm lý xã hội': 'Sâu sắc, tinh tế, giữ đúng ẩn ý và căng thẳng tâm lý nhân vật.',
    'Review phim': 'Giọng kể chuyện cuốn hút, mạch lạc, rõ ràng theo nhịp tóm tắt phim.',
    'Tùy chỉnh': 'Tuân thủ tuyệt đối hướng dẫn phong cách trong ô Prompt bổ sung.',
}

MODEL_DEMAND_PRESETS = {
    'Tiết kiệm': ('gemini-3.5-flash-lite', 'Dịch nhanh số lượng lớn'),
    'Cân bằng': ('gemini-helium', 'Ưu tiên hiệu suất & hội thoại tự nhiên'),
    'Chuyên sâu': ('gemini-4-neon', 'Tập trung ngữ cảnh & sắc thái nhân vật'),
    'Kiểm duyệt': ('gemini-4-carbon', 'Câu khó & rà soát chuyên sâu'),
    'Tùy chỉnh': ('', 'Tự chọn model dịch đã xác minh'),
}

SPEED_MODES = (
    'Siêu nhanh',
    'Cân bằng',
    'Chính xác cao',
    'Kiểm duyệt',
    'Tùy chỉnh',
)

WORKER_OPTIONS = ('Auto', '1', '2', '3', '4', '6', '8')

SCOPES = (
    'Toàn bộ Track',
    'Chỉ dòng đang chọn',
    'Các dòng được chọn',
    'Chỉ dòng chưa dịch',
    'Chỉ dòng lỗi',
    'Theo nhân vật',
    'Theo khoảng thời gian',
)

OUTPUT_MODES = (
    'Thay thế Track nguồn bằng bản dịch',
    'Tạo Track dịch mới',
    'Hiển thị song ngữ',
    'Chỉ cập nhật những câu chưa dịch',
)

SRC_LANGS = TS.ALL_SRC_LANGS
DST_LANGS = TS.ALL_DST_LANGS


def load_trans_prefs():
    d = {
        'provider': 'Google Gemini',
        'model': 'gemini-helium',
        'review_model': 'gemini-4-carbon',
        'style': 'Hội thoại tự nhiên',
        'speed_mode': 'Cân bằng',
        'context_level': 'Cân bằng',
        'output_mode': OUTPUT_MODES[0],
        'src_lang': SRC_LANGS[0],
        'dst_lang': DST_LANGS[0],
        'detect_chars': True,
        'opt_cps': True,
        'max_cps': 19,
        'target_cps': 17,
        'single_line_enabled': True,
        'auto_condense': True,
        'auto_shrink_font': True,
        'max_rewrite_attempts': 2,
        'apply_scope': 'Toàn bộ Track',
        'post_clean': True,
        'ai_review': False,
        'protect_manual': True,
        'use_cache': True,
        'workers': 'Auto',
        'save_default': False,
    }
    try:
        raw = json.loads(TRANS_PREFS_PATH.read_text(encoding='utf8'))
        if isinstance(raw, dict):
            d.update({k: raw[k] for k in d if k in raw})
    except Exception:
        pass
    return d


def save_trans_prefs(d):
    TRANS_PREFS_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = TRANS_PREFS_PATH.with_suffix('.tmp')
    tmp.write_text(json.dumps(d, ensure_ascii=False, indent=2), encoding='utf8')
    tmp.replace(TRANS_PREFS_PATH)


def compute_cps(text, dur_ms):
    dur_s = max(0.25, float(dur_ms) / 1000.0)
    return round(len((text or '').strip()) / dur_s, 1)


def clean_translated_text(raw_text, dur_ms, max_cps=19, enabled=True, single_line=True):
    """Non-destructive post-translation cleaner + Single-Line NFC sanitizer + CPS evaluator + Anti-JSON guard (§02, §08)."""
    orig = str(raw_text or '')
    txt = GP.sanitize_subtitle_text(orig) if enabled else orig.strip()
    if single_line and txt:
        txt = SOL.sanitize_single_line_text(txt)
    issues = []
    if enabled and txt:
        txt = re.sub(r'\s+([,.;:!?])', r'\1', txt)
    if not txt or txt.startswith('{') or txt.startswith('['):
        issues.append('Bản dịch trống hoặc lỗi JSON')
    cps = compute_cps(txt, dur_ms)
    if max_cps > 0 and cps > max_cps:
        issues.append(f'CPS cao ({cps:.1f} > {max_cps} ký tự/s)')
    return txt, orig, cps, issues


def select_scope_cues(ui, src_track, scope, target_clip=None, char_filter='', range_ms=None):
    all_cues = subtitles(ui.m, src_track)
    if scope == 'Chỉ dòng đang chọn':
        return [target_clip] if (target_clip and target_clip['k'] == src_track) else (all_cues[:1] if all_cues else [])
    if scope == 'Các dòng được chọn':
        sel = [c for c in all_cues if c['id'] in ui.ids]
        return sel if sel else ([target_clip] if target_clip else [])
    if scope == 'Từ câu hiện tại đến cuối Track':
        if target_clip and target_clip['k'] == src_track:
            idx = next((i for i, x in enumerate(all_cues) if x['id'] == target_clip['id']), 0)
            return all_cues[idx:]
        return all_cues
    if scope == 'Chỉ dòng chưa dịch':
        s2_pairs = {x.get('pair') for x in subtitles(ui.m, 'S2') if x.get('text', '').strip()}
        return [c for c in all_cues if not c.get('pair') or c.get('pair') not in s2_pairs]
    if scope == 'Chỉ dòng lỗi':
        return [c for c in all_cues if c.get('stt_status') == 'review' or c.get('trans_error') or C.bad(c.get('text', ''))]
    if scope == 'Theo nhân vật' and char_filter:
        return [c for c in all_cues if (c.get('role') or '') == char_filter]
    if scope == 'Theo khoảng thời gian' and range_ms:
        ra, rb = range_ms
        return [c for c in all_cues if c['b'] > ra and c['a'] < rb]
    return all_cues


class TranslationJobRunner:
    """Executes the real 6-step Manual Translation pipeline with batching, cache, pause/resume, cancel & session guard."""

    def __init__(self, ui, cfg, on_progress=None, on_done=None, on_error=None):
        self.ui = ui
        self.cfg = dict(cfg)
        self.on_progress = on_progress
        self.on_done = on_done
        self.on_error = on_error
        self.rt = AIR.get_runtime(ui)
        self.cancel_mgr = AIR.CancellationManager(job_id=f'trans_{int(time.time() * 1000)}')
        self.cancel_ev = self.cancel_mgr.cancel_ev
        self.pause_ev = self.cancel_mgr.pause_ev
        self.running = False
        self.session_file = ui.m.get('file', '')
        self.t0 = 0.0
        self._last_emit_ts = 0.0
        self._last_progress_snap = {}
        self.partial_translated = dict(cfg.get('existing_translated') or {})

    def cancel(self):
        self.rt.set_state('translate', AIR.JobState.CANCELLING)
        self.cancel_mgr.cancel()

    def pause(self):
        self.cancel_mgr.pause()
        self.rt.set_state('translate', AIR.JobState.PAUSED)
        self._emit(3, int(self._last_progress_snap.get('pct', 0)), '⏸ Đã tạm dừng dịch — giữ nguyên các câu đã xong',
                   'Đã tạm dừng theo yêu cầu.', int(self._last_progress_snap.get('done', 0)), force=True)

    def resume(self):
        self.cancel_mgr.resume()
        self.rt.set_state('translate', AIR.JobState.RUNNING)
        self._emit(3, int(self._last_progress_snap.get('pct', 0)), '▶ Đang tiếp tục dịch các câu còn lại…',
                   'Tiếp tục dịch từ điểm tạm dừng.', int(self._last_progress_snap.get('done', 0)), force=True)

    def toggle_pause(self) -> bool:
        if self.cancel_mgr.is_paused:
            self.resume()
            return False
        self.pause()
        return True

    @property
    def is_paused(self) -> bool:
        return self.cancel_mgr.is_paused

    def _emit(self, step, pct, stage, log_msg='', done_cnt=0, force=False, meta=None):
        now = time.monotonic()
        if log_msg:
            AIR.GLOBAL_LOG_WRITER.write('translate', log_msg)
        el = (now - self.t0) if self.t0 else 0.0
        total = len(self.cfg.get('targets') or [])
        cap_pct = min(99, int(pct)) if self.running and step < 6 else int(pct)
        self._last_progress_snap = {
            'step': step, 'pct': cap_pct, 'stage': stage, 'done': int(done_cnt),
            'total': total, 'elapsed': el, 'paused': self.cancel_mgr.is_paused, 'meta': dict(meta or {}),
        }
        if not force and (now - self._last_emit_ts) < 0.12:  # ~8 Hz throttle (§07)
            return
        self._last_emit_ts = now
        if self.on_progress:
            self.ui.q.put(lambda st=step, pc=cap_pct, sg=stage, lg=log_msg, dc=done_cnt, e0=el: self.on_progress(st, pc, sg, lg, dc, e0))

    def start(self):
        self.rt.register_job('translate', self, self.cancel_mgr)
        self.running = True
        self.t0 = time.monotonic()
        threading.Thread(target=self.run_sync, name='tunvn_trans_job', daemon=True).start()

    def run_sync(self):
        if not self.t0:
            self.t0 = time.monotonic()
        try:
            cfg = self.cfg
            targets = cfg['targets']
            all_scene = cfg['scene']
            if not targets:
                raise ValueError('Không có câu phụ đề nào thuộc phạm vi cần dịch.')

            # STEP 01: Validate config & track
            self._emit(1, 5, '01. Kiểm tra cấu hình & Track nguồn…',
                       f"Nguồn: {cfg['src_track']} ({len(targets)} câu cần dịch) • Model: {cfg['model']}", force=True)
            prov = cfg['provider']
            if prov == 'Google Gemini':
                if not self.ui.gemini.has_key:
                    raise ValueError('Chưa cấu hình Google Gemini API Key. Hãy nhập Key trong Google Gemini Manager.')
                ok_cap, cap_msg = self.ui.gemini.registry.validate_model_capability(cfg['model'], 'translation')
                if not ok_cap:
                    raise ValueError(cap_msg)
            elif prov == 'Qwen3 Offline (Ollama Local)':
                import qwen_local as QL
                QL.check(cfg['model'])
            elif prov == 'ChatGPT Account (Không cần API Key)':
                ok_cg, cg_msg = self.ui.chatgpt.can_translate()
                if not ok_cg:
                    raise ValueError(f'ChatGPT Account chưa sẵn sàng ({cg_msg}). Hãy bấm "Continue with ChatGPT" và cấp quyền sử dụng gói.')
                if not cfg['model']:
                    raise ValueError('Chưa chọn model ChatGPT khả dụng. Hãy bấm "Đồng bộ" để tải danh sách model từ tài khoản.')
            else:
                okey = self.ui.keys.get('OpenAI', os.getenv('OPENAI_API_KEY', '')).strip()
                if not okey:
                    raise ValueError('Chưa cấu hình OpenAI API Key.')

            if not self.cancel_mgr.wait_if_paused():
                return self._cancelled()

            # STEP 02: Context & Character Analysis (Real 56+ Style Rules + Master Prompt §10 + Strict Lip-Sync 1-to-1)
            ctx_win = {'Ít': 1, 'Cân bằng': 3, 'Chuyên sâu': 6}.get(cfg['context_level'], 3)
            style_rule = TS.get_style_prompt(cfg['style'])
            lipsync_rule = (
                " QUY TẮC KHỚP KHẨU HÌNH & PHỤ ĐỀ GỐC 1-1: Dịch CHÍNH XÁC từng câu theo đúng nội dung phụ đề gốc"
                " (tuyệt đối không bịa thêm từ, không diễn giải dài dòng, không gộp ý từ câu khác)."
                " Giữ số âm tiết tiếng Việt ngắn gọn tương đương nhịp nói & thời lượng durationMs (ưu tiên 1 dòng gọn <= 42 ký tự, tối đa 2 dòng ngắn)."
            )
            cps_rule = f" Giữ tốc độ đọc <= {cfg['max_cps']} ký tự/giây và khớp khẩu miệng nhân vật." if cfg['opt_cps'] else ''
            char_rule = ' Nhất quán tên riêng, vai nhân vật và cách xưng hô.' if cfg['detect_chars'] else ''
            full_ctx = f"{style_rule}{lipsync_rule}{cps_rule}{char_rule} {cfg.get('extra_prompt', '')}".strip()
            self._emit(2, 14, '02. Chuẩn bị ngữ cảnh & bảng nhân vật…', f'Mức ngữ cảnh: {cfg["context_level"]} (±{ctx_win} câu)', force=True)

            # STEP 03: High-Speed Parallel Batch Translation
            translated_map = dict(cfg.get('existing_translated') or {})
            failed_ids = []
            total = len(targets)
            all_src = subtitles(self.ui.m, cfg['src_track'])
            idx_map = {x['id']: i for i, x in enumerate(all_src)}
            confirmed = [
                {'source': x.get('text', ''), 'translation': y.get('text', '')}
                for y in subtitles(self.ui.m, 'S2') if y.get('manual')
                for x in all_src if x.get('pair') and x.get('pair') == y.get('pair')
            ][:8]

            if prov == 'Google Gemini':
                self._turbo = GTT.GeminiTurboTranslator(
                    self.ui.gemini, _TRANS_CACHE, _TRANS_CACHE_LOCK, save_cache_fn=_save_trans_cache,
                )
                ctx_win = {'Ít': 3, 'Cân bằng': 5, 'Chuyên sâu': 8}.get(cfg['context_level'], 5)
                t_res = self._turbo.translate_targets(
                    targets, all_src,
                    model_id=cfg['model'],
                    src_lang=cfg.get('src_lang', 'Auto'),
                    dst_lang=cfg['dst_lang'],
                    style=cfg['style'],
                    full_ctx=full_ctx,
                    ctx_win=ctx_win,
                    confirmed_samples=confirmed,
                    cancel_ev=self.cancel_ev,
                    pause_ev=self.pause_ev,
                    on_progress=lambda pct, st, lg, dn: self._emit(3, pct, st, lg, dn),
                    auto_repair=True,
                    use_cache=cfg.get('use_cache', True),
                    speed_mode=cfg.get('speed_mode', 'Cân bằng'),
                    user_workers=cfg.get('workers', 'Auto'),
                    character_memory=getattr(self.ui, 'char_memory', None),
                    existing_translated=cfg.get('existing_translated'),
                    allow_fallback=bool(cfg.get('allow_fallback', False)),
                    optimize_dubbing=bool(cfg.get('optimize_dubbing', False)),
                )
                translated_map = t_res['translated_map']
                failed_ids = t_res['failed_ids']
                self.partial_error = t_res.get('partial_error')
                self.active_model = t_res.get('active_model', cfg['model'])
                self.partial_translated = dict(translated_map)
                self.last_turbo_stats = t_res.get('stats', {})
                batches_to_run = []
            elif prov == 'Qwen3 Offline (Ollama Local)':
                import qwen_local as QL
                sp_mode = cfg.get('speed_mode', 'Cân bằng')
                if sp_mode not in QL.TURBO_MODES:
                    sp_mode = 'Siêu nhanh' if 'nhanh' in sp_mode.lower() else ('Chất lượng cao' if 'cao' in sp_mode.lower() or 'sâu' in sp_mode.lower() else 'Cân bằng')
                existing_q = {}
                ex_map = cfg.get('existing_translated') or {}
                for idx_q, c in enumerate(targets, 1):
                    it = ex_map.get(c['id'])
                    if it and (it.get('translatedText') or '').strip():
                        existing_q[idx_q] = it['translatedText'].strip()
                def _q_prog(dn, tot, st, meta=None):
                    m0 = meta or {}
                    pct = round(100.0 * dn / max(1, tot), 1)
                    tps_s = f" • {m0.get('tps', 0):.1f} tok/s" if m0.get('tps', 0) > 0 else ''
                    dev_s = f" • {m0.get('device', '')}" if m0.get('device') else ''
                    vram_s = f" • VRAM {m0.get('vram_gb', 0):.1f}GB" if m0.get('vram_gb', 0) > 0 else ''
                    lot_s = f" • Lô {m0.get('batch_idx', 0)}/{m0.get('total_batches', 0)}" if m0.get('total_batches', 0) > 0 else ''
                    eta_s = f" • Còn ~{m0.get('eta', 0):.0f}s" if m0.get('eta', 0) > 0.5 else ''
                    msg = f"Qwen3 ({cfg['model']}{dev_s}{vram_s}{tps_s}): {st} ({dn}/{tot}{lot_s} • Cache: {m0.get('cache_hits', 0)}{eta_s})"
                    self._emit(3, int(pct), msg, m0.get('cpu_only_warn') or msg, dn, meta=m0)
                q_res = QL.translate_turbo(
                    targets, cfg['model'], speed_mode=sp_mode, hints=full_ctx,
                    style=cfg.get('style', 'Tự nhiên'),
                    src_lang=cfg.get('src_lang', 'Tự phát hiện'),
                    dst_lang=cfg.get('dst_lang', 'Tiếng Việt'),
                    use_cache=bool(cfg.get('use_cache', True)),
                    cancel=self.cancel_ev, pause_ev=self.pause_ev,
                    existing_done=existing_q or None,
                    progress=_q_prog,
                )
                q_done = q_res['translated']
                self.last_turbo_stats = q_res.get('profile', {})
                for idx_q, c in enumerate(targets, 1):
                    if idx_q in q_done:
                        q_txt = q_done[idx_q]
                        translated_map[c['id']] = {'translatedText': q_txt, 'dubbingText': q_txt, 'needsReview': False}
                    else:
                        failed_ids.append(c['id'])
                self.partial_translated = dict(translated_map)
                batches_to_run = []
            else:
                w_cfg = str(cfg.get('workers', 'Auto')).strip()
                max_workers = max(1, min(8, int(w_cfg))) if w_cfg.isdigit() else 4
                batch_sz = max(5, min(20, (total + max_workers - 1) // max_workers)) if total > 6 else max(1, total)
                batches_to_run = []
                cache_hits = 0
                for b_idx, pos in enumerate(range(0, total, batch_sz)):
                    batch = targets[pos:pos + batch_sz]
                    to_send = []
                    for c in batch:
                        if c['id'] in translated_map and (translated_map[c['id']].get('translatedText') or '').strip():
                            cache_hits += 1
                            continue
                        ckey = hashlib.sha256(f"{prov}|{cfg['model']}|{cfg['dst_lang']}|{full_ctx}|{c['text']}".encode()).hexdigest()
                        with _TRANS_CACHE_LOCK:
                            hit = _TRANS_CACHE.get(ckey) if cfg.get('use_cache', True) else None
                        if hit is not None:
                            translated_map[c['id']] = dict(hit)
                            cache_hits += 1
                        else:
                            to_send.append((c, ckey))
                    if to_send:
                        batches_to_run.append((b_idx, pos, batch, to_send))

                if cache_hits:
                    self._emit(3, 22, f'03. Nạp sẵn {cache_hits}/{total} câu từ cache — chạy song song {len(batches_to_run)} lô…',
                               f'Cache hit: {cache_hits} câu • Cần gọi API: {total - cache_hits} câu ({len(batches_to_run)} lô)…', len(translated_map), force=True)
                elif batches_to_run:
                    self._emit(3, 20, f'03. Đang dịch song song {total} câu ({len(batches_to_run)} lô × {min(max_workers, len(batches_to_run))} luồng)…',
                               f'Gửi {len(batches_to_run)} lô (tối đa {batch_sz} câu/lô) tới {prov} ({cfg["model"]})…', 0, force=True)

            map_lock = threading.Lock()
            fatal_err = []

            def _run_batch(item_tuple):
                _b_idx, pos, batch, to_send = item_tuple
                if not self.cancel_mgr.wait_if_paused() or fatal_err:
                    return
                if prov == 'Google Gemini':
                    req_cues = [
                        {'cueId': c['id'], 'timestamp': f"{E.stamp(c['a'])}-{E.stamp(c['b'])}",
                         'speakerId': c.get('role', 'NV1'), 'sourceText': c['text']}
                        for c, _ck in to_send
                    ]
                    res = self.ui.gemini.translate(
                        req_cues, model_id=cfg['model'], context=full_ctx,
                        style_hint=cfg['style'], target_lang=cfg['dst_lang'],
                    )
                    with map_lock:
                        for c, ckey in to_send:
                            item = res['valid'].get(c['id'])
                            if item:
                                with _TRANS_CACHE_LOCK:
                                    _TRANS_CACHE[ckey] = dict(item)
                                translated_map[c['id']] = dict(item)
                            else:
                                failed_ids.append(c['id'])
                elif prov == 'ChatGPT Account (Không cần API Key)':
                    first_i = idx_map.get(batch[0]['id'], 0)
                    last_i = idx_map.get(batch[-1]['id'], first_i)
                    prev_ctx = [
                        {'cueId': x['id'], 'speaker': x.get('role', 'NV1'), 'text': x['text']}
                        for x in all_src[max(0, first_i - ctx_win):first_i]
                    ]
                    next_ctx = [
                        {'cueId': x['id'], 'speaker': x.get('role', 'NV1'), 'text': x['text']}
                        for x in all_src[last_i + 1:last_i + 1 + ctx_win]
                    ]
                    req_cues = [
                        {'cueId': c['id'], 'timestamp': f"{E.stamp(c['a'])}-{E.stamp(c['b'])}",
                         'durationMs': c['b'] - c['a'], 'speakerId': c.get('role', 'NV1'), 'sourceText': c['text']}
                        for c, _ck in to_send
                    ]
                    frames_b64 = []
                    if cfg.get('analyze_frames') and CGPT.ChatGPTAccountProvider.model_supports_vision(cfg['model']):
                        mid_ts = [int((c['a'] + c['b']) / 2) for c, _ck in to_send[::max(1, len(to_send) // 3)]]
                        frames_b64 = CGPT.ChatGPTAccountProvider.extract_scene_frames_b64(self.ui.m.get('file', ''), mid_ts, max_frames=3)
                    res = self.ui.chatgpt.translate_cues(
                        req_cues, model_id=cfg['model'], context=full_ctx,
                        style_hint=cfg['style'], target_lang=cfg['dst_lang'],
                        prev_context=prev_ctx, next_context=next_ctx,
                        confirmed_samples=confirmed, frames_b64=frames_b64,
                    )
                    with map_lock:
                        for c, ckey in to_send:
                            item = res['valid'].get(c['id'])
                            if item:
                                with _TRANS_CACHE_LOCK:
                                    _TRANS_CACHE[ckey] = dict(item)
                                translated_map[c['id']] = dict(item)
                            else:
                                failed_ids.append(c['id'])
                else:
                    okey = self.ui.keys.get('OpenAI', os.getenv('OPENAI_API_KEY', '')).strip()
                    ids = [c['id'] for c, _ck in to_send]
                    payload = dict(context=full_ctx, targets=ids, scene=[
                        dict(id=c['id'], source=c['text'], speaker=c.get('role', 'A'), ms=c['b'] - c['a'])
                        for c, _ck in to_send
                    ])
                    reply = C.ask('OpenAI', cfg['model'], okey, E.SYSTEM + C.dialogue.RULES + ' ' + full_ctx + ' Giữ nguyên ID chuỗi.', payload)
                    valid = C.collect(reply, ids)
                    with map_lock:
                        for c, ckey in to_send:
                            if c['id'] in valid:
                                item = {'translatedText': valid[c['id']][0], 'dubbingText': valid[c['id']][1], 'needsReview': False}
                                with _TRANS_CACHE_LOCK:
                                    _TRANS_CACHE[ckey] = dict(item)
                                translated_map[c['id']] = dict(item)
                            else:
                                failed_ids.append(c['id'])

                done_now = len(translated_map) + len(failed_ids)
                pct = 20 + int(56 * (done_now / max(1, total)))
                self._emit(3, pct, f'03. Đã dịch {done_now} / {total} câu…',
                           f'Hoàn tất lô {pos + 1}–{pos + len(batch)} ({done_now}/{total})', len(translated_map))

            if batches_to_run:
                n_workers = min(max_workers, len(batches_to_run))
                if n_workers <= 1:
                    _run_batch(batches_to_run[0])
                else:
                    with ThreadPoolExecutor(max_workers=n_workers, thread_name_prefix='dm_tr_w') as pool:
                        futs = [pool.submit(_run_batch, b) for b in batches_to_run]
                        for fut in as_completed(futs):
                            try:
                                fut.result()
                            except Exception as exc:
                                fatal_err.append(exc)
                _save_trans_cache()
                if fatal_err and not translated_map:
                    raise fatal_err[0]

            if self.cancel_ev.is_set():
                return self._cancelled()

            # STEP 04: Post-Translation Clean & CPS Check
            self._emit(4, 78, '04. Làm sạch bản dịch & kiểm tra CPS…', f'Kiểm tra {len(translated_map)} câu đã dịch…', len(translated_map))
            review_cnt = 0
            final_rows = []
            for c in targets:
                item = translated_map.get(c['id'])
                if not item:
                    continue
                cleaned_txt, raw_tr, cps, issues = clean_translated_text(
                    item['translatedText'], c['b'] - c['a'],
                    max_cps=cfg['max_cps'] if cfg['opt_cps'] else 0,
                    enabled=bool(cfg['post_clean']),
                    single_line=bool(cfg.get('single_line_enabled', True)),
                )
                needs_rev = bool(item.get('needsReview') or issues)
                if needs_rev:
                    review_cnt += 1
                final_rows.append({
                    'src_clip': c,
                    'translatedText': cleaned_txt,
                    'raw_translated': raw_tr,
                    'dubbingText': (item.get('dubbingText') or cleaned_txt).strip(),
                    'cps': cps,
                    'needsReview': needs_rev,
                    'reviewReason': '; '.join(issues),
                })

            # STEP 05: Optional AI Review (ONLY if explicitly checked by user!)
            if cfg.get('ai_review') and prov in ('Google Gemini', 'ChatGPT Account (Không cần API Key)') and final_rows:
                self._emit(5, 86, f"05. Kiểm duyệt bản dịch bằng {cfg['review_model']}…", f"Đang rà soát {len(final_rows)} câu bằng {cfg['review_model']}…")
                rev_cues = [{'cueId': r['src_clip']['id'], 'sourceText': r['src_clip']['text'], 'previousTranslation': r['translatedText']} for r in final_rows]
                if prov == 'Google Gemini':
                    rev_res = self.ui.gemini.review_translation(rev_cues, model_id=cfg['review_model'], context=full_ctx)
                else:
                    rev_res = self.ui.chatgpt.review_translation(rev_cues, model_id=cfg['review_model'] or cfg['model'], context=full_ctx)
                for r in final_rows:
                    rv = rev_res['valid'].get(r['src_clip']['id'])
                    if rv:
                        r['translatedText'] = rv['translatedText']
                        r['dubbingText'] = rv['dubbingText']
            else:
                self._emit(5, 88, '05. Kiểm tra Schema & ID hoàn tất', f'Hợp lệ: {len(final_rows)} · Lỗi: {len(failed_ids)} · Cần kiểm tra: {review_cnt}')

            # STEP 06: Commit to Timeline on UI thread
            self._emit(6, 95, '06. Đang ghi bản dịch vào Timeline…', 'Cập nhật Track đích & đồng bộ Preview…', len(final_rows), force=True)
            elapsed = time.monotonic() - self.t0
            _save_trans_cache(immediate=True)

            def commit():
                try:
                    rep = self._commit(final_rows, failed_ids, review_cnt, elapsed)
                    rep['partial_error'] = getattr(self, 'partial_error', None)
                    rep['partial_translated'] = dict(getattr(self, 'partial_translated', {}) or {})
                    rep['model'] = getattr(self, 'active_model', cfg['model'])
                    self.running = False
                    st_final = AIR.JobState.PARTIAL_ERROR if failed_ids else AIR.JobState.COMPLETED
                    self.rt.finish_job('translate', self.cancel_mgr.job_id, st_final)
                    if self.on_done:
                        self.on_done(rep)
                except Exception as exc:
                    self.running = False
                    self.rt.finish_job('translate', self.cancel_mgr.job_id, AIR.JobState.FAILED)
                    if self.on_error:
                        self.on_error(str(exc))

            self.ui.q.put(commit)
        except Exception as exc:
            self.running = False
            self.rt.finish_job('translate', self.cancel_mgr.job_id, AIR.JobState.FAILED)
            kind = getattr(exc, 'kind', '')
            msg = f'__OLLAMA__:{kind}:{exc}' if kind else GP.redact_secret(exc)
            if self.on_error:
                self.ui.q.put(lambda m=msg: self.on_error(m))

    def _cancelled(self):
        self.running = False
        self.rt.finish_job('translate', self.cancel_mgr.job_id, AIR.JobState.READY)
        if self.on_error:
            self.ui.q.put(lambda: self.on_error('__CANCELLED__'))

    def _commit(self, final_rows, failed_ids, review_cnt, elapsed):
        ui = self.ui
        m = ui.m
        cfg = self.cfg
        if self.session_file and m.get('file', '') != self.session_file:
            raise ValueError('Video trong phiên đã đổi — hủy ghi bản dịch cũ.')

        src_trk = cfg['src_track']
        # Guard against session reset or video switch while API request was in flight (TEST 04 & TEST 14)
        import workspace_reset as WR
        if not WR.is_session_valid(ui, cfg.get('_session_id')):
            raise RuntimeError('Phiên làm việc đã được làm mới — hủy ghi kết quả cũ.')
        snap_file = cfg.get('_video_file_snap')
        if snap_file and m.get('file') and m.get('file') != snap_file:
            raise RuntimeError('Video đã thay đổi trong lúc dịch — đã hủy ghi để bảo vệ dự án hiện tại.')

        out_mode = cfg['output_mode']
        is_replace_src = out_mode in ('Thay thế Track nguồn bằng bản dịch', 'Ghi đè trực tiếp Track nguồn')
        is_only_untranslated = (out_mode == 'Chỉ cập nhật những câu chưa dịch')
        if is_replace_src:
            dest_trk = src_trk
        else:
            dest_trk = cfg['dest_track']

        if dest_trk in m.get('locked', []):
            raise ValueError(f'Track đích {dest_trk} đang bị khóa.')

        existing_dest = {x.get('pair'): x for x in subtitles(m, dest_trk) if x.get('pair')}
        src_snap = cfg.get('_src_text_snap') or {}
        if is_replace_src:
            try:
                import translation_repair_engine as _TRE
                _TRE.snapshot_immutable_sources(m, cfg['src_track'])
            except Exception:
                pass
        ui.mark()  # Single atomic Undo step!
        written = 0
        skipped_manual = 0

        for row in final_rows:
            if GTT.is_corrupt_json_text(row.get('translatedText', '')):
                continue
            sc = row['src_clip']
            if is_replace_src:
                # Replace source track in-place preserving timestamp, font, position, style & speaker!
                live_c = next((x for x in m['clips'] if x['id'] == sc['id']), None)
                if not live_c:
                    continue
                if cfg['protect_manual'] and live_c.get('manual'):
                    skipped_manual += 1
                    continue
                # Respect concurrent user edits made during background translation (§18)
                if sc['id'] in src_snap and live_c.get('text') != src_snap[sc['id']]:
                    skipped_manual += 1
                    continue
                live_c['orig_text'] = live_c.get('orig_text', live_c['text'])
                live_c['raw_source'] = live_c.get('raw_source', live_c['text'])
                live_c['text'] = row['translatedText']
                live_c['dub'] = row['dubbingText']
                live_c['raw_translated'] = row['raw_translated']
                live_c['cps'] = row['cps']
                live_c['stt_status'] = 'review' if row['needsReview'] else 'ok'
                live_c['stt_reason'] = row['reviewReason']
                written += 1
            else:
                pair_id = sc.get('pair') or C.uid()
                live_sc = next((x for x in m['clips'] if x['id'] == sc['id']), None)
                if live_sc:
                    live_sc['pair'] = pair_id
                old = existing_dest.get(pair_id)
                if is_only_untranslated and old and (old.get('text') or '').strip():
                    skipped_manual += 1
                    continue
                if old and cfg['protect_manual'] and old.get('manual'):
                    skipped_manual += 1
                    continue
                if old:
                    old['text'] = row['translatedText']
                    old['dub'] = row['dubbingText']
                    old['raw_translated'] = row['raw_translated']
                    old['cps'] = row['cps']
                    old['stt_status'] = 'review' if row['needsReview'] else 'ok'
                    old['stt_reason'] = row['reviewReason']
                    spk_v = sc.get('speaker_id') or sc.get('role') or old.get('role') or 'SPEAKER_01'
                    old['role'] = spk_v
                    old['speaker_id'] = spk_v
                    if not old.get('immutable_source_text') and sc.get('text'):
                        old['immutable_source_text'] = sc.get('immutable_source_text') or sc.get('text', '')
                else:
                    spk_v = sc.get('speaker_id') or sc.get('role') or 'SPEAKER_01'
                    nc = clip(
                        dest_trk, sc['a'], sc['b'], row['translatedText'],
                        role=spk_v, speaker_id=spk_v, pair=pair_id, dub=row['dubbingText'],
                        immutable_source_text=(sc.get('immutable_source_text') or sc.get('text', '')),
                        raw_translated=row['raw_translated'], cps=row['cps'],
                        stt_status='review' if row['needsReview'] else 'ok',
                        stt_reason=row['reviewReason'], ai_generated=True, manual=False,
                    )
                    m['clips'].append(nc)
                written += 1

        if dest_trk in m.get('hidden', []):
            m['hidden'].remove(dest_trk)
        one_line_stats = {}
        if cfg.get('single_line_enabled', True):
            ol_cfg = dict(SOL.DEFAULT_ONE_LINE_CONFIG)
            ol_cfg.update({
                'single_line_enabled': True,
                'auto_shrink_font': bool(cfg.get('auto_shrink_font', True)),
                'target_cps': int(cfg.get('target_cps', 17)),
                'warning_cps': int(cfg.get('max_cps', 19)),
            })
            one_line_stats = SOL.apply_one_line_to_track(
                m, track=dest_trk, scope='Toàn bộ Track',
                protect_manual=bool(cfg.get('protect_manual', True)), cfg=ol_cfg,
            )
        if out_mode == 'Tạo Track dịch mới' and src_trk != dest_trk and src_trk not in m.get('hidden', []):
            # Hide original track when creating a new translated track (unless user explicitly chose Bilingual!)
            pass
        if cfg['extra_prompt']:
            m['context'] = cfg['extra_prompt']
        if hasattr(ui, 'tl_actions'):
            ui.tl_actions.bump_revision()
        if hasattr(ui, 'commit_ai_batch'):
            ui.commit_ai_batch(
                tracks_changed=[dest_trk],
                preserve_playhead=True,
                keep_player_running=True,
                refresh_inspector=True,
            )
        else:
            ui.update()
        ui.status(f'✓ Đã ghi {written} câu dịch vào Track {dest_trk}')
        return {
            'src_track': src_trk, 'dest_track': dest_trk, 'model': cfg['model'],
            'requested': len(cfg['targets']), 'written': written, 'failed': len(failed_ids),
            'failed_ids': failed_ids, 'review': review_cnt, 'skipped_manual': skipped_manual,
            'elapsed': elapsed, 'turbo_stats': getattr(self, 'last_turbo_stats', {}),
            'one_line_stats': one_line_stats,
            'usage': dict(ui.gemini.usage_stats) if cfg['provider'] == 'Google Gemini' else {},
        }


class ManualTranslatorDialog(tk.Toplevel):
    """4-Zone Theme-Synced Professional Manual Subtitle Translator 2026 (§02, §17, §18)."""

    def __init__(self, ui, target_clip=None):
        self.ui = ui
        self.tm = ui.tm
        p = self.tm.colors
        super().__init__(ui.r, bg=p['modal_bg'])
        self.title('🌐 Dịch phụ đề thủ công — TunVN')
        self.transient(ui.r)
        self._theme_manager = self.tm
        self.tm.register(self, bg='modal_bg')
        self.tm.track_window(self)

        sw, sh = ui.r.winfo_screenwidth(), ui.r.winfo_screenheight()
        dw, dh = min(740, sw - 40), min(760, sh - 60)
        x = max(12, ui.r.winfo_rootx() + (ui.r.winfo_width() - dw) // 2)
        y = max(12, ui.r.winfo_rooty() + (ui.r.winfo_height() - dh) // 2)
        self.geometry(f'{dw}x{dh}+{x}+{y}')
        self.minsize(640, 600)

        self.target_clip = target_clip
        self.prefs = load_trans_prefs()
        self.runner = None
        self.state = 'idle'
        self.last_report = None
        self._adv_open = False

        self._init_vars()
        self._build_ui()
        self._refresh_models()
        self._refresh_counts()
        self._set_state('idle')
        self.protocol('WM_DELETE_WINDOW', self._on_close)

    def _init_vars(self):
        pr = self.prefs
        src_k = self.target_clip['k'] if (self.target_clip and self.target_clip['k'] in TEXT) else ('S1' if subtitles(self.ui.m, 'S1') else 'S2')
        def_scope = 'Các dòng được chọn' if len(self.ui.ids) > 1 else ('Chỉ dòng đang chọn' if self.target_clip else 'Toàn bộ Track')
        self.v_src_trk = tk.StringVar(value=src_k)
        self.v_scope = tk.StringVar(value=def_scope)
        self.v_out_mode = tk.StringVar(value=pr['output_mode'])
        self.v_dest_trk = tk.StringVar(value='S2' if src_k != 'S2' else 'S2')
        self.v_src_lang = tk.StringVar(value=pr['src_lang'])
        self.v_dst_lang = tk.StringVar(value=pr['dst_lang'])
        self.v_provider = tk.StringVar(value=pr['provider'])
        self.v_model = tk.StringVar(value=pr['model'])
        self.v_rev_model = tk.StringVar(value=pr['review_model'])
        self.v_style = tk.StringVar(value=pr['style'])
        self.v_speed_mode = tk.StringVar(value=pr.get('speed_mode', 'Cân bằng'))
        self.v_ctx_lvl = tk.StringVar(value=pr['context_level'])
        self.v_detect_chars = tk.BooleanVar(value=pr['detect_chars'])
        self.v_opt_cps = tk.BooleanVar(value=pr['opt_cps'])
        self.v_max_cps = tk.IntVar(value=pr['max_cps'])
        self.v_post_clean = tk.BooleanVar(value=pr['post_clean'])
        self.v_ai_review = tk.BooleanVar(value=pr['ai_review'])
        self.v_protect = tk.BooleanVar(value=pr['protect_manual'])
        self.v_use_cache = tk.BooleanVar(value=pr.get('use_cache', True))
        self.v_workers = tk.StringVar(value=str(pr.get('workers', 'Auto')))
        self.v_save_def = tk.BooleanVar(value=pr['save_default'])
        self._live_poll_after = None

    def _build_ui(self):
        p = self.tm.colors
        # Header
        hdr = tk.Frame(self, bg=p['header_bg'], padx=14, pady=10)
        hdr.pack(fill='x')
        tk.Label(hdr, text='🌐  Dịch phụ đề thủ công', bg=p['header_bg'], fg=p['text_primary'],
                 font=('Segoe UI Semibold', -14)).pack(side='left')
        self.badge = tk.Label(hdr, text='Sẵn sàng', bg=p['accent_bg'], fg=p['accent'],
                              font=('Segoe UI Semibold', -10), padx=8, pady=2)
        self.badge.pack(side='right')

        # Zone D: Fixed Footer
        foot = tk.Frame(self, bg=p['header_bg'], padx=14, pady=10)
        foot.pack(side='bottom', fill='x')
        tk.Checkbutton(foot, text='Lưu cấu hình làm mặc định', variable=self.v_save_def,
                       bg=p['header_bg'], fg=p['text_secondary'], selectcolor=p['input_bg'],
                       activebackground=p['header_bg'], font=('Segoe UI', -10)).pack(side='left')
        self.btn_bar = tk.Frame(foot, bg=p['header_bg'])
        self.btn_bar.pack(side='right')

        # Scrollable body
        cv = tk.Canvas(self, bg=p['modal_bg'], highlightthickness=0)
        sb = ttk.Scrollbar(self, orient='vertical', command=cv.yview)
        cv.configure(yscrollcommand=sb.set)
        sb.pack(side='right', fill='y')
        cv.pack(side='left', fill='both', expand=True)
        body = tk.Frame(cv, bg=p['modal_bg'], padx=14, pady=8)
        wid = cv.create_window((0, 0), window=body, anchor='nw')
        body.bind('<Configure>', lambda _e: cv.configure(scrollregion=cv.bbox('all')))
        cv.bind('<Configure>', lambda e: cv.itemconfigure(wid, width=e.width))
        cv.bind('<MouseWheel>', lambda e: cv.yview_scroll(int(-1 * (e.delta / 120)), 'units'))

        # ZONE A: PHẠM VI DỊCH
        za = tk.LabelFrame(body, text=' A. Phạm vi dịch & Đầu ra ', bg=p['secondary_panel_bg'],
                           fg=p['accent'], font=('Segoe UI Semibold', -10), padx=10, pady=8, bd=1)
        za.pack(fill='x', pady=(0, 8))

        def mkrow(parent, lbl):
            r = tk.Frame(parent, bg=p['secondary_panel_bg'])
            r.pack(fill='x', pady=3)
            tk.Label(r, text=lbl, width=16, anchor='w', bg=p['secondary_panel_bg'], fg=p['text_secondary'], font=('Segoe UI', -10)).pack(side='left')
            return r

        r1 = mkrow(za, 'Track nguồn:')
        cb_st = ttk.Combobox(r1, textvariable=self.v_src_trk, values=['S1', 'S2', 'T1'], state='readonly', width=8)
        cb_st.pack(side='left')
        cb_st.bind('<<ComboboxSelected>>', lambda _e: self._refresh_counts())
        tk.Label(r1, text='Phạm vi:', bg=p['secondary_panel_bg'], fg=p['text_secondary'], font=('Segoe UI', -10)).pack(side='left', padx=(10, 4))
        cb_sc = ttk.Combobox(r1, textvariable=self.v_scope, values=list(SCOPES), state='readonly', width=24)
        cb_sc.pack(side='left', fill='x', expand=True)
        cb_sc.bind('<<ComboboxSelected>>', lambda _e: self._refresh_counts())

        self.cnt_lbl = tk.Label(za, text='', bg=p['secondary_panel_bg'], fg=p['accent'], font=('Segoe UI Semibold', -10), anchor='w')
        self.cnt_lbl.pack(fill='x', pady=(2, 4))

        r2 = mkrow(za, 'Đầu ra:')
        ttk.Combobox(r2, textvariable=self.v_out_mode, values=list(OUTPUT_MODES), state='readonly', width=26).pack(side='left', fill='x', expand=True)
        ttk.Combobox(r2, textvariable=self.v_dest_trk, values=['S2', 'S1', 'T1'], state='readonly', width=6).pack(side='left', padx=(6, 0))

        r3 = mkrow(za, 'Ngôn ngữ:')
        ttk.Combobox(r3, textvariable=self.v_src_lang, values=list(SRC_LANGS), state='readonly', width=22).pack(side='left')
        tk.Label(r3, text=' → ', bg=p['secondary_panel_bg'], fg=p['accent']).pack(side='left')
        ttk.Combobox(r3, textvariable=self.v_dst_lang, values=list(DST_LANGS), state='readonly', width=16).pack(side='left')

        # ZONE B: MODEL & CẤU HÌNH
        zb = tk.LabelFrame(body, text=' B. Model AI & Phong cách dịch ', bg=p['secondary_panel_bg'],
                           fg=p['accent'], font=('Segoe UI Semibold', -10), padx=10, pady=8, bd=1)
        zb.pack(fill='x', pady=(0, 8))

        rp = mkrow(zb, 'Nhà cung cấp:')
        cb_pv = ttk.Combobox(rp, textvariable=self.v_provider, values=['Google Gemini', 'ChatGPT Account (Không cần API Key)', 'OpenAI'], state='readonly', width=30)
        cb_pv.pack(side='left')
        cb_pv.bind('<<ComboboxSelected>>', lambda _e: self._refresh_models())
        self.key_status_lbl = tk.Label(rp, text='', bg=p['secondary_panel_bg'], fg=p['text_muted'], font=('Segoe UI', -10))
        self.key_status_lbl.pack(side='left', padx=8)
        self.btn_cgpt_login = tk.Button(
            rp, text='Continue with ChatGPT',
            command=lambda: chatgpt_account_dialog.open_chatgpt_account_dialog(self.ui),
            bg=p['accent'], fg=p['active_button_text'], bd=0, padx=8, pady=2, cursor='hand2', font=('Segoe UI Semibold', -9),
        )

        # 5 Speed Modes (§19) — changes speed/thinking/context WITHOUT overriding user's chosen model!
        dp_row = tk.Frame(zb, bg=p['secondary_panel_bg'])
        dp_row.pack(fill='x', pady=3)
        tk.Label(dp_row, text='Chế độ tốc độ:', width=16, anchor='w', bg=p['secondary_panel_bg'], fg=p['text_secondary'], font=('Segoe UI', -10)).pack(side='left')
        self._speed_btns = {}
        for sm in SPEED_MODES:
            is_a = (self.v_speed_mode.get() == sm)
            b_sm = tk.Button(
                dp_row, text=sm, command=lambda s0=sm: self._set_speed_mode(s0),
                bg=p['accent'] if is_a else p['card_bg'],
                fg=p['active_button_text'] if is_a else p['text_primary'],
                bd=0, padx=7, pady=2, cursor='hand2', font=('Segoe UI Semibold' if is_a else 'Segoe UI', -10),
            )
            b_sm.pack(side='left', padx=2)
            self._speed_btns[sm] = b_sm

        rm = mkrow(zb, 'Model dịch:')
        self.cb_mod = ttk.Combobox(rm, textvariable=self.v_model, state='normal', width=28)
        self.cb_mod.pack(side='left', fill='x', expand=True)
        tk.Button(rm, text='↻ Đồng bộ', command=self._refresh_models_from_api, bg=p['card_bg'], fg=p['accent'],
                  bd=0, padx=8, pady=2, cursor='hand2', font=('Segoe UI', -10)).pack(side='left', padx=(6, 0))
        self.model_speed_lbl = tk.Label(zb, text='', bg=p['secondary_panel_bg'], fg=p['text_muted'], font=('Segoe UI', -9), anchor='w')
        self.model_speed_lbl.pack(fill='x', padx=(116, 0), pady=(0, 3))
        self.v_model.trace_add('write', lambda *_: self._update_model_speed_hint())

        rs = mkrow(zb, 'Phong cách:')
        ttk.Combobox(rs, textvariable=self.v_style, values=list(STYLE_PRESETS.keys()), state='readonly', width=22).pack(side='left')
        tk.Label(rs, text='Ngữ cảnh:', bg=p['secondary_panel_bg'], fg=p['text_secondary'], font=('Segoe UI', -10)).pack(side='left', padx=(10, 4))
        ttk.Combobox(rs, textvariable=self.v_ctx_lvl, values=['Ít', 'Cân bằng', 'Chuyên sâu'], state='readonly', width=11).pack(side='left')

        # Checkboxes row
        self.v_analyze_frames = tk.BooleanVar(value=False)
        c_grid = tk.Frame(zb, bg=p['secondary_panel_bg'])
        c_grid.pack(fill='x', pady=(4, 2))
        for idx, (var, tx) in enumerate([
            (self.v_detect_chars, 'Nhận diện NV & xưng hô'),
            (self.v_post_clean, 'Làm sạch sau dịch'),
            (self.v_opt_cps, 'Tối ưu CPS'),
            (self.v_protect, 'Bảo vệ câu sửa thủ công'),
        ]):
            tk.Checkbutton(c_grid, text=tx, variable=var, bg=p['secondary_panel_bg'], fg=p['text_primary'],
                           selectcolor=p['input_bg'], activebackground=p['secondary_panel_bg'], font=('Segoe UI', -10)).grid(row=idx // 2, column=idx % 2, sticky='w', padx=(0, 14))
        self.chk_frames = tk.Checkbutton(
            c_grid, text='Phân tích khung hình video (Vision)', variable=self.v_analyze_frames,
            bg=p['secondary_panel_bg'], fg=p['text_primary'], selectcolor=p['input_bg'],
            activebackground=p['secondary_panel_bg'], font=('Segoe UI', -10),
        )
        self.chk_frames.grid(row=2, column=0, columnspan=2, sticky='w', pady=(2, 0))

        r_cps = tk.Frame(zb, bg=p['secondary_panel_bg'])
        r_cps.pack(fill='x', pady=2)
        tk.Label(r_cps, text='Giới hạn CPS:', bg=p['secondary_panel_bg'], fg=p['text_secondary'], font=('Segoe UI', -10)).pack(side='left')
        tk.Spinbox(r_cps, from_=10, to=35, textvariable=self.v_max_cps, width=4, bg=p['input_bg'], fg=p['text_primary'], bd=0).pack(side='left', padx=4)
        tk.Label(r_cps, text='Luồng dịch:', bg=p['secondary_panel_bg'], fg=p['text_secondary'], font=('Segoe UI', -10)).pack(side='left', padx=(8, 3))
        ttk.Combobox(r_cps, textvariable=self.v_workers, values=list(WORKER_OPTIONS), state='readonly', width=6).pack(side='left')
        tk.Checkbutton(r_cps, text='Sử dụng bộ nhớ đệm', variable=self.v_use_cache, bg=p['secondary_panel_bg'],
                       fg=p['text_primary'], selectcolor=p['input_bg'], activebackground=p['secondary_panel_bg'], font=('Segoe UI', -10)).pack(side='left', padx=(10, 0))

        r_rev = tk.Frame(zb, bg=p['secondary_panel_bg'])
        r_rev.pack(fill='x', pady=2)
        tk.Checkbutton(r_rev, text='Kiểm duyệt bản dịch bằng AI:', variable=self.v_ai_review, bg=p['secondary_panel_bg'],
                       fg=p['text_primary'], selectcolor=p['input_bg'], activebackground=p['secondary_panel_bg'], font=('Segoe UI', -10)).pack(side='left')
        self.cb_rev = ttk.Combobox(r_rev, textvariable=self.v_rev_model, state='readonly', width=20)
        self.cb_rev.pack(side='left', padx=(6, 0))

        # ZONE C: COLLAPSIBLE ADVANCED PROMPT & TERMS
        self.adv_btn = tk.Button(body, text='▸ C. Cấu hình nâng cao (Prompt bổ sung, Tên riêng & Xưng hô)',
                                 command=self._toggle_adv, bg=p['card_bg'], fg=p['accent'], bd=0, anchor='w',
                                 padx=10, pady=5, cursor='hand2', font=('Segoe UI Semibold', -10))
        self.adv_btn.pack(fill='x', pady=(0, 4))
        self.adv_box = tk.Frame(body, bg=p['secondary_panel_bg'], padx=10, pady=8)
        tk.Label(self.adv_box, text='Prompt bổ sung (Tên nhân vật, xưng hô, thuật ngữ, yêu cầu đặc biệt):',
                 bg=p['secondary_panel_bg'], fg=p['text_secondary'], font=('Segoe UI', -10)).pack(anchor='w')
        self.prompt_txt = tk.Text(self.adv_box, height=3, bg=p['input_bg'], fg=p['text_primary'], insertbackground=p['text_primary'],
                                  bd=0, highlightthickness=1, highlightbackground=p['input_border'], font=('Segoe UI', -10), wrap='word')
        self.prompt_txt.pack(fill='x', pady=(2, 4))
        if self.ui.m.get('context'):
            self.prompt_txt.insert('1.0', self.ui.m['context'])

        # PROGRESS & LOG
        zp = tk.LabelFrame(body, text=' Tiến trình 6 bước & Nhật ký ', bg=p['secondary_panel_bg'],
                           fg=p['accent'], font=('Segoe UI Semibold', -10), padx=10, pady=8, bd=1)
        zp.pack(fill='both', expand=True, pady=(4, 0))
        pt = tk.Frame(zp, bg=p['secondary_panel_bg'])
        pt.pack(fill='x')
        self.stage_lbl = tk.Label(pt, text='Chờ bắt đầu — chưa gọi API.', bg=p['secondary_panel_bg'], fg=p['text_primary'], font=('Segoe UI Semibold', -10), anchor='w')
        self.stage_lbl.pack(side='left', fill='x', expand=True)
        self.pct_lbl = tk.Label(pt, text='0%', bg=p['secondary_panel_bg'], fg=p['accent'], font=('Segoe UI Semibold', -10))
        self.pct_lbl.pack(side='right')
        self.pb = ttk.Progressbar(zp, mode='determinate', maximum=100, value=0)
        self.pb.pack(fill='x', pady=4)
        self.live_batch_lbl = tk.Label(zp, text='', bg=p['secondary_panel_bg'], fg=p['text_secondary'], font=('Consolas', -10), anchor='w', justify='left')
        self.live_batch_lbl.pack(fill='x', pady=(0, 3))
        self.log_box = tk.Text(zp, height=6, bg=p['input_bg'], fg=p['text_primary'], bd=0, font=('Consolas', -10), state='disabled', wrap='word')
        self.log_box.pack(fill='both', expand=True)

    def _set_speed_mode(self, mode):
        self.v_speed_mode.set(mode)
        p = self.tm.colors
        for sm, b in getattr(self, '_speed_btns', {}).items():
            is_a = (sm == mode)
            b.config(bg=p['accent'] if is_a else p['card_bg'], fg=p['active_button_text'] if is_a else p['text_primary'],
                     font=('Segoe UI Semibold' if is_a else 'Segoe UI', -10))
        if mode == 'Siêu nhanh':
            self.v_ctx_lvl.set('Ít'); self.v_ai_review.set(False)
        elif mode == 'Cân bằng':
            self.v_ctx_lvl.set('Cân bằng'); self.v_ai_review.set(False)
        elif mode == 'Chính xác cao':
            self.v_ctx_lvl.set('Chuyên sâu'); self.v_ai_review.set(False)
        elif mode == 'Kiểm duyệt':
            self.v_ai_review.set(True)
        # NEVER auto-change the user's chosen model! (§04, §19)
        self._log(f'Chế độ tốc độ: {mode} (giữ nguyên model {self.v_model.get()})')

    def _poll_live_batches(self):
        if not self.winfo_exists() or not (self.runner and self.runner.running):
            self._live_poll_after = None
            return
        turbo = getattr(self.runner, '_turbo', None)
        if turbo is not None:
            rows = turbo.get_live_batch_summary()
            if rows:
                parts = []
                for r in rows[:6]:
                    if r['status'] == 'done':
                        parts.append(f"Lô {r['batch_id']}: ✓ {r['done']}/{r['total']} câu ({r['elapsed_s']:.1f}s)")
                    elif r['status'] == 'waiting':
                        parts.append(f"Lô {r['batch_id']}: Đang chờ {self.v_model.get()} — {r['elapsed_s']:.1f}s")
                    elif r['status'] == 'error':
                        parts.append(f"Lô {r['batch_id']}: ✖ Lỗi ({r['elapsed_s']:.1f}s)")
                    else:
                        parts.append(f"Lô {r['batch_id']}: Chờ hàng đợi ({r['total']} câu)")
                self.live_batch_lbl.config(text='  |  '.join(parts))
        self._live_poll_after = self.after(400, self._poll_live_batches)

    def _update_model_speed_hint(self):
        lbl = getattr(self, 'model_speed_lbl', None)
        if not lbl or not lbl.winfo_exists():
            return
        p = self.tm.colors
        mid = (self.v_model.get() or '').strip().lower()
        if any(k in mid for k in ('flash-lite', 'lite')):
            lbl.config(text='⚡ Siêu tốc (Flash-Lite • thinkingBudget=0) — khuyên dùng khi dịch nhiều câu', fg=p.get('status_ok', p['accent']))
        elif any(k in mid for k in ('flash', 'helium', '4o-mini', '4.1-mini', '5-mini')):
            lbl.config(text='⚡ Nhanh & cân bằng (thinkingBudget=0) — khuyên dùng cho dịch phim', fg=p.get('status_ok', p['accent']))
        elif any(k in mid for k in ('hydrogen', 'carbon', 'neon', 'pro', 'thinking')):
            lbl.config(text='🐢 Model suy luận nặng (chậm hơn 4–8×) — nên bấm "Tiết kiệm" hoặc "Cân bằng" để dịch siêu nhanh', fg=p.get('status_warn', '#F59E0B'))
        else:
            lbl.config(text='', fg=p['text_muted'])

    def _toggle_adv(self):
        self._adv_open = not self._adv_open
        if self._adv_open:
            self.adv_btn.config(text='▾ C. Cấu hình nâng cao (Prompt bổ sung, Tên riêng & Xưng hô)')
            self.adv_box.pack(fill='x', pady=(0, 6), after=self.adv_btn)
        else:
            self.adv_btn.config(text='▸ C. Cấu hình nâng cao (Prompt bổ sung, Tên riêng & Xưng hô)')
            self.adv_box.pack_forget()

    def _apply_demand_preset(self, model_id):
        if self.v_provider.get() == 'ChatGPT Account (Không cần API Key)':
            rev_map = {
                'gemini-3.5-flash-lite': 'ChatGPT – Dịch nhanh',
                'gemini-helium': 'ChatGPT – Cân bằng',
                'gemini-4-neon': 'ChatGPT – Dịch chuyên sâu',
                'gemini-4-carbon': 'ChatGPT – Kiểm duyệt',
            }
            preset = rev_map.get(model_id, 'ChatGPT – Cân bằng')
            m_cg = self.ui.chatgpt.resolve_preset_model(preset)
            if m_cg:
                self.v_model.set(m_cg)
            return
        if model_id:
            self.v_provider.set('Google Gemini')
            self._refresh_models()
            self.v_model.set(model_id)

    def _refresh_models(self):
        prov = self.v_provider.get()
        if hasattr(self, 'btn_cgpt_login'):
            if prov == 'ChatGPT Account (Không cần API Key)':
                self.btn_cgpt_login.pack(side='right')
            else:
                self.btn_cgpt_login.pack_forget()
        if prov == 'Google Gemini':
            has_k = self.ui.gemini.has_key
            self.key_status_lbl.config(
                text='● Đã có Google API Key (DPAPI)' if has_k else '○ Chưa có Google API Key',
                fg=self.tm.colors['status_ok'] if has_k else self.tm.colors['status_warn'],
            )
            tr_models = [m['id'] for m in self.ui.gemini.registry.models_for_task('translation')]
            rev_models = [m['id'] for m in self.ui.gemini.registry.models_for_task('translation_review')]
            self.cb_mod['values'] = tr_models
            self.cb_rev['values'] = rev_models
            if self.v_model.get() not in tr_models and tr_models:
                self.v_model.set('gemini-helium' if 'gemini-helium' in tr_models else tr_models[0])
            if self.v_rev_model.get() not in rev_models and rev_models:
                self.v_rev_model.set('gemini-4-carbon' if 'gemini-4-carbon' in rev_models else rev_models[0])
        elif prov == 'ChatGPT Account (Không cần API Key)':
            ok_cg, st_cg = self.ui.chatgpt.can_translate()
            self.key_status_lbl.config(
                text=f'● {st_cg}' if ok_cg else f'○ {st_cg}',
                fg=self.tm.colors['status_ok'] if ok_cg else self.tm.colors['status_warn'],
            )
            cg_models = [m['id'] for m in self.ui.chatgpt.models]
            self.cb_mod['values'] = cg_models
            self.cb_rev['values'] = cg_models
            if cg_models and self.v_model.get() not in cg_models:
                self.v_model.set(self.ui.chatgpt.resolve_preset_model('ChatGPT – Cân bằng') or cg_models[0])
            if cg_models and self.v_rev_model.get() not in cg_models:
                self.v_rev_model.set(self.ui.chatgpt.resolve_preset_model('ChatGPT – Kiểm duyệt') or cg_models[0])
        else:
            has_k = bool(self.ui.keys.get('OpenAI', os.getenv('OPENAI_API_KEY', '')).strip())
            self.key_status_lbl.config(
                text='● Đã có OpenAI API Key' if has_k else '○ Chưa có OpenAI API Key',
                fg=self.tm.colors['status_ok'] if has_k else self.tm.colors['status_warn'],
            )
            omod = ['gpt-4o-mini', 'gpt-4.1-mini', 'gpt-4.1', 'gpt-4o']
            self.cb_mod['values'] = omod
            self.cb_rev['values'] = omod
            if self.v_model.get() not in omod:
                self.v_model.set(omod[0])

    def _refresh_models_from_api(self):
        if self.v_provider.get() == 'ChatGPT Account (Không cần API Key)':
            ok_cg, st_cg = self.ui.chatgpt.can_translate()
            if not ok_cg:
                mb.showwarning('ChatGPT Account', f'Trạng thái: {st_cg}. Hãy đăng nhập & cấp quyền gói ChatGPT trước.', parent=self)
                return
            self._log('Đang đồng bộ danh sách Model từ GET https://api.openai.com/v1/models…')
            def work_cg():
                try:
                    return True, self.ui.chatgpt.fetch_available_models()
                except Exception as exc:
                    return False, CGPT.redact_oauth_secret(exc)
            def done_cg(out):
                ok, res = out
                if ok:
                    self._refresh_models()
                    self._log(f'✓ Đã đồng bộ {len(res)} model ChatGPT khả dụng.')
                else:
                    self._log('✖ Lỗi đồng bộ ChatGPT: ' + str(res))
            threading.Thread(target=lambda: self.ui.q.put(lambda r=work_cg(): done_cg(r)), daemon=True).start()
            return
        if self.v_provider.get() != 'Google Gemini':
            self._refresh_models()
            return
        if not self.ui.gemini.has_key:
            mb.showwarning('Thiếu Key', 'Hãy nhập Google Gemini API Key trong Google Gemini Manager trước.', parent=self)
            return
        self._log('Đang đồng bộ danh sách Model từ Google Models API (v1beta)…')
        def work():
            try:
                return True, self.ui.gemini.list_models()
            except Exception as exc:
                return False, GP.redact_secret(exc)
        def done(out):
            ok, res = out
            if ok:
                self._refresh_models()
                self._log(f"✓ Đã đồng bộ {res['count']} models ({res['pages']} trang).")
            else:
                self._log('✖ Lỗi đồng bộ: ' + res)
        threading.Thread(target=lambda: self.ui.q.put(lambda r=work(): done(r)), daemon=True).start()

    def _refresh_counts(self):
        trk = self.v_src_trk.get()
        all_c = subtitles(self.ui.m, trk)
        sel_c = select_scope_cues(self.ui, trk, self.v_scope.get(), self.target_clip)
        man_c = sum(1 for c in sel_c if c.get('manual'))
        eff = max(0, len(sel_c) - (man_c if self.v_protect.get() else 0))
        self.cnt_lbl.config(text=f'Tổng ({trk}): {len(all_c)}  •  Phạm vi chọn: {len(sel_c)}  •  Đã sửa tay: {man_c}  •  Cần xử lý: {eff}')

    def _log(self, msg):
        if not msg or not self.winfo_exists():
            return
        self.log_box.config(state='normal')
        self.log_box.insert('end', msg + '\n')
        self.log_box.see('end')
        self.log_box.config(state='disabled')

    def _set_state(self, st):
        self.state = st
        p = self.tm.colors
        for w in self.btn_bar.winfo_children():
            w.destroy()
        def mk(tx, fn, acc=False, dng=False):
            bg = p['status_err'] if dng else (p['accent'] if acc else p['card_bg'])
            fg = '#FFFFFF' if dng else (p['active_button_text'] if acc else p['text_primary'])
            tk.Button(self.btn_bar, text=tx, command=fn, bg=bg, fg=fg, bd=0, padx=11, pady=5, cursor='hand2', font=('Segoe UI Semibold', -10)).pack(side='left', padx=(6, 0))
        if st == 'idle':
            mk('Đóng', self._on_close)
            mk('Kiểm tra cấu hình', self._check_config)
            mk('Bắt đầu dịch', self.start_translate, acc=True)
        elif st == 'running':
            mk('Thu nhỏ chạy nền', self.withdraw)
            mk('Dừng', lambda: self.runner.cancel() if self.runner else None, dng=True)
        else:
            mk('Đóng', self._on_close)
            if self.last_report and self.last_report.get('failed_ids'):
                mk('Chạy lại câu lỗi', lambda: self.start_translate(only_ids=self.last_report['failed_ids']))
            mk('Chạy lại', self.start_translate, acc=True)

    def _check_config(self):
        targets = select_scope_cues(self.ui, self.v_src_trk.get(), self.v_scope.get(), self.target_clip)
        if not targets:
            mb.showwarning('Kiểm tra cấu hình', 'Không có câu phụ đề nào trong phạm vi chọn.', parent=self)
            return
        if self.v_provider.get() == 'Google Gemini':
            ok, msg = self.ui.gemini.registry.validate_model_capability(self.v_model.get(), 'translation')
            if not ok:
                mb.showwarning('Model không hợp lệ', msg, parent=self)
                return
            if not self.ui.gemini.has_key:
                mb.showwarning('Thiếu Key', 'Chưa cấu hình Google Gemini API Key.', parent=self)
                return
        elif self.v_provider.get() == 'ChatGPT Account (Không cần API Key)':
            ok_cg, st_cg = self.ui.chatgpt.can_translate()
            if not ok_cg:
                mb.showwarning('ChatGPT Account', f'Trạng thái: {st_cg}. Hãy đăng nhập & cấp quyền sử dụng gói ChatGPT trước.', parent=self)
                return
            if not self.v_model.get().strip():
                mb.showwarning('Thiếu Model', 'Hãy bấm "↻ Đồng bộ" để lấy danh sách model ChatGPT khả dụng.', parent=self)
                return
        mb.showinfo('Cấu hình hợp lệ', f'Sẵn sàng dịch {len(targets)} câu từ {self.v_src_trk.get()} bằng {self.v_provider.get()} ({self.v_model.get()}).', parent=self)

    def start_translate(self, only_ids=None):
        if self.runner and self.runner.running:
            return
        src_trk = self.v_src_trk.get()
        targets = select_scope_cues(self.ui, src_trk, self.v_scope.get(), self.target_clip)
        if only_ids:
            id_set = set(only_ids)
            targets = [c for c in targets if c['id'] in id_set]
        if not targets:
            mb.showwarning('Không có câu nào', 'Không có câu phụ đề nào thuộc phạm vi chọn.', parent=self)
            return
        if self.v_save_def.get():
            save_trans_prefs({
                'provider': self.v_provider.get(), 'model': self.v_model.get(), 'review_model': self.v_rev_model.get(),
                'style': self.v_style.get(), 'speed_mode': self.v_speed_mode.get(),
                'context_level': self.v_ctx_lvl.get(), 'output_mode': self.v_out_mode.get(),
                'src_lang': self.v_src_lang.get(), 'dst_lang': self.v_dst_lang.get(),
                'detect_chars': self.v_detect_chars.get(), 'opt_cps': self.v_opt_cps.get(),
                'max_cps': self.v_max_cps.get(), 'post_clean': self.v_post_clean.get(),
                'ai_review': self.v_ai_review.get(), 'protect_manual': self.v_protect.get(),
                'use_cache': self.v_use_cache.get(), 'workers': self.v_workers.get(), 'save_default': True,
            })

        cfg = {
            'src_track': src_trk, 'dest_track': self.v_dest_trk.get(), 'output_mode': self.v_out_mode.get(),
            'src_lang': self.v_src_lang.get(), 'dst_lang': self.v_dst_lang.get(),
            'speed_mode': self.v_speed_mode.get(), 'use_cache': self.v_use_cache.get(),
            'workers': self.v_workers.get(),
            '_src_text_snap': {c['id']: c.get('text', '') for c in targets},
            'provider': self.v_provider.get(), 'model': self.v_model.get().strip(), 'review_model': self.v_rev_model.get().strip(),
            'style': self.v_style.get(), 'context_level': self.v_ctx_lvl.get(),
            'detect_chars': self.v_detect_chars.get(), 'opt_cps': self.v_opt_cps.get(), 'max_cps': self.v_max_cps.get(),
            'post_clean': self.v_post_clean.get(), 'ai_review': self.v_ai_review.get(), 'protect_manual': self.v_protect.get(),
            'analyze_frames': self.v_analyze_frames.get(),
            'extra_prompt': self.prompt_txt.get('1.0', 'end-1c').strip(),
            'targets': targets, 'scene': subtitles(self.ui.m, src_trk),
        }
        self.log_box.config(state='normal'); self.log_box.delete('1.0', 'end'); self.log_box.config(state='disabled')
        self.pb['value'] = 0; self.pct_lbl.config(text='0%')
        self.badge.config(text='Đang dịch…', fg=self.tm.colors['accent'])
        self._set_state('running')
        self.runner = TranslationJobRunner(self.ui, cfg, on_progress=self._on_progress, on_done=self._on_done, on_error=self._on_error)
        self.runner.start()
        if getattr(self, '_live_poll_after', None):
            try:
                self.after_cancel(self._live_poll_after)
            except Exception:
                pass
        self._live_poll_after = self.after(250, self._poll_live_batches)

    def _on_progress(self, _st, pct, stage, log_msg, _cnt, _el):
        if not self.winfo_exists():
            return
        self.pb['value'] = pct; self.pct_lbl.config(text=f'{pct}%')
        self.stage_lbl.config(text=stage)
        if log_msg:
            self._log(log_msg)

    def _on_done(self, rep):
        self.last_report = rep
        if not self.winfo_exists():
            return
        if getattr(self, '_live_poll_after', None):
            try:
                self.after_cancel(self._live_poll_after)
            except Exception:
                pass
            self._live_poll_after = None
        ts = rep.get('turbo_stats') or {}
        if ts:
            self.live_batch_lbl.config(
                text=f"Hoàn tất • {ts.get('api_batches', 0)} lượt gọi API • Cache: {ts.get('cache_hits', 0)} • Khử trùng: {ts.get('dedup_hits', 0)} • Sửa tự động: {ts.get('repaired', 0)} • Tổng: {rep['elapsed']:.2f}s"
            )
        self.pb['value'] = 100; self.pct_lbl.config(text='100%')
        ok_all = rep['failed'] == 0
        self.badge.config(text='✓ DỊCH HOÀN TẤT' if ok_all else f"Hoàn tất ({rep['failed']} lỗi)",
                          fg=self.tm.colors['status_ok'] if ok_all else self.tm.colors['status_warn'])
        self.stage_lbl.config(text=f"✓ Đã ghi {rep['written']}/{rep['requested']} câu vào Track {rep['dest_track']} ({rep['elapsed']:.1f}s)")
        self._log(f"✓ Hoàn tất: {rep['written']} thành công · {rep['failed']} lỗi · {rep['review']} cần kiểm tra · {rep['skipped_manual']} giữ sửa tay.")
        self._set_state('done')

    def _on_error(self, err):
        if not self.winfo_exists():
            return
        if err == '__CANCELLED__':
            self.badge.config(text='Đã dừng', fg=self.tm.colors['status_warn'])
            self._log('■ Đã dừng dịch theo yêu cầu.')
        else:
            self.badge.config(text='Lỗi dịch thuật', fg=self.tm.colors['status_err'])
            self._log('✖ Lỗi: ' + err)
        self._set_state('done')

    def _on_close(self):
        if self.runner and self.runner.running:
            self.withdraw()
            return
        self.ui.translator_win = None
        self.destroy()


def open_manual_translator(ui, target_clip=None):
    import translator_dialog_v2 as TD2
    existing = getattr(ui, 'translator_win', None)
    if existing and existing.winfo_exists():
        if hasattr(existing, 'on_reopen'):
            existing.on_reopen(target_clip=target_clip)
        else:
            existing.deiconify()
            existing.lift()
        return existing
    win = TD2.ManualTranslatorDialog(ui, target_clip=target_clip)
    ui.translator_win = win
    return win
