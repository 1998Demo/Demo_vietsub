"""DM Tool • ChatGPT Account (Sign in with ChatGPT — No API Key) Settings Dialog (§02, §05)."""
import threading
import tkinter as tk
from tkinter import messagebox as mb, ttk
import webbrowser

import chatgpt_oauth_provider as CGPT


class ChatGPTAccountDialog(tk.Toplevel):
    """AI Providers -> ChatGPT Account management window (OAuth/OIDC PKCE S256, DPAPI Storage)."""

    def __init__(self, ui):
        self.ui = ui
        self.tm = ui.tm
        p = self.tm.colors
        super().__init__(ui.r, bg=p['modal_bg'])
        self.title('AI Providers → ChatGPT Account (Không cần API Key) — DM Tool')
        self.transient(ui.r)
        self._theme_manager = self.tm
        self.tm.register(self, bg='modal_bg')
        self.tm.track_window(self)
        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        w, h = min(680, sw - 60), min(600, sh - 80)
        self.geometry(f'{w}x{h}+{(sw - w) // 2}+{(sh - h) // 2}')
        self.minsize(560, 480)

        self.provider: CGPT.ChatGPTAccountProvider = ui.chatgpt
        self._busy = False

        # Header
        hdr = tk.Frame(self, bg=p['header_bg'], padx=16, pady=12)
        hdr.pack(fill='x')
        tk.Label(
            hdr, text='CHATGPT ACCOUNT  •  SIGN IN WITH CHATGPT',
            bg=p['header_bg'], fg=p['text_primary'], font=('Segoe UI Semibold', -13),
        ).pack(side='left')
        self.status_badge = tk.Label(
            hdr, text='', bg=p['card_bg'], fg=p['text_muted'],
            font=('Segoe UI Semibold', -10), padx=10, pady=3,
        )
        self.status_badge.pack(side='right')
        tk.Frame(self, bg=p['divider'], height=1).pack(fill='x')

        body = tk.Frame(self, bg=p['modal_bg'], padx=16, pady=12)
        body.pack(fill='both', expand=True)

        # Sign-in card
        card = tk.Frame(body, bg=p['secondary_panel_bg'], padx=14, pady=12,
                        highlightthickness=1, highlightbackground=p['border_primary'])
        card.pack(fill='x', pady=(0, 10))

        tk.Label(
            card, text='Đăng nhập bằng tài khoản ChatGPT chính thức (OAuth PKCE S256) — Không cần nhập API Key, mật khẩu hay cookie.',
            bg=p['secondary_panel_bg'], fg=p['text_secondary'], font=('Segoe UI', -10),
            wraplength=600, justify='left',
        ).pack(anchor='w', pady=(0, 10))

        btn_row = tk.Frame(card, bg=p['secondary_panel_bg'])
        btn_row.pack(fill='x', pady=(0, 8))
        self.btn_signin = tk.Button(
            btn_row, text='Continue with ChatGPT', command=self._start_signin,
            bg=p['accent'], fg=p['active_button_text'], bd=0, padx=16, pady=7,
            font=('Segoe UI Semibold', -11), cursor='hand2',
        )
        self.btn_signin.pack(side='left')

        self.btn_sync = tk.Button(
            btn_row, text='Đồng bộ Models', command=self._sync_models,
            bg=p['card_bg'], fg=p['text_primary'], bd=0, padx=12, pady=7,
            font=('Segoe UI', -10), cursor='hand2',
        )
        self.btn_sync.pack(side='left', padx=(8, 0))

        self.btn_quota = tk.Button(
            btn_row, text='Quản lý hạn mức', command=lambda: webbrowser.open(CGPT.CHATGPT_QUOTA_URL),
            bg=p['card_bg'], fg=p['text_primary'], bd=0, padx=12, pady=7,
            font=('Segoe UI', -10), cursor='hand2',
        )
        self.btn_quota.pack(side='left', padx=(8, 0))

        self.btn_signout = tk.Button(
            btn_row, text='Đăng xuất', command=self._sign_out,
            bg=p['card_bg'], fg=p['status_err'], bd=0, padx=12, pady=7,
            font=('Segoe UI', -10), cursor='hand2',
        )
        self.btn_signout.pack(side='right')

        # Account metadata rows
        self.lbl_account = tk.Label(card, text='', bg=p['secondary_panel_bg'], fg=p['text_primary'],
                                    font=('Segoe UI Semibold', -11), anchor='w')
        self.lbl_account.pack(fill='x', pady=(4, 2))
        self.lbl_perm = tk.Label(card, text='', bg=p['secondary_panel_bg'], fg=p['text_secondary'],
                                 font=('Segoe UI', -10), anchor='w')
        self.lbl_perm.pack(fill='x', pady=1)
        self.lbl_host = tk.Label(card, text=f'Host ID thiết bị: {self.provider.host_id}  •  Lưu token: Windows DPAPI',
                                 bg=p['secondary_panel_bg'], fg=p['text_muted'], font=('Segoe UI', -9), anchor='w')
        self.lbl_host.pack(fill='x', pady=(2, 0))

        # Preset mapping section (§05)
        tk.Label(body, text='ÁNH XẠ PRESET DỊCH PHIM → MODEL THỰC TẾ CỦA TÀI KHOẢN',
                 bg=p['modal_bg'], fg=p['accent'], font=('Segoe UI Semibold', -10)).pack(anchor='w', pady=(4, 4))
        self.preset_box = tk.Frame(body, bg=p['secondary_panel_bg'], padx=10, pady=8,
                                   highlightthickness=1, highlightbackground=p['border_primary'])
        self.preset_box.pack(fill='x', pady=(0, 10))

        # Available models list (§05)
        tk.Label(body, text='MODEL KHẢ DỤNG (GET /v1/models)',
                 bg=p['modal_bg'], fg=p['accent'], font=('Segoe UI Semibold', -10)).pack(anchor='w', pady=(2, 4))
        list_wrap = tk.Frame(body, bg=p['secondary_panel_bg'], highlightthickness=1, highlightbackground=p['border_primary'])
        list_wrap.pack(fill='both', expand=True)
        self.tree = ttk.Treeview(list_wrap, columns=('display', 'id', 'vision'), show='headings', height=7)
        self.tree.heading('display', text='Tên hiển thị')
        self.tree.heading('id', text='Model ID')
        self.tree.heading('vision', text='Hỗ trợ ảnh')
        self.tree.column('display', width=220)
        self.tree.column('id', width=240)
        self.tree.column('vision', width=100, anchor='center')
        sb = ttk.Scrollbar(list_wrap, orient='vertical', command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        self.tree.pack(side='left', fill='both', expand=True)
        sb.pack(side='right', fill='y')

        # Footer
        foot = tk.Frame(self, bg=p['modal_bg'], padx=16, pady=10)
        foot.pack(fill='x')
        self.lbl_note = tk.Label(foot, text='', bg=p['modal_bg'], fg=p['text_muted'], font=('Segoe UI', -10))
        self.lbl_note.pack(side='left')
        tk.Button(foot, text='Đóng', command=self.destroy, bg=p['card_bg'], fg=p['text_primary'],
                  bd=0, padx=16, pady=5, cursor='hand2').pack(side='right')

        self.refresh_state()

    def refresh_state(self):
        p = self.tm.colors
        st = self.provider.get_status()
        fg = p['text_muted']
        if st == CGPT.STATUS_PLAN_AUTHORIZED:
            fg = p['status_ok']
        elif st in (CGPT.STATUS_QUOTA_EXCEEDED, CGPT.STATUS_REAUTH_REQUIRED):
            fg = p['status_err']
        elif st == CGPT.STATUS_NEEDS_CONSENT:
            fg = p.get('status_warn', p['accent'])
        self.status_badge.config(text=st, fg=fg)
        self.lbl_account.config(text=f'Tài khoản đang dùng: {self.provider.account_label}')
        if self.provider.has_plan_permission:
            self.lbl_perm.config(text='✓ Quyền sử dụng gói ChatGPT: Đã cấp phép (chatgpt.tokens.use.direct)', fg=p['status_ok'])
        elif self.provider.is_signed_in:
            self.lbl_perm.config(text='⚠ Chưa có quyền sử dụng gói ChatGPT — bấm "Continue with ChatGPT" để cấp quyền.', fg=p.get('status_warn', p['accent']))
        else:
            self.lbl_perm.config(text='Chưa kết nối tài khoản ChatGPT.', fg=p['text_muted'])

        self.btn_sync.config(state='normal' if self.provider.has_plan_permission else 'disabled')
        self.btn_signout.config(state='normal' if self.provider.is_signed_in else 'disabled')

        # Render preset mapping
        for w in self.preset_box.winfo_children():
            w.destroy()
        for preset in CGPT.CHATGPT_PRESETS:
            mid = self.provider.resolve_preset_model(preset) or '(Chưa đồng bộ model)'
            row = tk.Frame(self.preset_box, bg=p['secondary_panel_bg'])
            row.pack(fill='x', pady=1)
            tk.Label(row, text=preset, bg=p['secondary_panel_bg'], fg=p['text_primary'],
                     font=('Segoe UI', -10), width=26, anchor='w').pack(side='left')
            tk.Label(row, text=f'→  {mid}', bg=p['secondary_panel_bg'],
                     fg=p['accent'] if self.provider.models else p['text_muted'],
                     font=('Segoe UI Semibold', -10), anchor='w').pack(side='left')

        # Render model table
        for iid in self.tree.get_children():
            self.tree.delete(iid)
        for m in self.provider.models:
            self.tree.insert('', 'end', values=(m['display_name'], m['id'], 'Có' if m.get('vision') else 'Không'))

        if hasattr(self.ui, 'header'):
            self.ui.header.update_connection_badge()

    def _start_signin(self):
        if self._busy:
            return
        self._busy = True
        self.btn_signin.config(state='disabled', text='Đang chờ trình duyệt…')
        self.lbl_note.config(text='Đã mở trình duyệt hệ thống — vui lòng xác nhận đăng nhập & cấp quyền gói ChatGPT.')

        def work():
            try:
                res = self.provider.start_browser_sign_in()
                if res.get('has_plan_permission'):
                    try:
                        self.provider.fetch_available_models()
                    except Exception:
                        pass
                return True, res
            except Exception as exc:
                return False, CGPT.redact_oauth_secret(exc)

        def done(out):
            self._busy = False
            if not self.winfo_exists():
                return
            self.btn_signin.config(state='normal', text='Continue with ChatGPT')
            ok, payload = out
            self.refresh_state()
            if ok:
                self.lbl_note.config(text=f"✓ {payload['status']} — {payload['account']}")
                self.ui.status(f"ChatGPT Account: {payload['status']}")
            else:
                self.lbl_note.config(text='Đăng nhập chưa hoàn tất.')
                mb.showerror('Sign in with ChatGPT', str(payload), parent=self)

        threading.Thread(target=lambda: self.ui.q.put(lambda r=work(): done(r)), daemon=True).start()

    def _sync_models(self):
        if self._busy:
            return
        self._busy = True
        self.btn_sync.config(state='disabled')
        self.lbl_note.config(text='Đang tải danh sách model từ GET /v1/models…')

        def work():
            try:
                models = self.provider.fetch_available_models()
                return True, len(models)
            except Exception as exc:
                return False, CGPT.redact_oauth_secret(exc)

        def done(out):
            self._busy = False
            if not self.winfo_exists():
                return
            self.refresh_state()
            ok, val = out
            if ok:
                self.lbl_note.config(text=f'✓ Đã đồng bộ {val} model khả dụng từ tài khoản ChatGPT.')
            else:
                self.lbl_note.config(text='Đồng bộ model thất bại.')
                mb.showerror('Đồng bộ Models', str(val), parent=self)

        threading.Thread(target=lambda: self.ui.q.put(lambda r=work(): done(r)), daemon=True).start()

    def _sign_out(self):
        self.provider.sign_out()
        self.refresh_state()
        self.lbl_note.config(text='Đã đăng xuất & thu hồi phiên ChatGPT.')
        self.ui.status('Đã đăng xuất tài khoản ChatGPT')


def open_chatgpt_account_dialog(ui):
    return ChatGPTAccountDialog(ui)
