"""TunVN — Circular Smart Play Button (38px core / 46px live progress ring, #50E3BE)
& 5-Bar Real-Time PCM Equalizer (30 Hz) with ZERO-ALLOCATION Canvas Object Reuse (60 FPS).
- Initializes all Canvas graphic primitives ONCE and updates solely via coords() & itemconfigure().
- Never calls delete('all') during animation frames (§05).
- Supports all states: EMPTY (NO_MEDIA), READY, BUFFERING, PLAYING, PAUSED, SEEKING, ENDED, ERROR.
- Includes live glowing progress dot at arc tip + waveform fallback for Equalizer."""
import math
import time
import tkinter as tk

import playback_controller as PC


def _hex_to_rgb(hx, fallback=(80, 227, 190)):
    s = (hx or '').strip().lstrip('#')
    if len(s) != 6:
        return fallback
    try:
        return int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16)
    except ValueError:
        return fallback


def _rgb_to_hex(rgb):
    r, g, b = [max(0, min(255, int(round(c)))) for c in rgb]
    return f'#{r:02x}{g:02x}{b:02x}'


def _lerp_hex(c1, c2, t):
    u = max(0.0, min(1.0, float(t)))
    a, b = _hex_to_rgb(c1), _hex_to_rgb(c2)
    return _rgb_to_hex((a[0] + (b[0] - a[0]) * u, a[1] + (b[1] - a[1]) * u, a[2] + (b[2] - a[2]) * u))


class CircularSmartPlayButton(tk.Canvas):
    """38 px Circular Smart Play button surrounded by a 46 px live progress ring (#50E3BE).
    Uses strictly persistent Canvas item IDs (0 object allocations per frame!)."""

    PRIMARY_HEX = '#50E3BE'
    BTN_DIAMETER = 38.0
    RING_DIAMETER = 46.0
    CANVAS_SIZE = 54

    HOVER_MS = 120.0
    PRESS_MS = 80.0
    MORPH_MS = 140.0
    GLOW_PERIOD_S = 1.8

    def __init__(self, parent, ui, on_click, btn_diameter=38.0, ring_diameter=46.0, canvas_size=54):
        self.ui = ui
        self.tm = ui.tm
        self._on_click = on_click
        self.BTN_DIAMETER = float(btn_diameter)
        self.RING_DIAMETER = float(ring_diameter)
        self.CANVAS_SIZE = int(canvas_size)
        bg = self.tm.get('toolbar_bg')
        super().__init__(parent, width=self.CANVAS_SIZE, height=self.CANVAS_SIZE,
                         bg=bg, highlightthickness=0, bd=0, cursor='hand2')
        self.tm.register(self, bg='toolbar_bg')

        self._hover_v = 0.0
        self._hover_tgt = 0.0
        self._press_v = 0.0
        self._press_tgt = 0.0
        self._morph_v = 0.0
        self._morph_tgt = 0.0
        self._buf_angle = 0.0
        self._state = PC.PlaybackState.EMPTY
        self._last_tick = time.perf_counter()
        self._glow_t0 = time.perf_counter()
        self._tick_id = None

        # Pre-create ALL Canvas primitives ONCE (reused forever via coords + itemconfigure §05!)
        cx = cy = self.CANVAS_SIZE / 2.0
        r_ring = self.RING_DIAMETER / 2.0
        r_btn = self.BTN_DIAMETER / 2.0
        self._id_glow = self.create_oval(cx - r_ring - 2, cy - r_ring - 2, cx + r_ring + 2, cy + r_ring + 2, outline='', width=2.0, state='hidden')
        self._id_ring_bg = self.create_oval(cx - r_ring, cy - r_ring, cx + r_ring, cy + r_ring, outline='#29343D', width=2.2)
        self._id_ring_arc = self.create_arc(cx - r_ring, cy - r_ring, cx + r_ring, cy + r_ring, start=90, extent=0, style='arc', outline=self.PRIMARY_HEX, width=2.5, state='hidden')
        self._id_ring_dot = self.create_oval(cx - 2.5, cy - r_ring - 2.5, cx + 2.5, cy - r_ring + 2.5, fill='#72F5D3', outline='', state='hidden')
        self._id_core = self.create_oval(cx - r_btn, cy - r_btn, cx + r_btn, cy + r_btn, fill=self.PRIMARY_HEX, outline='')
        self._id_icon_l = self.create_polygon(0, 0, 0, 0, 0, 0, 0, 0, fill='#0B1412', outline='')
        self._id_icon_r = self.create_polygon(0, 0, 0, 0, 0, 0, 0, 0, fill='#0B1412', outline='')
        self._id_replay_arc = self.create_arc(cx - 7, cy - 7, cx + 7, cy + 7, start=40, extent=280, style='arc', outline='#0B1412', width=2.2, state='hidden')
        self._id_replay_tri = self.create_polygon(cx + 4.5, cy - 7.5, cx + 8.5, cy - 3.5, cx + 2.5, cy - 2.5, fill='#0B1412', outline='', state='hidden')

        self.bind('<Enter>', self._on_enter)
        self.bind('<Leave>', self._on_leave)
        self.bind('<ButtonPress-1>', self._on_press)
        self.bind('<ButtonRelease-1>', self._on_release)
        self._render_frame()

    def set_playback_state(self, state: PC.PlaybackState):
        self._state = state
        is_playing = state in (PC.PlaybackState.PLAYING, PC.PlaybackState.BUFFERING)
        self._morph_tgt = 1.0 if is_playing else 0.0
        if is_playing:
            self._glow_t0 = time.perf_counter()
        self._ensure_ticking()

    def refresh_progress(self):
        if self.winfo_exists():
            self._render_frame()

    def _on_enter(self, _e=None):
        self._hover_tgt = 1.0
        self._ensure_ticking()

    def _on_leave(self, _e=None):
        self._hover_tgt = 0.0
        self._press_tgt = 0.0
        self._ensure_ticking()

    def _on_press(self, _e=None):
        self._press_tgt = 1.0
        self._ensure_ticking()
        if self._on_click:
            self._on_click()

    def _on_release(self, _e=None):
        self._press_tgt = 0.0
        self._ensure_ticking()

    def _ensure_ticking(self):
        if self._tick_id is None and self.winfo_exists():
            self._last_tick = time.perf_counter()
            self._tick_id = self.after(16, self._tick)

    def _step(self, cur, tgt, dt_ms, dur_ms):
        if abs(tgt - cur) < 0.005:
            return tgt
        step = dt_ms / max(1.0, dur_ms)
        return min(tgt, cur + step) if tgt > cur else max(tgt, cur - step)

    def _tick(self):
        self._tick_id = None
        if not self.winfo_exists():
            return
        now = time.perf_counter()
        dt_ms = min(50.0, max(1.0, (now - self._last_tick) * 1000.0))
        self._last_tick = now

        self._hover_v = self._step(self._hover_v, self._hover_tgt, dt_ms, self.HOVER_MS)
        self._press_v = self._step(self._press_v, self._press_tgt, dt_ms, self.PRESS_MS)
        self._morph_v = self._step(self._morph_v, self._morph_tgt, dt_ms, self.MORPH_MS)
        if self._state == PC.PlaybackState.BUFFERING:
            self._buf_angle = (self._buf_angle - dt_ms * 0.36) % 360.0

        self._render_frame()

        playing = self._state in (PC.PlaybackState.PLAYING, PC.PlaybackState.BUFFERING)
        animating = (
            playing
            or abs(self._hover_v - self._hover_tgt) > 0.005
            or abs(self._press_v - self._press_tgt) > 0.005
            or abs(self._morph_v - self._morph_tgt) > 0.005
        )
        if animating:
            self._tick_id = self.after(16, self._tick)  # 60 FPS target

    def destroy(self):
        tid = getattr(self, '_tick_id', None)
        if tid:
            try:
                self.after_cancel(tid)
            except Exception:
                pass
            self._tick_id = None
        super().destroy()

    def _real_progress_frac(self) -> float:
        dur = float(self.ui.m.get('dur') or 0)
        if dur <= 0:
            return 0.0
        if self._state == PC.PlaybackState.ENDED:
            return 1.0
        if hasattr(self.ui, 'playback_ctrl') and self.ui.playback_ctrl.is_playing:
            cur = float(self.ui.playback_ctrl.clock.now_ms())
        else:
            cur = float(self.ui.at or 0)
        return max(0.0, min(1.0, cur / dur))

    def _render_frame(self):
        if not self.winfo_exists():
            return
        p = self.tm.colors
        bg = p.get('toolbar_bg', '#131A20')
        self.configure(bg=bg)

        cx = cy = self.CANVAS_SIZE / 2.0
        accent = p.get('accent', self.PRIMARY_HEX) if self.tm.name != 'Graphite Mint' else self.PRIMARY_HEX
        disabled = (self._state == PC.PlaybackState.EMPTY)
        playing = self._state == PC.PlaybackState.PLAYING
        buffering = self._state == PC.PlaybackState.BUFFERING
        is_err = self._state == PC.PlaybackState.ERROR

        # 1) 1.8s periodic ambient glow halo
        if not disabled and (playing or self._hover_v > 0.02):
            phase = ((time.perf_counter() - self._glow_t0) % self.GLOW_PERIOD_S) / self.GLOW_PERIOD_S
            pulse = (0.5 - 0.5 * math.cos(2.0 * math.pi * phase)) if playing else 0.0
            glow_strength = max(self._hover_v * 0.30, pulse * 0.50)
            r_glow = (self.RING_DIAMETER / 2.0) + 1.4 + pulse * 1.6
            self.coords(self._id_glow, cx - r_glow, cy - r_glow, cx + r_glow, cy + r_glow)
            self.itemconfigure(self._id_glow, outline=_lerp_hex(bg, accent, glow_strength * 0.55), state='normal')
        else:
            self.itemconfigure(self._id_glow, state='hidden')

        # 2) 46 px Progress Ring + Glowing Tip Dot (starts at 12 o'clock clockwise)
        r_ring = self.RING_DIAMETER / 2.0
        self.itemconfigure(self._id_ring_bg, outline=_lerp_hex(bg, accent, 0.22) if not disabled else p.get('border_primary', '#29343D'))
        prog = self._real_progress_frac()
        if buffering:
            self.itemconfigure(self._id_ring_arc, start=self._buf_angle, extent=95, outline=accent, state='normal')
            self.itemconfigure(self._id_ring_dot, state='hidden')
        elif not disabled and prog > 0.002:
            ring_col = _lerp_hex(accent, '#FFFFFF', self._hover_v * 0.18)
            self.itemconfigure(self._id_ring_arc, start=90, extent=-359.5 * prog, outline=ring_col, state='normal')
            # Tip dot at exact clockwise angle
            rad = math.radians(90.0 - 360.0 * prog)
            dx = cx + r_ring * math.cos(rad)
            dy = cy - r_ring * math.sin(rad)
            self.coords(self._id_ring_dot, dx - 2.3, dy - 2.3, dx + 2.3, dy + 2.3)
            self.itemconfigure(self._id_ring_dot, fill=_lerp_hex(accent, '#FFFFFF', 0.45), state='normal')
        else:
            self.itemconfigure(self._id_ring_arc, state='hidden')
            self.itemconfigure(self._id_ring_dot, state='hidden')

        # 3) 38 px Core Circle (hover +3% icon / press -4% core)
        r_btn = (self.BTN_DIAMETER / 2.0) * (1.0 - 0.045 * self._press_v)
        self.coords(self._id_core, cx - r_btn, cy - r_btn, cx + r_btn, cy + r_btn)
        if disabled:
            fill_col, icon_col = p.get('input_bg', '#1F2931'), p.get('text_muted', '#65717D')
        elif is_err:
            fill_col, icon_col = p.get('status_err', '#FF5268'), '#FFFFFF'
        else:
            fill_col = _lerp_hex(accent, '#72F5D3', self._hover_v * 0.65)
            if self._press_v > 0.01:
                fill_col = _lerp_hex(fill_col, '#26C9A4', self._press_v * 0.85)
            icon_col = '#0B1412'
        self.itemconfigure(self._id_core, fill=fill_col)

        # 4) 140 ms smooth Play <-> Pause morph OR Replay arc on ENDED (scaled proportionally to BTN_DIAMETER)
        ico_s = self.BTN_DIAMETER / 38.0
        if self._state == PC.PlaybackState.ENDED and self._morph_v < 0.05:
            self.itemconfigure(self._id_icon_l, state='hidden')
            self.itemconfigure(self._id_icon_r, state='hidden')
            self.itemconfigure(self._id_replay_arc, outline=icon_col, state='normal')
            self.itemconfigure(self._id_replay_tri, fill=icon_col, state='normal')
        else:
            self.itemconfigure(self._id_replay_arc, state='hidden')
            self.itemconfigure(self._id_replay_tri, state='hidden')
            m = self._morph_v
            sc = (1.0 + 0.03 * self._hover_v) * (1.0 - 0.04 * self._press_v) * ico_s
            l_play = [(-5.0, -6.5), (1.0, -3.2), (1.0, 3.2), (-5.0, 6.5)]
            l_pause = [(-5.5, -6.5), (-1.8, -6.5), (-1.8, 6.5), (-5.5, 6.5)]
            r_play = [(1.0, -3.2), (7.5, 0.0), (7.5, 0.0), (1.0, 3.2)]
            r_pause = [(1.8, -6.5), (5.5, -6.5), (5.5, 6.5), (1.8, 6.5)]

            def _pts(p0, p1):
                out = []
                for (x0, y0), (x1, y1) in zip(p0, p1):
                    out.extend((cx + (x0 + (x1 - x0) * m) * sc, cy + (y0 + (y1 - y0) * m) * sc))
                return out

            self.coords(self._id_icon_l, *_pts(l_play, l_pause))
            self.coords(self._id_icon_r, *_pts(r_play, r_pause))
            self.itemconfigure(self._id_icon_l, fill=icon_col, state='normal')
            self.itemconfigure(self._id_icon_r, fill=icon_col, state='normal')


class FiveBarEqualizer(tk.Canvas):
    """Compact 5-bar Real-Time Equalizer @ 30 Hz with persistent Canvas items (0 allocations/frame)."""

    PRIMARY_HEX = '#50E3BE'
    NUM_BARS = 5
    FREQ_MS = 33  # 30 Hz

    def __init__(self, parent, ui):
        self.ui = ui
        self.tm = ui.tm
        bg = self.tm.get('toolbar_bg')
        super().__init__(parent, width=32, height=22, bg=bg, highlightthickness=0, bd=0)
        self.tm.register(self, bg='toolbar_bg')
        self._bars = [0.0] * self.NUM_BARS
        self._bar_ids = []
        bar_w, gap = 3, 3
        total_w = self.NUM_BARS * bar_w + (self.NUM_BARS - 1) * gap
        x0 = (32 - total_w) // 2
        for i in range(self.NUM_BARS):
            x = x0 + i * (bar_w + gap)
            bid = self.create_rectangle(x, 16, x + bar_w, 19, fill='#29343D', outline='')
            self._bar_ids.append((bid, x, x + bar_w))
        self._poll()

    def _fallback_wave_bands(self):
        """Waveform cache fallback when audio plays outside PCM mixer (never random!)."""
        src = self.ui.m.get('file') if hasattr(self.ui, 'm') else ''
        vals = getattr(self.ui, 'wave', {}).get(src) if src else None
        if not vals:
            return [0.0] * 5
        idx = int(float(getattr(self.ui, 'at', 0)) * 0.4)
        n = len(vals)
        out = []
        for k in range(5):
            j = max(0, min(n - 1, idx + (k - 2) * 2))
            out.append(min(1.0, (vals[j] / 58.0) ** 0.72))
        return out

    def _poll(self):
        if not self.winfo_exists():
            return
        eng = getattr(self.ui, 'audio_mixer_engine', None)
        playing = bool(getattr(self.ui, 'playing', False))
        muted = bool(getattr(eng, 'master_mute', False)) if eng is not None else False
        if playing and not muted:
            raw = list(getattr(eng, 'eq_bands', [0.0] * 5)) if eng is not None else [0.0] * 5
            if max(raw) <= 0.005 and getattr(self.ui, 'm', {}).get('audio'):
                tgt = self._fallback_wave_bands()
            else:
                tgt = raw
        else:
            tgt = [0.0] * self.NUM_BARS

        changed = False
        for i in range(self.NUM_BARS):
            v = max(0.0, min(1.0, float(tgt[i])))
            nxt = self._bars[i] + (v - self._bars[i]) * (0.60 if v > self._bars[i] else 0.25)
            if nxt < 0.01:
                nxt = 0.0
            if abs(nxt - self._bars[i]) > 0.004:
                changed = True
            self._bars[i] = nxt

        if changed or playing:
            self._draw()
        interval = self.FREQ_MS if (playing or changed) else 180
        self._poll_id = self.after(interval, self._poll)

    def destroy(self):
        pid = getattr(self, '_poll_id', None)
        if pid:
            try:
                self.after_cancel(pid)
            except Exception:
                pass
            self._poll_id = None
        super().destroy()

    def _draw(self):
        p = self.tm.colors
        bg = p.get('toolbar_bg', '#131A20')
        self.configure(bg=bg)
        accent = p.get('accent', self.PRIMARY_HEX) if self.tm.name != 'Graphite Mint' else self.PRIMARY_HEX
        idle_col = p.get('border_primary', '#29343D')
        base_y = 19
        max_h = 16
        for i, (bid, x0, x1) in enumerate(self._bar_ids):
            val = self._bars[i]
            bh = max(3, int(round(max_h * val)))
            col = '#FACC15' if val > 0.85 else (accent if val > 0.03 else idle_col)
            self.coords(bid, x0, base_y - bh, x1, base_y)
            self.itemconfigure(bid, fill=col)
