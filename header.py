"""Professional single-row HeaderBar, 4x supersampled outline vector icons,
Win32 frameless-with-taskbar window controller, and integrated TTS Workspace
for TunVN."""
import ctypes
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from copy import deepcopy
from pathlib import Path
import tkinter as tk
from tkinter import filedialog as fd, messagebox as mb, ttk
from PIL import Image, ImageDraw, ImageTk

import branding_manager
import icons as base_icons
import studio_core as C
import themes
import ui_perf_monitor

APP_NAME = branding_manager.APP_NAME
APP_VERSION = branding_manager.APP_VERSION
APP_HOTLINE = branding_manager.SUPPORT_HOTLINE
APP_DEVELOPER = branding_manager.APP_NAME
ASSETS_DIR = Path(__file__).resolve().parent / 'assets'


def get_app_version():
    try:
        import version_info
        return version_info.get_version_string()
    except Exception:
        return APP_VERSION


def _rgba(hex_color, alpha=255):
    r, g, b = themes.rgb(hex_color)
    return (r, g, b, alpha)


class HeaderIcons:
    """4x supersampled outline vector icon renderer cached by (name, color, size)."""

    def __init__(self, root):
        self.root = root
        self._cache = {}
        self._logo_cache = {}

    def logo(self, size=24):
        if size in self._logo_cache:
            return self._logo_cache[size]
        p = ASSETS_DIR / 'logo_256.png'
        if p.is_file():
            im = Image.open(p).convert('RGBA').resize((size, size), Image.Resampling.LANCZOS)
        else:
            s = size * 4
            im = Image.new('RGBA', (s, s), (0, 0, 0, 0))
            d = ImageDraw.Draw(im)
            d.rounded_rectangle((4, 4, s - 4, s - 4), radius=s // 5, fill=(231, 138, 78, 255))
            im = im.resize((size, size), Image.Resampling.LANCZOS)
        photo = ImageTk.PhotoImage(im, master=self.root)
        self._logo_cache[size] = photo
        return photo

    def get(self, name, color, size=16):
        key = (name, color.lower(), size)
        if key in self._cache:
            return self._cache[key]
        scale = 4
        S = size * scale
        im = Image.new('RGBA', (S, S), (0, 0, 0, 0))
        d = ImageDraw.Draw(im)
        c = _rgba(color)
        lw = max(4, round(1.65 * scale))

        def pt(x, y):
            return (round(x * S / 24), round(y * S / 24))

        def box(x1, y1, x2, y2):
            return (round(x1 * S / 24), round(y1 * S / 24), round(x2 * S / 24), round(y2 * S / 24))

        if name == 'editor':
            # Clapperboard / film frame outline
            d.rounded_rectangle(box(3, 5, 21, 19), radius=round(2.5 * scale), outline=c, width=lw)
            d.line([pt(3, 9.5), pt(21, 9.5)], fill=c, width=lw)
            d.line([pt(8, 5), pt(6.5, 9.5)], fill=c, width=lw)
            d.line([pt(14, 5), pt(12.5, 9.5)], fill=c, width=lw)
            d.polygon([pt(10.2, 12.2), pt(15.2, 14.5), pt(10.2, 16.8)], fill=c)
        elif name == 'tts':
            # Microphone outline
            d.rounded_rectangle(box(9, 3, 15, 13), radius=round(3 * scale), outline=c, width=lw)
            d.arc(box(6, 7.5, 18, 16.5), start=0, end=180, fill=c, width=lw)
            d.line([pt(12, 16.5), pt(12, 20.5)], fill=c, width=lw)
            d.line([pt(8.5, 20.5), pt(15.5, 20.5)], fill=c, width=lw)
        elif name == 'layout':
            d.rounded_rectangle(box(3, 4, 21, 20), radius=round(2 * scale), outline=c, width=lw)
            d.line([pt(9.5, 4), pt(9.5, 20)], fill=c, width=lw)
            d.line([pt(9.5, 13), pt(21, 13)], fill=c, width=lw)
        elif name == 'panel_right':
            d.rounded_rectangle(box(3, 4, 21, 20), radius=round(2 * scale), outline=c, width=lw)
            d.line([pt(15, 4), pt(15, 20)], fill=c, width=lw)
        elif name == 'new_file':
            d.polygon([pt(5, 3), pt(14.5, 3), pt(19, 7.5), pt(19, 21), pt(5, 21)], outline=c, width=lw)
            d.line([pt(14.5, 3), pt(14.5, 7.5), pt(19, 7.5)], fill=c, width=lw)
            d.line([pt(12, 11.5), pt(12, 17.5)], fill=c, width=lw)
            d.line([pt(9, 14.5), pt(15, 14.5)], fill=c, width=lw)
        elif name == 'scissors':
            d.ellipse(box(3.5, 4.5, 9, 10), outline=c, width=lw)
            d.ellipse(box(3.5, 14, 9, 19.5), outline=c, width=lw)
            d.line([pt(8.5, 8.8), pt(19.5, 17.2)], fill=c, width=lw)
            d.line([pt(8.5, 15.2), pt(19.5, 6.8)], fill=c, width=lw)
        elif name == 'subtitle':
            # Curly braces / subtitle symbol
            d.rounded_rectangle(box(3, 5, 21, 19), radius=round(2.5 * scale), outline=c, width=lw)
            d.line([pt(7, 13.5), pt(13, 13.5)], fill=c, width=lw)
            d.line([pt(15, 13.5), pt(17.5, 13.5)], fill=c, width=lw)
            d.line([pt(7, 16.5), pt(10, 16.5)], fill=c, width=lw)
            d.line([pt(12, 16.5), pt(17.5, 16.5)], fill=c, width=lw)
        elif name == 'save':
            d.polygon([pt(4, 4), pt(17, 4), pt(20, 7), pt(20, 20), pt(4, 20)], outline=c, width=lw)
            d.rectangle(box(7.5, 4, 15, 9.5), outline=c, width=lw)
            d.rectangle(box(7.5, 13.5, 16.5, 20), outline=c, width=lw)
        elif name == 'open':
            d.polygon([pt(3, 6), pt(9.5, 6), pt(11.5, 8.5), pt(21, 8.5), pt(21, 19), pt(3, 19)], outline=c, width=lw)
        elif name == 'history':
            d.arc(box(4, 4, 20, 20), start=35, end=330, fill=c, width=lw)
            d.polygon([pt(4.5, 4.5), pt(4.5, 9.5), pt(9.5, 8.5)], fill=c)
            d.line([pt(12, 8), pt(12, 12.5), pt(15.5, 14.5)], fill=c, width=lw)
        elif name == 'ai':
            # 4-point sparkle + small dot
            d.polygon([
                pt(11, 3), pt(13.2, 8.8), pt(19, 11), pt(13.2, 13.2),
                pt(11, 19), pt(8.8, 13.2), pt(3, 11), pt(8.8, 8.8),
            ], outline=c, width=lw)
            d.ellipse(box(17.5, 16.5, 20.8, 19.8), fill=c)
        elif name == 'export':
            d.line([pt(12, 4), pt(12, 14.5)], fill=c, width=lw)
            d.line([pt(8, 8), pt(12, 4), pt(16, 8)], fill=c, width=lw)
            d.line([pt(4.5, 14.5), pt(4.5, 19.5), pt(19.5, 19.5), pt(19.5, 14.5)], fill=c, width=lw)
        elif name == 'more':
            for cx in (6, 12, 18):
                d.ellipse(box(cx - 1.5, 10.5, cx + 1.5, 13.5), fill=c)
        elif name == 'win_min':
            d.line([pt(6, 12.5), pt(18, 12.5)], fill=c, width=lw)
        elif name == 'win_max':
            d.rectangle(box(6, 6, 18, 18), outline=c, width=lw)
        elif name == 'win_restore':
            d.rectangle(box(5, 8, 15.5, 18.5), outline=c, width=lw)
            d.line([pt(8.5, 8), pt(8.5, 5.5), pt(19, 5.5), pt(19, 16), pt(15.5, 16)], fill=c, width=lw)
        elif name == 'win_close':
            d.line([pt(6.5, 6.5), pt(17.5, 17.5)], fill=c, width=lw)
            d.line([pt(17.5, 6.5), pt(6.5, 17.5)], fill=c, width=lw)

        im = im.resize((size, size), Image.Resampling.LANCZOS)
        photo = ImageTk.PhotoImage(im, master=self.root)
        self._cache[key] = photo
        return photo


class Win32WindowController:
    """Custom frameless window controller preserving Windows Taskbar, Alt+Tab,
    multi-monitor WorkArea Maximize (never covers Taskbar), Minimize, Drag, and Close."""

    GWL_STYLE = -16
    GWL_EXSTYLE = -20
    WS_CAPTION = 0x00C00000
    WS_THICKFRAME = 0x00040000
    WS_MINIMIZEBOX = 0x00020000
    WS_MAXIMIZEBOX = 0x00010000
    WS_SYSMENU = 0x00080000
    WS_EX_APPWINDOW = 0x00040000
    WS_EX_TOOLWINDOW = 0x00000080
    SW_MINIMIZE = 6
    SWP_FRAMECHANGED = 0x0020
    SWP_NOMOVE = 0x0002
    SWP_NOSIZE = 0x0001
    SWP_NOZORDER = 0x0004

    def __init__(self, root):
        self.root = root
        self.maximized = False
        self.normal_geom = None
        self._drag_origin = None
        self.frameless = False

    def enable_frameless(self):
        if sys.platform != 'win32':
            return False
        try:
            # Never strip window frame / call SetWindowLongW while root is withdrawn (causes Windows startup freeze/hidden window!)
            if self.root.state() == 'withdrawn':
                return False
            self.root.overrideredirect(True)
            self.root.update_idletasks()
            hwnd = self._hwnd()
            u32 = ui_perf_monitor._get_u32()
            if not hwnd or u32 is None:
                return False
            ex = u32.GetWindowLongW(hwnd, self.GWL_EXSTYLE)
            ex = (ex & ~self.WS_EX_TOOLWINDOW) | self.WS_EX_APPWINDOW
            u32.SetWindowLongW(hwnd, self.GWL_EXSTYLE, ex)
            style = u32.GetWindowLongW(hwnd, self.GWL_STYLE)
            style |= (self.WS_THICKFRAME | self.WS_MINIMIZEBOX | self.WS_MAXIMIZEBOX | self.WS_SYSMENU)
            u32.SetWindowLongW(hwnd, self.GWL_STYLE, style)
            u32.SetWindowPos(
                hwnd, 0, 0, 0, 0, 0,
                self.SWP_NOMOVE | self.SWP_NOSIZE | self.SWP_NOZORDER | self.SWP_FRAMECHANGED,
            )
            # Re-apply TunVN Win32 WM_SETICON on the newly recreated frameless HWND! (§05, §06)
            import version_info as _vi
            _vi.apply_win32_window_icon(self.root, set_default=True)
            self.frameless = True
            return True
        except Exception:
            try:
                self.root.overrideredirect(False)
            except Exception:
                pass
            self.frameless = False
            return False

    def _hwnd(self):
        return ui_perf_monitor.get_win32_hwnd(self.root)

    def _monitor_workarea(self):
        class RECT(ctypes.Structure):
            _fields_ = [('left', ctypes.c_long), ('top', ctypes.c_long),
                        ('right', ctypes.c_long), ('bottom', ctypes.c_long)]

        class MONITORINFO(ctypes.Structure):
            _fields_ = [('cbSize', ctypes.c_ulong), ('rcMonitor', RECT),
                        ('rcWork', RECT), ('dwFlags', ctypes.c_ulong)]

        try:
            u32 = ui_perf_monitor._get_u32()
            hwnd = self._hwnd()
            if u32 is not None and hwnd:
                hmon = u32.MonitorFromWindow(hwnd, 2)
                mi = MONITORINFO()
                mi.cbSize = ctypes.sizeof(MONITORINFO)
                if hmon and u32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
                    r = mi.rcWork
                    return r.left, r.top, max(320, r.right - r.left), max(240, r.bottom - r.top)
        except Exception:
            pass
        return 0, 0, max(320, self.root.winfo_screenwidth()), max(240, self.root.winfo_screenheight() - 40)

    def minimize(self):
        if sys.platform == 'win32' and self.frameless:
            try:
                u32 = ui_perf_monitor._get_u32()
                hwnd = self._hwnd()
                if u32 is not None and hwnd:
                    u32.ShowWindow(hwnd, self.SW_MINIMIZE)
                    return
            except Exception:
                pass
        try:
            self.root.iconify()
        except tk.TclError:
            pass

    def toggle_maximize(self):
        if not self.frameless:
            try:
                is_max = (self.root.state() == 'zoomed')
                self.root.state('normal' if is_max else 'zoomed')
                self.maximized = not is_max
            except tk.TclError:
                pass
            return self.maximized
        if self.maximized:
            if self.normal_geom:
                self.root.geometry(self.normal_geom)
            self.maximized = False
        else:
            self.normal_geom = self.root.geometry()
            x, y, w, h = self._monitor_workarea()
            self.root.geometry(f'{w}x{h}+{x}+{y}')
            self.maximized = True
        return self.maximized

    def start_drag(self, event):
        # Guard: never hijack clicks on interactive buttons or entries
        if event and getattr(event, 'widget', None) is not None:
            if event.widget.winfo_class() in ('Button', 'TButton', 'Entry', 'TEntry', 'TCombobox'):
                return
        if self.maximized:
            # Restore window smoothly centered under pointer (supports negative multi-monitor X!)
            rx = event.x_root
            ry = event.y_root
            self.toggle_maximize()
            self.root.update_idletasks()
            nw = max(320, self.root.winfo_width())
            nx = int(rx - nw // 2)
            ny = max(-10, int(ry - 16))
            self.root.geometry(f'+{nx}+{ny}')
        # Prefer asynchronous OS-native Win32 move (ReleaseCapture + PostMessageW WM_NCLBUTTONDOWN/HTCAPTION)
        if sys.platform == 'win32' and ui_perf_monitor.native_system_move(self.root):
            self._drag_origin = None
            return
        self._drag_origin = (event.x_root - self.root.winfo_x(), event.y_root - self.root.winfo_y())

    def do_drag(self, event):
        if not self._drag_origin:
            return
        dx, dy = self._drag_origin
        self.root.geometry(f'+{event.x_root - dx}+{event.y_root - dy}')

    def end_drag(self, _event=None):
        self._drag_origin = None


class TTSWorkspace(tk.Frame):
    """Integrated in-app TTS Studio workspace switched via Header [Editor | TTS]."""

    def __init__(self, parent, ui):
        self.ui = ui
        self.tm = ui.tm
        super().__init__(parent, bg=self.tm.get('app_bg'))
        self.tm.register(self, bg='app_bg')
        self.generated = []
        self._build()

    def _build(self):
        p = self.tm.colors
        # Top sub-bar inside TTS workspace
        bar = tk.Frame(self, bg=p['toolbar_bg'], padx=14, pady=8)
        self.tm.register(bar, bg='toolbar_bg')
        bar.pack(fill='x')
        lbl = tk.Label(bar, text='TTS Studio  —  Tổng hợp giọng đọc tích hợp',
                       bg=p['toolbar_bg'], fg=p['text_primary'], font=('Segoe UI', -13, 'bold'))
        self.tm.register(lbl, bg='toolbar_bg', fg='text_primary')
        lbl.pack(side='left')
        self.status_lbl = tk.Label(bar, text='Sẵn sàng', bg=p['toolbar_bg'], fg=p['status_ok'], font=('Segoe UI', -11))
        self.tm.register(self.status_lbl, bg='toolbar_bg', fg='status_ok')
        self.status_lbl.pack(side='right')

        body = tk.Frame(self, bg=p['app_bg'], padx=14, pady=10)
        self.tm.register(body, bg='app_bg')
        body.pack(fill='both', expand=True)
        body.columnconfigure(0, weight=3)
        body.columnconfigure(1, weight=2)
        body.rowconfigure(0, weight=1)

        # Left: Script / SRT lines editor
        left = tk.Frame(body, bg=p['main_panel_bg'], padx=12, pady=10,
                        highlightthickness=1, highlightbackground=p['panel_border'])
        self.tm.register(left, bg='main_panel_bg', highlightbackground='panel_border')
        left.grid(row=0, column=0, sticky='nsew', padx=(0, 8))

        ltop = tk.Frame(left, bg=p['main_panel_bg'])
        self.tm.register(ltop, bg='main_panel_bg')
        ltop.pack(fill='x', pady=(0, 6))
        t1 = tk.Label(ltop, text='Nội dung văn bản / Phụ đề cần đọc',
                      bg=p['main_panel_bg'], fg=p['text_primary'], font=('Segoe UI', -12, 'bold'))
        self.tm.register(t1, bg='main_panel_bg', fg='text_primary')
        t1.pack(side='left')
        self._btn(ltop, 'Nạp từ Track S2', self.load_from_s2, False, 'right')
        self._btn(ltop, 'Nhập SRT', self.import_srt, False, 'right')

        self.text = tk.Text(
            left, wrap='word', bd=0, padx=10, pady=8, font=('Segoe UI', -12),
            bg=p['input_bg'], fg=p['text_primary'], insertbackground=p['text_primary'],
            highlightthickness=1, highlightbackground=p['input_border'], highlightcolor=p['focus_border'],
        )
        self.tm.register(
            self.text, bg='input_bg', fg='text_primary', insertbackground='text_primary',
            highlightbackground='input_border', highlightcolor='focus_border',
        )
        self.text.pack(fill='both', expand=True, pady=(0, 8))

        lfoot = tk.Frame(left, bg=p['main_panel_bg'])
        self.tm.register(lfoot, bg='main_panel_bg')
        lfoot.pack(fill='x')
        self._btn(lfoot, 'Nghe thử', self.preview_play, False, 'left')
        self._btn(lfoot, 'Tạo lại dòng chọn', self.regen_selected, False, 'left')
        self._btn(lfoot, 'Tạo giọng đọc', self.generate_all, True, 'right')

        # Right: Model, voice, role, speed, volume & output list
        right = tk.Frame(body, bg=p['main_panel_bg'], padx=12, pady=10,
                         highlightthickness=1, highlightbackground=p['panel_border'])
        self.tm.register(right, bg='main_panel_bg', highlightbackground='panel_border')
        right.grid(row=0, column=1, sticky='nsew')

        t2 = tk.Label(right, text='Cấu hình giọng đọc & đầu ra',
                      bg=p['main_panel_bg'], fg=p['text_primary'], font=('Segoe UI', -12, 'bold'))
        self.tm.register(t2, bg='main_panel_bg', fg='text_primary')
        t2.pack(anchor='w', pady=(0, 8))

        engines = list(C.channels.VOICES.keys())
        self.engine_var = tk.StringVar(value=engines[0])
        self.voice_var = tk.StringVar(value=C.channels.VOICES[engines[0]][0])
        self.role_var = tk.StringVar(value='NV1')
        self.speed_var = tk.DoubleVar(value=1.0)
        self.vol_var = tk.IntVar(value=100)

        self._combo_row(right, 'Model TTS', self.engine_var, engines)
        self.voice_cb = self._combo_row(right, 'Giọng đọc', self.voice_var, C.channels.VOICES[engines[0]])
        self.engine_var.trace_add('write', self._on_engine_change)
        self._combo_row(right, 'Vai nhân vật', self.role_var, ['NV1', 'NV2', 'NV3', 'NV4', 'NV5', 'NV6'])
        self._spin_row(right, 'Tốc độ (x)', self.speed_var, 0.5, 2.0, 0.05)
        self._spin_row(right, 'Âm lượng (%)', self.vol_var, 0, 200, 5)

        t3 = tk.Label(right, text='Kết quả giọng đọc đã tạo',
                      bg=p['main_panel_bg'], fg=p['text_muted'], font=('Segoe UI', -11, 'bold'))
        self.tm.register(t3, bg='main_panel_bg', fg='text_muted')
        t3.pack(anchor='w', pady=(10, 4))

        self.out_list = tk.Listbox(
            right, height=8, bd=0, bg=p['input_bg'], fg=p['text_primary'],
            selectbackground=p['accent'], selectforeground=p['active_button_text'],
            highlightthickness=1, highlightbackground=p['input_border'],
        )
        self.tm.register(
            self.out_list, bg='input_bg', fg='text_primary',
            selectbackground='accent', selectforeground='active_button_text',
            highlightbackground='input_border',
        )
        self.out_list.pack(fill='both', expand=True, pady=(0, 8))

        rfoot = tk.Frame(right, bg=p['main_panel_bg'])
        self.tm.register(rfoot, bg='main_panel_bg')
        rfoot.pack(fill='x')
        self._btn(rfoot, 'Xuất WAV', self.export_wav, False, 'left')
        self._btn(rfoot, 'Đưa vào Timeline (A1)', self.send_to_timeline, True, 'right')

    def _btn(self, parent, text, cmd, accent=False, side='left'):
        p = self.tm.colors
        w = tk.Button(
            parent, text=text, command=cmd, bd=0, relief='flat', padx=10, pady=5, cursor='hand2',
            bg=p['accent'] if accent else p['card_bg'],
            fg=p['active_button_text'] if accent else p['text_primary'],
            activebackground=p['accent_hover'] if accent else p['hover_bg'],
            activeforeground=p['active_button_text'] if accent else p['text_primary'],
            font=('Segoe UI', -11, 'bold' if accent else 'normal'),
        )
        if accent:
            self.tm.register(w, bg='accent', fg='active_button_text',
                             activebackground='accent_hover', activeforeground='active_button_text')
        else:
            self.tm.register(w, bg='card_bg', fg='text_primary',
                             activebackground='hover_bg', activeforeground='text_primary')
        w.pack(side=side, padx=3)
        return w

    def _combo_row(self, parent, label_txt, var, vals):
        p = self.tm.colors
        row = tk.Frame(parent, bg=p['main_panel_bg'])
        self.tm.register(row, bg='main_panel_bg')
        row.pack(fill='x', pady=3)
        l = tk.Label(row, text=label_txt, width=13, anchor='w', bg=p['main_panel_bg'], fg=p['text_secondary'], font=('Segoe UI', -11))
        self.tm.register(l, bg='main_panel_bg', fg='text_secondary')
        l.pack(side='left')
        cb = ttk.Combobox(row, textvariable=var, values=vals, state='readonly')
        cb.pack(side='left', fill='x', expand=True)
        return cb

    def _spin_row(self, parent, label_txt, var, lo, hi, inc):
        p = self.tm.colors
        row = tk.Frame(parent, bg=p['main_panel_bg'])
        self.tm.register(row, bg='main_panel_bg')
        row.pack(fill='x', pady=3)
        l = tk.Label(row, text=label_txt, width=13, anchor='w', bg=p['main_panel_bg'], fg=p['text_secondary'], font=('Segoe UI', -11))
        self.tm.register(l, bg='main_panel_bg', fg='text_secondary')
        l.pack(side='left')
        sp = tk.Spinbox(
            row, from_=lo, to=hi, increment=inc, textvariable=var, width=8, bd=0,
            bg=p['input_bg'], fg=p['text_primary'], buttonbackground=p['card_bg'],
            insertbackground=p['text_primary'], highlightthickness=1, highlightbackground=p['input_border'],
        )
        self.tm.register(
            sp, bg='input_bg', fg='text_primary', buttonbackground='card_bg',
            insertbackground='text_primary', highlightbackground='input_border',
        )
        sp.pack(side='right', padx=(6, 0))
        ttk.Scale(row, from_=lo, to=hi, variable=var).pack(side='left', fill='x', expand=True)

    def _on_engine_change(self, *_):
        eng = self.engine_var.get()
        voices = C.channels.VOICES.get(eng, [])
        self.voice_cb.configure(values=voices)
        if voices:
            self.voice_var.set(voices[0])

    def _set_status(self, msg):
        self.status_lbl.config(text=str(msg)[:80])

    def load_from_s2(self):
        rows = C.subtitles(self.ui.m, 'S2')
        if not rows:
            self._set_status('Track S2 chưa có phụ đề')
            return
        self.text.delete('1.0', 'end')
        self.text.insert('1.0', '\n'.join(c['text'] for c in rows))
        self._set_status(f'Đã nạp {len(rows)} câu từ Track S2')

    def import_srt(self):
        path = fd.askopenfilename(filetypes=[('SRT', '*.srt')])
        if not path:
            return
        data = C.E.parse(Path(path).read_text(encoding='utf-8-sig'))
        lines = [r.get('source', '') for r in data.get('rows', []) if r.get('source')]
        self.text.delete('1.0', 'end')
        self.text.insert('1.0', '\n'.join(lines))
        self._set_status(f'Đã nhập {len(lines)} câu từ {Path(path).name}')

    def _collect_targets(self, only_selected=False):
        if only_selected:
            try:
                raw = self.text.get('sel.first', 'sel.last').strip()
            except tk.TclError:
                raw = self.text.get('insert linestart', 'insert lineend').strip()
        else:
            raw = self.text.get('1.0', 'end-1c').strip()
        lines = [ln.strip() for ln in raw.splitlines() if ln.strip()]
        targets = []
        cursor = 0
        for ln in lines:
            dur = max(1200, min(6000, len(ln) * 75))
            targets.append(C.clip('S2', cursor, cursor + dur, ln, role=self.role_var.get()))
            cursor += dur + 150
        return targets

    def _run_tts(self, targets, autoplay=False):
        if not targets:
            self._set_status('Nhập văn bản trước khi tạo giọng đọc')
            return
        eng = self.engine_var.get()
        voice = self.voice_var.get()
        spd = float(self.speed_var.get() or 1.0)
        vol = int(self.vol_var.get() or 100)
        self._set_status(f'Đang tạo giọng ({eng})…')

        def work():
            out_dir = Path.home() / 'DMStudioAudio' / ('tts_' + C.uid())
            clips = C.tts(targets, eng, voice, out_dir, lambda s: self.ui.q.put(lambda m=s: self._set_status(m)))
            for c in clips:
                c['speed'] = spd
                c['vol'] = vol
            return clips

        def done(clips):
            if autoplay and clips and shutil.which('ffplay'):
                subprocess.Popen(
                    ['ffplay', '-v', 'error', '-nodisp', '-autoexit', clips[0]['file']],
                    creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
                    stderr=subprocess.DEVNULL,
                )
            else:
                self.generated = clips
                self.out_list.delete(0, 'end')
                for idx, c in enumerate(clips, 1):
                    self.out_list.insert('end', f"{idx:02d}. {Path(c['file']).name}  •  {c['b'] - c['a']}ms")
            self._set_status(f'Hoàn tất {len(clips)} đoạn giọng đọc')

        self.ui.job(work, done, lambda e: self._set_status('Lỗi TTS: ' + str(e)[:60]))

    def preview_play(self):
        targets = self._collect_targets(only_selected=True)[:1]
        self._run_tts(targets, autoplay=True)

    def regen_selected(self):
        self._run_tts(self._collect_targets(only_selected=True), autoplay=False)

    def generate_all(self):
        self._run_tts(self._collect_targets(only_selected=False), autoplay=False)

    def export_wav(self):
        if not self.generated:
            self._set_status('Chưa có file giọng đọc để xuất')
            return
        sel = self.out_list.curselection()
        idx = sel[0] if sel else 0
        src = self.generated[idx]['file']
        dest = fd.asksaveasfilename(defaultextension='.wav', initialfile=Path(src).name)
        if dest:
            shutil.copyfile(src, dest)
            self._set_status('Đã xuất ' + Path(dest).name)

    def send_to_timeline(self):
        if not self.generated:
            self._set_status('Chưa có giọng đọc để đưa vào Timeline')
            return
        if 'A1' in self.ui.m['locked']:
            self._set_status('Track A1 đang bị khóa')
            return
        self.ui.mark()
        for c in self.generated:
            item = deepcopy(c)
            item['k'] = 'A1'
            self.ui.m['clips'].append(item)
            self.ui.peaks(item['file'])
        self.ui.update()
        self.ui.header.set_mode('Editor')
        self.ui.status(f'Đã đưa {len(self.generated)} đoạn giọng vào Track A1')


class HeaderBar(tk.Frame):
    """Professional 46px single-row 3-zone Header Bar synced with ThemeManager."""

    def __init__(self, root, ui, enable_frameless=True):
        self.root = root
        self.ui = ui
        self.tm = ui.tm
        self.ic = HeaderIcons(root)
        self.win = Win32WindowController(root)
        self.mode = 'Editor'
        self._editing_name = False
        self._tool_buttons = []
        self._icon_widgets = []  # (widget, icon_name, role_fg, size)
        self._ai_active = False

        p = self.tm.colors
        super().__init__(root, bg=p['header_bg'], height=46, bd=0, highlightthickness=0)
        self.pack_propagate(False)
        self.tm.register(self, bg='header_bg')

        # Bottom 1px divider
        self.bottom_line = tk.Frame(self, bg=p['header_divider'], height=1, bd=0, highlightthickness=0)
        self.tm.register(self.bottom_line, bg='header_divider')
        self.bottom_line.pack(side='bottom', fill='x')

        self.row = tk.Frame(self, bg=p['header_bg'], bd=0, highlightthickness=0)
        self.tm.register(self.row, bg='header_bg')
        self.row.pack(fill='both', expand=True, padx=0, pady=0)

        # Drag & double-click empty space to move / maximize window
        for w in (self, self.row):
            w.bind('<Button-1>', self.win.start_drag)
            w.bind('<B1-Motion>', self.win.do_drag)
            w.bind('<ButtonRelease-1>', self.win.end_drag)
            w.bind('<Double-Button-1>', lambda e: self._toggle_max())

        self._build_left()
        self._build_right()
        self._build_center()

        self.bind('<Configure>', self._on_resize)
        self.tm.subscribe(self.refresh_theme, owner=self)

        # Apply official unified TunVN TV icon (NEVER legacy assets/app.ico!)
        import version_info as _vi
        _vi.apply_win32_window_icon(root, set_default=True)

        if enable_frameless:
            self.win.enable_frameless()
            themes.apply_windows_titlebar(root, self.tm.colors['dark'], self.tm.colors.get('header_bg'))
            _vi.apply_win32_window_icon(root, set_default=True)

    # ---------- LEFT ZONE ----------
    def _build_left(self):
        p = self.tm.colors
        self.left_zone = tk.Frame(self.row, bg=p['header_bg'])
        self.tm.register(self.left_zone, bg='header_bg')
        self.left_zone.pack(side='left', fill='y', padx=(12, 0))

        # 1. Brand group: Official Horizontal TunVN Logo (transparent on header_bg) + Version Badge (§03, §04)
        brand = tk.Frame(self.left_zone, bg=p['header_bg'], cursor='hand2')
        self.tm.register(brand, bg='header_bg')
        brand.pack(side='left', fill='y', padx=(0, 12))

        self.logo_lbl = tk.Label(brand, bg=p['header_bg'], bd=0, highlightthickness=0)
        self.tm.register(self.logo_lbl, bg='header_bg')
        self.logo_lbl.pack(side='left', pady=9, padx=(0, 8))
        self.refresh_brand_logo()

        ver_box = tk.Frame(brand, bg=p['border_secondary'], padx=1, pady=1)
        self.tm.register(ver_box, bg='border_secondary')
        ver_box.pack(side='left', pady=12)
        ver_lbl = tk.Label(ver_box, text=get_app_version(), bg=p['badge_bg'], fg=p['text_secondary'],
                           font=('Segoe UI', -10), padx=6, pady=1)
        self.tm.register(ver_lbl, bg='badge_bg', fg='text_secondary')
        ver_lbl.pack()

        for el in (brand, self.logo_lbl, ver_box, ver_lbl):
            el.bind('<Button-1>', lambda e: self.open_about())
            base_icons.hint(el, f'{APP_NAME} {get_app_version()} · Thông tin phần mềm')

        # 2. Segmented Control: [ Editor | TTS ]
        seg_outer = tk.Frame(self.left_zone, bg=p['border_secondary'], padx=1, pady=1)
        self.tm.register(seg_outer, bg='border_secondary')
        seg_outer.pack(side='left', pady=8, padx=(0, 10))
        seg = tk.Frame(seg_outer, bg=p['header_secondary'], padx=2, pady=2)
        self.tm.register(seg, bg='header_secondary')
        seg.pack()

        self.btn_editor = tk.Button(
            seg, text=' Editor', compound='left', command=lambda: self.set_mode('Editor'),
            bd=0, relief='flat', padx=8, pady=2, cursor='hand2', font=('Segoe UI Semibold', -11),
        )
        self.btn_editor.pack(side='left', padx=(0, 2))
        base_icons.hint(self.btn_editor, 'Chế độ dựng video chính (Editor)')

        self.btn_tts = tk.Button(
            seg, text=' TTS', compound='left', command=lambda: self.set_mode('TTS'),
            bd=0, relief='flat', padx=8, pady=2, cursor='hand2', font=('Segoe UI Semibold', -11),
        )
        self.btn_tts.pack(side='left')
        base_icons.hint(self.btn_tts, 'Không gian tạo giọng đọc AI (TTS)')

        # 3. 7 Quick Tool Outline Icon Buttons
        self.tools_wrap = tk.Frame(self.left_zone, bg=p['header_bg'])
        self.tm.register(self.tools_wrap, bg='header_bg')
        self.tools_wrap.pack(side='left', fill='y', pady=8)

        tool_specs = [
            ('layout', 'Điều chỉnh bố cục', self.open_layout_menu),
            ('new_file', 'Tạo phiên mới · Ctrl+N', self.ui.new_session),
            ('scissors', 'Tách clip · Ctrl+B', self.ui.split),
            ('subtitle', 'Công cụ phụ đề', self.open_subtitle_menu),
            ('save', 'Lưu phiên · Ctrl+S', self.ui.save),
            ('open', 'Mở phiên · Ctrl+O', self.ui.load),
            ('history', 'Lịch sử chỉnh sửa ▾', self.open_history_menu),
        ]
        for icon_name, tip, cmd in tool_specs:
            b = self._icon_btn(self.tools_wrap, icon_name, tip, cmd)
            b.pack(side='left', padx=2)
            self._tool_buttons.append((b, icon_name, tip, cmd))

        # Overflow '...' button (shown only on narrow windows)
        self.overflow_btn = self._icon_btn(self.left_zone, 'more', 'Công cụ khác', self.open_overflow_menu)
        self._apply_mode_styles()

    # ---------- CENTER ZONE (True Window-Width Centering) ----------
    def _build_center(self):
        p = self.tm.colors
        self.center_zone = tk.Frame(self.row, bg=p['header_bg'])
        self.tm.register(self.center_zone, bg='header_bg')
        self.center_zone.place(relx=0.5, rely=0.5, anchor='center')

        self.project_lbl = tk.Label(
            self.center_zone, text='Untitled Project', bg=p['header_bg'], fg=p['text_primary'],
            font=('Segoe UI Semibold', -12), cursor='hand2',
        )
        self.tm.register(self.project_lbl, bg='header_bg', fg='text_primary')
        self.project_lbl.pack(side='left')
        self.project_lbl.bind('<Button-1>', lambda e: self.start_inline_rename())
        base_icons.hint(self.project_lbl, 'Nhấn để đổi tên dự án')

        self.meta_lbl = tk.Label(
            self.center_zone, text='1920×1080 · 30fps', bg=p['header_bg'], fg=p['text_muted'],
            font=('Segoe UI', -10), cursor='hand2',
        )
        self.tm.register(self.meta_lbl, bg='header_bg', fg='text_muted')
        self.meta_lbl.pack(side='left', padx=(8, 0))
        self.meta_lbl.bind('<Button-1>', lambda e: self.open_canvas_dialog())
        base_icons.hint(self.meta_lbl, 'Nhấn để thiết lập Canvas (Tỷ lệ, Độ phân giải, FPS)')

        # Expose heading alias for backward compatibility
        self.ui.heading = self.project_lbl

    # ---------- RIGHT ZONE ----------
    def _build_right(self):
        p = self.tm.colors
        self.right_zone = tk.Frame(self.row, bg=p['header_bg'])
        self.tm.register(self.right_zone, bg='header_bg')
        self.right_zone.pack(side='right', fill='y', padx=(0, 0))

        # Pack right-to-left: Window Controls -> Export -> AI -> Connection Badge -> Theme Selector -> Layout Toggle
        # 1. Windows Window Controls (Close, Maximize/Restore, Minimize)
        win_box = tk.Frame(self.right_zone, bg=p['header_bg'])
        self.tm.register(win_box, bg='header_bg')
        win_box.pack(side='right', fill='y', padx=(6, 0))

        self.btn_close = self._win_btn(win_box, 'win_close', 'Đóng ứng dụng · Alt+F4', self.ui.close, is_close=True)
        self.btn_max = self._win_btn(win_box, 'win_max', 'Phóng to / Khôi phục', self._toggle_max)
        self.btn_min = self._win_btn(win_box, 'win_min', 'Thu nhỏ', self.win.minimize)

        # 2. Primary Export Button
        self.btn_export = tk.Button(
            self.right_zone, text=' Xuất', compound='left', command=self.ui.export,
            bg=p['accent'], fg=p['active_button_text'],
            activebackground=p['accent_pressed'], activeforeground=p['active_button_text'],
            bd=0, relief='flat', padx=11, pady=4, cursor='hand2',
            font=('Segoe UI Semibold', -12),
        )
        self.tm.register(
            self.btn_export, bg='accent', fg='active_button_text',
            activebackground='accent_pressed', activeforeground='active_button_text',
        )
        self.btn_export.pack(side='right', pady=8, padx=(6, 2))
        self.btn_export.bind('<Enter>', lambda e: self.btn_export.configure(bg=self.tm.get('accent_hover')))
        self.btn_export.bind('<Leave>', lambda e: self.btn_export.configure(bg=self.tm.get('accent')))
        base_icons.hint(self.btn_export, 'Xuất video MP4 · Ctrl+E')
        self._icon_widgets.append((self.btn_export, 'export', 'active_button_text', 15))

        # 3. AI Assistant Icon Button (28x28, Accent border + Accent bg)
        ai_border = tk.Frame(self.right_zone, bg=p['accent'], padx=1, pady=1)
        self.tm.register(ai_border, bg='accent')
        ai_border.pack(side='right', pady=8, padx=(4, 2))
        self.btn_ai = tk.Button(
            ai_border, command=self.toggle_ai_assistant,
            bg=p['accent_bg'], activebackground=p['header_btn_hover'],
            bd=0, relief='flat', width=26, height=26, cursor='hand2',
        )
        self.tm.register(self.btn_ai, bg='accent_bg', activebackground='header_btn_hover')
        self.btn_ai.pack()
        base_icons.hint(self.btn_ai, 'Trợ lý AI — Mở / Thu gọn bảng AI Editor')
        self._icon_widgets.append((self.btn_ai, 'ai', 'accent', 16))

        # 4. Connection / Account Status Badge (Real state — NO fake credits!)
        conn_border = tk.Frame(self.right_zone, bg=p['border_secondary'], padx=1, pady=1)
        self.tm.register(conn_border, bg='border_secondary')
        conn_border.pack(side='right', pady=9, padx=(4, 2))
        conn_in = tk.Frame(conn_border, bg=p['badge_bg'], padx=7, pady=3, cursor='hand2')
        self.tm.register(conn_in, bg='badge_bg')
        conn_in.pack()
        self.conn_dot = tk.Canvas(conn_in, width=8, height=10, bg=p['badge_bg'], highlightthickness=0)
        self.tm.register(self.conn_dot, bg='badge_bg')
        self.conn_dot.pack(side='left', padx=(0, 4))
        self.conn_dot.create_oval(1, 2, 7, 8, fill=p['text_muted'], outline='', tags='cdot')
        self.conn_lbl = tk.Label(conn_in, text='Local', bg=p['badge_bg'], fg=p['text_secondary'],
                                 font=('Segoe UI', -10, 'bold'))
        self.tm.register(self.conn_lbl, bg='badge_bg', fg='text_secondary')
        self.conn_lbl.pack(side='left')
        for el in (conn_border, conn_in, self.conn_dot, self.conn_lbl):
            el.bind('<Button-1>', lambda e: self.open_connection_dialog())
            base_icons.hint(el, 'Trạng thái kết nối AI & cấu hình API Key')

        # 5. Theme Selector Chip (● Gruvbox Material  ▾)
        chip_border = tk.Frame(self.right_zone, bg=p['border_secondary'], padx=1, pady=1)
        self.tm.register(chip_border, bg='border_secondary')
        chip_border.pack(side='right', pady=8, padx=(4, 2))
        chip = tk.Frame(chip_border, bg=p['header_btn_bg'], cursor='hand2')
        self.tm.register(chip, bg='header_btn_bg')
        chip.pack()
        self.dot = tk.Canvas(chip, width=14, height=16, highlightthickness=0, bg=p['header_btn_bg'], cursor='hand2')
        self.tm.register(self.dot, bg='header_btn_bg')
        self.dot.pack(side='left', padx=(7, 0))
        self.dot.create_oval(2, 3, 11, 12, fill=p['accent'], outline='', tags='dot')
        self.themebutton = tk.Button(
            chip, text=self.ui.theme_label(), command=lambda: themes.popup(self.ui),
            bg=p['header_btn_bg'], fg=p['text_primary'],
            activebackground=p['header_btn_hover'], activeforeground=p['text_primary'],
            font=('Segoe UI', -11), highlightthickness=0, bd=0, relief='flat', cursor='hand2',
            padx=6, pady=3,
        )
        self.tm.register(
            self.themebutton, bg='header_btn_bg', fg='text_primary',
            activebackground='header_btn_hover', activeforeground='text_primary',
        )
        self.themebutton.pack(side='left')
        self.dot.bind('<Button-1>', lambda e: themes.popup(self.ui))
        base_icons.hint(self.themebutton, 'Chọn giao diện (16 Theme Tối & Sáng)')

        # Wire aliases onto Studio for backward compatibility
        self.ui.dot = self.dot
        self.ui.themebutton = self.themebutton
        self.ui.theme_btn = self.themebutton

        # 6. Right-side Layout Mode icon button
        self.btn_layout_right = self._icon_btn(self.right_zone, 'panel_right', 'Chế độ hiển thị & bố cục', self.open_layout_menu)
        self.btn_layout_right.pack(side='right', pady=8, padx=(2, 2))

        self._refresh_icons()
        self.update_connection_badge()

    def _icon_btn(self, parent, icon_name, tip, cmd):
        p = self.tm.colors
        b = tk.Button(
            parent, command=cmd, bg=p['header_bg'], activebackground=p['header_btn_pressed'],
            bd=0, relief='flat', width=28, height=28, cursor='hand2',
        )
        self.tm.register(b, bg='header_bg', activebackground='header_btn_pressed')
        b.bind('<Enter>', lambda e, btn=b, nm=icon_name: (
            btn.configure(bg=self.tm.get('header_btn_hover'), image=self.ic.get(nm, self.tm.get('header_icon_hover'), 16))
        ))
        b.bind('<Leave>', lambda e, btn=b, nm=icon_name: (
            btn.configure(bg=self.tm.get('header_bg'), image=self.ic.get(nm, self.tm.get('header_icon'), 16))
        ))
        base_icons.hint(b, tip)
        self._icon_widgets.append((b, icon_name, 'header_icon', 16))
        return b

    def _win_btn(self, parent, icon_name, tip, cmd, is_close=False):
        p = self.tm.colors
        b = tk.Button(
            parent, command=cmd, bg=p['header_bg'],
            activebackground='#A82316' if is_close else p['header_btn_pressed'],
            bd=0, relief='flat', width=42, height=45, cursor='hand2',
        )
        self.tm.register(b, bg='header_bg')
        b.pack(side='right', fill='y')
        if is_close:
            b.bind('<Enter>', lambda e: b.configure(bg='#C42B1C', image=self.ic.get('win_close', '#FFFFFF', 13)))
            b.bind('<Leave>', lambda e: b.configure(bg=self.tm.get('header_bg'), image=self.ic.get('win_close', self.tm.get('header_icon'), 13)))
        else:
            b.bind('<Enter>', lambda e, btn=b, nm=icon_name: btn.configure(
                bg=self.tm.get('header_btn_hover'),
                image=self.ic.get(self._current_win_icon(nm), self.tm.get('header_icon_hover'), 13),
            ))
            b.bind('<Leave>', lambda e, btn=b, nm=icon_name: btn.configure(
                bg=self.tm.get('header_bg'),
                image=self.ic.get(self._current_win_icon(nm), self.tm.get('header_icon'), 13),
            ))
        base_icons.hint(b, tip)
        self._icon_widgets.append((b, icon_name, 'header_icon', 13))
        return b

    def _current_win_icon(self, icon_name):
        if icon_name == 'win_max' and self.win.maximized:
            return 'win_restore'
        return icon_name

    def _toggle_max(self):
        self.win.toggle_maximize()
        self._refresh_icons()

    def _refresh_icons(self):
        p = self.tm.colors
        for w, nm, role_fg, sz in self._icon_widgets:
            if not w.winfo_exists():
                continue
            actual_nm = self._current_win_icon(nm) if nm == 'win_max' else nm
            w.configure(image=self.ic.get(actual_nm, p[role_fg], sz))

    def _apply_mode_styles(self):
        p = self.tm.colors
        for mode_name, btn_w, ic_name in (
            ('Editor', self.btn_editor, 'editor'),
            ('TTS', self.btn_tts, 'tts'),
        ):
            active = (self.mode == mode_name)
            bg = p['accent'] if active else p['header_secondary']
            fg = p['active_button_text'] if active else p['header_icon']
            abg = p['accent_hover'] if active else p['header_btn_hover']
            btn_w.configure(
                bg=bg, fg=fg, activebackground=abg, activeforeground=fg,
                image=self.ic.get(ic_name, fg, 15),
            )

    def refresh_brand_logo(self):
        """Swap horizontal TunVN logo immediately on Theme/Mode change with zero flicker (§05, §12)."""
        if not hasattr(self, 'logo_lbl') or not self.logo_lbl.winfo_exists():
            return
        bm = getattr(self.ui, 'brand', None)
        ph = bm.horizontal_logo(height=28, max_width=165) if bm else None
        if ph is not None:
            self.logo_lbl._brand_ref = ph
            self.logo_lbl.configure(image=ph, text='')
        else:
            self.logo_lbl.configure(image='', text=APP_NAME, fg=self.tm.get('text_primary'),
                                    font=('Segoe UI Semibold', -14))

    def refresh_theme(self, _colors=None):
        self._refresh_icons()
        self._apply_mode_styles()
        self.refresh_brand_logo()
        self.dot.itemconfig('dot', fill=self.tm.get('accent'))
        self.themebutton.configure(text=self.ui.theme_label())
        self.update_connection_badge()

    # ---------- RESPONSIVE OVERFLOW & CENTER COLLISION GUARD ----------
    def _on_resize(self, event=None):
        w = self.winfo_width()
        if w < 100 or w == getattr(self, '_last_w', None):
            return
        self._last_w = w
        tok = getattr(self, '_resize_tok', None)
        if tok:
            try:
                self.after_cancel(tok)
            except Exception:
                pass
        self._resize_tok = self.after(20, lambda width=w: self._apply_responsive(width))

    def _apply_responsive(self, w):
        self._resize_tok = None
        if not self.winfo_exists():
            return
        narrow = w < 1240
        if narrow:
            if self.tools_wrap.winfo_ismapped():
                self.tools_wrap.pack_forget()
            if not self.overflow_btn.winfo_ismapped():
                self.overflow_btn.pack(side='left', pady=8, padx=2)
        else:
            if self.overflow_btn.winfo_ismapped():
                self.overflow_btn.pack_forget()
            if not self.tools_wrap.winfo_ismapped():
                self.tools_wrap.pack(side='left', fill='y', pady=8)

        lx = self.left_zone.winfo_x() + self.left_zone.winfo_reqwidth()
        rw = self.right_zone.winfo_reqwidth()
        avail = w - lx - rw - 24
        if avail < 120:
            if self.center_zone.winfo_ismapped():
                self.center_zone.place_forget()
        else:
            if not self.center_zone.winfo_ismapped():
                self.center_zone.place(relx=0.5, rely=0.5, anchor='center')
            if avail < 230:
                if self.meta_lbl.winfo_ismapped():
                    self.meta_lbl.pack_forget()
            elif not self.meta_lbl.winfo_ismapped():
                self.meta_lbl.pack(side='left', padx=(8, 0))
            max_chars = max(10, min(32, int((avail - 110) / 7)))
            self._render_project_text(max_chars)

    def _render_project_text(self, max_chars=28):
        full = getattr(self.ui, 'project_name', '') or 'Untitled Project'
        shown = full if len(full) <= max_chars else full[:max_chars - 1] + '…'
        self.project_lbl.configure(text=shown)

    def update_project_info(self, name=None, w=0, h=0, fps=0.0):
        if name is not None:
            self.ui.project_name = name
        self._render_project_text()
        cw = w or self.ui.canvas_cfg.get('w', 1920)
        ch = h or self.ui.canvas_cfg.get('h', 1080)
        cfps = fps or self.ui.canvas_cfg.get('fps', 30)
        fps_str = f'{cfps:.0f}fps' if abs(cfps - round(cfps)) < 0.05 else f'{cfps:.2f}fps'
        self.meta_lbl.configure(text=f'{cw}×{ch} · {fps_str}')

    def update_connection_badge(self):
        p = self.tm.colors
        prov = self.ui.defaults.get('provider', '')
        has_key = bool(prov and (self.ui.keys.get(prov) or os.getenv(prov.upper() + '_API_KEY')))
        if has_key:
            text, dot_c = prov, p['status_ok']
        elif getattr(self.ui, 'chatgpt', None) and self.ui.chatgpt.has_plan_permission:
            text, dot_c = 'ChatGPT', p['status_ok']
        elif any(self.ui.keys.values()):
            k = next(k for k, v in self.ui.keys.items() if v)
            text, dot_c = k, p['status_ok']
        else:
            text, dot_c = 'Local', p['text_muted']
        self.conn_lbl.configure(text=text)
        self.conn_dot.itemconfig('cdot', fill=dot_c)

    def set_mode(self, mode):
        if mode not in ('Editor', 'TTS') or mode == self.mode:
            return
        self.mode = mode
        self._apply_mode_styles()
        self.ui.switch_workspace(mode)

    def set_ai_busy(self, busy):
        self._ai_active = bool(busy)
        self.btn_ai.configure(
            image=self.ic.get('ai', self.tm.get('status_ok' if busy else 'accent'), 16)
        )

    # ---------- INLINE RENAME ----------
    def start_inline_rename(self):
        if self._editing_name:
            return
        self._editing_name = True
        p = self.tm.colors
        var = tk.StringVar(value=getattr(self.ui, 'project_name', '') or 'Untitled Project')
        self.project_lbl.pack_forget()
        ent = tk.Entry(
            self.center_zone, textvariable=var, width=22, bd=0,
            bg=p['input_bg'], fg=p['text_primary'], insertbackground=p['text_primary'],
            highlightthickness=1, highlightbackground=p['focus_border'],
            font=('Segoe UI Semibold', -12),
        )
        ent.pack(side='left', before=self.meta_lbl if self.meta_lbl.winfo_ismapped() else None)
        ent.select_range(0, 'end')
        ent.focus_set()

        def finish(commit):
            if not self._editing_name:
                return
            self._editing_name = False
            if commit:
                new_val = var.get().strip() or 'Untitled Project'
                self.ui.project_name = new_val
                self.ui.status('Tên dự án  •  ' + new_val)
            ent.destroy()
            self.project_lbl.pack(side='left', before=self.meta_lbl if self.meta_lbl.winfo_ismapped() else None)
            self._render_project_text()

        ent.bind('<Return>', lambda e: finish(True))
        ent.bind('<Escape>', lambda e: finish(False))
        ent.bind('<FocusOut>', lambda e: finish(True))

    # ---------- MENUS & DIALOGS ----------
    def _styled_menu(self):
        p = self.tm.colors
        return tk.Menu(
            self.root, tearoff=0, bg=p['popup_bg'], fg=p['text_primary'],
            activebackground=p['accent'], activeforeground=p['active_button_text'],
            bd=1, relief='flat', font=('Segoe UI', -11),
        )

    def _popup_under(self, menu, widget):
        menu.tk_popup(widget.winfo_rootx(), widget.winfo_rooty() + widget.winfo_height() + 2)

    def open_layout_menu(self):
        m = self._styled_menu()
        items = [
            ('Bố cục mặc định', lambda: self.ui.apply_layout_preset('default')),
            ('Tập trung Preview', lambda: self.ui.apply_layout_preset('preview')),
            ('Tập trung Timeline', lambda: self.ui.apply_layout_preset('timeline')),
            ('Tập trung phụ đề', lambda: self.ui.apply_layout_preset('subtitle')),
            None,
            ('Thu gọn / Hiện Media', lambda: self.ui.apply_layout_preset('toggle_media')),
            ('Thu gọn / Hiện AI Editor', lambda: self.ui.apply_layout_preset('toggle_ai')),
            ('Ẩn / Hiện Timeline', lambda: self.ui.apply_layout_preset('toggle_timeline')),
            None,
            ('Khôi phục bố cục', lambda: self.ui.apply_layout_preset('reset')),
            None,
            ('Giao diện & Chống nhấp nháy…', lambda: ui_perf_monitor.open_appearance_perf_dialog(self.ui)),
        ]
        for it in items:
            if it is None:
                m.add_separator()
            else:
                m.add_command(label=it[0], command=it[1])
        self._popup_under(m, self._tool_buttons[0][0] if self._tool_buttons[0][0].winfo_ismapped() else self.btn_layout_right)

    def open_subtitle_menu(self):
        m = self._styled_menu()
        items = [
            ('Nhập SRT', self.ui.import_sub),
            ('Xuất SRT / ASS', self.ui.save_sub),
            None,
            ('Tách phụ đề', lambda: self.ui.dialog('Tách phụ đề')),
            ('OCR nhận diện chữ trên hình', lambda: self.ui.dialog('Tách phụ đề', True)),
            ('Dịch phụ đề', lambda: self.ui.dialog('Dịch')),
            ('Kiểm duyệt bản dịch', lambda: self.ui.dialog('Kiểm duyệt')),
            None,
            ('Làm sạch phụ đề', self.ui.clean_subtitles),
            ('Kiểm tra câu bị bỏ sót / lỗi', self.ui.errors),
            ('Đồng bộ thời gian (Bật/Tắt liên kết)', lambda: self.ui.switch('link')),
        ]
        for it in items:
            if it is None:
                m.add_separator()
            else:
                m.add_command(label=it[0], command=it[1])
        self._popup_under(m, self._tool_buttons[3][0] if self._tool_buttons[3][0].winfo_ismapped() else self.overflow_btn)

    def open_history_menu(self):
        m = self._styled_menu()
        u_cnt = len(self.ui.undo)
        r_cnt = len(self.ui.redo)
        m.add_command(
            label=f'Hoàn tác · Ctrl+Z ({u_cnt})',
            command=lambda: self.ui.history(False),
            state='normal' if u_cnt else 'disabled',
        )
        m.add_command(
            label=f'Làm lại · Ctrl+Y ({r_cnt})',
            command=lambda: self.ui.history(True),
            state='normal' if r_cnt else 'disabled',
        )
        recent = getattr(self.ui, 'recent_sessions', [])
        if recent:
            m.add_separator()
            for fp in recent[-5:][::-1]:
                m.add_command(label='Mở: ' + Path(fp).name, command=lambda p=fp: self.ui.load(p))
        self._popup_under(m, self._tool_buttons[6][0] if self._tool_buttons[6][0].winfo_ismapped() else self.overflow_btn)

    def open_overflow_menu(self):
        m = self._styled_menu()
        for _, tip, cmd in self._tool_buttons:
            m.add_command(label=tip, command=cmd)
        self._popup_under(m, self.overflow_btn)

    def toggle_ai_assistant(self):
        if self.mode != 'Editor':
            self.set_mode('Editor')
        self.ui.toggle_ai_panel()

    def open_about(self):
        return branding_manager.open_about_dialog(self.ui)

    def _legacy_open_about(self):
        p = self.tm.colors
        win = tk.Toplevel(self.root, bg=p['modal_bg'])
        win.title(f'Thông tin — {APP_NAME}')
        win.resizable(False, False)
        win.transient(self.root)
        self.tm.register(win, bg='modal_bg')
        self.tm.track_window(win)
        f = tk.Frame(win, bg=p['modal_bg'], padx=22, pady=18)
        self.tm.register(f, bg='modal_bg')
        f.pack(fill='both', expand=True)
        tk.Label(f, image=self.ic.logo(56), bg=p['modal_bg']).pack(pady=(0, 8))
        tk.Label(f, text=f'{APP_NAME} Editor', bg=p['modal_bg'], fg=p['text_primary'],
                 font=('Segoe UI Semibold', -16)).pack()
        tk.Label(f, text=f'Phiên bản: {get_app_version()}', bg=p['modal_bg'], fg=p['accent'],
                 font=('Segoe UI', -12, 'bold')).pack(pady=(2, 8))
        for line in (
            f'Nhà phát triển: {APP_DEVELOPER}',
            f'Hotline hỗ trợ: {APP_HOTLINE}',
            'Kiến trúc: DM Editor Engine · FFmpeg · ThemeManager',
        ):
            tk.Label(f, text=line, bg=p['modal_bg'], fg=p['text_secondary'],
                     font=('Segoe UI', -11)).pack(pady=1)
        tk.Button(
            f, text='Đóng', command=win.destroy, bg=p['accent'], fg=p['active_button_text'],
            bd=0, relief='flat', padx=18, pady=5, cursor='hand2', font=('Segoe UI Semibold', -11),
        ).pack(pady=(14, 0))

    def open_canvas_dialog(self):
        p = self.tm.colors
        win = tk.Toplevel(self.root, bg=p['modal_bg'])
        win.title('Thiết lập Canvas — TunVN')
        win.resizable(False, False)
        win.transient(self.root)
        self.tm.register(win, bg='modal_bg')
        self.tm.track_window(win)
        f = tk.Frame(win, bg=p['modal_bg'], padx=16, pady=14)
        self.tm.register(f, bg='modal_bg')
        f.pack(fill='both', expand=True)

        tk.Label(f, text='Thiết lập Canvas dự án', bg=p['modal_bg'], fg=p['text_primary'],
                 font=('Segoe UI Semibold', -14)).pack(anchor='w', pady=(0, 10))

        cfg = self.ui.canvas_cfg
        ratio_v = tk.StringVar(value=cfg.get('ratio', '16:9'))
        res_v = tk.StringVar(value=f"{cfg.get('w', 1920)}×{cfg.get('h', 1080)}")
        fps_v = tk.StringVar(value=str(cfg.get('fps', 30)))
        mode_v = tk.StringVar(value=cfg.get('mode', 'Fit'))

        ratio_presets = {
            'Original': f"{self.ui.m['w'] or 1920}×{self.ui.m['h'] or 1080}",
            '16:9': '1920×1080',
            '9:16': '1080×1920',
            '1:1': '1080×1080',
            '4:5': '1080×1350',
        }

        def row(lbl_txt, var, vals):
            r_f = tk.Frame(f, bg=p['modal_bg'])
            r_f.pack(fill='x', pady=4)
            tk.Label(r_f, text=lbl_txt, width=15, anchor='w', bg=p['modal_bg'], fg=p['text_secondary'],
                     font=('Segoe UI', -11)).pack(side='left')
            cb = ttk.Combobox(r_f, textvariable=var, values=vals, state='readonly', width=20)
            cb.pack(side='left', fill='x', expand=True)
            return cb

        row('Tỷ lệ khung hình', ratio_v, list(ratio_presets.keys()))
        row('Độ phân giải', res_v, ['1920×1080', '1080×1920', '1280×720', '720×1280', '2560×1440', '3840×2160', '1080×1080', '1080×1350'])
        row('Tốc độ khung (FPS)', fps_v, ['24', '25', '30', '50', '60'])
        row('Chế độ hiển thị', mode_v, ['Fit', 'Fill', 'Original'])

        ratio_v.trace_add('write', lambda *_: res_v.set(ratio_presets.get(ratio_v.get(), res_v.get())))

        foot = tk.Frame(f, bg=p['modal_bg'])
        foot.pack(fill='x', pady=(12, 0))

        def confirm():
            parts = res_v.get().replace('x', '×').split('×')
            w_val, h_val = int(parts[0]), int(parts[1])
            fps_val = float(fps_v.get())
            self.ui.canvas_cfg.update(ratio=ratio_v.get(), w=w_val, h=h_val, fps=fps_val, mode=mode_v.get())
            if self.ui.m.get('file'):
                self.ui.m['canvas_aspect'] = ratio_v.get()
                self.ui.m['canvas_w'] = w_val
                self.ui.m['canvas_h'] = h_val
                self.ui.m['canvas_fit'] = {'Fit': 'fit', 'Fill': 'fill', 'Blur Background': 'blur_bg'}.get(mode_v.get(), 'fit')
                self.ui._last_frame = None
            if hasattr(self.ui, '_refresh_aspect_buttons'):
                self.ui._refresh_aspect_buttons()
            self.update_project_info(w=w_val, h=h_val, fps=self.ui.m['fps'] if self.ui.m['file'] else fps_val)
            self.ui.status(f'Canvas: {w_val}×{h_val} · {int(fps_val)}fps ({mode_v.get()})')
            if self.ui.m.get('file'):
                self.ui.refresh(self.ui.playing)
            win.destroy()

        tk.Button(foot, text='Hủy', command=win.destroy, bg=p['card_bg'], fg=p['text_primary'],
                  bd=0, relief='flat', padx=12, pady=5, cursor='hand2').pack(side='left')
        tk.Button(foot, text='Xác nhận', command=confirm, bg=p['accent'], fg=p['active_button_text'],
                  bd=0, relief='flat', padx=14, pady=5, cursor='hand2',
                  font=('Segoe UI Semibold', -11)).pack(side='right')

    def open_connection_dialog(self):
        p = self.tm.colors
        win = tk.Toplevel(self.root, bg=p['modal_bg'])
        win.title('Kết nối AI & API — TunVN')
        win.resizable(False, False)
        win.transient(self.root)
        self.tm.register(win, bg='modal_bg')
        self.tm.track_window(win)
        f = tk.Frame(win, bg=p['modal_bg'], padx=16, pady=14)
        self.tm.register(f, bg='modal_bg')
        f.pack(fill='both', expand=True)

        tk.Label(f, text='Trạng thái kết nối AI', bg=p['modal_bg'], fg=p['text_primary'],
                 font=('Segoe UI Semibold', -14)).pack(anchor='w', pady=(0, 8))

        prov = self.ui.defaults.get('provider', 'Gemini')
        model = self.ui.defaults.get(prov, 'Chưa chọn') or 'Chưa chọn'
        raw_key = self.ui.keys.get(prov) or os.getenv(prov.upper() + '_API_KEY', '')
        masked = (raw_key[:4] + '••••••' + raw_key[-3:]) if len(raw_key) > 8 else ('Đã cấu hình' if raw_key else 'Chưa cấu hình')

        for k_lbl, val in (
            ('Nhà cung cấp:', prov),
            ('Model hiện tại:', model),
            ('Trạng thái API Key:', masked),
            ('Chế độ cục bộ:', 'TTS Piper / Whisper / FFmpeg sẵn sàng'),
        ):
            r_f = tk.Frame(f, bg=p['modal_bg'])
            r_f.pack(fill='x', pady=2)
            tk.Label(r_f, text=k_lbl, width=18, anchor='w', bg=p['modal_bg'], fg=p['text_muted'],
                     font=('Segoe UI', -11)).pack(side='left')
            tk.Label(r_f, text=val, anchor='w', bg=p['modal_bg'], fg=p['text_primary'],
                     font=('Segoe UI', -11, 'bold')).pack(side='left')

        note = tk.Label(f, text='Không tự động gửi request tính phí khi mở hộp thoại này.',
                        bg=p['modal_bg'], fg=p['text_muted'], font=('Segoe UI', -10))
        note.pack(anchor='w', pady=(8, 10))

        foot = tk.Frame(f, bg=p['modal_bg'])
        foot.pack(fill='x')
        tk.Button(foot, text='Đóng', command=win.destroy, bg=p['card_bg'], fg=p['text_primary'],
                  bd=0, relief='flat', padx=12, pady=5, cursor='hand2').pack(side='left')
        tk.Button(
            foot, text='Thiết lập API Key',
            command=lambda: (win.destroy(), self.set_mode('Editor'), self.ui.inspector('API')),
            bg=p['accent'], fg=p['active_button_text'], bd=0, relief='flat', padx=14, pady=5,
            cursor='hand2', font=('Segoe UI Semibold', -11),
        ).pack(side='right')
