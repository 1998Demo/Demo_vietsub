"""TunVN Timeline Context Menu & Unified Clip Action Engine.
Implements all 21 Video Clip right-click actions, Compound Clips, Speed (0.5x..2.0x),
Freeze Frame 3.000s, Detach Audio, Per-Clip Mute, Timeline Clipboard, and real
Segment AI / Audio Export dialogs wired into Studio's Undo/Redo & ThemeManager."""
from copy import deepcopy
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import time
import tkinter as tk
from tkinter import filedialog as fd, messagebox as mb, simpledialog, ttk

import studio_core as C
from studio_core import L, E, TRACKS, TEXT, clip, subtitles

SPEED_OPTIONS = (
    (0.5, 'Tốc độ 0.5×'),
    (1.0, 'Tốc độ 1.0× (Chuẩn)'),
    (1.5, 'Tốc độ 1.5×'),
    (2.0, 'Tốc độ 2.0×'),
)

FREEZE_DIR = Path.home() / '.dm_editor' / 'freeze'
DETACH_DIR = Path.home() / '.dm_editor' / 'detached_audio'
MODELS_ROOT = Path(__file__).resolve().parent / 'models'


def _overlap(a1, b1, a2, b2):
    return a1 < b2 and a2 < b1


def _has_collision(m, track_k, a, b, ignore_ids=()):
    ign = set(ignore_ids)
    for c in m.get('clips', []):
        if c['k'] == track_k and c['id'] not in ign:
            if _overlap(a, b, c['a'], c['b']):
                return c
    return None


def _next_free_slot(m, track_k, start_ms, dur_ms, ignore_ids=()):
    ign = set(ignore_ids)
    others = sorted(
        [c for c in m.get('clips', []) if c['k'] == track_k and c['id'] not in ign],
        key=lambda x: x['a'],
    )
    pos = max(0, int(start_ms))
    for c in others:
        if pos + dur_ms <= c['a']:
            return pos
        if pos < c['b']:
            pos = c['b']
    return pos


def _linked_audio_for_video(m, vclip):
    """Find A2 audio clip paired with or overlapping this V1 clip."""
    if vclip.get('pair'):
        found = [c for c in m['clips'] if c['k'] == 'A2' and c.get('pair') == vclip['pair']]
        if found:
            return found
    return [
        c for c in m['clips']
        if c['k'] == 'A2' and _overlap(c['a'], c['b'], vclip['a'], vclip['b'])
    ]


def _discover_stt_models():
    out = []
    for sub in ('stt_whisper', 'stt_funasr'):
        root = MODELS_ROOT / sub
        if not root.is_dir():
            continue
        for item in sorted(root.iterdir()):
            if item.is_dir():
                out.append((f'{sub}/{item.name}', str(item)))
    return out


def _discover_audio_sep_models():
    out = []
    for sub in ('Demucs', 'MDX-Net', 'audio_sep', 'RoFormer', 'MDX23C', 'MelBand'):
        root = MODELS_ROOT / sub
        if not root.is_dir():
            continue
        for item in sorted(root.rglob('*')):
            if item.is_file() and item.suffix.lower() in ('.onnx', '.ckpt', '.th', '.pt', '.pth', '.yaml'):
                out.append((f'{sub}/{item.name}', str(item)))
    return out


class TimelineActionEngine:
    """Single source of truth for Timeline clip actions (Context Menu + Shortcuts)."""

    def __init__(self, ui):
        self.ui = ui
        self.clipboard = []  # list of deep-copied clip dicts
        self._revision = 0

    def bump_revision(self):
        self._revision += 1
        return self._revision

    @property
    def revision(self):
        return self._revision

    def session_token(self, clip_id=''):
        return (self.ui.m.get('file', ''), clip_id, self._revision)

    def is_valid_token(self, token):
        f, cid, _rev = token
        if self.ui.m.get('file', '') != f:
            return False
        if cid and not any(c['id'] == cid for c in self.ui.m.get('clips', [])):
            return False
        return True

    def _selected_clips(self):
        ids = self.ui.ids
        return [c for c in self.ui.m.get('clips', []) if c['id'] in ids]

    def _editable_clips(self):
        locked = set(self.ui.m.get('locked', []))
        return [c for c in self._selected_clips() if c['k'] not in locked]

    def _ensure_dur(self, end_ms):
        if end_ms > self.ui.m.get('dur', 0):
            self.ui.m['dur'] = int(end_ms)

    def clip_has_audio(self, c):
        if not c:
            return False
        if c['k'].startswith('A'):
            return True
        if c.get('freeze'):
            return False
        return bool(self.ui.m.get('audio') or _linked_audio_for_video(self.ui.m, c))

    # ── 05. COPY (Ctrl+C) ────────────────────────────────────────────────
    def copy_selected(self):
        sel = self._selected_clips()
        if not sel:
            self.ui.status('Chưa chọn clip để sao chép')
            return False
        base_a = min(c['a'] for c in sel)
        copied = []
        for c in sel:
            d = deepcopy(c)
            d['_rel_a'] = c['a'] - base_a
            copied.append(d)
        self.clipboard = copied
        self.ui.status(f'Đã sao chép {len(copied)} clip vào Clipboard')
        return True

    # ── 06. PASTE AT PLAYHEAD (Ctrl+V) ───────────────────────────────────
    def paste_at_playhead(self, interactive=True):
        if not self.clipboard:
            self.ui.status('Clipboard đang trống')
            return []
        m = self.ui.m
        locked = set(m.get('locked', []))
        at = max(0, int(self.ui.at))

        # Check track locks
        locked_tracks = sorted({c['k'] for c in self.clipboard if c['k'] in locked})
        if locked_tracks:
            msg = f"Track {', '.join(locked_tracks)} đang bị khóa. Mở khóa trước khi dán."
            self.ui.status(msg)
            if interactive:
                mb.showwarning('Track đang khóa', msg, parent=self.ui.r)
            return []

        # Check collisions & resolve cleanly without overwriting
        pair_map = {}
        new_clips = []
        for src in self.clipboard:
            dur = max(40, int(src['b'] - src['a']))
            target_a = at + int(src.get('_rel_a', 0))
            target_b = target_a + dur
            if _has_collision(m, src['k'], target_a, target_b):
                target_a = _next_free_slot(m, src['k'], target_a, dur)
                target_b = target_a + dur
            d = deepcopy(src)
            d.pop('_rel_a', None)
            d['id'] = C.uid()
            if d.get('pair'):
                d['pair'] = pair_map.setdefault(d['pair'], C.uid())
            d['a'] = target_a
            d['b'] = target_b
            new_clips.append(d)

        self.ui.mark()
        for nc in new_clips:
            m['clips'].append(nc)
            self._ensure_dur(nc['b'])
        self.bump_revision()
        self.ui.ids = {nc['id'] for nc in new_clips}
        self.ui.sel = new_clips[0]['id']
        self.ui.update()
        self.ui.status(f'Đã dán {len(new_clips)} clip tại {E.stamp(at)}')
        return new_clips

    # ── 07. SPLIT AT PLAYHEAD (Ctrl+B) ───────────────────────────────────
    def can_split(self, target_clip=None):
        at = int(self.ui.at)
        locked = set(self.ui.m.get('locked', []))
        targets = [target_clip] if target_clip else self._editable_clips()
        return any(
            c and c['k'] not in locked and (c['a'] + 20) < at < (c['b'] - 20)
            for c in targets
        )

    def split_at_playhead(self, target_clip=None):
        at = int(self.ui.at)
        m = self.ui.m
        locked = set(m.get('locked', []))
        base_targets = [target_clip] if target_clip else self._editable_clips()
        targets = [c for c in base_targets if c and c['k'] not in locked and (c['a'] + 20) < at < (c['b'] - 20)]
        if not targets:
            self.ui.status('Đặt Playhead vào giữa clip để tách')
            return []

        # Include linked audio if Link is enabled
        if self.ui.link:
            extra = []
            for c in targets:
                if c['k'] == 'V1':
                    for ac in _linked_audio_for_video(m, c):
                        if ac['k'] not in locked and ac not in targets and ac not in extra:
                            if (ac['a'] + 20) < at < (ac['b'] - 20):
                                extra.append(ac)
            targets.extend(extra)

        self.ui.mark()
        pairs = {}
        created = []
        for c in targets:
            spd = max(0.25, min(4.0, float(c.get('speed', 1.0))))
            orig_b = c['b']
            d = deepcopy(c)
            d['id'] = C.uid()
            if c.get('pair'):
                d['pair'] = pairs.setdefault(c['pair'], C.uid())
            else:
                d['pair'] = C.uid()
            d['a'] = at
            d['b'] = orig_b
            d['offset'] = max(0, int(c.get('offset', 0)) + round((at - c['a']) * spd))
            # Update per-half source durations cleanly
            c['b'] = at
            c['src_dur'] = max(40, round((c['b'] - c['a']) * spd))
            d['src_dur'] = max(40, round((d['b'] - d['a']) * spd))
            m['clips'].append(d)
            created.append(d)
        self.bump_revision()
        self.ui.update()
        self.ui.status(f'Đã tách {len(created)} clip tại {E.stamp(at)}')
        return created

    # ── 08. DUPLICATE CLIP (Ctrl+D) ──────────────────────────────────────
    def duplicate_clip(self, target_clip=None):
        m = self.ui.m
        locked = set(m.get('locked', []))
        targets = [target_clip] if (target_clip and target_clip['k'] not in locked) else self._editable_clips()
        if not targets:
            self.ui.status('Không có clip mở khóa để nhân đôi')
            return []

        self.ui.mark()
        created = []
        pair_map = {}
        for c in targets:
            dur = max(40, int(c['b'] - c['a']))
            start_a = c['b']
            if _has_collision(m, c['k'], start_a, start_a + dur):
                start_a = _next_free_slot(m, c['k'], start_a, dur)
            d = deepcopy(c)
            d['id'] = C.uid()
            d['pair'] = pair_map.setdefault(c['pair'], C.uid()) if c.get('pair') else C.uid()
            d['a'] = start_a
            d['b'] = start_a + dur
            m['clips'].append(d)
            self._ensure_dur(d['b'])
            created.append(d)
        self.bump_revision()
        self.ui.ids = {x['id'] for x in created}
        self.ui.sel = created[0]['id']
        self.ui.update()
        self.ui.status(f'Đã nhân đôi {len(created)} clip')
        return created

    # ── 09. COMPOUND CLIP (CREATE / OPEN / RENAME / UNCOMPOUND) ──────────
    def can_create_compound(self):
        return len(self._editable_clips()) >= 2

    def create_compound(self, name=None):
        sel = self._editable_clips()
        if len(sel) < 2:
            self.ui.status('Chọn từ 2 clip trở lên để tạo Compound Clip')
            return None
        a0 = min(c['a'] for c in sel)
        b0 = max(c['b'] for c in sel)
        primary_track = 'V1' if any(c['k'] == 'V1' for c in sel) else sel[0]['k']
        label = name or f'Compound ({len(sel)} clip)'

        children = []
        for c in sel:
            ch = deepcopy(c)
            ch['_rel_a'] = c['a'] - a0
            children.append(ch)

        comp = clip(
            primary_track, a0, b0, label,
            compound=True,
            children=children,
            file=sel[0].get('file', self.ui.m.get('file', '')),
            offset=sel[0].get('offset', 0),
        )
        self.ui.mark()
        for c in sel:
            if c in self.ui.m['clips']:
                self.ui.m['clips'].remove(c)
        self.ui.m['clips'].append(comp)
        self.bump_revision()
        self.ui.ids = {comp['id']}
        self.ui.sel = comp['id']
        self.ui.update()
        self.ui.status(f'Đã tạo {label}')
        return comp

    def uncompound(self, comp_clip):
        if not comp_clip or not comp_clip.get('compound'):
            return []
        children = comp_clip.get('children', [])
        if not children:
            return []
        self.ui.mark()
        if comp_clip in self.ui.m['clips']:
            self.ui.m['clips'].remove(comp_clip)
        restored = []
        base_a = comp_clip['a']
        for ch in children:
            item = deepcopy(ch)
            dur = max(40, int(item['b'] - item['a']))
            rel = int(item.pop('_rel_a', 0))
            item['a'] = base_a + rel
            item['b'] = item['a'] + dur
            self.ui.m['clips'].append(item)
            restored.append(item)
        self.bump_revision()
        self.ui.ids = {x['id'] for x in restored}
        self.ui.sel = restored[0]['id']
        self.ui.update()
        self.ui.status(f'Đã tách Compound Clip thành {len(restored)} clip')
        return restored

    def rename_compound(self, comp_clip, new_name=None):
        if not comp_clip or not comp_clip.get('compound'):
            return False
        if new_name is None:
            new_name = simpledialog.askstring(
                'Đổi tên Compound Clip', 'Tên Compound Clip:',
                initialvalue=comp_clip.get('text', 'Compound Clip'), parent=self.ui.r,
            )
        if not new_name or not new_name.strip():
            return False
        self.ui.mark()
        comp_clip['text'] = new_name.strip()
        self.ui.update()
        self.ui.status('Đã đổi tên Compound Clip: ' + comp_clip['text'])
        return True

    def open_compound_dialog(self, comp_clip):
        if not comp_clip or not comp_clip.get('compound'):
            return
        p = self.ui.tm.colors
        win = tk.Toplevel(self.ui.r, bg=p['modal_bg'])
        win.title(f"Chỉnh sửa Compound Clip • {comp_clip.get('text', '')}")
        win.transient(self.ui.r)
        win.geometry('520x360')
        self.ui.tm.register(win, bg='modal_bg')
        self.ui.tm.track_window(win)

        tk.Label(win, text=comp_clip.get('text', 'Compound Clip'), bg=p['modal_bg'], fg=p['text_primary'],
                 font=('Segoe UI Semibold', -13)).pack(anchor='w', padx=14, pady=(12, 4))
        tk.Label(win, text=f"Phạm vi: {E.stamp(comp_clip['a'])} → {E.stamp(comp_clip['b'])} • {len(comp_clip.get('children', []))} thành phần",
                 bg=p['modal_bg'], fg=p['text_muted'], font=('Segoe UI', -10)).pack(anchor='w', padx=14, pady=(0, 8))

        lb = tk.Listbox(win, bg=p['input_bg'], fg=p['text_primary'], selectbackground=p['accent'],
                        selectforeground=p['active_button_text'], bd=0, highlightthickness=1,
                        highlightbackground=p['border_secondary'])
        lb.pack(fill='both', expand=True, padx=14, pady=4)
        for ch in comp_clip.get('children', []):
            lb.insert('end', f"[{ch['k']}]  {E.stamp(ch['a'])}–{E.stamp(ch['b'])}  •  {ch.get('text', '')}")

        foot = tk.Frame(win, bg=p['modal_bg'])
        foot.pack(fill='x', padx=14, pady=12)
        tk.Button(foot, text='Đổi tên', command=lambda: (self.rename_compound(comp_clip), win.destroy()),
                  bg=p['card_bg'], fg=p['text_primary'], bd=0, padx=10, pady=5, cursor='hand2').pack(side='left')
        tk.Button(foot, text='Tách Compound (Uncompound)', command=lambda: (self.uncompound(comp_clip), win.destroy()),
                  bg=p['accent'], fg=p['active_button_text'], bd=0, padx=10, pady=5, cursor='hand2').pack(side='left', padx=8)
        tk.Button(foot, text='Đóng', command=win.destroy,
                  bg=p['card_bg'], fg=p['text_primary'], bd=0, padx=10, pady=5, cursor='hand2').pack(side='right')

    # ── 10. MUTE / UNMUTE CLIP ───────────────────────────────────────────
    def toggle_mute_clip(self, target_clip):
        if not target_clip or not self.clip_has_audio(target_clip):
            self.ui.status('Clip không có luồng âm thanh')
            return False
        if target_clip['k'] in self.ui.m.get('locked', []):
            self.ui.status('Track đang khóa')
            return False
        self.ui.mark()
        new_state = not bool(target_clip.get('muted', False))
        target_clip['muted'] = new_state
        if target_clip['k'] == 'V1':
            for ac in _linked_audio_for_video(self.ui.m, target_clip):
                if ac['a'] >= target_clip['a'] - 5 and ac['b'] <= target_clip['b'] + 5:
                    ac['muted'] = new_state
        self.bump_revision()
        self.ui.update()
        self.ui.status('Đã tắt tiếng clip' if new_state else 'Đã bật tiếng clip')
        return True

    # ── 11. DETACH AUDIO TO SEPARATE TRACK ───────────────────────────────
    def detach_audio(self, target_clip):
        if not target_clip or target_clip['k'] != 'V1' or not self.clip_has_audio(target_clip):
            self.ui.status('Clip video không có âm thanh để tách')
            return None
        if target_clip['k'] in self.ui.m.get('locked', []) or 'A2' in self.ui.m.get('locked', []):
            self.ui.status('Track Video hoặc Audio đang bị khóa')
            return None

        m = self.ui.m
        src_file = target_clip.get('file') or m['file']
        spd = max(0.25, min(4.0, float(target_clip.get('speed', 1.0))))
        off_s = max(0.0, (float(target_clip.get('offset', 0)) + float(target_clip.get('audio_offset', 0))) / 1000.0)
        tl_dur_s = max(0.05, (target_clip['b'] - target_clip['a']) / 1000.0)
        src_dur_s = tl_dur_s * spd

        DETACH_DIR.mkdir(parents=True, exist_ok=True)
        out_wav = DETACH_DIR / f"detach_{C.uid()}.wav"
        cmd = C.base() + [
            '-ss', f'{off_s:.3f}', '-t', f'{src_dur_s:.3f}', '-i', src_file,
            '-vn', '-acodec', 'pcm_s16le', '-ar', '44100', '-ac', '2', '-y', str(out_wav),
        ]
        L.run(cmd)
        if not out_wav.is_file() or out_wav.stat().st_size < 100:
            raise ValueError('Không trích xuất được luồng âm thanh từ clip')

        dest_track = 'A3' if _has_collision(m, 'A2', target_clip['a'], target_clip['b']) else 'A2'
        pair_id = target_clip.get('pair') or C.uid()

        self.ui.mark()
        target_clip['pair'] = pair_id
        target_clip['muted'] = True
        target_clip['audio_detached'] = True
        for ac in _linked_audio_for_video(m, target_clip):
            ac['muted'] = True

        new_audio = clip(
            dest_track, target_clip['a'], target_clip['b'],
            f"Audio • {Path(src_file).stem}",
            file=str(out_wav.resolve()),
            offset=0,
            speed=spd,
            vol=target_clip.get('vol', 100),
            fadein=target_clip.get('fadein', 0),
            fadeout=target_clip.get('fadeout', 0),
            muted=False,
            pair=pair_id,
            detached_from=target_clip['id'],
        )
        m['clips'].append(new_audio)
        if dest_track in m.get('hidden', []):
            m['hidden'].remove(dest_track)
        self.bump_revision()
        self.ui.peaks(str(out_wav.resolve()))
        self.ui.ids = {new_audio['id']}
        self.ui.sel = new_audio['id']
        self.ui.update()
        self.ui.status(f'Đã tách Audio sang {dest_track} (đã tắt âm nhúng trên V1)')
        return new_audio

    def reattach_audio(self, target_clip):
        """Re-attach previously detached embedded audio back into V1 clip."""
        if not target_clip or target_clip['k'] != 'V1' or not target_clip.get('audio_detached'):
            return False
        m = self.ui.m
        self.ui.mark()
        detached = [c for c in m['clips'] if c.get('detached_from') == target_clip['id']]
        for ac in detached:
            if ac in m['clips']:
                m['clips'].remove(ac)
        target_clip['audio_detached'] = False
        target_clip['muted'] = False
        self.bump_revision()
        self.ui.update()
        self.ui.status('Đã gắn lại Audio gốc vào clip V1')
        return True

    def reset_audio_sync(self, target_clip):
        if not target_clip:
            return False
        self.ui.mark()
        target_clip['audio_offset'] = 0
        target_clip['vol'] = 100
        target_clip['fadein'] = 0
        target_clip['fadeout'] = 0
        self.bump_revision()
        self.ui.update()
        self.ui.status('Đã đặt lại đồng bộ âm thanh gốc')
        return True

    # ── 12. FREEZE FRAME 3.000s AT PLAYHEAD ──────────────────────────────
    def can_freeze(self, target_clip):
        if not target_clip or target_clip['k'] != 'V1':
            return False
        if target_clip['k'] in self.ui.m.get('locked', []):
            return False
        at = int(self.ui.at)
        return target_clip['a'] <= at < target_clip['b']

    def create_freeze_frame(self, target_clip, duration_ms=3000):
        if not self.can_freeze(target_clip):
            self.ui.status('Đặt Playhead bên trong clip video để tạo khung đóng băng')
            return None
        m = self.ui.m
        at = int(self.ui.at)
        spd = max(0.25, min(4.0, float(target_clip.get('speed', 1.0))))
        src_ms = max(0, int(target_clip.get('offset', 0)) + round((at - target_clip['a']) * spd))
        src_file = target_clip.get('file') or m['file']

        FREEZE_DIR.mkdir(parents=True, exist_ok=True)
        out_png = FREEZE_DIR / f"freeze_{C.uid()}.png"
        L.run(C.base() + ['-ss', f'{src_ms / 1000.0:.3f}', '-i', src_file, '-frames:v', '1', '-y', str(out_png)])
        if not out_png.is_file():
            raise ValueError('Không trích xuất được khung hình tại vị trí Playhead')

        self.ui.mark()
        dur = int(duration_ms)
        orig_b = target_clip['b']
        has_left = (at - target_clip['a']) > 20
        has_right = (orig_b - at) > 20

        # Shift any downstream V1 clips after orig_b by +dur so nothing is overwritten
        for c in m['clips']:
            if c['k'] == 'V1' and c is not target_clip and c['a'] >= orig_b:
                c['a'] += dur
                c['b'] += dur

        if has_left and has_right:
            right = deepcopy(target_clip)
            right['id'] = C.uid()
            right['pair'] = C.uid()
            right['a'] = at + dur
            right['b'] = orig_b + dur
            right['offset'] = src_ms
            target_clip['b'] = at
            m['clips'].append(right)
            freeze_a = at
        elif has_left:
            freeze_a = orig_b
        else:
            target_clip['a'] += dur
            target_clip['b'] += dur
            freeze_a = at

        fclip = clip(
            'V1', freeze_a, freeze_a + dur,
            f'Đóng băng {dur / 1000:.1f}s',
            freeze=True,
            freeze_img=str(out_png.resolve()),
            file=src_file,
            muted=True,
            speed=1.0,
        )
        m['clips'].append(fclip)
        self._ensure_dur(max(c['b'] for c in m['clips']))
        self.bump_revision()
        self.ui.ids = {fclip['id']}
        self.ui.sel = fclip['id']
        self.ui.update()
        self.ui.status(f'Đã tạo khung đóng băng {dur / 1000:.1f}s tại {E.stamp(at)}')
        return fclip

    # ── 13. VIDEO SPEED SYSTEM (0.5x / 1.0x / 1.5x / 2.0x) ──────────────
    def set_speed(self, target_clip, new_speed, interactive=True):
        if not target_clip or target_clip['k'] in self.ui.m.get('locked', []):
            self.ui.status('Track đang khóa')
            return False
        m = self.ui.m
        new_spd = max(0.25, min(4.0, float(new_speed)))
        old_spd = max(0.25, min(4.0, float(target_clip.get('speed', 1.0))))
        src_dur = int(target_clip.get('src_dur') or round((target_clip['b'] - target_clip['a']) * old_spd))
        new_tl_dur = max(40, round(src_dur / new_spd))
        new_b = target_clip['a'] + new_tl_dur

        # Collision check when clip expands
        coll = _has_collision(m, target_clip['k'], target_clip['a'], new_b, ignore_ids=(target_clip['id'],))
        if coll is not None:
            msg = f"Đổi tốc độ {new_spd}× làm clip dài tới {E.stamp(new_b)}, chạm clip kế tiếp ({E.stamp(coll['a'])}). Dịch chuyển clip phía sau?"
            if interactive and not mb.askyesno('Kiểm tra va chạm Timeline', msg, parent=self.ui.r):
                return False
            shift = new_b - coll['a']
            self.ui.mark()
            for c in m['clips']:
                if c['k'] == target_clip['k'] and c is not target_clip and c['a'] >= coll['a']:
                    c['a'] += shift
                    c['b'] += shift
        else:
            self.ui.mark()

        target_clip['src_dur'] = src_dur
        target_clip['speed'] = new_spd
        target_clip['b'] = new_b

        # Keep linked audio synchronized in speed and duration
        if target_clip['k'] == 'V1':
            for ac in _linked_audio_for_video(m, target_clip):
                if ac['k'] not in m.get('locked', []):
                    ac['src_dur'] = int(ac.get('src_dur') or round((ac['b'] - ac['a']) * float(ac.get('speed', 1.0))))
                    ac['speed'] = new_spd
                    ac['b'] = ac['a'] + max(40, round(ac['src_dur'] / new_spd))

        self._ensure_dur(max(c['b'] for c in m['clips']))
        self.bump_revision()
        self.ui.update()
        self.ui.status(f'Tốc độ clip: {new_spd}×  •  Thời lượng {E.stamp(new_tl_dur)}')
        return True

    # ── 14. BATCH SELECTION ──────────────────────────────────────────────
    def select_all_on_track(self, track_k):
        locked = set(self.ui.m.get('locked', []))
        if track_k in locked:
            self.ui.status(f'Track {track_k} đang khóa')
            return []
        items = [c for c in self.ui.m.get('clips', []) if c['k'] == track_k]
        self.ui.ids = {c['id'] for c in items}
        self.ui.sel = items[0]['id'] if items else None
        self.ui.draw()
        self.ui.inspector()
        self.ui.status(f'Đã chọn {len(items)} clip trên track {track_k}')
        return items

    def select_all_timeline(self):
        locked = set(self.ui.m.get('locked', []))
        items = [c for c in self.ui.m.get('clips', []) if c['k'] not in locked]
        self.ui.ids = {c['id'] for c in items}
        self.ui.sel = items[0]['id'] if items else None
        self.ui.draw()
        self.ui.inspector()
        self.ui.status(f'Đã chọn toàn bộ {len(items)} clip trên Timeline')
        return items

    # ── 15. SEGMENT STT DIALOG ───────────────────────────────────────────
    def open_stt_dialog(self, target_clip):
        import stt_studio
        return stt_studio.open_manual_stt(self.ui, target_clip=target_clip)

    # ── 16. SPEAKER / GENDER ANALYSIS DIALOG ─────────────────────────────
    def open_speaker_dialog(self, target_clip):
        if not target_clip:
            return
        p = self.ui.tm.colors
        cues = [
            c for c in self.ui.m.get('clips', [])
            if c['k'] in ('S1', 'S2') and _overlap(c['a'], c['b'], target_clip['a'], target_clip['b'])
        ]
        cues.sort(key=lambda x: x['a'])

        win = tk.Toplevel(self.ui.r, bg=p['modal_bg'])
        win.title('Phân tách Nam/Nữ & Người nói — TunVN')
        win.transient(self.ui.r)
        win.geometry('660x440')
        self.ui.tm.register(win, bg='modal_bg')
        self.ui.tm.track_window(win)

        f = tk.Frame(win, bg=p['modal_bg'], padx=14, pady=12)
        f.pack(fill='both', expand=True)
        tk.Label(f, text='Phân tích người nói theo Segment (F0 Acoustic Pitch)', bg=p['modal_bg'], fg=p['text_primary'],
                 font=('Segoe UI Semibold', -13)).pack(anchor='w')
        tk.Label(f, text=f"Segment: {E.stamp(target_clip['a'])} → {E.stamp(target_clip['b'])} • {len(cues)} câu thoại • Phân loại Nam/Nữ là dự kiến, cho sửa thủ công.",
                 bg=p['modal_bg'], fg=p['text_muted'], font=('Segoe UI', -10)).pack(anchor='w', pady=(2, 8))

        cols = ('role', 'time', 'text', 'gender', 'conf')
        tree = ttk.Treeview(f, columns=cols, show='headings', height=11)
        for cid, title, w in [('role', 'Nhân vật', 75), ('time', 'Thời gian', 110), ('text', 'Nội dung', 230), ('gender', 'Nhãn giọng', 110), ('conf', 'Độ tin cậy', 75)]:
            tree.heading(cid, text=title)
            tree.column(cid, width=w)
        tree.pack(fill='both', expand=True, pady=4)

        results = []

        def populate():
            tree.delete(*tree.get_children())
            for idx, item in enumerate(results):
                c = item['clip']
                tree.insert('', 'end', iid=str(idx), values=(
                    item['role'], f"{E.stamp(c['a'])}–{E.stamp(c['b'])}", c.get('text', '')[:40], item['gender'], item['conf']
                ))

        for c in cues:
            results.append({'clip': c, 'role': c.get('role', 'NV1'), 'gender': 'Chưa phân tích', 'conf': '—'})
        populate()

        status_lbl = tk.Label(f, text='Nhấn "Phân tích giọng" để đo cao độ F0 thực tế của từng câu thoại.',
                              bg=p['modal_bg'], fg=p['text_muted'])
        status_lbl.pack(anchor='w', pady=4)

        def run_analyze():
            if not cues:
                status_lbl.config(text='Chưa có câu phụ đề (S1/S2) trong segment để phân vai.', fg=p['status_warn'])
                return
            btn_an.config(state='disabled')
            status_lbl.config(text='Đang phân tích phổ cao độ F0 từ âm thanh segment…')

            def work():
                try:
                    import numpy as np
                    import soundfile as sf
                except ImportError:
                    return None, 'Thiếu numpy/soundfile để phân tích âm thanh.'
                try:
                    src = target_clip.get('file') or self.ui.m['file']
                    spd = max(0.25, min(4.0, float(target_clip.get('speed', 1.0))))
                    off_s = max(0.0, float(target_clip.get('offset', 0)) / 1000.0)
                    src_dur_s = max(0.1, (target_clip['b'] - target_clip['a']) / 1000.0 * spd)
                    with tempfile.TemporaryDirectory() as td:
                        wav_p = Path(td, 'seg.wav')
                        L.run(C.base() + ['-ss', f'{off_s:.3f}', '-t', f'{src_dur_s:.3f}', '-i', src,
                                          '-vn', '-ac', '1', '-ar', '16000', '-y', str(wav_p)])
                        y, sr = sf.read(str(wav_p), dtype='float32')
                    out = []
                    for item in results:
                        c = item['clip']
                        s0 = max(0, int(((c['a'] - target_clip['a']) / 1000.0 * spd) * sr))
                        s1 = min(len(y), int(((c['b'] - target_clip['a']) / 1000.0 * spd) * sr))
                        seg = y[s0:s1]
                        if len(seg) < sr * 0.08 or float(np.sqrt(np.mean(seg ** 2))) < 0.005:
                            out.append(('NV1', 'Không rõ', '0%'))
                            continue
                        # Autocorrelation F0 estimate in human speech band 75..320 Hz
                        frame = seg[:min(len(seg), sr)]
                        frame = frame - np.mean(frame)
                        corr = np.correlate(frame, frame, mode='full')[len(frame) - 1:]
                        lo, hi = int(sr / 320), int(sr / 75)
                        if hi >= len(corr):
                            out.append(('NV1', 'Không rõ', '0%'))
                            continue
                        peak_i = lo + int(np.argmax(corr[lo:hi]))
                        f0 = sr / max(1, peak_i)
                        conf = min(98, max(35, int(100 * corr[peak_i] / max(1e-9, corr[0]))))
                        if f0 < 155:
                            out.append(('NV1', f'Nam dự kiến ({f0:.0f}Hz)', f'{conf}%'))
                        elif f0 > 180:
                            out.append(('NV2', f'Nữ dự kiến ({f0:.0f}Hz)', f'{conf}%'))
                        else:
                            out.append(('NV3', f'Không rõ ({f0:.0f}Hz)', f'{conf}%'))
                    return out, ''
                except Exception as exc:
                    return None, str(exc)

            def done(res):
                btn_an.config(state='normal')
                data, err = res
                if err:
                    status_lbl.config(text='Lỗi: ' + err, fg=p['status_err'])
                    return
                for item, (rl, gd, cf) in zip(results, data):
                    item['role'] = rl
                    item['gender'] = gd
                    item['conf'] = cf
                populate()
                status_lbl.config(text='Đã phân tích xong — bạn có thể chọn dòng để sửa vai rồi nhấn Áp dụng.', fg=p['status_ok'])

            threading.Thread(target=lambda: self.ui.q.put(lambda r=work(): done(r)), daemon=True).start()

        def edit_selected_role():
            sel = tree.selection()
            if not sel:
                return
            nv = simpledialog.askstring('Gán vai nhân vật', 'Tên vai (VD: NV1, NV2, Nam chính):', parent=win)
            if not nv or not nv.strip():
                return
            for iid in sel:
                results[int(iid)]['role'] = nv.strip()
            populate()

        def apply_roles():
            self.ui.mark()
            for item in results:
                item['clip']['role'] = item['role']
            self.ui.update()
            self.ui.status(f'Đã cập nhật nhãn nhân vật cho {len(results)} câu')
            win.destroy()

        foot = tk.Frame(f, bg=p['modal_bg'])
        foot.pack(fill='x', pady=(8, 0))
        btn_an = tk.Button(foot, text='Phân tích giọng', command=run_analyze,
                           bg=p['accent'], fg=p['active_button_text'], bd=0, padx=10, pady=5, cursor='hand2')
        btn_an.pack(side='left')
        tk.Button(foot, text='Sửa / Gộp vai chọn', command=edit_selected_role,
                  bg=p['card_bg'], fg=p['text_primary'], bd=0, padx=10, pady=5, cursor='hand2').pack(side='left', padx=6)
        tk.Button(foot, text='Áp dụng vào Timeline', command=apply_roles,
                  bg=p['accent'], fg=p['active_button_text'], bd=0, padx=10, pady=5, cursor='hand2').pack(side='right')
        tk.Button(foot, text='Đóng', command=win.destroy,
                  bg=p['card_bg'], fg=p['text_primary'], bd=0, padx=10, pady=5, cursor='hand2').pack(side='right', padx=6)

    # ── 17. CLEAR AI SUBTITLES IN SEGMENT ────────────────────────────────
    def clear_ai_subtitles_in_range(self, seg_a, seg_b, tracks=('S1', 'S2')):
        """Remove or boundary-trim AI-generated cues inside [seg_a, seg_b]. Single Undo step."""
        m = self.ui.m
        locked = set(m.get('locked', []))
        removed = 0
        trimmed = 0
        to_remove = []
        to_add = []
        for c in list(m.get('clips', [])):
            if c['k'] not in tracks or c['k'] in locked:
                continue
            if c.get('manual'):
                continue
            if not _overlap(c['a'], c['b'], seg_a, seg_b):
                continue
            if c['a'] >= seg_a and c['b'] <= seg_b:
                to_remove.append(c)
                removed += 1
            else:
                # Boundary-crossing cue: keep portion outside [seg_a, seg_b]!
                trimmed += 1
                if c['a'] < seg_a and c['b'] > seg_b:
                    right = deepcopy(c)
                    right['id'] = C.uid()
                    right['a'] = seg_b
                    c['b'] = seg_a
                    to_add.append(right)
                elif c['a'] < seg_a:
                    c['b'] = seg_a
                else:
                    c['a'] = seg_b

        if not removed and not trimmed:
            return 0, 0
        self.ui.mark()
        for c in to_remove:
            if c in m['clips']:
                m['clips'].remove(c)
        for c in to_add:
            m['clips'].append(c)
        self.bump_revision()
        self.ui.update()
        return removed, trimmed

    def open_clear_ai_sub_dialog(self, target_clip):
        if not target_clip:
            return
        seg_a, seg_b = target_clip['a'], target_clip['b']
        affected = [
            c for c in self.ui.m.get('clips', [])
            if c['k'] in ('S1', 'S2') and not c.get('manual') and _overlap(c['a'], c['b'], seg_a, seg_b)
        ]
        boundary = [c for c in affected if c['a'] < seg_a or c['b'] > seg_b]
        tracks_hit = sorted({c['k'] for c in affected})

        p = self.ui.tm.colors
        win = tk.Toplevel(self.ui.r, bg=p['modal_bg'])
        win.title('Xóa phụ đề AI (Segment này) — TunVN')
        win.transient(self.ui.r)
        win.geometry('460x270')
        self.ui.tm.register(win, bg='modal_bg')
        self.ui.tm.track_window(win)

        f = tk.Frame(win, bg=p['modal_bg'], padx=16, pady=14)
        f.pack(fill='both', expand=True)
        tk.Label(f, text='Xác nhận xóa phụ đề AI trong Segment', bg=p['modal_bg'], fg=p['text_primary'],
                 font=('Segoe UI Semibold', -13)).pack(anchor='w')

        info = (
            f"• Phạm vi thời gian: {E.stamp(seg_a)} → {E.stamp(seg_b)}\n"
            f"• Số câu AI bị ảnh hưởng: {len(affected)} câu (cắt ranh giới: {len(boundary)} câu sẽ giữ phần ngoài segment)\n"
            f"• Track phụ đề liên quan: {', '.join(tracks_hit) if tracks_hit else 'Không có'}\n\n"
            "Lưu ý: Chỉ xóa phụ đề AI trên Timeline (giữ nguyên câu sửa thủ công, video gốc và âm thanh). "
            "Nếu chữ bị cháy cứng trong hình, hãy dùng công cụ Che sub (Blur)."
        )
        tk.Label(f, text=info, bg=p['modal_bg'], fg=p['text_secondary'], wraplength=420, justify='left').pack(anchor='w', pady=10)

        def confirm():
            rm, tr = self.clear_ai_subtitles_in_range(seg_a, seg_b)
            self.ui.status(f'Đã xóa {rm} câu phụ đề AI, cắt gọn {tr} câu giao ranh giới (Ctrl+Z để hoàn tác)')
            win.destroy()

        foot = tk.Frame(f, bg=p['modal_bg'])
        foot.pack(fill='x', side='bottom')
        tk.Button(foot, text='Hủy', command=win.destroy,
                  bg=p['card_bg'], fg=p['text_primary'], bd=0, padx=12, pady=5, cursor='hand2').pack(side='left')
        btn_del = tk.Button(foot, text='Xóa phụ đề AI', command=confirm,
                            bg=p['status_err'], fg='#FFFFFF', bd=0, padx=14, pady=5, cursor='hand2',
                            state='normal' if affected else 'disabled')
        btn_del.pack(side='right')

    # ── 18. AI AUDIO SEPARATION DIALOG ───────────────────────────────────
    def open_ai_audio_sep_dialog(self, target_clip):
        if not target_clip:
            return
        import bgm_stem_manager as BSM
        local_onnx = BSM.find_local_onnx_sep_models()
        demucs_py = BSM.find_demucs_python()
        has_demucs_w = BSM.has_demucs_weights_cached('htdemucs')
        models = _discover_audio_sep_models()
        p = self.ui.tm.colors
        win = tk.Toplevel(self.ui.r, bg=p['modal_bg'])
        win.title('Tách Audio AI theo Segment — TunVN')
        win.transient(self.ui.r)
        win.geometry('500x380')
        self.ui.tm.register(win, bg='modal_bg')
        self.ui.tm.track_window(win)

        f = tk.Frame(win, bg=p['modal_bg'], padx=16, pady=12)
        f.pack(fill='both', expand=True)
        tk.Label(f, text='Tách nguồn âm thanh AI (Vocals / Nhạc nền BGM)', bg=p['modal_bg'], fg=p['text_primary'],
                 font=('Segoe UI Semibold', -13)).pack(anchor='w')
        tk.Label(f, text=f"Segment: {E.stamp(target_clip['a'])} → {E.stamp(target_clip['b'])}",
                 bg=p['modal_bg'], fg=p['text_muted'], font=('Segoe UI', -10)).pack(anchor='w', pady=(2, 10))

        def row(lbl):
            r = tk.Frame(f, bg=p['modal_bg'])
            r.pack(fill='x', pady=4)
            tk.Label(r, text=lbl, width=18, anchor='w', bg=p['modal_bg'], fg=p['text_secondary']).pack(side='left')
            return r

        v_mode = tk.StringVar(value='Vocals + Instrumental')
        ttk.Combobox(row('Chế độ tách'), textvariable=v_mode,
                     values=['Tách giọng nói (Vocals)', 'Tách nhạc nền (Instrumental)', 'Vocals + Instrumental'],
                     state='readonly', width=26).pack(side='left', fill='x', expand=True)

        engine_choices = []
        if 'mdx_inst_hq5' in local_onnx:
            engine_choices.append(('UVR-MDX-NET Inst HQ5 (ONNX GPU DirectML)', 'mdx_inst_hq5'))
        if 'mdx_inst_hq3' in local_onnx:
            engine_choices.append(('UVR-MDX-NET Inst HQ3 (ONNX GPU DirectML)', 'mdx_inst_hq3'))
        if 'mdx_kim_vocal2' in local_onnx:
            engine_choices.append(('Kim Vocal 2 (ONNX GPU DirectML)', 'mdx_kim_vocal2'))
        if 'htdemucs_onnx' in local_onnx:
            engine_choices.append(('HTDemucs v4 (ONNX 4-stem Offline)', 'htdemucs_onnx'))
        if demucs_py and has_demucs_w:
            engine_choices.append(('Demucs v4 PyTorch (htdemucs)', 'htdemucs'))
        engine_choices.append(('DSP Phổ Giọng Offline (Siêu nhanh)', 'dsp'))

        mnames = [x[0] for x in engine_choices]
        eng_by_label = dict(engine_choices)
        v_model = tk.StringVar(value=mnames[0])
        ttk.Combobox(row('Engine / Model'), textvariable=v_model, values=mnames, state='readonly', width=26).pack(side='left', fill='x', expand=True)

        v_dev = tk.StringVar(value='GPU DirectML / Tự động' if getattr(self.ui.hw_accel, 'has_nvidia', False) else 'CPU')
        ttk.Combobox(row('Thiết bị'), textvariable=v_dev, values=['GPU DirectML / Tự động', 'CPU'], state='readonly', width=26).pack(side='left', fill='x', expand=True)

        msg = (
            f"Sẵn sàng {len(local_onnx)} model AI tách nhạc nền ONNX cục bộ (tổng {len(models)} tệp trong models/). "
            f"Kết quả lưu vào A3 (Nhạc nền) và A4 (Giọng gốc), không xóa âm thanh gốc."
        )
        status_lbl = tk.Label(f, text=msg, bg=p['modal_bg'], fg=p['text_secondary'], wraplength=460, justify='left')
        status_lbl.pack(anchor='w', pady=12)

        def start():
            btn_go.config(state='disabled')
            status_lbl.config(text='Đang tách nguồn âm thanh AI cho segment…', fg=p['accent'])
            eng_key = eng_by_label.get(v_model.get(), 'auto')

            def work():
                src = target_clip.get('file') or self.ui.m['file']
                spd = max(0.25, min(4.0, float(target_clip.get('speed', 1.0))))
                off_s = max(0.0, float(target_clip.get('offset', 0)) / 1000.0)
                src_dur_s = max(0.1, (target_clip['b'] - target_clip['a']) / 1000.0 * spd)
                DETACH_DIR.mkdir(parents=True, exist_ok=True)
                with tempfile.TemporaryDirectory() as td:
                    seg_wav = Path(td, 'seg.wav')
                    L.run(C.base() + ['-ss', f'{off_s:.3f}', '-t', f'{src_dur_s:.3f}', '-i', src,
                                      '-vn', '-ar', '44100', '-ac', '2', '-y', str(seg_wav)])
                    sep = BSM.separate_video_stems(seg_wav, engine=eng_key, force_reseparate=True)
                    if not sep.ok:
                        raise RuntimeError(sep.message)
                    saved = []
                    if sep.vocals_wav and Path(sep.vocals_wav).is_file() and 'Instrumental' not in v_mode.get():
                        dst = DETACH_DIR / f'vocals_{C.uid()}.wav'
                        shutil.copyfile(sep.vocals_wav, dst)
                        saved.append(('A4', 'Giọng gốc AI (Vocals)', str(dst)))
                    if sep.bgm_wav and Path(sep.bgm_wav).is_file() and 'Vocals)' not in v_mode.get():
                        dst = DETACH_DIR / f'bgm_{C.uid()}.wav'
                        shutil.copyfile(sep.bgm_wav, dst)
                        saved.append(('A3', 'Nhạc nền AI (BGM)', str(dst)))
                    return saved, sep.message

            def done(res):
                btn_go.config(state='normal')
                if isinstance(res, Exception):
                    status_lbl.config(text=f'Lỗi tách âm: {res}', fg=p['status_err'])
                    return
                saved, note = res
                if not saved:
                    status_lbl.config(text='Không xuất được stem nào.', fg=p['status_err'])
                    return
                self.ui.mark()
                for trk, lbl, fp in saved:
                    nc = clip(trk, target_clip['a'], target_clip['b'], lbl, file=fp, speed=target_clip.get('speed', 1.0))
                    self.ui.m['clips'].append(nc)
                    self.ui.peaks(fp)
                if hasattr(self.ui, 'audio_mixer_bar'):
                    try:
                        self.ui.audio_mixer_bar.sync_from_project(self.ui.m)
                    except Exception:
                        pass
                self.ui.update()
                status_lbl.config(text=f'Hoàn tất tách {len(saved)} stem âm thanh! {note}', fg=p['status_ok'])

            def _bg():
                try:
                    out = work()
                except Exception as exc:
                    out = exc
                self.ui.q.put(lambda r=out: done(r))

            threading.Thread(target=_bg, daemon=True).start()

        foot = tk.Frame(f, bg=p['modal_bg'])
        foot.pack(fill='x', side='bottom')
        tk.Button(foot, text='Đóng', command=win.destroy,
                  bg=p['card_bg'], fg=p['text_primary'], bd=0, padx=12, pady=5, cursor='hand2').pack(side='left')
        btn_go = tk.Button(foot, text='Bắt đầu tách Audio AI', command=start,
                           bg=p['accent'], fg=p['active_button_text'], bd=0, padx=14, pady=5, cursor='hand2')
        btn_go.pack(side='right')

    # ── 19. EXPORT SEGMENT AUDIO ─────────────────────────────────────────
    def export_segment_audio_sync(self, target_clip, dest_path, source_mode='Âm thanh gốc',
                                  fmt='WAV', sample_rate=48000, channels=2, bitrate='192k'):
        """Export exact segment [a, b] audio and verify with ffprobe."""
        m = self.ui.m
        dest = Path(dest_path)
        dest.parent.mkdir(parents=True, exist_ok=True)
        seg_a, seg_b = int(target_clip['a']), int(target_clip['b'])
        tl_dur_s = max(0.05, (seg_b - seg_a) / 1000.0)
        spd = max(0.25, min(4.0, float(target_clip.get('speed', 1.0))))

        codec_args = {
            'WAV': ['-c:a', 'pcm_s16le'],
            'MP3': ['-c:a', 'libmp3lame', '-b:a', bitrate],
            'AAC': ['-c:a', 'aac', '-b:a', bitrate],
            'FLAC': ['-c:a', 'flac'],
        }.get(fmt.upper(), ['-c:a', 'pcm_s16le'])

        with tempfile.TemporaryDirectory() as td:
            if source_mode == 'Âm thanh gốc':
                src = target_clip.get('file') or m['file']
                off_s = max(0.0, float(target_clip.get('offset', 0)) / 1000.0)
                src_dur_s = tl_dur_s * spd
                af = f'atempo={spd:.4f}' if abs(spd - 1.0) >= 0.01 else 'anull'
                cmd = C.base() + [
                    '-ss', f'{off_s:.3f}', '-t', f'{src_dur_s:.3f}', '-i', src,
                    '-vn', '-af', af, '-ar', str(sample_rate), '-ac', str(channels),
                ] + codec_args + ['-y', str(dest)]
                L.run(cmd)
            else:
                sub_m = deepcopy(m)
                if source_mode == 'Giọng AI':
                    sub_m['clips'] = [c for c in sub_m['clips'] if c['k'] == 'A1']
                mixed = C.mix(sub_m, td, seg_a)
                if not mixed:
                    raise ValueError('Không có luồng âm thanh phù hợp trong segment này')
                cmd = C.base() + [
                    '-i', str(mixed), '-t', f'{tl_dur_s:.3f}',
                    '-ar', str(sample_rate), '-ac', str(channels),
                ] + codec_args + ['-y', str(dest)]
                L.run(cmd)

        # Verify output via ffprobe
        j = json.loads(L.run(['ffprobe', '-v', 'error', '-show_streams', '-show_format', '-of', 'json', str(dest)], timeout=15))
        a_st = next((s for s in j.get('streams', []) if s.get('codec_type') == 'audio'), None)
        if not a_st:
            raise ValueError('Tệp âm thanh xuất ra không có luồng audio hợp lệ')
        out_dur = float(a_st.get('duration') or j.get('format', {}).get('duration') or 0)
        return {'path': str(dest), 'codec': a_st.get('codec_name', ''), 'sample_rate': a_st.get('sample_rate', ''), 'channels': a_st.get('channels', 0), 'duration_s': out_dur}

    def open_export_audio_dialog(self, target_clip):
        if not target_clip:
            return
        p = self.ui.tm.colors
        src_stem = Path(target_clip.get('file') or self.ui.m.get('file') or 'segment').stem
        default_dir = str(Path(self.ui.m['file']).parent) if self.ui.m.get('file') else str(Path.home() / 'Music')

        win = tk.Toplevel(self.ui.r, bg=p['modal_bg'])
        win.title('Xuất âm thanh đoạn (Segment) — TunVN')
        win.transient(self.ui.r)
        win.geometry('500x410')
        self.ui.tm.register(win, bg='modal_bg')
        self.ui.tm.track_window(win)

        f = tk.Frame(win, bg=p['modal_bg'], padx=16, pady=12)
        f.pack(fill='both', expand=True)
        tk.Label(f, text='Xuất âm thanh đoạn (Segment)', bg=p['modal_bg'], fg=p['text_primary'],
                 font=('Segoe UI Semibold', -13)).pack(anchor='w')
        tk.Label(f, text=f"Phạm vi: {E.stamp(target_clip['a'])} → {E.stamp(target_clip['b'])} ({(target_clip['b'] - target_clip['a']) / 1000:.2f}s)",
                 bg=p['modal_bg'], fg=p['text_muted'], font=('Segoe UI', -10)).pack(anchor='w', pady=(2, 10))

        def row(lbl):
            r = tk.Frame(f, bg=p['modal_bg'])
            r.pack(fill='x', pady=4)
            tk.Label(r, text=lbl, width=16, anchor='w', bg=p['modal_bg'], fg=p['text_secondary']).pack(side='left')
            return r

        v_name = tk.StringVar(value=f'{src_stem}_seg')
        tk.Entry(row('Tên tệp'), textvariable=v_name, bg=p['input_bg'], fg=p['text_primary'], bd=0,
                 highlightthickness=1, highlightbackground=p['input_border']).pack(side='left', fill='x', expand=True, ipady=3)

        v_dir = tk.StringVar(value=default_dir)
        rd = row('Thư mục lưu')
        tk.Entry(rd, textvariable=v_dir, bg=p['input_bg'], fg=p['text_primary'], bd=0,
                 highlightthickness=1, highlightbackground=p['input_border']).pack(side='left', fill='x', expand=True, ipady=3)
        tk.Button(rd, text='Chọn', command=lambda: v_dir.set(fd.askdirectory(parent=win) or v_dir.get()),
                  bg=p['card_bg'], fg=p['text_primary'], bd=0, padx=8, pady=2, cursor='hand2').pack(side='left', padx=(6, 0))

        v_src = tk.StringVar(value='Âm thanh gốc')
        ttk.Combobox(row('Nguồn âm thanh'), textvariable=v_src, values=['Âm thanh gốc', 'Giọng AI', 'Bản mix'], state='readonly', width=22).pack(side='left', fill='x', expand=True)

        v_fmt = tk.StringVar(value='WAV')
        ttk.Combobox(row('Định dạng'), textvariable=v_fmt, values=['WAV', 'MP3', 'AAC', 'FLAC'], state='readonly', width=12).pack(side='left')

        v_sr = tk.StringVar(value='48000')
        ttk.Combobox(row('Sample Rate'), textvariable=v_sr, values=['44100', '48000'], state='readonly', width=12).pack(side='left')

        v_ch = tk.StringVar(value='Stereo')
        ttk.Combobox(row('Kênh âm thanh'), textvariable=v_ch, values=['Stereo', 'Mono'], state='readonly', width=12).pack(side='left')

        v_br = tk.StringVar(value='192k')
        ttk.Combobox(row('Bitrate'), textvariable=v_br, values=['128k', '192k', '256k', '320k'], state='readonly', width=12).pack(side='left')

        status_lbl = tk.Label(f, text='Sẵn sàng xuất đúng phạm vi segment.', bg=p['modal_bg'], fg=p['text_muted'], wraplength=450, justify='left')
        status_lbl.pack(anchor='w', pady=8)

        def go():
            ext = {'WAV': '.wav', 'MP3': '.mp3', 'AAC': '.m4a', 'FLAC': '.flac'}[v_fmt.get()]
            dest = Path(v_dir.get()) / (v_name.get().strip() + ext)
            if dest.exists() and not mb.askyesno('Ghi đè tệp?', f'Tệp đã tồn tại:\n{dest}\n\nGhi đè?', parent=win):
                return
            btn_go.config(state='disabled')
            status_lbl.config(text='Đang xuất âm thanh segment…')

            def work():
                try:
                    return self.export_segment_audio_sync(
                        target_clip, dest, v_src.get(), v_fmt.get(),
                        int(v_sr.get()), 2 if v_ch.get() == 'Stereo' else 1, v_br.get(),
                    ), ''
                except Exception as exc:
                    return None, str(exc)

            def done(res):
                btn_go.config(state='normal')
                info, err = res
                if err:
                    status_lbl.config(text='Lỗi: ' + err, fg=p['status_err'])
                    return
                status_lbl.config(
                    text=f"Xuất thành công: {Path(info['path']).name} ({info['codec']} · {info['sample_rate']}Hz · {info['duration_s']:.2f}s)",
                    fg=p['status_ok'],
                )
                self.ui.status('Đã xuất âm thanh segment: ' + Path(info['path']).name)

            threading.Thread(target=lambda: self.ui.q.put(lambda r=work(): done(r)), daemon=True).start()

        foot = tk.Frame(f, bg=p['modal_bg'])
        foot.pack(fill='x', side='bottom')
        tk.Button(foot, text='Bỏ qua', command=win.destroy,
                  bg=p['card_bg'], fg=p['text_primary'], bd=0, padx=12, pady=5, cursor='hand2').pack(side='left')
        btn_go = tk.Button(foot, text='Xuất âm thanh', command=go,
                           bg=p['accent'], fg=p['active_button_text'], bd=0, padx=14, pady=5, cursor='hand2')
        btn_go.pack(side='right')

    # ── 20. REVEAL SOURCE FILE ───────────────────────────────────────────
    def reveal_source_file(self, target_clip, interactive=True):
        raw_path = (target_clip.get('file') if target_clip else '') or self.ui.m.get('file', '')
        p = Path(raw_path) if raw_path else None
        if not p or not p.is_file():
            self.ui.status('Không tìm thấy tệp nguồn')
            if interactive and mb.askyesno('Không tìm thấy tệp nguồn', f'Tệp không tồn tại:\n{raw_path}\n\nBạn có muốn tìm và liên kết lại media?', parent=self.ui.r):
                new_p = fd.askopenfilename(title='Liên kết lại tệp nguồn', parent=self.ui.r)
                if new_p and Path(new_p).is_file():
                    self.ui.mark()
                    if target_clip and target_clip.get('file'):
                        target_clip['file'] = str(Path(new_p).resolve())
                    else:
                        self.ui.m['file'] = str(Path(new_p).resolve())
                    self.ui.update()
                    self.ui.status('Đã liên kết lại: ' + Path(new_p).name)
                    return True
            return False

        if os.name == 'nt':
            subprocess.Popen(['explorer', '/select,', str(p.resolve())])
        else:
            subprocess.Popen(['xdg-open', str(p.resolve().parent)])
        self.ui.status('Đã mở vị trí tệp: ' + p.name)
        return True

    # ── SUBTITLE-SPECIFIC ACTIONS (§07-§19) ──────────────────────────────
    def subtitle_index_1based(self, c):
        if not c or c['k'] not in TEXT:
            return 1
        trk_cues = subtitles(self.ui.m, c['k'])
        for idx, x in enumerate(trk_cues, 1):
            if x['id'] == c['id']:
                return idx
        return 1

    def snap_subtitle_to_playhead(self, target_clip):
        """Shift cue(s) start time to current Playhead (NOT language translation!).
        Respects Link/Unlink with A1 audio, prevents negative timestamps or overlap."""
        if not target_clip or target_clip['k'] not in TEXT:
            return False
        m = self.ui.m
        locked = set(m.get('locked', []))
        if target_clip['k'] in locked:
            self.ui.status('Track phụ đề đang bị khóa')
            return False

        sel = [c for c in self._editable_clips() if c['k'] == target_clip['k']]
        if target_clip not in sel:
            sel = [target_clip]
        sel.sort(key=lambda x: x['a'])

        at = max(0, int(self.ui.at))
        delta = at - sel[0]['a']
        if delta == 0:
            self.ui.status('Đầu phụ đề đã khớp đúng vị trí Playhead')
            return True

        sel_ids = {c['id'] for c in sel}
        # Validate non-negative and check collision with non-selected cues on same track
        for c in sel:
            na, nb = c['a'] + delta, c['b'] + delta
            if na < 0 or nb <= na:
                self.ui.status('Không thể dịch chuyển vì mốc thời gian âm')
                return False
            coll = _has_collision(m, c['k'], na, nb, ignore_ids=sel_ids)
            if coll is not None:
                self.ui.status(f'Không thể dịch chuyển: bị chồng lấn với phụ đề tại {E.stamp(coll["a"])}')
                return False

        self.ui.mark()
        linked_moved = 0
        linked_unmoved = 0
        for c in sel:
            c['a'] += delta
            c['b'] += delta
            self._ensure_dur(c['b'])
            if c.get('pair'):
                for ac in m['clips']:
                    if ac['k'] == 'A1' and ac.get('pair') == c['pair']:
                        if self.ui.link and 'A1' not in locked:
                            ac['a'] = max(0, ac['a'] + delta)
                            ac['b'] = max(ac['a'] + 40, ac['b'] + delta)
                            self._ensure_dur(ac['b'])
                            linked_moved += 1
                        else:
                            linked_unmoved += 1

        self.bump_revision()
        self.ui.update()
        if linked_unmoved:
            self.ui.status(f'Đã dịch {len(sel)} phụ đề tới {E.stamp(at)} (⚠ {linked_unmoved} audio A1 chưa liên kết — kiểm tra đồng bộ)')
        elif linked_moved:
            self.ui.status(f'Đã dịch {len(sel)} phụ đề + {linked_moved} giọng A1 khớp đầu tại {E.stamp(at)}')
        else:
            self.ui.status(f'Đã dịch {len(sel)} phụ đề khớp đầu tại {E.stamp(at)}')
        return True

    def open_translate_subtitle_dialog(self, target_clip):
        import translator_studio
        return translator_studio.open_manual_translator(self.ui, target_clip=target_clip)

    def open_tts_subtitle_dialog(self, target_clip):
        import subtitle_dialogs
        return subtitle_dialogs.open_tts_subtitle_dialog(self.ui, target_clip)

    def open_summary_characters_dialog(self, target_clip):
        import subtitle_dialogs
        return subtitle_dialogs.open_summary_characters_dialog(self.ui, target_clip)

    def reveal_subtitle_file(self, target_clip, interactive=True):
        raw = (target_clip.get('source_sub_file') if target_clip else '') or self.ui.m.get('source_sub_file', '')
        p = Path(raw) if raw else None
        if not p or not p.is_file():
            self.ui.status('Phụ đề chưa được xuất thành tệp')
            if interactive and mb.askyesno(
                'Phụ đề chưa được xuất thành tệp',
                'Phụ đề này được tạo trực tiếp trên Timeline (STT/AI) và chưa có tệp SRT/ASS trên ổ đĩa.\n\nBạn có muốn xuất ra tệp SRT / ASS ngay không?',
                parent=self.ui.r,
            ):
                self.ui.save_sub()
            return False
        if os.name == 'nt':
            subprocess.Popen(['explorer', '/select,', str(p.resolve())])
        else:
            subprocess.Popen(['xdg-open', str(p.resolve().parent)])
        self.ui.status('Đã mở vị trí tệp phụ đề: ' + p.name)
        return True

    def delete_subtitle_clip(self, target_clip, delete_linked_audio=None, interactive=True):
        m = self.ui.m
        locked = set(m.get('locked', []))
        targets = [c for c in self._editable_clips() if c['k'] in TEXT]
        if not targets and target_clip and target_clip['k'] not in locked:
            targets = [target_clip]
        if not targets:
            self.ui.status('Track phụ đề đang bị khóa')
            return 0

        pairs = {c.get('pair') for c in targets if c.get('pair')}
        linked_a1 = [x for x in m['clips'] if x['k'] == 'A1' and x.get('pair') in pairs and 'A1' not in locked]
        if linked_a1 and delete_linked_audio is None:
            if interactive:
                delete_linked_audio = mb.askyesno(
                    'Audio AI liên kết',
                    f'Có {len(linked_a1)} clip giọng lồng tiếng A1 liên kết với phụ đề này.\n\nXóa luôn Audio AI liên kết? (Chọn No để giữ lại Audio A1)',
                    parent=self.ui.r,
                )
            else:
                delete_linked_audio = bool(self.ui.link)

        self.ui.mark()
        for c in targets:
            if c in m['clips']:
                m['clips'].remove(c)
        if delete_linked_audio:
            for ac in linked_a1:
                if ac in m['clips']:
                    m['clips'].remove(ac)
        self.bump_revision()
        self.ui.choose(None)
        self.ui.status(f'Đã xóa {len(targets)} dòng phụ đề (Ctrl+Z để hoàn tác)')
        return len(targets)

    # ── 21. DELETE SELECTED CLIPS (Delete) ───────────────────────────────
    def delete_selected(self, target_clip=None):
        m = self.ui.m
        locked = set(m.get('locked', []))
        targets = self._editable_clips()
        if not targets and target_clip and target_clip['k'] not in locked:
            targets = [target_clip]
        if not targets:
            self.ui.status('Không có clip mở khóa để xóa')
            return 0
        if self.ui.link:
            extra = []
            for c in targets:
                if c.get('pair'):
                    for x in m['clips']:
                        if x not in targets and x not in extra and x.get('pair') == c['pair'] and x['k'] not in locked:
                            extra.append(x)
            targets.extend(extra)
        self.ui.mark()
        for c in targets:
            if c in m['clips']:
                m['clips'].remove(c)
        self.bump_revision()
        self.ui.choose(None)
        self.ui.status(f'Đã xóa {len(targets)} clip khỏi Timeline (tệp gốc còn nguyên)')
        return len(targets)


class TimelineContextMenu:
    """Theme-synced custom popup menu for Timeline clips with 21 video actions,
    16px icons, right-aligned shortcuts, checkmarks, tooltips, and smart edge clamping."""

    def __init__(self, ui, engine):
        self.ui = ui
        self.engine = engine
        self.win = None
        self._tip_win = None
        self._tip_after = None

    def close(self, _e=None):
        self._hide_tip()
        if self.win and self.win.winfo_exists():
            try:
                self.win.destroy()
            except tk.TclError:
                pass
        self.win = None

    def _hide_tip(self):
        if self._tip_after:
            try:
                self.ui.r.after_cancel(self._tip_after)
            except Exception:
                pass
            self._tip_after = None
        if self._tip_win and self._tip_win.winfo_exists():
            try:
                self._tip_win.destroy()
            except tk.TclError:
                pass
        self._tip_win = None

    def _schedule_tip(self, widget, text):
        self._hide_tip()
        if not text:
            return
        def show():
            if not widget.winfo_exists():
                return
            p = self.ui.tm.colors
            tbg = p.get('tooltip_bg', p['card_bg'])
            tfg = p.get('tooltip_fg', p['text_primary'])
            tw = tk.Toplevel(self.ui.r, bg=tbg)
            tw.overrideredirect(True)
            tw.attributes('-topmost', True)
            tk.Label(tw, text=text, bg=tbg, fg=tfg,
                     font=('Segoe UI', -10), padx=8, pady=4, relief='solid', bd=1).pack()
            x = widget.winfo_rootx() + widget.winfo_width() + 6
            y = widget.winfo_rooty()
            sw = self.ui.r.winfo_screenwidth()
            if x + 240 > sw:
                x = max(8, widget.winfo_rootx() - 230)
            tw.geometry(f'+{x}+{y}')
            self._tip_win = tw
        self._tip_after = self.ui.r.after(320, show)

    def _build_subtitle_items(self, c, track_k):
        """Return exact 12 Subtitle Context Menu actions matching Master Prompt §02."""
        eng = self.engine
        m = self.ui.m
        locked = track_k in m.get('locked', [])
        has_cb = bool(eng.clipboard)
        has_aud = bool(m.get('audio'))
        sub_file = (c.get('source_sub_file') if c else '') or m.get('source_sub_file', '')
        has_sub_file = bool(sub_file and Path(sub_file).is_file())

        return [
            # Group 1: Copy / Paste
            ('⎘', 'Sao chép phụ đề', 'Ctrl+C', True, '', eng.copy_selected, False),
            ('📋', 'Dán tại Playhead', 'Ctrl+V', has_cb and not locked,
             'Clipboard đang trống' if not has_cb else ('Track đang khóa' if locked else ''),
             eng.paste_at_playhead, False),
            None,
            # Group 2: AI Subtitle Operations (+ Smart Translation Repair §03, §04, §12)
            ('🌐', 'Dịch phụ đề...', '', not locked,
             'Track đang khóa' if locked else '', lambda: eng.open_translate_subtitle_dialog(c), False),
            ('↻',
             (f'Dịch lại {len([x for x in m.get("clips", []) if x.get("id") in (getattr(self.ui, "ids", []) or []) and x.get("k") in ("S1", "S2")])} câu đã chọn'
              if len([x for x in m.get("clips", []) if x.get("id") in (getattr(self.ui, "ids", []) or []) and x.get("k") in ("S1", "S2")]) > 1
              else 'Dịch lại câu này'),
             '', not locked and hasattr(self.ui, 'trans_repair'),
             'Track đang khóa' if locked else '',
             lambda: self.ui.trans_repair.repair_selected(
                 [x for x in m.get('clips', []) if x.get('id') in (getattr(self.ui, 'ids', []) or []) and x.get('k') in ('S1', 'S2')] or [c]
             ), False),
            ('↻',
             f'Dịch lại câu lỗi ({len(self.ui.trans_repair.issues)})' if (hasattr(self.ui, 'trans_repair') and self.ui.trans_repair.issues) else 'Dịch lại câu lỗi',
             '', not locked and hasattr(self.ui, 'trans_repair') and bool(self.ui.trans_repair.issues),
             'Không có câu dịch lỗi' if (not hasattr(self.ui, 'trans_repair') or not self.ui.trans_repair.issues) else '',
             lambda: self.ui.trans_repair.repair_errors(max_rounds=1), False),
            ('✂', 'Rút gọn câu (khớp khẩu hình)', '', not locked and hasattr(self.ui, 'trans_repair'),
             'Track đang khóa' if locked else '',
             lambda: self.ui.trans_repair.repair_selected([c], shorten_only=True), False),
            ('✓', 'Bỏ qua cảnh báo câu này', '',
             hasattr(self.ui, 'trans_repair') and (self.ui.trans_repair.get_clip_issue(c['id'], c.get('pair', '')) is not None),
             'Câu này không có cảnh báo',
             lambda: self.ui.trans_repair.ignore_warning(c), False),
            ('🎙', 'Lồng tiếng phụ đề...', '', True, '', lambda: eng.open_tts_subtitle_dialog(c), False),
            ('👥', 'Phân tách Nam/Nữ...', '', has_aud,
             'Video không có âm thanh gốc để phân tách người nói' if not has_aud else '',
             lambda: eng.open_speaker_dialog(c), False),
            ('📝', 'Tóm tắt & Liệt kê nhân vật...', '', True, '',
             lambda: eng.open_summary_characters_dialog(c), False),
            None,
            # Group 3: Timing, Duplicate & Batch Selection
            ('⇥', 'Dịch phụ đề khớp đầu tới Playhead', '', not locked,
             'Dịch chuyển mốc thời gian đầu câu tới Playhead (không phải dịch ngôn ngữ)',
             lambda: eng.snap_subtitle_to_playhead(c), False),
            ('⧉', 'Nhân đôi dòng phụ đề này', '', not locked,
             'Track đang khóa' if locked else '', lambda: eng.duplicate_clip(c), False),
            ('☰', f'Chọn tất cả phụ đề trên {track_k}', '', not locked,
             'Track đang khóa' if locked else '', lambda: eng.select_all_on_track(track_k), False),
            ('▣', 'Chọn toàn bộ Timeline', 'Ctrl+A', bool(m.get('clips')),
             'Timeline chưa có clip' if not m.get('clips') else '', eng.select_all_timeline, False),
            None,
            # Group 4: Reveal Subtitle Source File
            ('📁', 'Mở vị trí tệp phụ đề', '', True,
             'Mở tệp SRT/ASS nguồn hoặc xuất tệp nếu phụ đề tạo từ STT' if not has_sub_file else '',
             lambda: eng.reveal_subtitle_file(c), False),
            None,
            # Group 5: Delete Subtitle (Danger)
            ('🗑', 'Xóa phụ đề này', 'Delete', not locked,
             'Track đang khóa' if locked else '', lambda: eng.delete_subtitle_clip(c), True),
        ]

    def _build_items(self, c, track_k):
        """Return ordered list of menu specs (12 items for Subtitle clips, 21 items for Video clips)."""
        if c is not None and c['k'] in TEXT:
            return self._build_subtitle_items(c, track_k or c['k'])
        eng = self.engine
        m = self.ui.m
        locked = track_k in m.get('locked', [])
        is_video = (c is not None and c['k'] == 'V1')
        is_compound = bool(c and c.get('compound'))
        has_clip = c is not None
        has_clip_cb = bool(eng.clipboard)
        can_split = eng.can_split(c) if has_clip else False
        can_comp = eng.can_create_compound()
        has_aud = eng.clip_has_audio(c) if has_clip else False
        is_muted = bool(c and c.get('muted'))
        can_frz = eng.can_freeze(c) if is_video else False
        cur_spd = float(c.get('speed', 1.0)) if has_clip else 1.0

        # Exact 21 video actions matching Master Prompt §02!
        items = []

        if is_compound:
            items += [
                ('📂', 'Mở chỉnh sửa Compound Clip', '', True, '', lambda: eng.open_compound_dialog(c), False),
                ('✎', 'Đổi tên Compound Clip', '', not locked, 'Track đang khóa' if locked else '', lambda: eng.rename_compound(c), False),
                ('⊞', 'Tách Compound Clip (Uncompound)', '', not locked, 'Track đang khóa' if locked else '', lambda: eng.uncompound(c), False),
                None,
            ]

        items += [
            # Group 1: Copy / Paste
            ('⎘', 'Sao chép', 'Ctrl+C', has_clip, 'Chưa chọn clip' if not has_clip else '', eng.copy_selected, False),
            ('📋', 'Dán tại Playhead', 'Ctrl+V', has_clip_cb, 'Clipboard đang trống' if not has_clip_cb else '', eng.paste_at_playhead, False),
            None,
            # Group 2: Split / Duplicate / Compound
            ('✂', 'Tách clip tại Playhead', 'Ctrl+B', can_split,
             'Đặt Playhead vào bên trong clip để tách' if not can_split else '', lambda: eng.split_at_playhead(c), False),
            ('⧉', 'Nhân đôi clip', 'Ctrl+D', has_clip and not locked,
             'Track đang khóa' if locked else ('Chưa chọn clip' if not has_clip else ''), lambda: eng.duplicate_clip(c), False),
            ('⊟', 'Tạo Compound Clip (Gộp clip chọn)', '', can_comp,
             'Chọn từ 2 clip mở khóa trở lên để gộp' if not can_comp else '', eng.create_compound, False),
            None,
            # Group 3: Mute / Detach / Freeze
            ('🔇' if not is_muted else '🔊', 'Bật tiếng clip' if is_muted else 'Tắt tiếng clip', '',
             has_clip and has_aud and not locked,
             'Video không có luồng âm thanh' if not has_aud else ('Track đang khóa' if locked else ''),
             lambda: eng.toggle_mute_clip(c), False),
            ('♪', 'Tách Audio ra Track riêng', '',
             is_video and has_aud and not locked,
             'Chỉ hỗ trợ clip video có luồng âm thanh' if not (is_video and has_aud) else ('Track đang khóa' if locked else ''),
             lambda: eng.detach_audio(c), False),
            ('❄', 'Tạo khung đóng băng 3s tại Playhead', '',
             can_frz,
             'Đặt Playhead vào bên trong clip video mở khóa' if not can_frz else '',
             lambda: eng.create_freeze_frame(c, 3000), False),
            None,
        ]

        # Group 4: Speed (4 options with ✓ checkmark)
        for spd, lbl in SPEED_OPTIONS:
            active_chk = '✓' if (has_clip and abs(cur_spd - spd) < 0.05) else ''
            items.append((
                '⏱', lbl, active_chk,
                has_clip and not locked and not (c and c.get('freeze')),
                'Không áp dụng cho khung đóng băng' if (c and c.get('freeze')) else ('Track đang khóa' if locked else ''),
                lambda s=spd: eng.set_speed(c, s), False,
            ))

        items += [
            None,
            # Group 5: Batch Selection
            ('☰', 'Chọn tất cả trên Track này', '', bool(track_k) and not locked,
             'Track đang khóa' if locked else '', lambda: eng.select_all_on_track(track_k), False),
            ('▣', 'Chọn toàn bộ Timeline', 'Ctrl+A', bool(m.get('clips')),
             'Timeline chưa có clip' if not m.get('clips') else '', eng.select_all_timeline, False),
            None,
            # Group 6: AI & Audio Segment Tools + Reveal File
            ('🎤', 'Bóc phụ đề (STT)...', '', has_clip and has_aud,
             'Clip không có âm thanh để nhận diện' if not has_aud else '', lambda: eng.open_stt_dialog(c), False),
            ('👥', 'Phân tách Nam/Nữ...', '', has_clip and has_aud,
             'Clip không có âm thanh để phân tích' if not has_aud else '', lambda: eng.open_speaker_dialog(c), False),
            ('🧹', 'Xóa phụ đề AI (segment này)...', '', has_clip,
             'Chưa chọn clip' if not has_clip else '', lambda: eng.open_clear_ai_sub_dialog(c), False),
            ('🎚', 'Tách Audio AI...', '', has_clip and has_aud,
             'Clip không có âm thanh' if not has_aud else '', lambda: eng.open_ai_audio_sep_dialog(c), False),
            ('⬇', 'Xuất âm thanh đoạn (segment) này...', '', has_clip and has_aud,
             'Clip không có âm thanh' if not has_aud else '', lambda: eng.open_export_audio_dialog(c), False),
            ('📁', 'Mở vị trí tệp', '', has_clip and bool(c.get('file') or m.get('file')),
             'Không có đường dẫn tệp nguồn' if not (has_clip and (c.get('file') or m.get('file'))) else '',
             lambda: eng.reveal_source_file(c), False),
            None,
            # Group 7: Delete (Danger)
            ('🗑', 'Xóa clip', 'Delete', has_clip and not locked,
             'Track đang khóa' if locked else ('Chưa chọn clip' if not has_clip else ''),
             lambda: eng.delete_selected(c), True),
        ]
        return items

    def _build_waveform_audio_items(self, c, track_k):
        """Dedicated Audio Waveform Context Menu (§06) when right-clicking inside V1 waveform region.
        Does NOT alter any video properties when editing audio or waveform display."""
        eng = self.engine
        ui = self.ui
        m = ui.m
        locked = track_k in m.get('locked', [])
        is_muted = bool(c.get('muted', False))
        vol = int(round(c.get('vol', 100)))
        wh_pct = round(getattr(ui, 'wave_height_pct', 0.28) * 100)
        op_pct = round(getattr(ui, 'wave_opacity', 0.62) * 100)
        pos_mode = getattr(ui, 'wave_pos_mode', 'bottom')

        def _set_vol(v):
            if locked:
                return
            ui.mark()
            c['vol'] = max(0, min(200, int(v)))
            if c['vol'] > 0 and c.get('muted'):
                c['muted'] = False
            ui.v1_edit_mode = 'audio'
            ui.draw()
            ui.inspector()
            if ui.playing:
                ui.refresh(True)
            ui.status(f"Âm lượng V1: {c['vol']}%")

        def _open_audio_insp():
            ui.v1_edit_mode = 'audio'
            ui.choose(c, True, False)
            ui.inspector('Inspector')

        def _set_wh(pct):
            ui.wave_height_pct = max(0.10, min(1.00, pct / 100.0))
            ui.draw()
            ui.status(f'Chiều cao sóng âm: {pct}%')

        def _set_pos(pm):
            ui.wave_pos_mode = pm
            ui.draw()
            ui.status(f'Vị trí sóng âm: {pm}')

        def _toggle_wave():
            ui.wave_show = not ui.wave_show
            if hasattr(ui, 'wavebtn'):
                ui.tm.rebind(ui.wavebtn, fg='accent' if ui.wave_show else 'text_muted')
            ui.draw()
            ui.status('Đã hiện waveform' if ui.wave_show else 'Đã ẩn waveform')

        def _reset_all():
            if not locked:
                ui.mark()
                c['vol'] = 100
                c['muted'] = False
                c['fadein'] = 0
                c['fadeout'] = 0
            ui.reset_waveform_defaults()
            ui.inspector()
            if ui.playing:
                ui.refresh(True)

        return [
            ('🔊' if is_muted else '🔇', 'Bật tiếng' if is_muted else 'Tắt tiếng', '', not locked,
             'Track đang khóa' if locked else '', lambda: eng.toggle_mute_clip(c), False),
            ('🎚', f'Điều chỉnh âm lượng ({vol}%)…', '', not locked,
             'Track đang khóa' if locked else '', _open_audio_insp, False),
            ('•', 'Âm lượng 50% (-6.0 dB)', '✓' if vol == 50 else '', not locked, '', lambda: _set_vol(50), False),
            ('•', 'Âm lượng 100% (0.0 dB • Chuẩn)', '✓' if vol == 100 else '', not locked, '', lambda: _set_vol(100), False),
            ('•', 'Âm lượng 150% (+3.5 dB)', '✓' if vol == 150 else '', not locked, '', lambda: _set_vol(150), False),
            None,
            ('🎵', 'Tách Audio ra Track riêng', '', not locked,
             'Track đang khóa' if locked else '', lambda: eng.detach_audio(c), False),
            ('🔗', 'Hủy liên kết (Unlink)' if ui.link else 'Liên kết (Link)', '', True, '',
             lambda: ui.switch('link'), False),
            None,
            ('🌊', 'Ẩn waveform' if ui.wave_show else 'Hiện waveform', '', True, '', _toggle_wave, False),
            ('↕', f'Chiều cao waveform: 25%', '✓' if abs(wh_pct - 25) <= 4 else '', True, '', lambda: _set_wh(25), False),
            ('↕', f'Chiều cao waveform: 50%', '✓' if abs(wh_pct - 50) <= 4 else '', True, '', lambda: _set_wh(50), False),
            ('↕', f'Chiều cao waveform: 100%', '✓' if wh_pct >= 96 else '', True, '', lambda: _set_wh(100), False),
            ('⇵', 'Vị trí: Sát đáy / Chính giữa / Sát trên', pos_mode, True, '',
             lambda: _set_pos({'bottom': 'center', 'center': 'top', 'top': 'bottom'}.get(pos_mode, 'bottom')), False),
            ('🎨', f'Độ trong suốt ({op_pct}%) & Màu sóng…', '', True, '', ui.open_waveform_settings, False),
            None,
            ('↺', 'Khôi phục mặc định', '', True, '', _reset_all, False),
        ]

    def show(self, event, target_clip, track_k, in_wave=False):
        """Open context menu at cursor without stopping playback or moving Playhead."""
        self.close()
        p = self.ui.tm.colors
        m_bg = p.get('menu_bg', p['secondary_panel_bg'])
        m_bd = p.get('menu_border', p['border_primary'])
        m_hov = p.get('menu_hover', p['hover_bg'])
        if in_wave and target_clip and target_clip.get('k') == 'V1':
            items = self._build_waveform_audio_items(target_clip, track_k)
        else:
            items = self._build_items(target_clip, track_k)
            if target_clip and str(target_clip.get('k', '')).startswith('A'):
                c_a = target_clip
                wav_path = str(c_a.get('file') or '')
                has_wav = bool(wav_path and Path(wav_path).is_file())

                def _play_from_here():
                    self.ui.seek(int(c_a.get('a', 0)))
                    if not self.ui.playing:
                        self.ui.toggle()

                def _check_audio_health():
                    import audio_health as _AH
                    rep = _AH.check_wav_health(wav_path)
                    mb.showinfo('Kiểm tra âm thanh A1', f"{Path(wav_path).name}\n\n{rep.summary_vi()}", parent=self.ui.r)

                def _open_wav_dir():
                    if has_wav and os.name == 'nt':
                        os.startfile(str(Path(wav_path).parent))

                a1_items = [
                    ('▶', 'Nghe riêng câu này', '', has_wav, 'Không tìm thấy file WAV',
                     lambda: self.ui.audition_wav_clip(c_a), False),
                    ('⏩', 'Phát từ câu này', '', True, '', _play_from_here, False),
                    ('🎙', 'Tạo lại / Đổi giọng', '', True, '',
                     lambda: self.engine.open_dubbing_dialog(c_a), False),
                    ('🩺', 'Kiểm tra âm thanh (RMS / Peak)', '', has_wav, 'Không tìm thấy file WAV',
                     _check_audio_health, False),
                    ('📁', 'Mở thư mục tệp WAV', '', has_wav, 'Không tìm thấy file WAV',
                     _open_wav_dir, False),
                    None,
                ]
                items = a1_items + items

        win = tk.Toplevel(self.ui.r, bg=m_bd)
        win.overrideredirect(True)
        win.attributes('-topmost', True)
        self.win = win

        inner = tk.Frame(win, bg=m_bg, padx=4, pady=4)
        inner.pack(fill='both', expand=True, padx=1, pady=1)

        # Header showing Subtitle #<N> for subtitle clips, or Audio Waveform / source filename
        sel_n = len(self.ui.ids)
        if in_wave and target_clip and target_clip.get('k') == 'V1':
            hdr_text = f"Sóng âm V1 • {target_clip.get('vol', 100)}%"
        elif target_clip and target_clip['k'] in TEXT:
            idx = self.engine.subtitle_index_1based(target_clip)
            hdr_text = f'Phụ đề #{idx}  ({sel_n} câu)' if sel_n > 1 else f'Phụ đề #{idx}'
        elif target_clip:
            src_name = Path(target_clip.get('file') or self.ui.m.get('file') or target_clip.get('text', 'Clip')).name
            hdr_text = f'{src_name}  ({sel_n} clip)' if sel_n > 1 else src_name
        else:
            hdr_text = f'Track {track_k}' if track_k else 'Timeline'
        tk.Label(
            inner, text=hdr_text[:36], bg=m_bg, fg=p['text_muted'],
            font=('Segoe UI Semibold', -11), anchor='w', padx=10, pady=4,
        ).pack(fill='x')
        tk.Frame(inner, bg=p['divider'], height=1).pack(fill='x', padx=6, pady=(2, 3))

        # Estimate height & enable vertical scroll if taller than screen
        menu_w = 296
        est_h = 34 + sum(9 if it is None else 28 for it in items) + 12
        sh = self.ui.r.winfo_screenheight()
        sw = self.ui.r.winfo_screenwidth()
        need_scroll = est_h > (sh - 32)
        final_h = min(est_h, sh - 32)

        if need_scroll:
            cv = tk.Canvas(inner, bg=m_bg, highlightthickness=0, width=menu_w - 10, height=final_h - 42)
            sb = ttk.Scrollbar(inner, orient='vertical', command=cv.yview)
            cv.configure(yscrollcommand=sb.set)
            sb.pack(side='right', fill='y')
            cv.pack(side='left', fill='both', expand=True)
            body = tk.Frame(cv, bg=m_bg)
            cv.create_window((0, 0), window=body, anchor='nw', width=menu_w - 24)
            body.bind('<Configure>', lambda _e: cv.configure(scrollregion=cv.bbox('all')))
            cv.bind('<MouseWheel>', lambda e: cv.yview_scroll(int(-1 * (e.delta / 120)), 'units'))
        else:
            body = inner

        self._rendered_actions = []

        for spec in items:
            if spec is None:
                tk.Frame(body, bg=p['divider'], height=1).pack(fill='x', padx=8, pady=3)
                continue
            ic, lbl, sc, enabled, tip, cmd, is_danger = spec
            self._rendered_actions.append((lbl, enabled, sc))

            row = tk.Frame(body, bg=m_bg, height=27, cursor='hand2' if enabled else 'arrow')
            row.pack(fill='x', padx=2, pady=0)
            row.pack_propagate(False)

            fg_col = p['text_disabled'] if not enabled else (p['status_err'] if is_danger else p['text_primary'])
            sc_col = p['accent'] if sc == '✓' else (p['text_disabled'] if not enabled else p['text_muted'])

            l_ic = tk.Label(row, text=ic, width=2, bg=m_bg, fg=fg_col, font=('Segoe UI Emoji', -11))
            l_ic.pack(side='left', padx=(6, 4))
            l_tx = tk.Label(row, text=lbl, bg=m_bg, fg=fg_col, font=('Segoe UI', -11), anchor='w')
            l_tx.pack(side='left', fill='x', expand=True)
            l_sc = tk.Label(row, text=sc, bg=m_bg, fg=sc_col,
                            font=('Segoe UI Semibold' if sc == '✓' else 'Segoe UI', -10), anchor='e')
            l_sc.pack(side='right', padx=(6, 8))

            parts = (row, l_ic, l_tx, l_sc)
            if enabled:
                hov_bg = p['status_err'] if is_danger else m_hov
                hov_fg = '#FFFFFF' if is_danger else p['text_primary']
                def on_enter(_e, ps=parts, hb=hov_bg, hf=hov_fg, dg=is_danger):
                    for w in ps:
                        w.config(bg=hb)
                    if dg:
                        ps[1].config(fg=hf); ps[2].config(fg=hf); ps[3].config(fg=hf)
                def on_leave(_e, ps=parts, nb=m_bg, nf=fg_col, sf=sc_col):
                    for w in ps:
                        w.config(bg=nb)
                    ps[1].config(fg=nf); ps[2].config(fg=nf); ps[3].config(fg=sf)
                def on_click(_e, fn=cmd):
                    self.close()
                    fn()
                for w in parts:
                    w.bind('<Enter>', on_enter)
                    w.bind('<Leave>', on_leave)
                    w.bind('<Button-1>', on_click)
            elif tip:
                for w in parts:
                    w.bind('<Enter>', lambda _e, ww=row, t=tip: self._schedule_tip(ww, t))
                    w.bind('<Leave>', lambda _e: self._hide_tip())

        win.update_idletasks()
        rw = max(menu_w, win.winfo_reqwidth())
        rh = final_h if need_scroll else win.winfo_reqheight()
        x = event.x_root
        y = event.y_root
        if x + rw > sw - 6:
            x = max(6, sw - rw - 6)
        if y + rh > sh - 6:
            y = max(6, sh - rh - 6)
        win.geometry(f'{rw}x{rh}+{x}+{y}')
        win.focus_force()
        win.bind('<Escape>', self.close)
        win.bind('<FocusOut>', lambda e: self.ui.r.after(40, self._check_focus_out))
        return win

    def _check_focus_out(self):
        if not self.win or not self.win.winfo_exists():
            return
        try:
            foc = self.ui.r.focus_get()
            if foc is None or not str(foc).startswith(str(self.win)):
                self.close()
        except Exception:
            self.close()
