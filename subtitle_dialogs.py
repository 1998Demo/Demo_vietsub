"""DM Tool • Manual Subtitle Dialogs (Translate, TTS Dubbing with Preview, Summary & Character Bible).
All dialogs run asynchronously with session/revision guards, never auto-trigger downstream stages,
and preserve manually edited subtitles & custom styles."""
from collections import Counter
from copy import deepcopy
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import threading
import time
import tkinter as tk
from tkinter import messagebox as mb, simpledialog, ttk

import channels
import studio_core as C
from studio_core import E, TRACKS, TEXT, clip, subtitles

TRANSLATE_STYLES = (
    'Hội thoại tự nhiên',
    'Sát nghĩa',
    'Phim hiện đại',
    'Cổ trang',
    'Hài hước',
    'Tùy chỉnh',
)

TRANSLATE_SCOPES = (
    'Câu đang chọn',
    'Các câu được chọn',
    'Toàn bộ Track',
    'Chỉ câu chưa dịch',
    'Chỉ câu lỗi',
)

TTS_SCOPES = (
    'Câu đang chọn',
    'Các câu được chọn',
    'Toàn bộ Track',
    'Câu chưa có giọng',
    'Câu lỗi',
)


def _resolve_scope_cues(ui, target_clip, scope_label, kind='translate'):
    m = ui.m
    trk = target_clip['k'] if target_clip else 'S1'
    all_trk = subtitles(m, trk)
    if scope_label == 'Câu đang chọn':
        return [target_clip] if target_clip else []
    if scope_label == 'Các câu được chọn':
        sel = [c for c in all_trk if c['id'] in ui.ids]
        return sel if sel else ([target_clip] if target_clip else [])
    if scope_label == 'Chỉ câu chưa dịch':
        s2_pairs = {x.get('pair') for x in subtitles(m, 'S2') if x.get('text', '').strip()}
        return [c for c in all_trk if c.get('pair') not in s2_pairs]
    if scope_label == 'Câu chưa có giọng':
        a1_pairs = {x.get('pair') for x in subtitles(m, 'A1') if x.get('file') and Path(x['file']).is_file()}
        return [c for c in all_trk if c.get('pair') not in a1_pairs]
    if scope_label in ('Chỉ câu lỗi', 'Câu lỗi'):
        return [c for c in all_trk if c.get('stt_status') == 'review' or C.bad(c.get('text', '')) or c.get('obsolete')]
    return all_trk


# ── 07-09. MANUAL TRANSLATE SUBTITLE DIALOG ──────────────────────────────────
def open_translate_subtitle_dialog(ui, target_clip):
    p = ui.tm.colors
    win = tk.Toplevel(ui.r, bg=p['modal_bg'])
    win.title('Dịch phụ đề thủ công — DM Tool')
    win.transient(ui.r)
    win.geometry('620x620')
    ui.tm.register(win, bg='modal_bg')
    ui.tm.track_window(win)

    src_trk = target_clip['k'] if target_clip else 'S1'
    default_dest = 'S2' if src_trk != 'S2' else 'S2'
    default_scope = 'Các câu được chọn' if len(ui.ids) > 1 else 'Câu đang chọn'

    hdr = tk.Frame(win, bg=p['header_bg'], padx=14, pady=10)
    hdr.pack(fill='x')
    tk.Label(hdr, text=f'🌐  Dịch phụ đề thủ công  (Nguồn: {src_trk})', bg=p['header_bg'], fg=p['text_primary'],
             font=('Segoe UI Semibold', -13)).pack(side='left')
    st_badge = tk.Label(hdr, text='Sẵn sàng', bg=p['accent_bg'], fg=p['accent'], font=('Segoe UI Semibold', -10), padx=8, pady=2)
    st_badge.pack(side='right')

    foot = tk.Frame(win, bg=p['header_bg'], padx=14, pady=10)
    foot.pack(side='bottom', fill='x')
    btn_bar = tk.Frame(foot, bg=p['header_bg'])
    btn_bar.pack(side='right')

    f = tk.Frame(win, bg=p['modal_bg'], padx=14, pady=8)
    f.pack(fill='both', expand=True)

    def row(lbl):
        r = tk.Frame(f, bg=p['modal_bg'])
        r.pack(fill='x', pady=3)
        tk.Label(r, text=lbl, width=18, anchor='w', bg=p['modal_bg'], fg=p['text_secondary']).pack(side='left')
        return r

    v_scope = tk.StringVar(value=default_scope)
    ttk.Combobox(row('Phạm vi dịch'), textvariable=v_scope, values=list(TRANSLATE_SCOPES), state='readonly', width=24).pack(side='left', fill='x', expand=True)

    r_lg = row('Ngôn ngữ')
    v_slang = tk.StringVar(value='Tiếng Trung (Auto)')
    v_tlang = tk.StringVar(value='Tiếng Việt')
    ttk.Combobox(r_lg, textvariable=v_slang, values=['Auto', 'Tiếng Trung (Auto)', 'Tiếng Anh', 'Tiếng Nhật', 'Tiếng Hàn'], state='readonly', width=18).pack(side='left')
    tk.Label(r_lg, text=' → ', bg=p['modal_bg'], fg=p['accent']).pack(side='left')
    ttk.Combobox(r_lg, textvariable=v_tlang, values=['Tiếng Việt', 'Tiếng Anh', 'Tiếng Trung'], state='readonly', width=16).pack(side='left')

    r_pv = row('Nhà cung cấp & Model')
    v_prov = tk.StringVar(value=ui.defaults.get('provider', 'Gemini'))
    v_mod = tk.StringVar(value=ui.defaults.get(v_prov.get(), 'gemini-2.5-flash' if v_prov.get() == 'Gemini' else 'gpt-4o-mini'))
    cb_pv = ttk.Combobox(r_pv, textvariable=v_prov, values=['Gemini', 'OpenAI'], state='readonly', width=12)
    cb_pv.pack(side='left')
    cb_pv.bind('<<ComboboxSelected>>', lambda _e: v_mod.set(ui.defaults.get(v_prov.get(), 'gemini-2.5-flash' if v_prov.get() == 'Gemini' else 'gpt-4o-mini')))
    tk.Entry(r_pv, textvariable=v_mod, bg=p['input_bg'], fg=p['text_primary'], bd=0,
             highlightthickness=1, highlightbackground=p['input_border']).pack(side='left', fill='x', expand=True, padx=(6, 0), ipady=3)

    r_st = row('Phong cách & Track đích')
    v_style = tk.StringVar(value=TRANSLATE_STYLES[0])
    v_dest = tk.StringVar(value=default_dest)
    ttk.Combobox(r_st, textvariable=v_style, values=list(TRANSLATE_STYLES), state='readonly', width=20).pack(side='left')
    tk.Label(r_st, text='Ghi vào:', bg=p['modal_bg'], fg=p['text_secondary']).pack(side='left', padx=(8, 4))
    ttk.Combobox(r_st, textvariable=v_dest, values=['S2', 'S1', 'T1'], state='readonly', width=6).pack(side='left')

    # Options grid
    opt_box = tk.Frame(f, bg=p['secondary_panel_bg'], padx=8, pady=6)
    opt_box.pack(fill='x', pady=6)
    opts = {}
    for idx, (k, lbl) in enumerate([
        ('ctx', 'Phân tích ngữ cảnh'), ('names', 'Giữ nguyên tên riêng'),
        ('pronouns', 'Nhất quán xưng hô'), ('missing', 'Kiểm tra câu thiếu'),
        ('length', 'Tối ưu độ dài thoại'), ('protect', 'Bảo vệ câu sửa thủ công'),
    ]):
        v = tk.BooleanVar(value=True)
        opts[k] = v
        tk.Checkbutton(opt_box, text=lbl, variable=v, bg=p['secondary_panel_bg'], fg=p['text_primary'],
                       selectcolor=p['input_bg'], activebackground=p['secondary_panel_bg'], font=('Segoe UI', -10)).grid(row=idx // 2, column=idx % 2, sticky='w', padx=6, pady=1)

    tk.Label(f, text='Prompt bổ sung / Hồ sơ nhân vật & xưng hô:', bg=p['modal_bg'], fg=p['text_secondary'], anchor='w').pack(fill='x', pady=(4, 2))
    prompt_txt = tk.Text(f, height=3, bg=p['input_bg'], fg=p['text_primary'], insertbackground=p['text_primary'],
                         bd=0, highlightthickness=1, highlightbackground=p['input_border'], font=('Segoe UI', -10), wrap='word')
    prompt_txt.pack(fill='x', pady=(0, 6))
    if ui.m.get('context'):
        prompt_txt.insert('1.0', ui.m['context'])

    pb = ttk.Progressbar(f, mode='determinate', maximum=100, value=0)
    pb.pack(fill='x', pady=(2, 4))
    log_box = tk.Text(f, height=6, bg=p['input_bg'], fg=p['text_primary'], bd=0, font=('Consolas', -10), state='disabled', wrap='word')
    log_box.pack(fill='both', expand=True)

    cancel_ev = threading.Event()
    running = [False]
    token = ui.tl_actions.session_token(target_clip['id'] if target_clip else '')

    def log(msg):
        if not win.winfo_exists():
            return
        log_box.config(state='normal')
        log_box.insert('end', msg + '\n')
        log_box.see('end')
        log_box.config(state='disabled')

    def set_btns(mode):
        for w in btn_bar.winfo_children():
            w.destroy()
        def mk(tx, fn, acc=False, dng=False):
            bg = p['status_err'] if dng else (p['accent'] if acc else p['card_bg'])
            fg = '#FFFFFF' if dng else (p['active_button_text'] if acc else p['text_primary'])
            tk.Button(btn_bar, text=tx, command=fn, bg=bg, fg=fg, bd=0, padx=12, pady=5, cursor='hand2', font=('Segoe UI Semibold', -10)).pack(side='left', padx=(6, 0))
        if mode == 'idle':
            mk('Đóng', close_dlg)
            mk('Bắt đầu dịch', start, acc=True)
        elif mode == 'running':
            mk('Thu nhỏ chạy nền', win.withdraw)
            mk('Dừng', lambda: (cancel_ev.set(), log('Đang yêu cầu dừng dịch…')), dng=True)
        else:
            mk('Đóng', close_dlg)
            mk('Chạy lại', start, acc=True)

    def close_dlg():
        if running[0]:
            win.withdraw()
            return
        win.destroy()

    def start():
        if running[0]:
            return
        targets = _resolve_scope_cues(ui, target_clip, v_scope.get(), 'translate')
        if not targets:
            mb.showwarning('Không có câu nào', 'Không có câu phụ đề nào thuộc phạm vi đã chọn.', parent=win)
            return
        prov = v_prov.get()
        key = ui.keys.get(prov, os.getenv(prov.upper() + '_API_KEY', '')).strip()
        if not key:
            mb.showwarning('Thiếu API Key', f'Chưa cấu hình API Key cho {prov}. Hãy nhập khóa tại tab API trước khi dịch.', parent=win)
            return
        cancel_ev.clear()
        running[0] = True
        st_badge.config(text='Đang dịch…')
        set_btns('running')
        pb['value'] = 5
        log(f'Bắt đầu dịch {len(targets)} câu ({src_trk} → {v_dest.get()}) bằng {prov} / {v_mod.get()}…')

        extra_ctx = prompt_txt.get('1.0', 'end-1c').strip()
        dest_trk = v_dest.get()
        scene = subtitles(ui.m, src_trk)
        existing_dest = {x.get('pair'): x for x in subtitles(ui.m, dest_trk) if x.get('pair')}
        style_hint = f"Phong cách: {v_style.get()}. Đích: {v_tlang.get()}."

        def work():
            results = []
            err = ''
            total = len(targets)
            for pos in range(0, total, 12):
                if cancel_ev.is_set():
                    break
                batch = targets[pos:pos + 12]
                ids = [c['id'] for c in batch]
                sel_idx = {i for i, c in enumerate(scene) if c['id'] in ids}
                payload = dict(
                    context=(extra_ctx + ' ' + style_hint).strip(),
                    targets=ids,
                    scene=[dict(id=c['id'], source=c['text'], speaker=c.get('role', 'A'), ms=c['b'] - c['a'])
                           for i, c in enumerate(scene) if (not opts['ctx'].get() and i in sel_idx) or (opts['ctx'].get() and any(abs(i - n) <= 3 for n in sel_idx))],
                )
                ui.q.put(lambda p0=pos, b0=len(batch): (pb.configure(value=min(90, int(10 + 80 * (p0 / max(1, total))))), log(f'Đang dịch câu {p0 + 1}–{p0 + b0} / {total}…')))
                try:
                    reply = C.ask(prov, v_mod.get().strip(), key, E.SYSTEM + C.dialogue.RULES + ' ' + style_hint + ' Giữ nguyên ID chuỗi.', payload)
                    valid = C.collect(reply, ids)
                except Exception as exc:
                    err = str(exc)
                    break
                for c in batch:
                    if c['id'] in valid:
                        results.append((c, valid[c['id']][0], valid[c['id']][1]))
            return results, err

        def done(res):
            running[0] = False
            results, err = res
            if cancel_ev.is_set():
                st_badge.config(text='Đã dừng')
                log('■ Đã dừng theo yêu cầu.')
                set_btns('done')
                return
            if not ui.tl_actions.is_valid_token(token):
                st_badge.config(text='Phiên đã đổi')
                log('⚠ Phiên video đã thay đổi — hủy ghi bản dịch cũ.')
                set_btns('done')
                return
            if dest_trk in ui.m.get('locked', []):
                st_badge.config(text='Track khóa')
                log(f'✖ Track đích {dest_trk} đang khóa.')
                set_btns('done')
                return
            if results:
                ui.mark()
                written = 0
                skipped_manual = 0
                for src_c, tr_txt, dub_txt in results:
                    pair_id = src_c.get('pair') or C.uid()
                    src_c['pair'] = pair_id
                    old = existing_dest.get(pair_id)
                    if old and opts['protect'].get() and old.get('manual'):
                        skipped_manual += 1
                        continue
                    if old:
                        # Preserve existing custom Style!
                        old['text'] = tr_txt
                        old['dub'] = dub_txt
                        old['manual'] = False
                    else:
                        nc = clip(dest_trk, src_c['a'], src_c['b'], tr_txt, role=src_c.get('role', 'A'), pair=pair_id, dub=dub_txt, ai_generated=True, manual=False)
                        ui.m['clips'].append(nc)
                    written += 1
                if dest_trk in ui.m.get('hidden', []):
                    ui.m['hidden'].remove(dest_trk)
                ui.m['context'] = extra_ctx
                ui.tl_actions.bump_revision()
                ui.update()
                pb['value'] = 100
                st_badge.config(text='✓ Hoàn tất' if not err else 'Hoàn thành một phần')
                log(f'✓ Đã ghi {written}/{len(targets)} câu vào {dest_trk} (bảo vệ {skipped_manual} câu sửa tay).')
            if err:
                st_badge.config(text='Có lỗi')
                log('✖ Lỗi: ' + err)
            set_btns('done')

        threading.Thread(target=lambda: ui.q.put(lambda r=work(): done(r)), daemon=True).start()

    set_btns('idle')
    win.protocol('WM_DELETE_WINDOW', close_dlg)
    return win


# ── 10-11. MANUAL TTS SUBTITLE DIALOG (ADVANCED VOICE STUDIO) ────────────────
def open_tts_subtitle_dialog(ui, target_clip):
    import voice_studio
    return voice_studio.open_voice_studio(ui, target_clip=target_clip)

def _legacy_open_tts_subtitle_dialog(ui, target_clip):
    p = ui.tm.colors
    win = tk.Toplevel(ui.r, bg=p['modal_bg'])
    win.title('Lồng tiếng phụ đề thủ công (TTS) — DM Tool')
    win.transient(ui.r)
    win.geometry('580x540')
    ui.tm.register(win, bg='modal_bg')
    ui.tm.track_window(win)

    src_trk = target_clip['k'] if target_clip else 'S2'
    default_scope = 'Các câu được chọn' if len(ui.ids) > 1 else 'Câu đang chọn'

    hdr = tk.Frame(win, bg=p['header_bg'], padx=14, pady=10)
    hdr.pack(fill='x')
    tk.Label(hdr, text=f'🎙  Lồng tiếng phụ đề (TTS → Track A1)', bg=p['header_bg'], fg=p['text_primary'],
             font=('Segoe UI Semibold', -13)).pack(side='left')
    st_badge = tk.Label(hdr, text='Sẵn sàng', bg=p['accent_bg'], fg=p['accent'], font=('Segoe UI Semibold', -10), padx=8, pady=2)
    st_badge.pack(side='right')

    foot = tk.Frame(win, bg=p['header_bg'], padx=14, pady=10)
    foot.pack(side='bottom', fill='x')

    f = tk.Frame(win, bg=p['modal_bg'], padx=14, pady=10)
    f.pack(fill='both', expand=True)

    def row(lbl):
        r = tk.Frame(f, bg=p['modal_bg'])
        r.pack(fill='x', pady=4)
        tk.Label(r, text=lbl, width=18, anchor='w', bg=p['modal_bg'], fg=p['text_secondary']).pack(side='left')
        return r

    v_scope = tk.StringVar(value=default_scope)
    ttk.Combobox(row('Phạm vi lồng tiếng'), textvariable=v_scope, values=list(TTS_SCOPES), state='readonly', width=26).pack(side='left', fill='x', expand=True)

    engines = list(channels.VOICES.keys())
    v_eng = tk.StringVar(value=engines[0])
    v_voice = tk.StringVar(value=channels.VOICES[engines[0]][0])
    cb_eng = ttk.Combobox(row('Engine TTS cục bộ'), textvariable=v_eng, values=engines, state='readonly', width=24)
    cb_eng.pack(side='left', fill='x', expand=True)
    cb_voice = ttk.Combobox(row('Giọng đọc'), textvariable=v_voice, values=channels.VOICES[engines[0]], state='readonly', width=24)
    cb_voice.pack(side='left', fill='x', expand=True)
    cb_eng.bind('<<ComboboxSelected>>', lambda _e: (cb_voice.configure(values=channels.VOICES[v_eng.get()]), v_voice.set(channels.VOICES[v_eng.get()][0])))

    r_sp = row('Tốc độ & Âm lượng')
    v_spd = tk.StringVar(value='1.0')
    v_vol = tk.StringVar(value='100')
    ttk.Combobox(r_sp, textvariable=v_spd, values=['0.8', '0.9', '1.0', '1.1', '1.2', '1.3'], state='readonly', width=8).pack(side='left')
    tk.Label(r_sp, text='Âm lượng %:', bg=p['modal_bg'], fg=p['text_secondary']).pack(side='left', padx=(12, 4))
    tk.Entry(r_sp, textvariable=v_vol, width=6, bg=p['input_bg'], fg=p['text_primary'], bd=0, highlightthickness=1, highlightbackground=p['input_border']).pack(side='left', ipady=2)

    opt_f = tk.Frame(f, bg=p['secondary_panel_bg'], padx=8, pady=6)
    opt_f.pack(fill='x', pady=8)
    v_fit_time = tk.BooleanVar(value=True)
    v_keep_old = tk.BooleanVar(value=True)
    v_cache = tk.BooleanVar(value=True)
    for var, tx in [(v_fit_time, 'Khớp thời gian phụ đề (không cắt mất lời)'), (v_keep_old, 'Giữ nguyên giọng đã tạo trước đó'), (v_cache, 'Sử dụng Audio Cache')]:
        tk.Checkbutton(opt_f, text=tx, variable=var, bg=p['secondary_panel_bg'], fg=p['text_primary'],
                       selectcolor=p['input_bg'], activebackground=p['secondary_panel_bg'], font=('Segoe UI', -10)).pack(anchor='w')

    pb = ttk.Progressbar(f, mode='indeterminate')
    pb.pack(fill='x', pady=(2, 6))
    log_box = tk.Text(f, height=7, bg=p['input_bg'], fg=p['text_primary'], bd=0, font=('Consolas', -10), state='disabled', wrap='word')
    log_box.pack(fill='both', expand=True)

    running = [False]
    token = ui.tl_actions.session_token(target_clip['id'] if target_clip else '')

    def log(msg):
        if not win.winfo_exists():
            return
        log_box.config(state='normal')
        log_box.insert('end', msg + '\n')
        log_box.see('end')
        log_box.config(state='disabled')

    def preview_voice():
        sample = (target_clip.get('dub') or target_clip.get('text', '')).strip() if target_clip else 'Xin chào, đây là giọng thử DM Tool.'
        if not sample:
            sample = 'Xin chào, đây là giọng thử DM Tool.'
        log(f'Nghe thử ({v_eng.get()} · {v_voice.get()}): "{sample[:40]}"…')
        def work():
            with tempfile.TemporaryDirectory() as td:
                channels.generate(v_eng.get(), [dict(id=1, text=sample, voice=v_voice.get())], Path(td), lambda m: ui.q.put(lambda s=m: log(s)))
                wav_p = Path(td, '0001.wav')
                if wav_p.is_file() and shutil.which('ffplay'):
                    subprocess.run(['ffplay', '-v', 'error', '-nodisp', '-autoexit', str(wav_p)], creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            return 'Đã phát xong mẫu nghe thử (không sửa Timeline).'
        threading.Thread(target=lambda: ui.q.put(lambda m=work(): log(m)), daemon=True).start()

    def start_tts():
        if running[0]:
            return
        targets = _resolve_scope_cues(ui, target_clip, v_scope.get(), 'tts')
        if not targets:
            mb.showwarning('Không có câu', 'Không có câu phụ đề nào thuộc phạm vi đã chọn.', parent=win)
            return
        if 'A1' in ui.m.get('locked', []):
            mb.showwarning('Track A1 đang khóa', 'Hãy mở khóa Track A1 trước khi lồng tiếng.', parent=win)
            return
        running[0] = True
        btn_go.config(state='disabled')
        pb.start(12)
        st_badge.config(text='Đang tạo giọng…')
        log(f'Bắt đầu tạo giọng TTS cho {len(targets)} câu ({v_eng.get()} · {v_voice.get()})…')

        def work():
            try:
                out_dir = Path.home() / 'DMStudioAudio' / C.uid()
                clips_a1 = C.tts(targets, v_eng.get(), v_voice.get(), out_dir, lambda m: ui.q.put(lambda s=m: log(s)))
                return clips_a1, ''
            except Exception as exc:
                return [], str(exc)

        def done(res):
            running[0] = False
            pb.stop()
            btn_go.config(state='normal')
            clips_a1, err = res
            if err:
                st_badge.config(text='Thất bại')
                log('✖ Lỗi TTS: ' + err)
                return
            if not ui.tl_actions.is_valid_token(token):
                log('⚠ Phiên đã thay đổi — hủy ghi A1.')
                return
            ui.mark()
            vol_val = max(0, min(200, int(v_vol.get() or 100)))
            added = 0
            for ac in clips_a1:
                ac['vol'] = vol_val
                if not v_keep_old.get():
                    for old in [x for x in subtitles(ui.m, 'A1') if x.get('pair') == ac.get('pair')]:
                        ui.m['clips'].remove(old)
                ui.m['clips'].append(ac)
                ui.peaks(ac['file'])
                added += 1
            if 'A1' in ui.m.get('hidden', []):
                ui.m['hidden'].remove('A1')
            ui.tl_actions.bump_revision()
            ui.update()
            st_badge.config(text='✓ Hoàn tất')
            log(f'✓ Đã tạo và ghi {added} Audio Clip độc lập vào Track A1 (không tự Render).')

        threading.Thread(target=lambda: ui.q.put(lambda r=work(): done(r)), daemon=True).start()

    tk.Button(foot, text='🔊 Nghe thử', command=preview_voice, bg=p['card_bg'], fg=p['accent'], bd=0, padx=10, pady=5, cursor='hand2').pack(side='left')
    btn_go = tk.Button(foot, text='Bắt đầu lồng tiếng', command=start_tts, bg=p['accent'], fg=p['active_button_text'], bd=0, padx=14, pady=5, cursor='hand2')
    btn_go.pack(side='right', padx=(6, 0))
    tk.Button(foot, text='Đóng', command=win.destroy, bg=p['card_bg'], fg=p['text_primary'], bd=0, padx=12, pady=5, cursor='hand2').pack(side='right')
    return win


# ── 13. SUMMARY & CHARACTER LISTING DIALOG (NON-FABRICATING) ─────────────────
def analyze_subtitles_factually(cues):
    """Factually summarize subtitle cues & group real speakers/terms without fabricating characters or plot."""
    if not cues:
        return {'total': 0, 'dur_ms': 0, 'speakers': [], 'terms': [], 'summary_text': 'Chưa có câu phụ đề trong phạm vi chọn.'}
    sp_map = {}
    proper_terms = Counter()
    for c in cues:
        role = (c.get('role') or '').strip() or 'Người nói 01'
        if role in ('A', '1', 'NV1'):
            role = 'Người nói 01'
        elif role in ('B', '2', 'NV2'):
            role = 'Người nói 02'
        entry = sp_map.setdefault(role, {'role': role, 'count': 0, 'sample': '', 'pronoun': 'Chưa xác định', 'voice': ''})
        entry['count'] += 1
        txt = (c.get('text') or '').strip()
        if txt and not entry['sample']:
            entry['sample'] = txt[:64]
        # Extract capitalized Vietnamese/Latin proper nouns (2+ consecutive capitalized words)
        for m_tok in re.findall(r'\b[A-ZÀ-Ỹ][a-zà-ỹ]+(?:\s+[A-ZÀ-Ỹ][a-zà-ỹ]+)+\b', txt):
            proper_terms[m_tok] += 1

    a0 = min(c['a'] for c in cues)
    b0 = max(c['b'] for c in cues)
    speakers = sorted(sp_map.values(), key=lambda x: -x['count'])
    top_terms = [t for t, _n in proper_terms.most_common(12)]
    summary_text = (
        f"• Phạm vi phân tích: {E.stamp(a0)} → {E.stamp(b0)} ({len(cues)} câu thoại thực tế)\n"
        f"• Số nhãn người nói phát hiện: {len(speakers)} ({', '.join(s['role'] for s in speakers)})\n"
        f"• Thuật ngữ / tên riêng lặp lại trong thoại: {', '.join(top_terms) if top_terms else 'Chưa đủ bằng chứng tên riêng trong phạm vi chọn'}\n"
        f"• Câu mở đầu: \"{(cues[0].get('text') or '')[:80]}\"\n"
        f"• Câu kết thúc: \"{(cues[-1].get('text') or '')[:80]}\""
    )
    return {'total': len(cues), 'dur_ms': b0 - a0, 'speakers': speakers, 'terms': top_terms, 'summary_text': summary_text}


def open_summary_characters_dialog(ui, target_clip):
    p = ui.tm.colors
    win = tk.Toplevel(ui.r, bg=p['modal_bg'])
    win.title('Tóm tắt & Liệt kê nhân vật — DM Tool')
    win.transient(ui.r)
    win.geometry('660x540')
    ui.tm.register(win, bg='modal_bg')
    ui.tm.track_window(win)

    f = tk.Frame(win, bg=p['modal_bg'], padx=14, pady=12)
    f.pack(fill='both', expand=True)

    tk.Label(f, text='Tóm tắt nội dung & Hồ sơ nhân vật (Dựa trên phụ đề thực tế)', bg=p['modal_bg'], fg=p['text_primary'],
             font=('Segoe UI Semibold', -13)).pack(anchor='w')

    top_bar = tk.Frame(f, bg=p['modal_bg'])
    top_bar.pack(fill='x', pady=(6, 8))
    tk.Label(top_bar, text='Phạm vi:', bg=p['modal_bg'], fg=p['text_secondary']).pack(side='left')
    v_scope = tk.StringVar(value='Toàn bộ Track')
    cb_sc = ttk.Combobox(top_bar, textvariable=v_scope, values=['Câu đang chọn', 'Các câu được chọn', 'Toàn bộ Track'], state='readonly', width=22)
    cb_sc.pack(side='left', padx=6)

    sum_box = tk.Text(f, height=6, bg=p['input_bg'], fg=p['text_primary'], bd=0, padx=8, pady=6,
                      font=('Segoe UI', -10), wrap='word')
    sum_box.pack(fill='x', pady=(0, 8))

    tk.Label(f, text='Bảng nhân vật / Speaker ID (Nhấp đúp để chỉnh sửa tên, xưng hô, giọng đọc):', bg=p['modal_bg'], fg=p['text_secondary']).pack(anchor='w', pady=(0, 4))
    cols = ('role', 'count', 'pronoun', 'voice', 'sample')
    tree = ttk.Treeview(f, columns=cols, show='headings', height=8)
    for cid, title, w in [('role', 'Nhân vật / Speaker', 120), ('count', 'Số câu', 55), ('pronoun', 'Xưng hô', 100), ('voice', 'Giọng đề xuất', 100), ('sample', 'Lời thoại mẫu', 220)]:
        tree.heading(cid, text=title)
        tree.column(cid, width=w)
    tree.pack(fill='both', expand=True)

    bible_rows = []

    def reload_analysis(*_):
        cues = _resolve_scope_cues(ui, target_clip, v_scope.get(), 'summary')
        info = analyze_subtitles_factually(cues)
        sum_box.delete('1.0', 'end')
        sum_box.insert('1.0', info['summary_text'])
        bible_rows[:] = info['speakers']
        tree.delete(*tree.get_children())
        for idx, sp in enumerate(bible_rows):
            tree.insert('', 'end', iid=str(idx), values=(sp['role'], sp['count'], sp['pronoun'], sp['voice'] or '—', sp['sample']))

    def edit_row(_e=None):
        sel = tree.selection()
        if not sel:
            return
        idx = int(sel[0])
        sp = bible_rows[idx]
        nm = simpledialog.askstring('Chỉnh sửa nhân vật', 'Tên / Nhãn nhân vật:', initialvalue=sp['role'], parent=win)
        if nm and nm.strip():
            sp['role'] = nm.strip()
        pr = simpledialog.askstring('Cách xưng hô', 'Xưng hô đề xuất (VD: anh/em, tôi/cô):', initialvalue=sp['pronoun'], parent=win)
        if pr and pr.strip():
            sp['pronoun'] = pr.strip()
        tree.item(str(idx), values=(sp['role'], sp['count'], sp['pronoun'], sp['voice'] or '—', sp['sample']))

    def save_bible():
        ui.mark()
        ui.m['character_bible'] = deepcopy(bible_rows)
        lines = [f"{r['role']} ({r['count']} câu, xưng hô: {r['pronoun']})" for r in bible_rows]
        ui.m['context'] = 'Hồ sơ nhân vật: ' + '; '.join(lines)
        ui.status('Đã lưu hồ sơ nhân vật cho dịch thuật & TTS (không ghi đè phụ đề)')
        win.destroy()

    cb_sc.bind('<<ComboboxSelected>>', reload_analysis)
    tree.bind('<Double-Button-1>', edit_row)
    reload_analysis()

    foot = tk.Frame(f, bg=p['modal_bg'])
    foot.pack(fill='x', pady=(10, 0))
    tk.Button(foot, text='Sửa nhân vật chọn', command=edit_row, bg=p['card_bg'], fg=p['text_primary'], bd=0, padx=10, pady=5, cursor='hand2').pack(side='left')
    tk.Button(foot, text='Lưu hồ sơ nhân vật', command=save_bible, bg=p['accent'], fg=p['active_button_text'], bd=0, padx=14, pady=5, cursor='hand2').pack(side='right')
    tk.Button(foot, text='Đóng', command=win.destroy, bg=p['card_bg'], fg=p['text_primary'], bd=0, padx=12, pady=5, cursor='hand2').pack(side='right', padx=6)
    return win
