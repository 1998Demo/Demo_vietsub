"""TunVN — AI Error Recovery & Quality Control UI (§10–§13, §18).

Provides:
  - AIRecoveryDialog: "KIỂM TRA KẾT QUẢ XỬ LÝ AI" (940x600 adaptive, ThemeManager synced,
    6 filter tabs, real-time retry progress, Timeline sync, per-row actions, CSV/JSON export)
  - open_recovery_settings_dialog: "Cài đặt > AI > Kiểm tra và khôi phục" (16 options)
"""
from pathlib import Path
import threading
import time
import tkinter as tk
from tkinter import filedialog as fd, messagebox as mb, simpledialog, ttk

import ai_recovery_engine as ARE
import branding_manager as BM

MOD_LABELS = {
    'all': 'Tất cả',
    'stt': 'Bóc phụ đề',
    'ocr': 'OCR',
    'translate': 'Dịch thuật',
    'tts': 'Lồng tiếng',
    'pending': 'Chưa xử lý',
    'warning': 'Cần kiểm tra',
}


class AIRecoveryDialog(tk.Toplevel):
    """KIỂM TRA KẾT QUẢ XỬ LÝ AI — Theme-synced Quality Control & Selective Recovery Dialog."""

    def __init__(self, ui, initial_module: str = 'all'):
        self.ui = ui
        self.tm = ui.tm
        self.mgr: ARE.AIJobManager = ui.ai_recovery
        p = self.tm.colors
        super().__init__(ui.r, bg=p['modal_bg'])
        self.title(f'{BM.APP_NAME} — KIỂM TRA KẾT QUẢ XỬ LÝ AI')
        self.transient(ui.r)
        self.tm.register(self, bg='modal_bg')
        self.tm.track_window(self)

        sw = self.winfo_screenwidth()
        sh = self.winfo_screenheight()
        w = min(980, max(820, sw - 120))
        h = min(620, max(500, sh - 120))
        x = max(16, (sw - w) // 2)
        y = max(16, (sh - h) // 2)
        self.geometry(f'{w}x{h}+{x}+{y}')
        self.minsize(780, 480)

        self._active_tab = initial_module if initial_module in ('stt', 'translate', 'tts') else 'all'
        self._checked_keys = set()
        self._row_map = {}      # tree_iid -> AIErrorRecord
        self._cancel_ev = threading.Event()
        self._running_retry = False

        self._build_ui()
        self._select_failed_default()
        self.refresh_table()
        self.protocol('WM_DELETE_WINDOW', self._on_close)

    def _rec_key(self, r: ARE.AIErrorRecord) -> str:
        return f'{r.module}|{r.track_id}|{r.subtitle_id or r.segment_id}|{r.error_code}|{r.start_ms}'

    def _build_ui(self):
        p = self.tm.colors
        # ── Header Summary (§10) ──
        hdr = tk.Frame(self, bg=p['header_bg'], padx=14, pady=10)
        hdr.pack(fill='x')
        self.tm.register(hdr, bg='header_bg')

        top_r = tk.Frame(hdr, bg=p['header_bg'])
        top_r.pack(fill='x')
        tk.Label(top_r, text='KIỂM TRA KẾT QUẢ XỬ LÝ AI', bg=p['header_bg'], fg=p['accent'],
                 font=('Segoe UI Semibold', -14)).pack(side='left')
        self.lbl_meta = tk.Label(top_r, text='', bg=p['header_bg'], fg=p['text_secondary'],
                                 font=('Segoe UI', -10))
        self.lbl_meta.pack(side='right')

        stat_r = tk.Frame(hdr, bg=p['header_bg'])
        stat_r.pack(fill='x', pady=(6, 0))
        self.lbl_stats = tk.Label(stat_r, text='', bg=p['header_bg'], fg=p['text_primary'],
                                  font=('Segoe UI Semibold', -11), anchor='w')
        self.lbl_stats.pack(side='left')

        # ── Tabs & Search Toolbar (§10) ──
        tbar = tk.Frame(self, bg=p['main_panel_bg'], padx=12, pady=6)
        tbar.pack(fill='x')
        self.tm.register(tbar, bg='main_panel_bg')

        self._tab_btns = {}
        for key in ('all', 'stt', 'translate', 'tts', 'pending', 'warning'):
            b = tk.Button(
                tbar, text=MOD_LABELS[key], command=lambda k=key: self._switch_tab(k),
                bg=p['accent'] if key == self._active_tab else p['card_bg'],
                fg=p['active_button_text'] if key == self._active_tab else p['text_primary'],
                bd=0, padx=9, pady=4, cursor='hand2', font=('Segoe UI Semibold', -10),
            )
            b.pack(side='left', padx=(0, 4))
            self._tab_btns[key] = b

        self.v_search = tk.StringVar()
        self.v_search.trace_add('write', lambda *_: self.refresh_table())
        ent = tk.Entry(tbar, textvariable=self.v_search, width=22, bg=p['input_bg'], fg=p['text_primary'],
                       insertbackground=p['text_primary'], relief='flat', bd=4, font=('Segoe UI', -10))
        ent.pack(side='right', padx=(6, 0))
        tk.Label(tbar, text='Tìm:', bg=p['main_panel_bg'], fg=p['text_muted'],
                 font=('Segoe UI', -10)).pack(side='right')

        # ── Selection Helper Row ──
        sel_r = tk.Frame(self, bg=p['modal_bg'], padx=12, pady=2)
        sel_r.pack(fill='x')
        for txt, fn in (
            ('Chọn tất cả lỗi', self._select_failed_default),
            ('Bỏ chọn tất cả', self._unselect_all),
            ('Đi đến Timeline', self._jump_selected),
            ('Xem chi tiết', self._show_detail_selected),
            ('Bỏ qua (xác nhận)', self._skip_selected),
            ('Sao chép lỗi', self._copy_selected),
            ('Xuất CSV', lambda: self._export('csv')),
            ('Xuất JSON', lambda: self._export('json')),
        ):
            tk.Button(sel_r, text=txt, command=fn, bg=p['card_bg'], fg=p['text_secondary'],
                      bd=0, padx=7, pady=2, cursor='hand2', font=('Segoe UI', -9)).pack(side='left', padx=(0, 4))

        # ── Main Error Table (Treeview) ──
        tbl_wrap = tk.Frame(self, bg=p['modal_bg'], padx=12, pady=4)
        tbl_wrap.pack(fill='both', expand=True)

        cols = ('chk', 'idx', 'tc', 'mod', 'src', 'res', 'code', 'reason', 'try', 'st')
        self.tree = ttk.Treeview(tbl_wrap, columns=cols, show='headings', selectmode='browse')
        headers = [
            ('chk', '✓', 30), ('idx', 'STT', 42), ('tc', 'Timecode', 90),
            ('mod', 'Chức năng', 80), ('src', 'Nội dung gốc', 165), ('res', 'Kết quả', 155),
            ('code', 'Mã lỗi', 76), ('reason', 'Nguyên nhân', 195), ('try', 'Thử', 36), ('st', 'Trạng thái', 95),
        ]
        for cid, htxt, cw in headers:
            self.tree.heading(cid, text=htxt)
            self.tree.column(cid, width=cw, anchor='center' if cid in ('chk', 'idx', 'tc', 'code', 'try', 'st') else 'w')

        sb = ttk.Scrollbar(tbl_wrap, orient='vertical', command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        self.tree.pack(side='left', fill='both', expand=True)
        sb.pack(side='right', fill='y')

        # Color tags (§10)
        for st_val, col in ARE.STATUS_COLORS.items():
            self.tree.tag_configure(st_val, foreground=col)

        self.tree.bind('<Button-1>', self._on_tree_click)
        self.tree.bind('<<TreeviewSelect>>', self._on_row_select)
        self.tree.bind('<Double-1>', lambda _e: self._manual_edit_selected())

        # ── Real Recovery Progress Strip (§13) ──
        self.prog_fr = tk.Frame(self, bg=p['secondary_panel_bg'], padx=12, pady=6)
        self.lbl_prog = tk.Label(self.prog_fr, text='Sẵn sàng', bg=p['secondary_panel_bg'], fg=p['accent'],
                                 font=('Segoe UI Semibold', -10), anchor='w')
        self.lbl_prog.pack(fill='x')
        self.pb = ttk.Progressbar(self.prog_fr, mode='determinate', maximum=100)
        self.pb.pack(fill='x', pady=(4, 0))

        # ── Primary Action Footer (§12) ──
        foot = tk.Frame(self, bg=p['header_bg'], padx=12, pady=10)
        foot.pack(fill='x', side='bottom')
        self.tm.register(foot, bg='header_bg')

        self.btn_retry_all = tk.Button(
            foot, text='Chạy lại tất cả câu lỗi', command=lambda: self._start_retry(selected_only=False),
            bg=p['accent'], fg=p['active_button_text'], bd=0, padx=12, pady=6, cursor='hand2',
            font=('Segoe UI Semibold', -10),
        )
        self.btn_retry_all.pack(side='left', padx=(0, 6))

        self.btn_retry_sel = tk.Button(
            foot, text='Chạy lại đã chọn', command=lambda: self._start_retry(selected_only=True),
            bg=p['card_bg'], fg=p['text_primary'], bd=0, padx=10, pady=6, cursor='hand2',
            font=('Segoe UI Semibold', -10),
        )
        self.btn_retry_sel.pack(side='left', padx=(0, 6))

        tk.Button(foot, text='Kiểm tra lại', command=self._recheck_all,
                  bg=p['card_bg'], fg=p['text_primary'], bd=0, padx=10, pady=6, cursor='hand2',
                  font=('Segoe UI', -10)).pack(side='left', padx=(0, 6))
        tk.Button(foot, text='Sửa thủ công', command=self._manual_edit_selected,
                  bg=p['card_bg'], fg=p['text_primary'], bd=0, padx=10, pady=6, cursor='hand2',
                  font=('Segoe UI', -10)).pack(side='left', padx=(0, 6))
        tk.Button(foot, text='Cài đặt AI', command=lambda: open_recovery_settings_dialog(self.ui, parent=self),
                  bg=p['card_bg'], fg=p['text_secondary'], bd=0, padx=9, pady=6, cursor='hand2',
                  font=('Segoe UI', -10)).pack(side='left', padx=(0, 6))

        tk.Button(foot, text='Đóng', command=self._on_close,
                  bg=p['card_bg'], fg=p['text_primary'], bd=0, padx=12, pady=6, cursor='hand2',
                  font=('Segoe UI', -10)).pack(side='right')
        self.btn_cancel = tk.Button(
            foot, text='Hủy tác vụ', command=self._cancel_retry,
            bg=p['status_err'], fg='#FFFFFF', bd=0, padx=10, pady=6, cursor='hand2',
            font=('Segoe UI Semibold', -10), state='disabled',
        )
        self.btn_cancel.pack(side='right', padx=(0, 6))

    def _switch_tab(self, tab_key: str):
        self._active_tab = tab_key
        p = self.tm.colors
        for k, b in self._tab_btns.items():
            b.config(
                bg=p['accent'] if k == tab_key else p['card_bg'],
                fg=p['active_button_text'] if k == tab_key else p['text_primary'],
            )
        self.refresh_table()

    def _filtered_records(self) -> list:
        q = self.v_search.get().strip().lower()
        out = []
        for r in self.mgr.errors.records:
            if self._active_tab in ('stt', 'translate', 'tts') and r.module != self._active_tab:
                continue
            elif self._active_tab == 'pending' and r.status not in (ARE.ItemStatus.PENDING.value, ARE.ItemStatus.FAILED.value):
                continue
            elif self._active_tab == 'warning' and r.status not in (ARE.ItemStatus.WARNING.value, ARE.ItemStatus.STALE.value):
                continue
            if q:
                blob = f'{r.error_code} {r.error_message} {r.source_text} {r.translated_text} {r.track_id}'.lower()
                if q not in blob:
                    continue
            out.append(r)
        out.sort(key=lambda x: (x.start_ms, x.index_no))
        return out

    def _select_failed_default(self):
        self._checked_keys.clear()
        for r in self.mgr.errors.records:
            if r.status in (ARE.ItemStatus.FAILED.value, ARE.ItemStatus.STALE.value, ARE.ItemStatus.PENDING.value):
                self._checked_keys.add(self._rec_key(r))
        if hasattr(self, 'tree'):
            self.refresh_table()

    def _unselect_all(self):
        self._checked_keys.clear()
        self.refresh_table()

    def refresh_table(self):
        self.tree.delete(*self.tree.get_children())
        self._row_map.clear()
        recs = self._filtered_records()
        # Cap visible rows to 500 for smooth Treeview responsiveness (§19)
        for r in recs[:500]:
            k = self._rec_key(r)
            chk = '☑' if k in self._checked_keys else '☐'
            res_txt = r.translated_text or r.dub_text or ''
            iid = self.tree.insert(
                '', 'end',
                values=(
                    chk, r.index_no or '—', ARE.fmt_tc(r.start_ms),
                    MOD_LABELS.get(r.module, r.module),
                    (r.source_text or '')[:38], res_txt[:36],
                    r.error_code, (r.error_message or '')[:48],
                    r.retry_count, ARE.STATUS_LABELS_VI.get(r.status, r.status),
                ),
                tags=(r.status,),
            )
            self._row_map[iid] = r

        cnt = self.mgr.errors.active_counts()
        vname = Path(self.ui.m.get('file', '')).name if self.ui.m.get('file') else 'Chưa có video'
        jobs = list(self.mgr.errors.jobs.values())
        last_j = jobs[-1] if jobs else None
        meta = f'Video: {vname}'
        if last_j:
            meta += f'  •  Model: {last_j.model or "Mặc định"}  •  {last_j.elapsed_s:.1f}s'
        self.lbl_meta.config(text=meta)
        self.lbl_stats.config(
            text=(
                f"Tổng mục ghi nhận: {cnt['total']}   •   "
                f"Lỗi: {cnt['failed']}   •   "
                f"Cần kiểm tra: {cnt['warning']}   •   "
                f"Đã khắc phục: {cnt['success']}   •   "
                f"Đang chọn: {len(self._checked_keys)}"
            )
        )

    def _on_tree_click(self, ev):
        col = self.tree.identify_column(ev.x)
        iid = self.tree.identify_row(ev.y)
        if col == '#1' and iid in self._row_map:
            r = self._row_map[iid]
            k = self._rec_key(r)
            if k in self._checked_keys:
                self._checked_keys.remove(k)
            else:
                self._checked_keys.add(k)
            self.refresh_table()

    def _selected_record(self):
        sel = self.tree.selection()
        if not sel:
            return None
        return self._row_map.get(sel[0])

    def _on_row_select(self, _ev=None):
        r = self._selected_record()
        if r is not None:
            self._jump_to_record(r)

    def _jump_to_record(self, r: ARE.AIErrorRecord):
        try:
            self.ui.at = max(0, int(r.start_ms))
            if r.subtitle_id:
                self.ui.sel = r.subtitle_id
                self.ui.ids = {r.subtitle_id}
            self.ui.head()
            if hasattr(self.ui, 'refresh'):
                self.ui.refresh(False, fast_seek=True)
            if hasattr(self.ui, 'draw'):
                self.ui.draw()
        except Exception:
            pass

    def _jump_selected(self):
        r = self._selected_record()
        if r:
            self._jump_to_record(r)

    def _show_detail_selected(self):
        r = self._selected_record()
        if not r:
            return
        body = (
            f"Chức năng: {MOD_LABELS.get(r.module, r.module)}  •  Track: {r.track_id}\n"
            f"Timecode: {ARE.fmt_tc(r.start_ms)} → {ARE.fmt_tc(r.end_ms)}\n"
            f"Mã lỗi: {r.error_code}  •  Trạng thái: {ARE.STATUS_LABELS_VI.get(r.status, r.status)}\n"
            f"Model: {r.model or '—'}  •  Số lần thử lại: {r.retry_count}\n\n"
            f"Nguyên nhân: {r.error_message}\n"
            f"Đề xuất khắc phục: {r.suggestion or 'Kiểm tra và chạy lại riêng câu này.'}\n\n"
            f"Nội dung gốc: {r.source_text or '(trống)'}\n"
            f"Kết quả: {r.translated_text or r.dub_text or '(trống)'}"
        )
        mb.showinfo(f'Chi tiết lỗi {r.error_code}', body, parent=self)

    def _skip_selected(self):
        r = self._selected_record()
        if not r:
            return
        if not mb.askyesno('Xác nhận bỏ qua', f'Bỏ qua mục {r.error_code} tại {ARE.fmt_tc(r.start_ms)}?', parent=self):
            return
        self.mgr.errors.update_record_status(r.subtitle_id or r.segment_id, r.module, ARE.ItemStatus.SKIPPED.value)
        self._checked_keys.discard(self._rec_key(r))
        self.refresh_table()
        if hasattr(self.ui, 'draw'):
            self.ui.draw()

    def _copy_selected(self):
        r = self._selected_record()
        if not r:
            return
        txt = f'[{r.error_code}] {ARE.fmt_tc(r.start_ms)} | {r.error_message} | {r.source_text}'
        self.clipboard_clear()
        self.clipboard_append(txt)
        self.ui.status('Đã sao chép thông tin lỗi vào clipboard')

    def _export(self, fmt: str):
        ext = '.csv' if fmt == 'csv' else '.json'
        fp = fd.asksaveasfilename(
            parent=self, defaultextension=ext, initialfile=f'tunvn_ai_errors{ext}',
            filetypes=[('CSV', '*.csv')] if fmt == 'csv' else [('JSON', '*.json')],
        )
        if not fp:
            return
        if fmt == 'csv':
            self.mgr.errors.export_csv(fp)
        else:
            self.mgr.errors.export_json(fp)
        mb.showinfo('Đã xuất báo cáo', f'Đã lưu báo cáo lỗi AI tại:\n{fp}', parent=self)

    def _manual_edit_selected(self):
        r = self._selected_record()
        if not r:
            return
        target_track = r.track_id or ('S2' if r.module == 'translate' else 'S1')
        cur_txt = r.translated_text if r.module == 'translate' else (r.source_text or r.dub_text)
        new_txt = simpledialog.askstring(
            'Sửa thủ công nội dung',
            f'[{r.error_code}] {ARE.fmt_tc(r.start_ms)} — Track {target_track}\nGốc: {r.source_text[:80]}',
            initialvalue=cur_txt, parent=self,
        )
        if new_txt is None:
            return
        new_txt = new_txt.strip()
        # Update matching clip in Studio project
        updated = False
        for c in self.ui.m.get('clips', []):
            if c.get('k') == target_track and (c.get('id') == r.subtitle_id or (r.segment_id and c.get('pair') == r.segment_id)):
                c['text'] = new_txt
                c['manual'] = True
                c['obsolete'] = False
                ARE.AIResultValidator.mark_downstream_stale(self.ui.m, target_track, c.get('pair') or c.get('id'))
                updated = True
                break
        if updated:
            self.mgr.errors.update_record_status(r.subtitle_id or r.segment_id, r.module, ARE.ItemStatus.SUCCESS.value, new_result=new_txt)
            self._checked_keys.discard(self._rec_key(r))
            self.refresh_table()
            if hasattr(self.ui, 'draw'):
                self.ui.draw()
            self.ui.status('✓ Đã lưu chỉnh sửa thủ công và gỡ đánh dấu lỗi')

    def _recheck_all(self):
        m = self.ui.m
        clips = m.get('clips', [])
        if any(c.get('k') == 'S1' for c in clips):
            self.mgr.audit_after_task('stt', len([c for c in clips if c.get('k') == 'S1']), open_dialog=False)
        if any(c.get('k') == 'S2' for c in clips):
            self.mgr.audit_after_task('translate', len([c for c in clips if c.get('k') == 'S1']), open_dialog=False)
        if any(c.get('k') == 'A1' for c in clips):
            self.mgr.audit_after_task('tts', len([c for c in clips if c.get('k') in ('S2', 'S1')]), open_dialog=False)
        self._select_failed_default()
        self.refresh_table()
        self.ui.status('✓ Đã kiểm tra lại toàn bộ kết quả AI hiện tại')

    def _start_retry(self, selected_only: bool = False):
        if self._running_retry:
            return
        targets = []
        for r in self.mgr.errors.records:
            if selected_only:
                if self._rec_key(r) in self._checked_keys:
                    targets.append(r)
            elif r.status in (ARE.ItemStatus.FAILED.value, ARE.ItemStatus.STALE.value, ARE.ItemStatus.PENDING.value):
                targets.append(r)
        if not targets:
            mb.showinfo('Không có câu lỗi', 'Không có mục lỗi nào cần chạy lại.', parent=self)
            return

        # Group by module and dispatch to real backend studio / retry worker
        mods = {r.module for r in targets}
        if 'tts' in mods and hasattr(self.ui, 'open_voice_studio'):
            try:
                dlg = self.ui.open_voice_studio()
                if dlg and hasattr(dlg, 'start_dubbing'):
                    dlg.start_dubbing(only_failed=True)
                    return
            except Exception:
                pass
        if 'translate' in mods and hasattr(self.ui, 'open_translate_studio'):
            try:
                self.ui.open_translate_studio()
                return
            except Exception:
                pass
        if 'stt' in mods and hasattr(self.ui, 'open_stt_studio'):
            try:
                self.ui.open_stt_studio()
                return
            except Exception:
                pass
        # Fallback: re-validate in background
        self._recheck_all()

    def _cancel_retry(self):
        self._cancel_ev.set()
        self.lbl_prog.config(text='Đang hủy tác vụ khôi phục an toàn...')

    def _on_close(self):
        if self._running_retry:
            self._cancel_ev.set()
        self.ui._ai_recovery_win = None
        self.destroy()


def open_recovery_dialog(ui, initial_module: str = 'all'):
    existing = getattr(ui, '_ai_recovery_win', None)
    if existing is not None and existing.winfo_exists():
        existing.deiconify()
        existing.lift()
        existing.refresh_table()
        return existing
    dlg = AIRecoveryDialog(ui, initial_module=initial_module)
    ui._ai_recovery_win = dlg
    return dlg


def open_recovery_settings_dialog(ui, parent=None):
    """Cài đặt > AI > Kiểm tra và khôi phục (§18)."""
    p = ui.tm.colors
    win = tk.Toplevel(parent or ui.r, bg=p['modal_bg'])
    win.title(f'{BM.APP_NAME} — Cài đặt > AI > Kiểm tra và khôi phục')
    win.transient(parent or ui.r)
    win.resizable(False, False)
    ui.tm.register(win, bg='modal_bg')
    ui.tm.track_window(win)

    cfg = ARE.load_recovery_settings()
    fr = tk.Frame(win, bg=p['modal_bg'], padx=16, pady=14)
    fr.pack(fill='both', expand=True)
    tk.Label(fr, text='Cài đặt kiểm tra lỗi & khôi phục AI', bg=p['modal_bg'], fg=p['accent'],
             font=('Segoe UI Semibold', -13)).pack(anchor='w', pady=(0, 8))

    labels = [
        ('auto_check_stt', 'Tự kiểm tra sau bóc phụ đề (STT)'),
        ('auto_check_translate', 'Tự kiểm tra sau dịch phụ đề'),
        ('auto_check_tts', 'Tự kiểm tra sau lồng tiếng (TTS)'),
        ('auto_retry_transient', 'Tự thử lại lỗi tạm thời (1s → 3s)'),
        ('retry_failed_only', 'Chỉ chạy lại câu lỗi (giữ câu thành công)'),
        ('protect_manual_edits', 'Bảo vệ câu người dùng đã sửa thủ công'),
        ('keep_valid_results', 'Giữ kết quả hợp lệ khi gặp lỗi'),
        ('save_checkpoints', 'Lưu tiến trình khôi phục (SQLite Checkpoint)'),
        ('mark_timeline_errors', 'Đánh dấu lỗi trực tiếp trên Timeline'),
        ('notify_bell', 'Thông báo gộp qua Chuông thông báo'),
        ('show_dialog_on_errors', 'Tự hiển thị bảng kiểm tra khi còn lỗi'),
        ('auto_close_on_success', 'Tự đóng khi hoàn thành 100% không lỗi'),
        ('auto_close_on_error', 'Tự đóng khi vẫn còn lỗi'),
        ('tts_stt_backcheck', 'Kiểm tra STT lại giọng đọc (tùy chọn nâng cao)'),
        ('allow_paid_fallback', 'Cho phép tự chuyển sang model trả phí'),
    ]
    bvars = {}
    for k, lbl in labels:
        v = tk.BooleanVar(value=bool(cfg.get(k, False)))
        bvars[k] = v
        tk.Checkbutton(
            fr, text=lbl, variable=v,
            bg=p['modal_bg'], fg=p['text_primary'], selectcolor=p['input_bg'],
            activebackground=p['modal_bg'], activeforeground=p['accent'],
            font=('Segoe UI', -10),
        ).pack(anchor='w', pady=1)

    row_r = tk.Frame(fr, bg=p['modal_bg'])
    row_r.pack(fill='x', pady=(6, 10))
    tk.Label(row_r, text='Số lần tự thử lại tối đa:', bg=p['modal_bg'], fg=p['text_secondary'],
             font=('Segoe UI', -10)).pack(side='left')
    v_max = tk.IntVar(value=int(cfg.get('max_retries', 2)))
    tk.Spinbox(row_r, from_=0, to=5, width=4, textvariable=v_max, bg=p['input_bg'], fg=p['text_primary'],
               buttonbackground=p['card_bg'], relief='flat').pack(side='left', padx=8)

    foot = tk.Frame(fr, bg=p['modal_bg'])
    foot.pack(fill='x')

    def _save():
        new_cfg = {k: bool(v.get()) for k, v in bvars.items()}
        new_cfg['max_retries'] = int(v_max.get())
        ARE.save_recovery_settings(new_cfg)
        if hasattr(ui, 'ai_recovery'):
            ui.ai_recovery.reload_settings()
        ui.status('✓ Đã lưu cài đặt Kiểm tra & Khôi phục AI')
        win.destroy()

    tk.Button(foot, text='Lưu cài đặt', command=_save, bg=p['accent'], fg=p['active_button_text'],
              bd=0, padx=14, pady=6, cursor='hand2', font=('Segoe UI Semibold', -10)).pack(side='right')
    tk.Button(foot, text='Đóng', command=win.destroy, bg=p['card_bg'], fg=p['text_primary'],
              bd=0, padx=12, pady=6, cursor='hand2', font=('Segoe UI', -10)).pack(side='right', padx=(0, 6))
    return win
