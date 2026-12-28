"""TunVN — Centralized Single-Source-of-Truth Playback Controller & Master Audio Clock.
Eliminates Play/Pause icon desync, double-click play stalls, seek queue flooding,
and A/V drift across Preview, Timeline Playhead, Subtitles, and Audio Visualizer."""
from enum import Enum
import threading
import time


class PlaybackState(str, Enum):
    EMPTY = 'EMPTY'
    LOADING = 'LOADING'
    READY = 'READY'
    BUFFERING = 'BUFFERING'
    PLAYING = 'PLAYING'
    PAUSED = 'PAUSED'
    SEEKING = 'SEEKING'
    STOPPED = 'STOPPED'
    ENDED = 'ENDED'
    ERROR = 'ERROR'


class MasterPlaybackClock:
    """Single shared playback clock:
    - Prefers real Audio Device sample clock (latency-compensated) whenever audio is active.
    - Falls back cleanly to monotonic wall clock when video has no audio or is muted.
    - Never accumulates timer drift (`currentTime += 40ms` is forbidden)."""

    def __init__(self):
        self._lock = threading.Lock()
        self._anchor_ms = 0.0
        self._anchor_mono = time.monotonic()
        self._running = False
        self._rate = 1.0
        self._audio_clock_fn = None

    def set_audio_clock(self, fn):
        with self._lock:
            self._audio_clock_fn = fn

    def start(self, start_ms: float, rate: float = 1.0):
        with self._lock:
            self._anchor_ms = max(0.0, float(start_ms))
            self._anchor_mono = time.monotonic()
            self._rate = max(0.25, min(4.0, float(rate or 1.0)))
            self._running = True

    def pause(self) -> float:
        cur = self.now_ms()
        with self._lock:
            self._anchor_ms = cur
            self._anchor_mono = time.monotonic()
            self._running = False
        return cur

    def seek(self, ms: float):
        with self._lock:
            self._anchor_ms = max(0.0, float(ms))
            self._anchor_mono = time.monotonic()

    def set_rate(self, rate: float):
        cur = self.now_ms()
        with self._lock:
            self._anchor_ms = cur
            self._anchor_mono = time.monotonic()
            self._rate = max(0.25, min(4.0, float(rate or 1.0)))

    @property
    def rate(self) -> float:
        with self._lock:
            return self._rate

    @property
    def running(self) -> bool:
        with self._lock:
            return self._running

    def now_ms(self) -> float:
        with self._lock:
            running = self._running
            anchor_ms = self._anchor_ms
            anchor_mono = self._anchor_mono
            rate = self._rate
            aud_fn = self._audio_clock_fn
        if not running:
            return anchor_ms
        if aud_fn is not None and abs(rate - 1.0) < 0.01:
            try:
                ams = aud_fn()
                if ams is not None and ams >= 0.0:
                    return float(ams)
            except Exception:
                pass
        return anchor_ms + (time.monotonic() - anchor_mono) * 1000.0 * rate


class PlaybackController:
    """Single source of truth for TunVN Player state, commands, Seek Generation ID,
    and UI state listeners (Play/Pause button, shortcuts, Timeline, Audio Visualizer)."""

    def __init__(self, ui):
        self.ui = ui
        self.clock = MasterPlaybackClock()
        self._lock = threading.Lock()
        self._state = PlaybackState.EMPTY
        self._desired_playing = False
        self._session_id = 0
        self._seek_gen = 0
        self._last_error = ''
        self._listeners = []
        self._mute_preview = False
        self._playback_rate = 1.0
        # Real latency telemetry
        self.play_latencies_ms = []
        self.pause_latencies_ms = []
        self.seek_latencies_ms = []

    @property
    def state(self) -> PlaybackState:
        with self._lock:
            return self._state

    @property
    def is_playing(self) -> bool:
        with self._lock:
            return self._state in (PlaybackState.PLAYING, PlaybackState.BUFFERING)

    @property
    def desired_playing(self) -> bool:
        with self._lock:
            return self._desired_playing

    @property
    def session_id(self) -> int:
        with self._lock:
            return self._session_id

    @property
    def seek_gen(self) -> int:
        with self._lock:
            return self._seek_gen

    @property
    def playback_rate(self) -> float:
        with self._lock:
            return self._playback_rate

    @property
    def last_error(self) -> str:
        with self._lock:
            return self._last_error

    def add_listener(self, fn):
        if fn not in self._listeners:
            self._listeners.append(fn)

    def _set_state(self, new_state: PlaybackState, err_msg: str = ''):
        with self._lock:
            old = self._state
            self._state = new_state
            if err_msg:
                self._last_error = err_msg
            elif new_state != PlaybackState.ERROR:
                self._last_error = ''
        # Sync legacy boolean for any external module still reading ui.playing
        self.ui.playing = new_state in (PlaybackState.PLAYING, PlaybackState.BUFFERING)
        if old != new_state or new_state in (PlaybackState.PLAYING, PlaybackState.PAUSED, PlaybackState.ERROR):
            for fn in list(self._listeners):
                try:
                    fn(new_state, err_msg)
                except Exception:
                    pass

    def notify_media_loaded(self, has_file: bool):
        with self._lock:
            self._session_id += 1
            self._desired_playing = False
            self._playback_rate = 1.0
        self.clock.pause()
        self.clock.seek(0.0)
        self._set_state(PlaybackState.READY if has_file else PlaybackState.EMPTY)

    def reset_empty(self):
        """Safe full stop when closing or deleting Media (zero ghost audio or orphan decoder)."""
        with self._lock:
            self._session_id += 1
            self._seek_gen += 1
            self._desired_playing = False
            self._playback_rate = 1.0
        self.clock.pause()
        self.clock.seek(0.0)
        self.ui._halt_backend_pipeline()
        self._set_state(PlaybackState.EMPTY)

    def toggle_play_pause(self):
        """Unified entry point for Play/Pause button, Space, and K shortcuts."""
        if not self.ui.m.get('file'):
            self._set_state(PlaybackState.EMPTY)
            return
        cur = self.state
        if cur in (PlaybackState.PLAYING, PlaybackState.BUFFERING) or self.desired_playing:
            self.pause()
        else:
            self.play()

    def play(self):
        t0 = time.perf_counter()
        if not self.ui.m.get('file'):
            self._set_state(PlaybackState.EMPTY)
            return
        dur = max(1, int(self.ui.m.get('dur') or 0))
        if self.state == PlaybackState.ENDED or self.ui.at >= dur - 60:
            self.ui.at = 0
        with self._lock:
            self._session_id += 1
            self._desired_playing = True
            sid = self._session_id
            rate = self._playback_rate
        # Immediate UI state transition to PLAYING so button icon flips to Pause in < 5ms
        self.clock.start(self.ui.at, rate=rate)
        self._set_state(PlaybackState.PLAYING)
        self.ui._start_playback_pipeline(sid, self.ui.at, rate=rate)
        dt = (time.perf_counter() - t0) * 1000.0
        self.play_latencies_ms.append(dt)
        if len(self.play_latencies_ms) > 250:
            self.play_latencies_ms.pop(0)
        self.ui.perf_stats.last_play_response_ms = dt

    def pause(self, keep_frame=True):
        t0 = time.perf_counter()
        cur_ms = self.clock.pause()
        with self._lock:
            self._session_id += 1
            self._desired_playing = False
        dur = int(self.ui.m.get('dur') or 0)
        if dur > 0 and cur_ms > 0:
            self.ui.at = max(0, min(dur, int(round(cur_ms))))
        self.ui._halt_backend_pipeline()
        self._set_state(PlaybackState.PAUSED if self.ui.m.get('file') else PlaybackState.EMPTY)
        if hasattr(self.ui, 'form'):
            try:
                self.ui.form()
            except Exception:
                pass
        dt = (time.perf_counter() - t0) * 1000.0
        self.pause_latencies_ms.append(dt)
        if len(self.pause_latencies_ms) > 250:
            self.pause_latencies_ms.pop(0)
        self.ui.perf_stats.last_play_response_ms = dt

    def stop(self, reset_pos=False):
        with self._lock:
            self._session_id += 1
            self._desired_playing = False
        self.clock.pause()
        if reset_pos:
            self.ui.at = 0
            self.clock.seek(0.0)
        self.ui._halt_backend_pipeline()
        self._set_state(PlaybackState.STOPPED if self.ui.m.get('file') else PlaybackState.EMPTY)

    def mark_ended(self, sid: int):
        with self._lock:
            if sid != self._session_id:
                return
            self._desired_playing = False
        self.clock.pause()
        self.ui._halt_backend_pipeline()
        self._set_state(PlaybackState.ENDED)

    def mark_error(self, sid: int, err_msg: str):
        with self._lock:
            if sid != self._session_id:
                return
            self._desired_playing = False
        self.clock.pause()
        self.ui._halt_backend_pipeline()
        self._set_state(PlaybackState.ERROR, err_msg)

    def seek(self, ms: float, scrubbing: bool = False):
        """Seek with Seek Generation ID:
        - Instant UI Playhead & timecode update (< 5 ms).
        - Drops superseded seek requests.
        - Preserves Playing vs Paused intent when scrubbing finishes."""
        t0 = time.perf_counter()
        if not self.ui.m.get('file'):
            return
        dur = max(0, int(self.ui.m.get('dur') or 0))
        target = max(0, min(dur, int(round(ms))))
        with self._lock:
            self._seek_gen += 1
            was_playing = self._desired_playing
            gen = self._seek_gen
        self.ui.at = target
        self.clock.seek(target)
        # Instant Playhead + Timecode + Active Subtitle highlight (ZERO full Timeline redraw!)
        self.ui.head()
        if hasattr(self.ui, '_update_live_timecode'):
            self.ui._update_live_timecode(target)
        if hasattr(self.ui, '_update_active_timeline_highlights'):
            self.ui._update_active_timeline_highlights(target, is_playing=was_playing and not scrubbing)

        if scrubbing:
            if self.is_playing:
                self.ui._halt_backend_pipeline()
                self._set_state(PlaybackState.SEEKING)
            self.ui._schedule_scrub_frame(gen, target)
        else:
            if was_playing:
                self.play()
            else:
                self._set_state(PlaybackState.PAUSED)
                self.ui._schedule_single_frame(gen, target)
        dt = (time.perf_counter() - t0) * 1000.0
        self.seek_latencies_ms.append(dt)
        if len(self.seek_latencies_ms) > 250:
            self.seek_latencies_ms.pop(0)
        self.ui.perf_stats.last_seek_response_ms = dt

    def step_frames(self, delta_frames: int):
        fps = max(1.0, float(self.ui.m.get('fps') or 30.0))
        if self.is_playing:
            self.pause()
        self.seek(self.ui.at + delta_frames * (1000.0 / fps), scrubbing=False)

    def shuttle_forward(self):
        """L key: play or cycle forward speed 1.0x -> 1.5x -> 2.0x -> 1.0x."""
        if not self.is_playing:
            self._playback_rate = 1.0
            self.play()
            return
        nxt = {1.0: 1.5, 1.5: 2.0}.get(round(self._playback_rate, 1), 1.0)
        self._playback_rate = nxt
        self.clock.set_rate(nxt)
        self.play()
        if hasattr(self.ui, 'status'):
            self.ui.status(f'Tốc độ phát: {nxt:g}×')

    def shuttle_back(self):
        """J key: step back 2 seconds cleanly."""
        self.seek(self.ui.at - 2000, scrubbing=False)

    def toggle_mute_preview(self):
        """M key: toggle master preview mute instantly without stopping video."""
        self._mute_preview = not self._mute_preview
        if hasattr(self.ui, 'audio_mixer_engine'):
            self.ui.audio_mixer_engine.master_mute = self._mute_preview
        if hasattr(self.ui, 'status'):
            self.ui.status('Đã tắt âm Preview (M)' if self._mute_preview else 'Đã bật âm Preview (M)')
        return self._mute_preview
