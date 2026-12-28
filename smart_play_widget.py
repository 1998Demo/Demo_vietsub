"""TunVN — Circular Smart Play Button (38px button / 46px live progress ring, #50E3BE)
& 5-Bar Real-Time PCM Equalizer (30 Hz) with 60 FPS GPU-light Canvas animations.
Specifications:
- Button diameter:       38 px
- Progress ring:         46 px (synced 100% to real PlaybackController.clock.now_ms() / dur)
- Primary Accent:        #50E3BE (blends cleanly with active ThemeManager bg)
- Hover transition:      120 ms
- Press transition:      80 ms
- Play <-> Pause morph:  140 ms
- Ambient glow cycle:    1.8 s / cycle while PLAYING
- Equalizer:             5 bars @ 30 Hz driven by real 5-band PCM FFT from RealtimeAudioMixerEngine
- Animation loop:        60 FPS (~16 ms) when active, 0% CPU when idle."""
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
    """38 px Circular Smart Play button surrounded by a 46 px live progress ring (#50E3BE)."""

    PRIMARY_HEX = '#50E3BE'
    BTN_DIAMETER = 38.0
    RING_DIAMETER = 46.0
    CANVAS_SIZE = 54  # Extra 4px margin on each side for 1.8s pulse glow halo

    HOVER_MS = 120.0
    PRESS_MS = 80.0
    MORPH_MS = 140.0
    GLOW_PERIOD_S = 1.8

    def __init__(self, parent, ui, on_click):
        self.ui = ui
        self.tm = ui.tm
        self._on_click = on_click
        bg = self.tm.get('toolbar_bg')
        super().__init__(parent, width=self.CANVAS_SIZE, height=self.CANVAS_SIZE,
                         bg=bg, highlightthickness=0, bd=0, cursor='hand2')
        self.tm.register(self, bg='toolbar_bg')

        # Animation states [0.0 .. 1.0]
        self._hover_v = 0.0
        self._hover_tgt = 0.0
        self._press_v = 0.0
        self._press_tgt = 0.0
        self._morph_v = 0.0    # 0.0 = Play triangle, 1.0 = Pause bars
        self._morph_tgt = 0.0
        self._state = PC.PlaybackState.EMPTY
        self._last_tick = time.perf_counter()
        self._glow_t0 = time.perf_counter()
        self._tick_id = None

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
        """Instant progress ring repaint on seek when paused."""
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
            self._tick_id = self.after(16, self._tick)  # 60 FPS target

    def _step(self, cur, tgt, dt_ms, dur_ms):
        if abs(tgt - cur) < 0.005:
            return tgt
        step = dt_ms / max(1.0, dur_ms)
        if tgt > cur:
            return min(tgt, cur + step)
        return max(tgt, cur - step)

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

        self._render_frame()

        playing = self._state in (PC.PlaybackState.PLAYING, PC.PlaybackState.BUFFERING)
        animating = (
            playing
            or abs(self._hover_v - self._hover_tgt) > 0.005
            or abs(self._press_v - self._press_tgt) > 0.005
            or abs(self._morph_v - self._morph_tgt) > 0.005
        )
        if animating:
            self._tick_id = self.after(16, self._tick)  # 60 FPS

    def _real_progress_frac(self) -> float:
        dur = float(self.ui.m.get('dur') or 0)
        if dur <= 0:
            return 0.0
        if hasattr(self.ui, 'playback_ctrl') and self.ui.playback_ctrl.is_playing:
            cur = float(self.ui.playback_ctrl.clock.now_ms())
        else:
            cur = float(self.ui.at or 0)
        return max(0.0, min(1.0, cur / dur))

    def _render_frame(self):
        if not self.winfo_exists():
            return
        p = self.tm.colors
        bg = p.get('toolbar_bg', '#171A20')
        self.configure(bg=bg)
        self.delete('all')

        cx = cy = self.CANVAS_SIZE / 2.0
        accent = self.PRIMARY_HEX
        disabled = (self._state == PC.PlaybackState.EMPTY)
        playing = self._state in (PC.PlaybackState.PLAYING, PC.PlaybackState.BUFFERING)

        # 1) 1.8s periodic ambient glow halo while playing or hovered
        if not disabled and (playing or self._hover_v > 0.02):
            phase = ((time.perf_counter() - self._glow_t0) % self.GLOW_PERIOD_S) / self.GLOW_PERIOD_S
            pulse = 0.5 - 0.5 * math.cos(2.0 * math.pi * phase) if playing else 0.0
            glow_strength = max(self._hover_v * 0.35, pulse * 0.55)
            r_glow = (self.RING_DIAMETER / 2.0) + 1.5 + pulse * 1.8
            glow_col = _lerp_hex(bg, accent, glow_strength * 0.55)
            self.create_oval(cx - r_glow, cy - r_glow, cx + r_glow, cy + r_glow, outline=glow_col, width=2.0)

        # 2) 46 px Progress Ring (track + live elapsed arc synced to real playback time)
        r_ring = self.RING_DIAMETER / 2.0
        track_col = _lerp_hex(bg, p.get('border_primary', '#343A40'), 0.75)
        self.create_oval(cx - r_ring, cy - r_ring, cx + r_ring, cy + r_ring, outline=track_col, width=2.2)
        prog = self._real_progress_frac()
        if not disabled and prog > 0.002:
            extent = -359.5 * prog
            ring_col = _lerp_hex(accent, '#FFFFFF', self._hover_v * 0.22)
            self.create_arc(cx - r_ring, cy - r_ring, cx + r_ring, cy + r_ring,
                            start=90, extent=extent, style='arc', outline=ring_col, width=2.4)

        # 3) 38 px Circular Smart Play Core (hover brightness + 80ms press scale-down)
        r_btn = (self.BTN_DIAMETER / 2.0) * (1.0 - 0.075 * self._press_v)
        if disabled:
            fill_col = p.get('input_bg', '#25283D')
            icon_col = p.get('text_muted', '#727B85')
        else:
            fill_col = _lerp_hex(accent, '#FFFFFF', self._hover_v * 0.20)
            if self._press_v > 0.01:
                fill_col = _lerp_hex(fill_col, '#0B1412', self._press_v * 0.14)
            icon_col = '#0B1412'

        self.create_oval(cx - r_btn, cy - r_btn, cx + r_btn, cy + r_btn, fill=fill_col, outline='')

        # 4) 140 ms smooth morph between Play triangle (m=0) & Pause dual bars (m=1) or Replay arc
        if self._state == PC.PlaybackState.ENDED and self._morph_v < 0.05:
            rr = 7.0
            self.create_arc(cx - rr, cy - rr, cx + rr, cy + rr, start=40, extent=280, style='arc', outline=icon_col, width=2.2)
            self.create_polygon(cx + 4.5, cy - 7.5, cx + 8.5, cy - 3.5, cx + 2.5, cy - 2.5, fill=icon_col, outline='')
        else:
            m = self._morph_v
            sc = 1.0 - 0.07 * self._press_v
            # Left half morphs: Play left-half quad -> Pause left bar
            l_play = [(-5.0, -6.5), (1.0, -3.2), (1.0, 3.2), (-5.0, 6.5)]
            l_pause = [(-5.5, -6.5), (-1.8, -6.5), (-1.8, 6.5), (-5.5, 6.5)]
            # Right half morphs: Play right tip triangle (as 4-pt poly) -> Pause right bar
            r_play = [(1.0, -3.2), (7.5, 0.0), (7.5, 0.0), (1.0, 3.2)]
            r_pause = [(1.8, -6.5), (5.5, -6.5), (5.5, 6.5), (1.8, 6.5)]

            def _interp_poly(p0, p1):
                pts = []
                for (x0, y0), (x1, y1) in zip(p0, p1):
                    px = cx + (x0 + (x1 - x0) * m) * sc
                    py = cy + (y0 + (y1 - y0) * m) * sc
                    pts.extend((px, py))
                return pts

            self.create_polygon(*_interp_poly(l_play, l_pause), fill=icon_col, outline='')
            self.create_polygon(*_interp_poly(r_play, r_pause), fill=icon_col, outline='')


class FiveBarEqualizer(tk.Canvas):
    """Compact 5-bar Real-Time Equalizer @ 30 Hz driven by real 5-band PCM FFT (#50E3BE)."""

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
        self._poll()

    def _poll(self):
        if not self.winfo_exists():
            return
        eng = getattr(self.ui, 'audio_mixer_engine', None)
        playing = bool(getattr(self.ui, 'playing', False))
        if eng is not None and playing:
            tgt = list(getattr(eng, 'eq_bands', [0.0] * 5))
        else:
            tgt = [0.0] * self.NUM_BARS

        changed = False
        for i in range(self.NUM_BARS):
            v = max(0.0, min(1.0, float(tgt[i])))
            nxt = self._bars[i] + (v - self._bars[i]) * (0.65 if v > self._bars[i] else 0.30)
            if nxt < 0.01:
                nxt = 0.0
            if abs(nxt - self._bars[i]) > 0.005:
                changed = True
            self._bars[i] = nxt

        if changed or playing:
            self._draw()
        self.after(self.FREQ_MS, self._poll)

    def _draw(self):
        p = self.tm.colors
        bg = p.get('toolbar_bg', '#171A20')
        self.configure(bg=bg)
        self.delete('all')
        w = max(28, self.winfo_width() if self.winfo_width() > 1 else 32)
        h = max(18, self.winfo_height() if self.winfo_height() > 1 else 22)
        bar_w = 3
        gap = 3
        total_w = self.NUM_BARS * bar_w + (self.NUM_BARS - 1) * gap
        x0 = (w - total_w) // 2
        base_y = h - 3
        max_h = h - 6
        idle_col = p.get('border_primary', '#343A40')

        for i, val in enumerate(self._bars):
            x = x0 + i * (bar_w + gap)
            bh = max(2, int(round(max_h * val)))
            col = self.PRIMARY_HEX if val > 0.03 else idle_col
            if val > 0.85:
                col = '#FACC15'
            self.create_rectangle(x, base_y - bh, x + bar_w, base_y, fill=col, outline='')
