"""TunVN Digital Startup — Minimal Premium Splash Screen with 60-Segment Digital LED Loading (§01–§12).

Strict 3-color Brand Palette (independent of Editor theme):
  - Pure Black  : #000000
  - Brand Red   : #FF1025
  - Pure White  : #FFFFFF

Architecture:
  - Single tk.Tk() root; Splash is a borderless Toplevel (820x410, 2:1, Win11 rounded corners)
  - Zero-Allocation Canvas Reuse: 60 LEDs created once; only changed LEDs update fill color
  - 60 FPS EaseOutCubic interpolation (auto-throttles to 30 FPS on low-spec hardware, zero time.sleep())
  - Synced to 6 real startup milestones (01/06..06/06 -> LED 01..60)
  - Supports Esc to hide, --no-splash, smart error recovery overlay, and persistent Startup Settings
"""
import ctypes
import json
import math
import os
from pathlib import Path
import sys
import time
import tkinter as tk
from tkinter import messagebox as mb

try:
    from PIL import Image, ImageTk
except Exception:
    Image = None
    ImageTk = None

import version_info

# ── STRICT 3-COLOR BRAND PALETTE (§02) ────────────────────────────────────────
BG_BLACK = '#000000'
BRAND_RED = '#FF1025'
PURE_WHITE = '#FFFFFF'

# Alpha-blended shades strictly derived from #FF1025 and #FFFFFF on #000000
LED_UNLIT = '#2E0307'       # ~18% Brand Red on Pure Black
LED_TRAIL_1 = '#D90E1F'     # ~85% Brand Red
LED_TRAIL_2 = '#A60A18'     # ~65% Brand Red
LED_GLOW_HALO = '#6B0710'   # Subtle localized red glow behind leading white LED
TEXT_SUBTLE = '#B8B8B8'     # 72% White on Black (for secondary technical/error text)
BTN_BG = '#141414'          # 8% White on Black

NUM_LEDS = 60
TOTAL_STEPS = 6

# Exact 6 real startup steps (§06, §07)
STARTUP_STEPS = {
    1: ('01 / 06', 'Đang nạp bộ công cụ dựng phim…'),
    2: ('02 / 06', 'Đang đọc thiết lập giao diện…'),
    3: ('03 / 06', 'Đang chuẩn bị phông chữ…'),
    4: ('04 / 06', 'Đang tạo không gian chỉnh sửa…'),
    5: ('05 / 06', 'Đang dựng dòng thời gian…'),
    6: ('06 / 06', 'Đang mở trình biên tập…'),
}

SETTINGS_PATH = Path.home() / '.dm_editor' / 'startup_settings.json'

DEFAULT_STARTUP_SETTINGS = {
    'show_splash': True,
    'enable_animations': True,
    'show_led_bar': True,
    'show_status_text': True,
    'reduce_motion': False,
    'preload_ai_models': False,
    'show_tech_info': False,
}


def load_startup_settings() -> dict:
    cfg = dict(DEFAULT_STARTUP_SETTINGS)
    if SETTINGS_PATH.is_file():
        try:
            raw = json.loads(SETTINGS_PATH.read_text(encoding='utf-8'))
            if isinstance(raw, dict):
                for k in cfg:
                    if k in raw and isinstance(raw[k], bool):
                        cfg[k] = raw[k]
        except Exception:
            pass
    return cfg


def save_startup_settings(cfg: dict) -> dict:
    out = dict(DEFAULT_STARTUP_SETTINGS)
    for k in out:
        if k in cfg:
            out[k] = bool(cfg[k])
    SETTINGS_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = SETTINGS_PATH.with_suffix('.tmp')
    tmp.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding='utf-8')
    tmp.replace(SETTINGS_PATH)
    return out


def _apply_win11_rounded_corners(win):
    """Apply native Windows 11 rounded corners (DWMWA_WINDOW_CORNER_PREFERENCE=33, DWMWCP_ROUND=2)."""
    if sys.platform != 'win32':
        return
    try:
        win.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(win.winfo_id()) or win.winfo_id()
        pref = ctypes.c_int(2)  # DWMWCP_ROUND
        ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 33, ctypes.byref(pref), ctypes.sizeof(pref))
    except Exception:
        pass


def _ease_out_cubic(t: float) -> float:
    t = max(0.0, min(1.0, float(t)))
    return 1.0 - (1.0 - t) ** 3


def compute_led_count(completed_steps: int, current_step_fraction: float = 0.0) -> int:
    """Exact §07 formula: progress = (completed_steps + current_step_fraction) / 6; active = floor(progress * 60)."""
    progress = (float(completed_steps) + max(0.0, min(1.0, float(current_step_fraction)))) / float(TOTAL_STEPS)
    return max(0, min(NUM_LEDS, int(math.floor(progress * NUM_LEDS + 1e-9))))


class TunVNDigitalSplash(tk.Toplevel):
    """Minimal Premium 820x410 Pure Black Splash with Official TV TunVN Lockup & 60-Segment Digital LED Bar."""

    def __init__(self, root: tk.Tk, settings: dict = None, no_splash: bool = False):
        self.root = root
        self.settings = dict(DEFAULT_STARTUP_SETTINGS)
        if settings:
            self.settings.update(settings)
        self._disabled = bool(no_splash or not self.settings.get('show_splash', True))
        self._closed = False
        self._hidden_by_esc = False
        self._anim_id = None
        self._fade_id = None
        self._error_frame = None
        self._retry_cb = None

        # Animation & progress state (monotonic clock — zero time.sleep!)
        self._t_created = time.perf_counter()
        self._t_step_start = self._t_created
        self._cur_step = 1
        self._completed_steps = 0
        self._target_leds = 0.0
        self._display_leds = 0.0
        self._interp_start_leds = 0.0
        self._interp_t0 = self._t_created
        self._interp_dur_s = 0.16
        self._finished = False
        self._slow_warned = False
        self._frame_interval_ms = 16  # 60 FPS target; auto-adapts to 33ms (30 FPS) if busy
        self._last_led_colors = [None] * NUM_LEDS
        self._last_glow_idx = -1
        self._logo_photo = None
        self._led_ids = []
        self._glow_id = None
        self._status_lbl_id = None
        self._step_cnt_id = None
        self._tech_lbl_id = None

        super().__init__(root, bg=BG_BLACK)
        self.overrideredirect(True)
        self.configure(bg=BG_BLACK)
        try:
            self.attributes('-topmost', True)
        except Exception:
            pass

        if self._disabled:
            self.withdraw()
            return

        # Compute DPI-friendly 820x410 (2:1) geometry centered on screen
        sw = max(800, self.winfo_screenwidth())
        sh = max(600, self.winfo_screenheight())
        w = min(820, int(sw * 0.86))
        h = int(round(w / 2.0))
        if h > int(sh * 0.80):
            h = int(sh * 0.80)
            w = int(h * 2)
        self.W, self.H = w, h
        x = max(0, (sw - w) // 2)
        y = max(0, (sh - h) // 2)
        self.geometry(f'{w}x{h}+{x}+{y}')

        # Start slightly transparent for smooth 180ms Fade-In (unless reduce_motion)
        reduce_m = bool(self.settings.get('reduce_motion', False) or not self.settings.get('enable_animations', True))
        self._reduce_motion = reduce_m
        try:
            self.attributes('-alpha', 1.0 if reduce_m else 0.05)
        except Exception:
            pass

        self.canvas = tk.Canvas(self, width=w, height=h, bg=BG_BLACK, bd=0, highlightthickness=0)
        self.canvas.pack(fill='both', expand=True)

        self._build_scene()
        _apply_win11_rounded_corners(self)

        # Esc hides splash while Editor keeps initializing in background (§12)
        self.bind('<Escape>', lambda _e: self.hide_for_background())
        self.update_idletasks()
        self.update()

        if not reduce_m:
            self._start_fade_in()
        self._schedule_anim()

    def _resolve_font(self, preferred_list, fallback='Segoe UI'):
        try:
            import tkinter.font as tkfont
            avail = {f.lower(): f for f in tkfont.families(self.root)}
            for name in preferred_list:
                if name.lower() in avail:
                    return avail[name.lower()]
        except Exception:
            pass
        return fallback

    def _build_scene(self):
        c = self.canvas
        w, h = self.W, self.H
        scale = w / 820.0

        brand_font = self._resolve_font(['Be Vietnam Pro ExtraBold', 'Be Vietnam Pro', 'Montserrat', 'Segoe UI'], 'Segoe UI')
        sub_font = self._resolve_font(['Be Vietnam Pro Medium', 'Be Vietnam Pro', 'Inter', 'Segoe UI'], 'Segoe UI')

        # ── 03. BRAND LOCKUP (centered horizontally, y ≈ 40% height) ──────────
        cy_brand = int(round(h * 0.37))
        logo_h = max(36, int(round(62 * scale)))
        gap_tv = max(14, int(round(22 * scale)))
        title_px = max(34, int(round(56 * scale)))

        # Load official TV symbol PNG (high-res transparent)
        tv_img_w = 0
        sym_path = version_info.get_resource_path('assets', 'branding', 'symbol', 'tv-symbol.png')
        if Image is not None and ImageTk is not None and sym_path.is_file():
            try:
                im = Image.open(sym_path).convert('RGBA')
                bbox = im.getbbox()
                if bbox:
                    im = im.crop(bbox)
                ar = im.width / max(1, im.height)
                tw = max(24, int(round(logo_h * ar)))
                im = im.resize((tw, logo_h), Image.LANCZOS)
                self._logo_photo = ImageTk.PhotoImage(im)
                tv_img_w = tw
            except Exception:
                self._logo_photo = None

        # Measure "TunVN" width accurately so [TV] + gap + [TunVN] is dead-center
        est_text_w = int(round(title_px * 3.18))
        if tv_img_w <= 0:
            tv_img_w = int(round(logo_h * 1.15))
        total_lockup_w = tv_img_w + gap_tv + est_text_w
        x_start = (w - total_lockup_w) / 2.0

        if self._logo_photo is not None:
            c.create_image(x_start + tv_img_w / 2.0, cy_brand, image=self._logo_photo, anchor='center', tags='brand')
        else:
            # Crisp vector fallback (upright White T + Brand Red V, zero Play icon!)
            c.create_text(x_start + tv_img_w * 0.28, cy_brand, text='T', fill=PURE_WHITE,
                          font=(brand_font, -int(logo_h * 1.05), 'bold'), anchor='center', tags='brand')
            c.create_text(x_start + tv_img_w * 0.78, cy_brand, text='V', fill=BRAND_RED,
                          font=(brand_font, -int(logo_h * 1.05), 'bold'), anchor='center', tags='brand')

        c.create_text(
            x_start + tv_img_w + gap_tv, cy_brand,
            text='TunVN', fill=PURE_WHITE,
            font=(brand_font, -title_px, 'bold'), anchor='w', tags='brand',
        )

        # Tagline directly below lockup (§03)
        sub_px = max(14, int(round(21 * scale)))
        cy_sub = cy_brand + int(round(logo_h * 0.62)) + int(round(12 * scale))
        c.create_text(
            w / 2.0, cy_sub,
            text='Dựng phim và lồng tiếng AI', fill=PURE_WHITE,
            font=(sub_font, -sub_px, 'normal'), anchor='center', tags='brand',
        )

        # ── 04. 60-SEGMENT DIGITAL LED LOADING BAR (60% width, y ≈ 79% height) ─
        bar_w = int(round(w * 0.60))
        bar_x0 = (w - bar_w) / 2.0
        bar_y0 = int(round(h * 0.77))
        seg_h = max(10, int(round(13 * scale)))
        # Exact fit for 60 segments across bar_w (~5px seg + ~3px gap at 820px)
        pitch = bar_w / float(NUM_LEDS)
        gap = max(2.0, min(3.2, pitch * 0.36))
        seg_w = max(2.5, pitch - gap)
        actual_bar_w = NUM_LEDS * pitch - gap
        bar_x0 = (w - actual_bar_w) / 2.0
        self._bar_x0 = bar_x0
        self._bar_x1 = bar_x0 + actual_bar_w
        self._bar_y0 = bar_y0
        self._seg_h = seg_h
        self._pitch = pitch
        self._seg_w = seg_w

        if self.settings.get('show_led_bar', True):
            # Subtle localized glow halo (repositioned behind the single leading white LED)
            self._glow_id = c.create_rectangle(-50, -50, -40, -40, fill=LED_GLOW_HALO, outline='', tags='led_glow')
            for i in range(NUM_LEDS):
                sx0 = bar_x0 + i * pitch
                sx1 = sx0 + seg_w
                rid = c.create_rectangle(sx0, bar_y0, sx1, bar_y0 + seg_h, fill=LED_UNLIT, outline='', tags='led')
                self._led_ids.append(rid)
                self._last_led_colors[i] = LED_UNLIT

        # ── 06. STATUS ROW BELOW LED BAR ──────────────────────────────────────
        st_y = bar_y0 + seg_h + max(14, int(round(18 * scale)))
        st_px = max(12, int(round(15 * scale)))
        cnt_px = max(13, int(round(16 * scale)))
        if self.settings.get('show_status_text', True):
            self._status_lbl_id = c.create_text(
                self._bar_x0, st_y, text=STARTUP_STEPS[1][1], fill=PURE_WHITE,
                font=(sub_font, -st_px, 'normal'), anchor='w', tags='status',
            )
            self._step_cnt_id = c.create_text(
                self._bar_x1, st_y, text=STARTUP_STEPS[1][0], fill=BRAND_RED,
                font=('Consolas', -cnt_px, 'bold'), anchor='e', tags='status',
            )

        if self.settings.get('show_tech_info', False):
            ver = version_info.get_version_string()
            self._tech_lbl_id = c.create_text(
                w / 2.0, h - 14, text=f'TunVN {ver}  •  Python {sys.version.split()[0]}',
                fill=TEXT_SUBTLE, font=('Consolas', -10), anchor='center', tags='tech',
            )

    def _start_fade_in(self):
        t0 = time.perf_counter()
        dur = 0.18  # 180ms smooth fade-in (§05)

        def _step():
            if self._closed or self._hidden_by_esc or not self.winfo_exists():
                return
            frac = min(1.0, (time.perf_counter() - t0) / dur)
            alpha = 0.05 + 0.95 * _ease_out_cubic(frac)
            try:
                self.attributes('-alpha', alpha)
            except Exception:
                return
            if frac < 1.0:
                self._fade_id = self.after(16, _step)
            else:
                self._fade_id = None

        self._fade_id = self.after(16, _step)

    def _schedule_anim(self):
        if self._closed or self._disabled or not self.winfo_exists():
            return
        self._anim_id = self.after(self._frame_interval_ms, self._anim_tick)

    def _anim_tick(self):
        self._anim_id = None
        if self._closed or self._disabled or self._hidden_by_esc or not self.winfo_exists():
            return
        t0 = time.perf_counter()

        # Interpolate display_leds -> target_leds using EaseOutCubic (§05)
        if self._reduce_motion:
            self._display_leds = self._target_leds
        else:
            elapsed = t0 - self._interp_t0
            frac = min(1.0, elapsed / max(0.05, self._interp_dur_s))
            self._display_leds = self._interp_start_leds + (self._target_leds - self._interp_start_leds) * _ease_out_cubic(frac)

        # Slow-step notice after > 10s without crashing (§11)
        if not self._finished and not self._slow_warned and (t0 - self._t_step_start) > 10.0:
            self._slow_warned = True
            if self._status_lbl_id is not None:
                step_txt = STARTUP_STEPS.get(self._cur_step, ('', ''))[1]
                self.canvas.itemconfigure(self._status_lbl_id, text=f'{step_txt} (đang xử lý lâu hơn dự kiến…)')

        self._render_leds(t0)

        # Auto-adapt 60 FPS -> 30 FPS if frame took > 22ms (§05)
        dt_ms = (time.perf_counter() - t0) * 1000.0
        self._frame_interval_ms = 33 if dt_ms > 22.0 else 16
        if not self._closed:
            self._schedule_anim()

    def _render_leds(self, now_t: float):
        if not self._led_ids:
            return
        c = self.canvas
        lit = max(0, min(NUM_LEDS, int(round(self._display_leds))))

        if self._finished or lit >= NUM_LEDS:
            # Completed: ALL 60 LEDs bright Brand Red, leading white LED disappears (§04.D)
            if self._glow_id is not None and self._last_glow_idx != -1:
                c.coords(self._glow_id, -50, -50, -40, -40)
                self._last_glow_idx = -1
            for i in range(NUM_LEDS):
                if self._last_led_colors[i] != BRAND_RED:
                    c.itemconfigure(self._led_ids[i], fill=BRAND_RED)
                    self._last_led_colors[i] = BRAND_RED
            return

        lead_idx = max(0, min(NUM_LEDS - 1, lit))
        # Subtle 1.2s pulse on leading glow when waiting (§05)
        pulse = 0.5 + 0.5 * math.sin((now_t - self._t_created) * (2.0 * math.pi / 1.2))
        glow_pad_x = 2.0 + 1.0 * pulse
        glow_pad_y = 2.0 + 1.0 * pulse
        if self._glow_id is not None:
            gx0 = self._bar_x0 + lead_idx * self._pitch - glow_pad_x
            gx1 = gx0 + self._seg_w + 2.0 * glow_pad_x
            c.coords(self._glow_id, gx0, self._bar_y0 - glow_pad_y, gx1, self._bar_y0 + self._seg_h + glow_pad_y)
            self._last_glow_idx = lead_idx

        for i in range(NUM_LEDS):
            if i == lead_idx:
                col = PURE_WHITE
            elif i == lead_idx - 1:
                col = LED_TRAIL_1
            elif i == lead_idx - 2:
                col = LED_TRAIL_2
            elif i < lead_idx:
                col = BRAND_RED
            else:
                col = LED_UNLIT
            if self._last_led_colors[i] != col:
                c.itemconfigure(self._led_ids[i], fill=col)
                self._last_led_colors[i] = col

    # ── PUBLIC REAL-STEP API (§06, §07) ───────────────────────────────────────
    def set_step(self, step_num: int, fraction: float = 0.0, custom_text: str = None):
        """Advance to real startup step (1..6) with optional intra-step fraction (0.0..1.0)."""
        if self._closed or self._disabled:
            return
        step_num = max(1, min(TOTAL_STEPS, int(step_num)))
        if step_num != self._cur_step:
            self._cur_step = step_num
            self._t_step_start = time.perf_counter()
            self._slow_warned = False
        completed = max(0, step_num - 1)
        self._completed_steps = completed
        new_target = float(compute_led_count(completed, fraction))
        if new_target > self._target_leds:
            self._interp_start_leds = self._display_leds
            self._target_leds = new_target
            self._interp_t0 = time.perf_counter()

        cnt_txt, msg_txt = STARTUP_STEPS.get(step_num, (f'{step_num:02d} / 06', ''))
        if custom_text:
            msg_txt = custom_text
        if self.winfo_exists():
            if self._status_lbl_id is not None:
                self.canvas.itemconfigure(self._status_lbl_id, text=msg_txt)
            if self._step_cnt_id is not None:
                self.canvas.itemconfigure(self._step_cnt_id, text=cnt_txt)
            self._render_leds(time.perf_counter())
            try:
                self.update_idletasks()
                self.update()
            except Exception:
                pass

    def set_complete(self):
        """Mark Editor 100% ready: all 60 LEDs turn Brand Red, 'Sẵn sàng sử dụng!'."""
        if self._closed or self._disabled:
            return
        self._finished = True
        self._target_leds = float(NUM_LEDS)
        self._display_leds = float(NUM_LEDS)
        if self.winfo_exists():
            if self._status_lbl_id is not None:
                self.canvas.itemconfigure(self._status_lbl_id, text='Sẵn sàng sử dụng!')
            if self._step_cnt_id is not None:
                self.canvas.itemconfigure(self._step_cnt_id, text='06 / 06')
            self._render_leds(time.perf_counter())
            try:
                self.update_idletasks()
                self.update()
            except Exception:
                pass

    def hide_for_background(self):
        """Esc pressed: hide Splash immediately while Editor keeps initializing in background (§12)."""
        self._hidden_by_esc = True
        self._cancel_timers()
        try:
            if self.winfo_exists():
                self.withdraw()
        except Exception:
            pass

    def show_error(self, step_num: int, exc_msg: str, log_path: str = '',
                   can_continue: bool = False, on_retry=None, on_continue=None, on_exit=None):
        """Pure Black / Red / White smart startup error overlay (§11)."""
        self._cancel_timers()
        if self._disabled:
            try:
                self.deiconify()
                self.attributes('-alpha', 1.0)
            except Exception:
                pass
        if not self.winfo_exists():
            return
        if self._error_frame and self._error_frame.winfo_exists():
            self._error_frame.destroy()

        step_code, step_name = STARTUP_STEPS.get(step_num, (f'{step_num:02d} / 06', 'Khởi động ứng dụng'))
        fr = tk.Frame(self, bg=BG_BLACK, padx=28, pady=20, highlightthickness=1, highlightbackground=BRAND_RED)
        fr.place(relx=0.5, rely=0.5, anchor='center', relwidth=0.86)
        self._error_frame = fr

        tk.Label(fr, text=f'LỖI KHỞI ĐỘNG  •  BƯỚC {step_code}', bg=BG_BLACK, fg=BRAND_RED,
                 font=('Consolas', -13, 'bold'), anchor='w').pack(fill='x')
        tk.Label(fr, text=step_name, bg=BG_BLACK, fg=PURE_WHITE,
                 font=('Segoe UI Semibold', -14), anchor='w').pack(fill='x', pady=(4, 6))
        tk.Label(fr, text=str(exc_msg)[:280], bg=BG_BLACK, fg=TEXT_SUBTLE,
                 font=('Consolas', -11), justify='left', anchor='w', wraplength=620).pack(fill='x', pady=(0, 12))

        bar = tk.Frame(fr, bg=BG_BLACK)
        bar.pack(fill='x')

        def _copy():
            try:
                self.clipboard_clear()
                self.clipboard_append(f'Step {step_code}: {exc_msg}\nLog: {log_path}')
            except Exception:
                pass

        def _open_log():
            if log_path and Path(log_path).is_file() and sys.platform == 'win32':
                try:
                    os.startfile(str(log_path))
                except Exception:
                    pass

        if on_retry:
            tk.Button(bar, text='Thử lại', command=on_retry, bg=BRAND_RED, fg=PURE_WHITE,
                      bd=0, padx=14, pady=6, cursor='hand2', font=('Segoe UI Semibold', -11)).pack(side='left', padx=(0, 6))
        tk.Button(bar, text='Sao chép lỗi', command=_copy, bg=BTN_BG, fg=PURE_WHITE,
                  bd=0, padx=10, pady=6, cursor='hand2', font=('Segoe UI', -10)).pack(side='left', padx=(0, 6))
        if log_path:
            tk.Button(bar, text='Mở nhật ký', command=_open_log, bg=BTN_BG, fg=PURE_WHITE,
                      bd=0, padx=10, pady=6, cursor='hand2', font=('Segoe UI', -10)).pack(side='left', padx=(0, 6))
        if can_continue and on_continue:
            tk.Button(bar, text='Tiếp tục', command=on_continue, bg=BTN_BG, fg=PURE_WHITE,
                      bd=0, padx=12, pady=6, cursor='hand2', font=('Segoe UI', -10)).pack(side='left', padx=(0, 6))
        tk.Button(bar, text='Thoát', command=on_exit or self.close_safe, bg=BTN_BG, fg=BRAND_RED,
                  bd=0, padx=12, pady=6, cursor='hand2', font=('Segoe UI Semibold', -10)).pack(side='right')

    def _cancel_timers(self):
        for attr in ('_anim_id', '_fade_id'):
            tok = getattr(self, attr, None)
            if tok:
                try:
                    self.after_cancel(tok)
                except Exception:
                    pass
                setattr(self, attr, None)

    def close_safe(self, fade_out: bool = True):
        """Close Splash cleanly (<= 150ms fade-out or immediate), cancelling ALL timers (§09, §10)."""
        if self._closed:
            return
        self._closed = True
        self._cancel_timers()
        if self._disabled or self._hidden_by_esc or not self.winfo_exists():
            try:
                if self.winfo_exists():
                    self.destroy()
            except Exception:
                pass
            return

        if fade_out and not self._reduce_motion:
            # Non-blocking <= 120ms quick fade-out using after() (zero time.sleep!)
            steps = [0.75, 0.45, 0.18, 0.0]
            def _fade(idx=0):
                if not self.winfo_exists():
                    return
                if idx >= len(steps):
                    try:
                        self.destroy()
                    except Exception:
                        pass
                    return
                try:
                    self.attributes('-alpha', steps[idx])
                except Exception:
                    try:
                        self.destroy()
                    except Exception:
                        pass
                    return
                self.after(28, lambda: _fade(idx + 1))
            _fade(0)
        else:
            try:
                self.destroy()
            except Exception:
                pass


def open_startup_settings_dialog(ui, parent=None):
    """Cài đặt > Giao diện > Khởi động (§12)."""
    p = ui.tm.colors
    win = tk.Toplevel(parent or ui.r, bg=p['modal_bg'])
    win.title('TunVN — Cài đặt > Giao diện > Khởi động')
    win.transient(parent or ui.r)
    win.resizable(False, False)
    ui.tm.register(win, bg='modal_bg')
    ui.tm.track_window(win)

    cfg = load_startup_settings()
    fr = tk.Frame(win, bg=p['modal_bg'], padx=16, pady=14)
    fr.pack(fill='both', expand=True)
    tk.Label(fr, text='Cài đặt trình khởi động (TunVN Digital Startup)', bg=p['modal_bg'], fg=p['accent'],
             font=('Segoe UI Semibold', -13)).pack(anchor='w', pady=(0, 8))

    items = [
        ('show_splash', 'Hiển thị màn hình khởi động'),
        ('enable_animations', 'Hiệu ứng chuyển động (Fade & EaseOutCubic)'),
        ('show_led_bar', 'Thanh Digital LED Loading (60 vạch)'),
        ('show_status_text', 'Hiển thị trạng thái khởi tạo (01 / 06 – 06 / 06)'),
        ('reduce_motion', 'Giảm hiệu ứng chuyển động'),
        ('preload_ai_models', 'Tải trước model AI (tăng thời gian mở)'),
        ('show_tech_info', 'Hiển thị thông tin kỹ thuật khi khởi động'),
    ]
    bvars = {}
    for k, lbl in items:
        v = tk.BooleanVar(value=bool(cfg.get(k, False)))
        bvars[k] = v
        tk.Checkbutton(
            fr, text=lbl, variable=v,
            bg=p['modal_bg'], fg=p['text_primary'], selectcolor=p['input_bg'],
            activebackground=p['modal_bg'], activeforeground=p['accent'],
            font=('Segoe UI', -10),
        ).pack(anchor='w', pady=2)

    tk.Label(fr, text='Mẹo: Nhấn Esc để ẩn màn hình khởi động hoặc chạy với --no-splash.',
             bg=p['modal_bg'], fg=p['text_muted'], font=('Segoe UI', -9)).pack(anchor='w', pady=(8, 10))

    foot = tk.Frame(fr, bg=p['modal_bg'])
    foot.pack(fill='x')

    def _save():
        save_startup_settings({k: bool(v.get()) for k, v in bvars.items()})
        ui.status('✓ Đã lưu cài đặt trình khởi động')
        win.destroy()

    tk.Button(foot, text='Lưu cài đặt', command=_save, bg=p['accent'], fg=p['active_button_text'],
              bd=0, padx=14, pady=6, cursor='hand2', font=('Segoe UI Semibold', -10)).pack(side='right')
    tk.Button(foot, text='Đóng', command=win.destroy, bg=p['card_bg'], fg=p['text_primary'],
              bd=0, padx=12, pady=6, cursor='hand2', font=('Segoe UI', -10)).pack(side='right', padx=(0, 6))
    return win
