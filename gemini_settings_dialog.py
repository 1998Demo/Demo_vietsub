"""DM Tool • Google Gemini API & Model Manager 2026 UI (Theme-synced, DPAPI Secure Storage)."""
from datetime import datetime
import threading
import tkinter as tk
from tkinter import messagebox as mb, simpledialog, ttk
import webbrowser

import gemini_provider as GP


class GeminiManagerDialog(tk.Toplevel):
    """AI Providers -> Google Gemini management window (§02, §05, §08)."""

    def __init__(self, ui):
        self.ui = ui
        self.tm = ui.tm
        p = self.tm.colors
        super().__init__(ui.r, bg=p['modal_bg'])
        self.title('AI Providers → Google Gemini API & Model Manager 2026 — DM Tool')
        self.transient(ui.r)
        self._theme_manager = self.tm
        self.tm.register(self, bg='modal_bg')
        self.tm.track_window(self)

        sw, sh = ui.r.winfo_screenwidth(), ui.r.winfo_screenheight()
        dw, dh = min(820, sw - 40), min(700, sh - 70)
        x = max(12, ui.r.winfo_rootx() + (ui.r.winfo_width() - dw) // 2)
        y = max(12, ui.r.winfo_rooty() + (ui.r.winfo_height() - dh) // 2)
        self.geometry(f'{dw}x{dh}+{x}+{y}')
        self.minsize(700, 560)

        self.provider = ui.gemini
        self.registry = ui.gemini.registry
        self._show_key = False
        self._shown_models = []
        self._task_vars = {}

        self._build_ui()
        self._load_saved_key()
        self._refresh_model_list()
        self._refresh_meta_panel()

    def _build_ui(self):
        p = self.tm.colors
        # Header
        hdr = tk.Frame(self, bg=p['header_bg'], padx=14, pady=10)
        hdr.pack(fill='x')
        tk.Label(hdr, text='✦  GOOGLE GEMINI API & MODEL MANAGER 2026', bg=p['header_bg'], fg=p['text_primary'],
                 font=('Segoe UI Semibold', -14)).pack(side='left')
        self.conn_badge = tk.Label(hdr, text='Chưa xác minh kết nối', bg=p['card_bg'], fg=p['text_muted'],
                                   font=('Segoe UI Semibold', -10), padx=9, pady=2)
        self.conn_badge.pack(side='right')

        # Footer
        foot = tk.Frame(self, bg=p['header_bg'], padx=14, pady=10)
        foot.pack(side='bottom', fill='x')
        self.usage_lbl = tk.Label(foot, text='Requests: 0  •  Tokens: 0 in / 0 out  •  Lưu bảo mật Windows DPAPI',
                                  bg=p['header_bg'], fg=p['text_muted'], font=('Segoe UI', -10))
        self.usage_lbl.pack(side='left')
        tk.Button(foot, text='Đóng', command=self.destroy, bg=p['card_bg'], fg=p['text_primary'],
                  bd=0, padx=14, pady=5, cursor='hand2', font=('Segoe UI Semibold', -10)).pack(side='right')

        body = tk.Frame(self, bg=p['modal_bg'], padx=14, pady=10)
        body.pack(fill='both', expand=True)

        # SECTION 1: API KEY (DPAPI)
        kbox = tk.LabelFrame(body, text=' 1. Google AI Studio API Key (Mã hóa DPAPI — không lưu plaintext) ',
                             bg=p['secondary_panel_bg'], fg=p['accent'], font=('Segoe UI Semibold', -10), padx=10, pady=8, bd=1)
        kbox.pack(fill='x', pady=(0, 8))

        krow = tk.Frame(kbox, bg=p['secondary_panel_bg'])
        krow.pack(fill='x')
        tk.Label(krow, text='API Key:', width=10, anchor='w', bg=p['secondary_panel_bg'], fg=p['text_secondary']).pack(side='left')
        self.v_key = tk.StringVar()
        self.key_ent = tk.Entry(krow, textvariable=self.v_key, show='•', bg=p['input_bg'], fg=p['text_primary'],
                                insertbackground=p['text_primary'], bd=0, highlightthickness=1,
                                highlightbackground=p['input_border'])
        self.key_ent.pack(side='left', fill='x', expand=True, ipady=4)
        self.eye_btn = tk.Button(krow, text='👁', command=self._toggle_eye, bg=p['card_bg'], fg=p['text_primary'],
                                 bd=0, padx=8, pady=3, cursor='hand2')
        self.eye_btn.pack(side='left', padx=(4, 0))

        brow = tk.Frame(kbox, bg=p['secondary_panel_bg'])
        brow.pack(fill='x', pady=(6, 0))
        tk.Button(brow, text='Kiểm tra kết nối', command=self._test_connection, bg=p['accent'], fg=p['active_button_text'],
                  bd=0, padx=10, pady=4, cursor='hand2', font=('Segoe UI Semibold', -10)).pack(side='left')
        tk.Button(brow, text='Lưu Key (DPAPI)', command=self._save_key, bg=p['card_bg'], fg=p['text_primary'],
                  bd=0, padx=10, pady=4, cursor='hand2').pack(side='left', padx=6)
        tk.Button(brow, text='Xóa Key', command=self._delete_key, bg=p['card_bg'], fg=p['status_err'],
                  bd=0, padx=10, pady=4, cursor='hand2').pack(side='left')
        self.storage_lbl = tk.Label(brow, text='', bg=p['secondary_panel_bg'], fg=p['text_muted'], font=('Segoe UI', -10))
        self.storage_lbl.pack(side='left', padx=10)
        tk.Button(brow, text='Lấy Key tại AI Studio ↗', command=lambda: webbrowser.open('https://aistudio.google.com/apikey'),
                  bg=p['secondary_panel_bg'], fg=p['accent'], bd=0, cursor='hand2', font=('Segoe UI', -10, 'underline')).pack(side='right')

        # SECTION 2: NOTEBOOK (Model Catalog & Discovery | Per-Task Model Assignment)
        nb = ttk.Notebook(body)
        nb.pack(fill='both', expand=True)

        tab_cat = tk.Frame(nb, bg=p['modal_bg'], padx=8, pady=8)
        tab_tasks = tk.Frame(nb, bg=p['modal_bg'], padx=10, pady=10)
        nb.add(tab_cat, text='  Danh sách Models & Đồng bộ API  ')
        nb.add(tab_tasks, text='  Cấu hình Model riêng cho từng bước  ')

        # --- Tab 1: Searchable Model Discovery ---
        sbar = tk.Frame(tab_cat, bg=p['modal_bg'])
        sbar.pack(fill='x', pady=(0, 6))
        self.v_search = tk.StringVar()
        tk.Entry(sbar, textvariable=self.v_search, bg=p['input_bg'], fg=p['text_primary'],
                 insertbackground=p['text_primary'], bd=0, highlightthickness=1,
                 highlightbackground=p['input_border']).pack(side='left', fill='x', expand=True, ipady=3)
        self.v_filter = tk.StringVar(value='Tất cả')
        ttk.Combobox(sbar, textvariable=self.v_filter, values=['Tất cả'] + list(GP.TASK_GROUPS.values()),
                     state='readonly', width=20).pack(side='left', padx=6)
        tk.Button(sbar, text='Đồng bộ Models', command=self._sync_models, bg=p['accent'], fg=p['active_button_text'],
                  bd=0, padx=10, pady=3, cursor='hand2', font=('Segoe UI Semibold', -10)).pack(side='left')
        tk.Button(sbar, text='+ Thêm Model ID', command=self._add_manual_model, bg=p['card_bg'], fg=p['text_primary'],
                  bd=0, padx=8, pady=3, cursor='hand2').pack(side='left', padx=(6, 0))

        self.v_search.trace_add('write', lambda *_: self._refresh_model_list())
        self.v_filter.trace_add('write', lambda *_: self._refresh_model_list())

        split = tk.Frame(tab_cat, bg=p['modal_bg'])
        split.pack(fill='both', expand=True)

        # Left: Model Tree
        cols = ('id', 'tasks', 'source')
        self.tree = ttk.Treeview(split, columns=cols, show='headings', height=12)
        self.tree.heading('id', text='Model ID')
        self.tree.heading('tasks', text='Tác vụ hỗ trợ')
        self.tree.heading('source', text='Trạng thái')
        self.tree.column('id', width=210)
        self.tree.column('tasks', width=200)
        self.tree.column('source', width=110)
        self.tree.pack(side='left', fill='both', expand=True)
        self.tree.bind('<<TreeviewSelect>>', lambda _e: self._refresh_meta_panel())

        # Right: Metadata Inspector
        meta_card = tk.Frame(split, bg=p['secondary_panel_bg'], width=240, padx=10, pady=8,
                             highlightthickness=1, highlightbackground=p['border_secondary'])
        meta_card.pack(side='right', fill='y', padx=(8, 0))
        meta_card.pack_propagate(False)
        tk.Label(meta_card, text='Thông tin Model', bg=p['secondary_panel_bg'], fg=p['accent'],
                 font=('Segoe UI Semibold', -11)).pack(anchor='w', pady=(0, 6))
        self.meta_txt = tk.Label(meta_card, text='', bg=p['secondary_panel_bg'], fg=p['text_primary'],
                                 font=('Segoe UI', -10), anchor='nw', justify='left', wraplength=215)
        self.meta_txt.pack(fill='both', expand=True)

        # --- Tab 2: Per-Task Model Assignment (§08) ---
        tk.Label(tab_tasks, text='Chọn Model mặc định cho từng công đoạn (lọc chặt theo đúng khả năng model):',
                 bg=p['modal_bg'], fg=p['text_secondary'], font=('Segoe UI', -10)).pack(anchor='w', pady=(0, 8))
        task_rows = [
            ('stt', 'stt', 'Bóc phụ đề (STT)'),
            ('translation', 'translation', 'Dịch phim Trung – Việt'),
            ('translation_review', 'translation_review', 'Kiểm duyệt bản dịch chuyên sâu'),
            ('fast_translation', 'translation', 'Dịch nhanh (tiết kiệm)'),
            ('tts', 'tts', 'Lồng tiếng (TTS)'),
            ('summary', 'assistant', 'Tóm tắt & Phân tích nhân vật'),
            ('video_understanding', 'video_understanding', 'Phân tích Video / Hình ảnh'),
            ('assistant', 'assistant', 'Trợ lý AI'),
        ]
        for tkey, cap_group, tlabel in task_rows:
            r = tk.Frame(tab_tasks, bg=p['modal_bg'])
            r.pack(fill='x', pady=3)
            tk.Label(r, text=tlabel, width=28, anchor='w', bg=p['modal_bg'], fg=p['text_primary']).pack(side='left')
            allowed = [m['id'] for m in self.registry.models_for_task(cap_group)]
            cur_val = self.registry.task_models.get(tkey, allowed[0] if allowed else '')
            var = tk.StringVar(value=cur_val)
            self._task_vars[tkey] = var
            ttk.Combobox(r, textvariable=var, values=allowed, state='readonly', width=32).pack(side='left', fill='x', expand=True)

        tk.Button(tab_tasks, text='Lưu cấu hình Model mặc định', command=self._save_task_models,
                  bg=p['accent'], fg=p['active_button_text'], bd=0, padx=14, pady=6, cursor='hand2',
                  font=('Segoe UI Semibold', -10)).pack(anchor='e', pady=(12, 0))

    def _toggle_eye(self):
        self._show_key = not self._show_key
        self.key_ent.config(show='' if self._show_key else '•')

    def _load_saved_key(self):
        key, src = GP.GeminiKeyStore.load_key()
        if key:
            self.v_key.set(key)
            self.provider.set_api_key(key)
            self.ui.keys['Gemini'] = key
            self.storage_lbl.config(text=f'Nguồn Key: {src} ({GP.GeminiKeyStore.mask(key)})')
        else:
            self.storage_lbl.config(text='Chưa lưu Key')

    def _save_key(self):
        k = self.v_key.get().strip()
        if not k:
            mb.showwarning('Thiếu API Key', 'Vui lòng nhập Google Gemini API Key.', parent=self)
            return
        try:
            where = GP.GeminiKeyStore.save_key(k)
            self.provider.set_api_key(k)
            self.ui.keys['Gemini'] = k
            self.ui.header.update_connection_badge()
            self.storage_lbl.config(text=f'Đã lưu an toàn ({where}): {GP.GeminiKeyStore.mask(k)}')
            self.ui.status('Đã lưu Google Gemini API Key bằng ' + where)
        except Exception as exc:
            mb.showerror('Lỗi lưu Key', GP.redact_secret(exc, k), parent=self)

    def _delete_key(self):
        GP.GeminiKeyStore.delete_key()
        self.v_key.set('')
        self.provider.set_api_key('')
        self.ui.keys.pop('Gemini', None)
        self.ui.header.update_connection_badge()
        self.conn_badge.config(text='Chưa có Key', fg=self.tm.colors['text_muted'])
        self.storage_lbl.config(text='Đã xóa Key khỏi máy')
        self.ui.status('Đã xóa Google Gemini API Key')

    def _test_connection(self):
        k = self.v_key.get().strip()
        if not k:
            mb.showwarning('Thiếu API Key', 'Hãy nhập API Key trước khi kiểm tra kết nối.', parent=self)
            return
        self.provider.set_api_key(k)
        self.conn_badge.config(text='Đang kiểm tra…', fg=self.tm.colors['accent'])

        def work():
            try:
                res = self.provider.validate_credentials()
                return True, f"✓ Đã kết nối ({res['api_ver']})"
            except Exception as exc:
                return False, GP.redact_secret(exc, k)

        def done(out):
            if not self.winfo_exists():
                return
            ok, msg = out
            self._update_usage()
            if ok:
                try:
                    where = self.ui.save_api_credentials('Gemini', k)
                    self.storage_lbl.config(text=f'Đã tự động lưu ({where}): {GP.GeminiKeyStore.mask(k)}')
                except Exception:
                    pass
                self.conn_badge.config(text=msg, fg=self.tm.colors['status_ok'])
                self.ui.status('Kết nối Google Gemini API thành công & đã lưu Key')
            else:
                self.conn_badge.config(text='Kết nối thất bại', fg=self.tm.colors['status_err'])
                mb.showerror('Kiểm tra kết nối thất bại', msg, parent=self)

        threading.Thread(target=lambda: self.ui.q.put(lambda r=work(): done(r)), daemon=True).start()

    def _sync_models(self):
        k = self.v_key.get().strip()
        if not k:
            mb.showwarning('Thiếu API Key', 'Cần API Key hợp lệ để đồng bộ Models API.', parent=self)
            return
        self.provider.set_api_key(k)
        self.conn_badge.config(text='Đang đồng bộ Models…', fg=self.tm.colors['accent'])

        def work():
            try:
                return True, self.provider.list_models()
            except Exception as exc:
                return False, GP.redact_secret(exc, k)

        def done(out):
            if not self.winfo_exists():
                return
            ok, res = out
            self._update_usage()
            if ok:
                try:
                    where = self.ui.save_api_credentials('Gemini', k)
                    self.storage_lbl.config(text=f'Đã tự động lưu ({where}): {GP.GeminiKeyStore.mask(k)}')
                except Exception:
                    pass
                self.conn_badge.config(text=f"✓ Đã đồng bộ {res['count']} models ({res['pages']} trang)", fg=self.tm.colors['status_ok'])
                self._refresh_model_list()
                self._refresh_meta_panel()
            else:
                self.conn_badge.config(text='Chưa xác minh kết nối', fg=self.tm.colors['status_warn'])
                mb.showerror('Lỗi đồng bộ Models', res, parent=self)

        threading.Thread(target=lambda: self.ui.q.put(lambda r=work(): done(r)), daemon=True).start()

    def _add_manual_model(self):
        mid = simpledialog.askstring('Thêm Model ID thủ công', 'Nhập Model ID (VD: gemini-4-carbon):', parent=self)
        if not mid or not mid.strip():
            return
        norm = GP.normalize_model_id(mid)
        if self.provider.has_key:
            try:
                self.provider.get_model_metadata(norm)
                self._refresh_model_list()
                self.ui.status(f'Đã xác minh & thêm model: {norm}')
                return
            except Exception as exc:
                if not mb.askyesno('Không xác minh được từ API', f'{GP.redact_secret(exc)}\n\nVẫn thêm "{norm}" dạng chưa xác minh?', parent=self):
                    return
        self.registry.models[norm] = {
            'id': norm, 'name': f'models/{norm}', 'displayName': norm,
            'baseModelId': norm, 'version': '', 'description': 'Thêm thủ công (chưa xác minh)',
            'inputTokenLimit': 0, 'outputTokenLimit': 0, 'supportedGenerationMethods': [],
            'tasks': [], 'api_ver': 'v1beta', 'source': 'manual', 'listed_by_api': False, 'verified': False, 'deprecated': False,
        }
        self.registry.save_cache()
        self._refresh_model_list()

    def _refresh_model_list(self):
        q = self.v_search.get().strip().lower()
        flt_lbl = self.v_filter.get()
        flt_key = next((k for k, v in GP.TASK_GROUPS.items() if v == flt_lbl), None)
        self.tree.delete(*self.tree.get_children())
        self._shown_models = []
        for mid in sorted(self.registry.models.keys()):
            info = self.registry.models[mid]
            if q and q not in mid.lower() and q not in (info.get('displayName') or '').lower():
                continue
            if flt_key and flt_key not in (info.get('tasks') or []):
                continue
            self._shown_models.append(info)
            t_str = ', '.join(GP.TASK_GROUPS.get(t, t) for t in (info.get('tasks') or [])[:3]) or 'Chưa xác minh'
            st = 'API Live' if info.get('listed_by_api') else ('Ngừng hỗ trợ' if info.get('deprecated') else 'Catalog 2026')
            self.tree.insert('', 'end', iid=mid, values=(mid, t_str, st))

    def _refresh_meta_panel(self):
        sel = self.tree.selection()
        mid = sel[0] if sel else (self._shown_models[0]['id'] if self._shown_models else '')
        info = self.registry.models.get(mid) if mid else None
        sync_s = datetime.fromtimestamp(self.registry.last_sync_ts).strftime('%H:%M:%S %d/%m/%Y') if self.registry.last_sync_ts else 'Chưa đồng bộ'
        if not info:
            self.meta_txt.config(text=f'Chọn model để xem chi tiết.\nĐồng bộ gần nhất: {sync_s}')
            return
        tasks_s = ', '.join(GP.TASK_GROUPS.get(t, t) for t in (info.get('tasks') or [])) or 'Chưa xác minh'
        txt = (
            f"Tên: {info.get('displayName', mid)}\n"
            f"Model ID: {info['id']}\n"
            f"Resource: {info.get('name', 'models/' + mid)}\n"
            f"API Version: {info.get('api_ver', 'v1beta')}\n"
            f"Tác vụ: {tasks_s}\n"
            f"Input Limit: {info.get('inputTokenLimit') or 'N/A'}\n"
            f"Output Limit: {info.get('outputTokenLimit') or 'N/A'}\n"
            f"Trạng thái: {'Liệt kê bởi API' if info.get('listed_by_api') else 'Catalog tham chiếu (chưa xác minh Key)'}\n"
            f"Đồng bộ gần nhất: {sync_s}"
        )
        self.meta_txt.config(text=txt)

    def _save_task_models(self):
        for k, var in self._task_vars.items():
            if var.get().strip():
                self.registry.task_models[k] = var.get().strip()
        self.registry.save_task_models()
        self.ui.defaults['Gemini'] = self.registry.task_models.get('translation', 'gemini-helium')
        self.ui.status('Đã lưu cấu hình Model mặc định cho từng bước Google Gemini')

    def _update_usage(self):
        u = self.provider.usage_stats
        self.usage_lbl.config(text=f"Requests: {u['requests']}  •  Tokens: {u['input_tokens']} in / {u['output_tokens']} out  •  DPAPI Secure")


def open_gemini_manager(ui):
    existing = getattr(ui, 'gemini_win', None)
    if existing and existing.winfo_exists():
        existing.deiconify()
        existing.lift()
        return existing
    win = GeminiManagerDialog(ui)
    ui.gemini_win = win
    return win
