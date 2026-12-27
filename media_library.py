"""Professional Media Library & MediaManager for DM Tool Editor.
Supports stable IDs, Natural Season/Episode sort (16 modes), accent-insensitive
Vietnamese search & filters, 3-state Select All, multi-select (Ctrl/Shift/Checkbox/Drag),
safe delete with Library Undo, smart multi-point thumbnail generation via bounded worker
pool, Grid & List views, URL download, CapCut folder import, Smart Episode Join with
missing-episode detection, and sequential multi-item Timeline insertion."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
import unicodedata
import urllib.request
import uuid
from pathlib import Path
import tkinter as tk
from tkinter import filedialog as fd, messagebox as mb, simpledialog, ttk
from PIL import Image, ImageDraw, ImageStat, ImageTk

import icons as base_icons
import studio_core as C
import themes

VIDEO_EXTS = {'.mp4', '.mov', '.mkv', '.avi', '.webm', '.m4v', '.flv', '.mpeg', '.mpg', '.ts'}
AUDIO_EXTS = {'.mp3', '.wav', '.aac', '.m4a', '.flac', '.ogg'}
IMAGE_EXTS = {'.png', '.jpg', '.jpeg', '.webp', '.bmp'}
SUB_EXTS = {'.srt', '.ass', '.vtt'}
ALL_EXTS = VIDEO_EXTS | AUDIO_EXTS | IMAGE_EXTS | SUB_EXTS

SORT_MODES = [
    'Số tăng dần (1, 2, 3...)',
    'Số giảm dần (10, 9, 8...)',
    'Tên A → Z',
    'Tên Z → A',
    'Thứ tự nhập',
    'Mới nhập gần nhất',
    'Ngày tạo mới nhất',
    'Ngày tạo cũ nhất',
    'Thời lượng tăng dần',
    'Thời lượng giảm dần',
    'Dung lượng tăng dần',
    'Dung lượng giảm dần',
    'Độ phân giải cao nhất',
    'Độ phân giải thấp nhất',
    'Theo loại Media',
    'Sắp xếp thủ công',
]

FILTER_MODES = [
    'Tất cả Media',
    'Video',
    'Audio',
    'Hình ảnh',
    'Phụ đề',
    'Đã đưa vào Timeline',
    'Chưa sử dụng',
    'Tệp bị lỗi',
    'Tệp bị thiếu',
]

THUMB_CACHE_DIR = Path.home() / '.dm_editor' / 'thumb_cache'
_SE_RE = re.compile(r'[sS](\d+)[eE](\d+)')
_EP_RE = re.compile(r'(?:tap|tập|ep|episode|phan|phần)[\s._-]*(\d+)', re.IGNORECASE)
_NUM_SPLIT_RE = re.compile(r'(\d+)')


def normalize_path(path):
    return os.path.normcase(os.path.normpath(str(Path(path).resolve())))


def strip_accents(text):
    s = unicodedata.normalize('NFD', str(text or ''))
    s = ''.join(ch for ch in s if unicodedata.category(ch) != 'Mn')
    return s.replace('đ', 'd').replace('Đ', 'D').casefold()


def parse_episode(name):
    """Extract (season, episode) tuple if present in filename."""
    m = _SE_RE.search(name)
    if m:
        return (int(m.group(1)), int(m.group(2)))
    m2 = _EP_RE.search(name)
    if m2:
        return (0, int(m2.group(1)))
    return None


def natural_key(name):
    """Natural sort key prioritizing SxxExxx season/episode, then numeric runs."""
    stem = Path(name).stem
    se = _SE_RE.search(stem)
    if se:
        prefix = strip_accents(stem[:se.start()])
        rest = [int(p) if p.isdigit() else strip_accents(p) for p in _NUM_SPLIT_RE.split(stem[se.end():])]
        return (0, prefix, int(se.group(1)), int(se.group(2)), rest)
    parts = [int(p) if p.isdigit() else strip_accents(p) for p in _NUM_SPLIT_RE.split(stem)]
    return (1, '', 0, 0, parts)


def detect_kind(path):
    ext = Path(path).suffix.lower()
    if ext in VIDEO_EXTS:
        return 'Video'
    if ext in AUDIO_EXTS:
        return 'Audio'
    if ext in IMAGE_EXTS:
        return 'Image'
    if ext in SUB_EXTS:
        return 'Subtitle'
    return None


def fmt_dur(ms):
    ms = max(0, int(ms or 0))
    sec = ms // 1000
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    return f'{h:02d}:{m:02d}:{s:02d}' if h else f'{m:02d}:{s:02d}'


def fmt_size(nbytes):
    n = float(nbytes or 0)
    for u in ('B', 'KB', 'MB', 'GB'):
        if n < 1024 or u == 'GB':
            return f'{n:.1f} {u}' if u != 'B' else f'{int(n)} B'
        n /= 1024


def probe_media_full(path):
    """Read full metadata using ffprobe (UTF-8 safe for Unicode paths)."""
    p = Path(path)
    meta = {
        'size_bytes': p.stat().st_size if p.is_file() else 0,
        'mtime': p.stat().st_mtime if p.is_file() else 0.0,
        'dur_ms': 0, 'w': 0, 'h': 0, 'fps': 0.0,
        'vcodec': '', 'acodec': '', 'rotation': 0, 'sub_count': 0,
    }
    kind = detect_kind(path)
    if kind == 'Subtitle':
        try:
            raw = p.read_text(encoding='utf-8-sig', errors='replace')
            parsed = C.E.parse(raw)
            rows = parsed.get('rows', [])
            meta['sub_count'] = len(rows)
            if rows:
                meta['dur_ms'] = max(int(r.get('end', 0)) for r in rows)
        except Exception:
            pass
        return meta
    if kind == 'Image':
        try:
            with Image.open(p) as im:
                meta['w'], meta['h'] = im.size
        except Exception:
            pass
        return meta
    if not shutil.which('ffprobe'):
        return meta
    try:
        out = subprocess.run(
            ['ffprobe', '-v', 'error', '-show_streams', '-show_format', '-of', 'json', str(p)],
            capture_output=True, text=True, encoding='utf-8', errors='replace',
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0), timeout=15,
        )
        if out.returncode != 0 or not out.stdout.strip():
            return meta
        info = json.loads(out.stdout)
        fmt = info.get('format') or {}
        if fmt.get('duration'):
            try:
                meta['dur_ms'] = int(float(fmt['duration']) * 1000)
            except ValueError:
                pass
        for st in info.get('streams') or []:
            ct = st.get('codec_type')
            if ct == 'video' and not meta['vcodec']:
                meta['vcodec'] = st.get('codec_name', '')
                meta['w'] = int(st.get('width') or 0)
                meta['h'] = int(st.get('height') or 0)
                fr = st.get('avg_frame_rate') or st.get('r_frame_rate') or '0/1'
                if '/' in fr:
                    num, den = fr.split('/', 1)
                    try:
                        meta['fps'] = float(num) / float(den) if float(den) else 0.0
                    except ValueError:
                        pass
                rot = int((st.get('tags') or {}).get('rotate') or 0)
                for sd in st.get('side_data_list') or []:
                    if 'rotation' in sd:
                        rot = int(sd['rotation'])
                meta['rotation'] = rot
                if abs(rot) in (90, 270) and meta['w'] and meta['h']:
                    meta['w'], meta['h'] = meta['h'], meta['w']
                if not meta['dur_ms'] and st.get('duration'):
                    try:
                        meta['dur_ms'] = int(float(st['duration']) * 1000)
                    except ValueError:
                        pass
            elif ct == 'audio' and not meta['acodec']:
                meta['acodec'] = st.get('codec_name', '')
    except Exception:
        pass
    return meta


def generate_smart_thumbnail(path, dur_ms=0, size=(120, 68), force=False):
    """Smart multi-point thumbnail selector (5%, 15%, 30%, 50%) avoiding black/white frames.
    Center-crops cleanly without distorting aspect ratio and caches PNG on disk."""
    THUMB_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    p = Path(path)
    stat_sig = f'{normalize_path(p)}|{p.stat().st_mtime if p.is_file() else 0}|{size[0]}x{size[1]}'
    cache_file = THUMB_CACHE_DIR / (hashlib.md5(stat_sig.encode('utf8')).hexdigest() + '.png')
    if not force and cache_file.is_file():
        return str(cache_file)

    kind = detect_kind(path)
    if kind == 'Image':
        try:
            with Image.open(p) as im:
                im = im.convert('RGBA')
                tw, th = size
                ratio = max(tw / max(1, im.width), th / max(1, im.height))
                nw, nh = max(1, round(im.width * ratio)), max(1, round(im.height * ratio))
                im = im.resize((nw, nh), Image.Resampling.LANCZOS)
                left = max(0, (nw - tw) // 2)
                top = max(0, (nh - th) // 2)
                im = im.crop((left, top, left + tw, top + th))
                im.save(cache_file, 'PNG')
                return str(cache_file)
        except Exception:
            return ''

    if kind != 'Video' or not shutil.which('ffmpeg'):
        return ''

    dur_s = max(0.2, (dur_ms or 0) / 1000.0)
    points = [0.1] if dur_s < 1.2 else [dur_s * f for f in (0.05, 0.15, 0.30, 0.50)]
    best_im = None
    best_score = -1.0
    tw, th = size

    for ts in points:
        try:
            cmd = [
                'ffmpeg', '-v', 'error', '-ss', f'{ts:.3f}', '-i', str(p),
                '-frames:v', '1',
                '-vf', f'scale={tw}:{th}:force_original_aspect_ratio=increase,crop={tw}:{th}',
                '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-',
            ]
            res = subprocess.run(
                cmd, capture_output=True,
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0), timeout=8,
            )
            raw = res.stdout
            if len(raw) != tw * th * 3:
                continue
            im = Image.frombytes('RGB', (tw, th), raw)
            gray = im.convert('L')
            st = ImageStat.Stat(gray)
            mean_l = st.mean[0]
            std_l = st.stddev[0]
            # Penalize nearly pure black (<14) or pure white (>242) frames
            penalty = 0.15 if (mean_l < 14 or mean_l > 242) else 1.0
            score = std_l * penalty
            if score > best_score:
                best_score = score
                best_im = im
            if score >= 28.0:
                break
        except Exception:
            continue

    if best_im is not None:
        try:
            best_im.save(cache_file, 'PNG')
            return str(cache_file)
        except Exception:
            pass
    return ''


class MediaManager:
    """Stable ID-based Media store with bounded background workers, deduplication,
    natural sorting, accent-insensitive search, selection & Undo/Redo."""

    def __init__(self, ui):
        self.ui = ui
        self.items = {}          # id -> dict
        self.order = []          # list[id] in import/manual order
        self.path_index = {}     # normalized_path -> id
        self.selected_ids = set()
        self.anchor_id = None
        self.active_id = None
        self.sort_mode = SORT_MODES[0]
        self.filter_mode = FILTER_MODES[0]
        self.search_query = ''
        self.view_mode = 'grid'  # 'grid' | 'list'
        self.undo_stack = []
        self.redo_stack = []
        self._seq = 0
        self._pool = ThreadPoolExecutor(max_workers=3, thread_name_prefix='dm_media')
        self._closed = False
        self._futures = {}       # id -> Future
        self._thumb_tk = {}      # (id, size) -> PhotoImage

    def shutdown(self):
        self._closed = True
        for f in list(self._futures.values()):
            f.cancel()
        self._futures.clear()
        self._pool.shutdown(wait=False, cancel_futures=True)
        self._thumb_tk.clear()

    def _snapshot(self):
        return (
            {k: {kk: vv for kk, vv in v.items() if kk != '_photo'} for k, v in self.items.items()},
            list(self.order),
            set(self.selected_ids),
            self.active_id,
        )

    def _push_undo(self):
        self.undo_stack = (self.undo_stack + [self._snapshot()])[-40:]
        self.redo_stack.clear()

    def _restore(self, snap):
        items_copy, order_copy, sel_copy, act = snap
        self.items = items_copy
        self.order = order_copy
        self.path_index = {normalize_path(v['path']): k for k, v in self.items.items()}
        self.selected_ids = set(sel_copy) & set(self.items.keys())
        self.active_id = act if act in self.items else None
        self._sync_legacy_studio()

    def undo(self):
        if not self.undo_stack:
            return False
        self.redo_stack.append(self._snapshot())
        self._restore(self.undo_stack.pop())
        return True

    def redo(self):
        if not self.redo_stack:
            return False
        self.undo_stack.append(self._snapshot())
        self._restore(self.redo_stack.pop())
        return True

    def _sync_legacy_studio(self):
        """Keep Studio's legacy self.media / self.pick attributes synchronized."""
        self.ui.media = [self.items[i]['path'] for i in self.order if i in self.items]
        if self.active_id and self.active_id in self.items:
            self.ui.pick = self.items[self.active_id]['path']
        elif self.selected_ids:
            first = next(iter(self.selected_ids))
            self.ui.pick = self.items[first]['path'] if first in self.items else None
        else:
            self.ui.pick = self.ui.media[0] if self.ui.media else None

    def add_paths(self, paths, on_update=None):
        """Import one or many paths, deduplicating by normalized path, launching bounded metadata+thumb jobs."""
        added_ids = []
        skipped = 0
        invalid = 0
        for raw in paths:
            p = Path(raw)
            kind = detect_kind(p)
            if not kind:
                invalid += 1
                continue
            if not p.is_file():
                invalid += 1
                continue
            norm = normalize_path(p)
            if norm in self.path_index:
                skipped += 1
                continue
            mid = 'm_' + uuid.uuid4().hex[:10]
            self._seq += 1
            try:
                st = p.stat()
                sz, mt = st.st_size, st.st_mtime
            except OSError:
                sz, mt = 0, 0.0
            item = {
                'id': mid,
                'path': str(p.resolve()),
                'orig_name': p.name,
                'display_name': p.name,
                'kind': kind,
                'ext': p.suffix.lower().lstrip('.'),
                'size_bytes': sz,
                'mtime': mt,
                'dur_ms': 0,
                'w': 0, 'h': 0, 'fps': 0.0,
                'vcodec': '', 'acodec': '', 'rotation': 0,
                'sub_count': 0,
                'thumb_path': '',
                'imported_at': time.time(),
                'import_seq': self._seq,
                'manual_order': self._seq,
                'status': 'pending',
                'error_msg': '',
            }
            self.items[mid] = item
            self.order.append(mid)
            self.path_index[norm] = mid
            added_ids.append(mid)
            self._schedule_probe(mid, on_update=on_update)

        self._sync_legacy_studio()
        return added_ids, skipped, invalid

    def _schedule_probe(self, mid, force_thumb=False, on_update=None):
        if self._closed or mid not in self.items:
            return
        path = self.items[mid]['path']

        def work():
            if self._closed or mid not in self.items:
                return
            if not Path(path).is_file():
                def mark_missing():
                    if mid in self.items:
                        self.items[mid]['status'] = 'missing'
                        if on_update:
                            on_update(mid)
                self.ui.q.put(mark_missing)
                return
            try:
                meta = probe_media_full(path)
                thumb = generate_smart_thumbnail(path, meta.get('dur_ms', 0), force=force_thumb)
            except Exception as exc:
                def mark_err(err=str(exc)):
                    if mid in self.items:
                        self.items[mid]['status'] = 'error'
                        self.items[mid]['error_msg'] = err
                        if on_update:
                            on_update(mid)
                self.ui.q.put(mark_err)
                return

            def apply_meta():
                if self._closed or mid not in self.items:
                    return
                it = self.items[mid]
                it.update(meta)
                it['thumb_path'] = thumb
                it['status'] = 'ready'
                self._thumb_tk.pop((mid, 'grid'), None)
                self._thumb_tk.pop((mid, 'list'), None)
                if on_update:
                    on_update(mid)
            self.ui.q.put(apply_meta)

        fut = self._pool.submit(work)
        self._futures[mid] = fut

    def get_photo(self, mid, mode='grid', size=(116, 65)):
        it = self.items.get(mid)
        if not it or not it.get('thumb_path') or not Path(it['thumb_path']).is_file():
            return None
        key = (mid, mode, size)
        if key in self._thumb_tk:
            return self._thumb_tk[key]
        try:
            with Image.open(it['thumb_path']) as im:
                im = im.convert('RGBA')
                if im.size != size:
                    im = im.resize(size, Image.Resampling.LANCZOS)
                ph = ImageTk.PhotoImage(im, master=self.ui.r)
                self._thumb_tk[key] = ph
                return ph
        except Exception:
            return None

    def timeline_used_paths(self):
        used = set()
        if self.ui.m.get('file'):
            used.add(normalize_path(self.ui.m['file']))
        for c in self.ui.m.get('clips', []):
            fp = c.get('file')
            if fp:
                used.add(normalize_path(fp))
        return used

    def is_used_in_timeline(self, mid):
        it = self.items.get(mid)
        if not it:
            return False
        return normalize_path(it['path']) in self.timeline_used_paths()

    def visible_items(self):
        """Return filtered & sorted list of media item dicts (in-memory, zero FFprobe)."""
        used_paths = self.timeline_used_paths()
        q = strip_accents(self.search_query.strip())
        fm = self.filter_mode
        out = []
        for mid in self.order:
            it = self.items.get(mid)
            if not it:
                continue
            if fm == 'Video' and it['kind'] != 'Video':
                continue
            elif fm == 'Audio' and it['kind'] != 'Audio':
                continue
            elif fm == 'Hình ảnh' and it['kind'] != 'Image':
                continue
            elif fm == 'Phụ đề' and it['kind'] != 'Subtitle':
                continue
            elif fm == 'Đã đưa vào Timeline' and normalize_path(it['path']) not in used_paths:
                continue
            elif fm == 'Chưa sử dụng' and normalize_path(it['path']) in used_paths:
                continue
            elif fm == 'Tệp bị lỗi' and it['status'] != 'error':
                continue
            elif fm == 'Tệp bị thiếu' and it['status'] != 'missing':
                continue
            if q:
                hay = strip_accents(
                    f"{it['display_name']} {it['orig_name']} {it['ext']} {it['w']}x{it['h']} {it['kind']}"
                )
                if q not in hay:
                    continue
            out.append(it)

        sm = self.sort_mode
        if sm == 'Số tăng dần (1, 2, 3...)':
            out.sort(key=lambda x: natural_key(x['display_name']))
        elif sm == 'Số giảm dần (10, 9, 8...)':
            out.sort(key=lambda x: natural_key(x['display_name']), reverse=True)
        elif sm == 'Tên A → Z':
            out.sort(key=lambda x: strip_accents(x['display_name']))
        elif sm == 'Tên Z → A':
            out.sort(key=lambda x: strip_accents(x['display_name']), reverse=True)
        elif sm == 'Thứ tự nhập':
            out.sort(key=lambda x: x['import_seq'])
        elif sm == 'Mới nhập gần nhất':
            out.sort(key=lambda x: x['import_seq'], reverse=True)
        elif sm == 'Ngày tạo mới nhất':
            out.sort(key=lambda x: x['mtime'], reverse=True)
        elif sm == 'Ngày tạo cũ nhất':
            out.sort(key=lambda x: x['mtime'])
        elif sm == 'Thời lượng tăng dần':
            out.sort(key=lambda x: x['dur_ms'])
        elif sm == 'Thời lượng giảm dần':
            out.sort(key=lambda x: x['dur_ms'], reverse=True)
        elif sm == 'Dung lượng tăng dần':
            out.sort(key=lambda x: x['size_bytes'])
        elif sm == 'Dung lượng giảm dần':
            out.sort(key=lambda x: x['size_bytes'], reverse=True)
        elif sm == 'Độ phân giải cao nhất':
            out.sort(key=lambda x: x['w'] * x['h'], reverse=True)
        elif sm == 'Độ phân giải thấp nhất':
            out.sort(key=lambda x: x['w'] * x['h'])
        elif sm == 'Theo loại Media':
            rank = {'Video': 0, 'Audio': 1, 'Image': 2, 'Subtitle': 3}
            out.sort(key=lambda x: (rank.get(x['kind'], 9), natural_key(x['display_name'])))
        elif sm == 'Sắp xếp thủ công':
            out.sort(key=lambda x: x['manual_order'])
        return out

    def select_single(self, mid):
        self.selected_ids = {mid} if mid in self.items else set()
        self.anchor_id = mid
        self.active_id = mid
        self._sync_legacy_studio()

    def toggle_select(self, mid):
        if mid not in self.items:
            return
        if mid in self.selected_ids:
            self.selected_ids.remove(mid)
            if self.active_id == mid:
                self.active_id = next(iter(self.selected_ids), None)
        else:
            self.selected_ids.add(mid)
            self.active_id = mid
        self.anchor_id = mid
        self._sync_legacy_studio()

    def select_range(self, mid, additive=False):
        vis_ids = [x['id'] for x in self.visible_items()]
        if mid not in vis_ids:
            return
        if not self.anchor_id or self.anchor_id not in vis_ids:
            return self.select_single(mid)
        a, b = vis_ids.index(self.anchor_id), vis_ids.index(mid)
        lo, hi = min(a, b), max(a, b)
        span = set(vis_ids[lo:hi + 1])
        if additive:
            self.selected_ids |= span
        else:
            self.selected_ids = span
        self.active_id = mid
        self._sync_legacy_studio()

    def select_all_visible(self):
        vis_ids = [x['id'] for x in self.visible_items()]
        self.selected_ids |= set(vis_ids)
        if vis_ids:
            self.active_id = vis_ids[0]
        self._sync_legacy_studio()

    def deselect_all(self, only_visible=False):
        if only_visible:
            vis_ids = {x['id'] for x in self.visible_items()}
            self.selected_ids -= vis_ids
        else:
            self.selected_ids.clear()
        if self.active_id not in self.selected_ids:
            self.active_id = next(iter(self.selected_ids), None)
        self._sync_legacy_studio()

    def invert_selection_visible(self):
        vis_ids = {x['id'] for x in self.visible_items()}
        for mid in vis_ids:
            if mid in self.selected_ids:
                self.selected_ids.remove(mid)
            else:
                self.selected_ids.add(mid)
        self.active_id = next(iter(self.selected_ids), None)
        self._sync_legacy_studio()

    def remove_ids(self, ids):
        """Safely remove references from library ONLY (never deletes disk files or Timeline clips)."""
        target = [mid for mid in ids if mid in self.items]
        if not target:
            return 0
        self._push_undo()
        for mid in target:
            fut = self._futures.pop(mid, None)
            if fut:
                fut.cancel()
            it = self.items.pop(mid)
            self.path_index.pop(normalize_path(it['path']), None)
            if mid in self.order:
                self.order.remove(mid)
            self.selected_ids.discard(mid)
            for k in [tk_k for tk_k in self._thumb_tk if tk_k[0] == mid]:
                self._thumb_tk.pop(k, None)
        if self.active_id not in self.items:
            self.active_id = next(iter(self.selected_ids), None)
        self._sync_legacy_studio()
        return len(target)

    def clear_all(self):
        if not self.items:
            return 0
        return self.remove_ids(list(self.order))

    def rename_display(self, mid, new_name):
        if mid in self.items and new_name.strip():
            self._push_undo()
            self.items[mid]['display_name'] = new_name.strip()
            return True
        return False

    def relink_path(self, mid, new_path, on_update=None):
        if mid not in self.items or not Path(new_path).is_file():
            return False
        it = self.items[mid]
        self.path_index.pop(normalize_path(it['path']), None)
        it['path'] = str(Path(new_path).resolve())
        it['orig_name'] = Path(new_path).name
        it['status'] = 'pending'
        self.path_index[normalize_path(it['path'])] = mid
        self._schedule_probe(mid, force_thumb=True, on_update=on_update)
        self._sync_legacy_studio()
        return True

    def check_missing_files(self):
        missing = 0
        for it in self.items.values():
            if not Path(it['path']).is_file():
                it['status'] = 'missing'
                missing += 1
        return missing


class MediaLibraryPanel(tk.Frame):
    """6-zone professional Media Library Panel matching the Gruvbox Material reference."""

    def __init__(self, parent, ui, manager):
        self.ui = ui
        self.tm = ui.tm
        self.mgr = manager
        super().__init__(parent, bg=self.tm.get('main_panel_bg'), padx=7, pady=6)
        self._bg_role = 'main_panel_bg'
        self.tm.register(self, bg='main_panel_bg')

        self._hover_id = None
        self._card_rects = []   # (x1, y1, x2, y2, cb_rect, mid)
        self._rubber = None     # (x0, y0, rect_id)
        self._drag_media = None
        self._search_visible = False
        self._search_after = None
        self._resize_after = None

        self._build_header()
        self._build_import_bar()
        self._build_sort_bar()
        self._build_selection_bar()
        self._build_search_bar()
        self._build_footer()
        self._build_canvas()
        self._bind_shortcuts()

        self.tm.subscribe(lambda _c: self.render(), owner=self)
        self.bind('<Destroy>', self._on_destroy)
        self.render()

    def _on_destroy(self, e):
        if e.widget is not self:
            return
        for tok in (self._resize_after, self._search_after):
            if tok:
                try:
                    self.after_cancel(tok)
                except Exception:
                    pass
        self._resize_after = self._search_after = None

    # ---------- ZONE 1: HEADER ----------
    def _build_header(self):
        p = self.tm.colors
        hdr = tk.Frame(self, bg=p['main_panel_bg'], height=30)
        self.tm.register(hdr, bg='main_panel_bg')
        hdr.pack(fill='x', pady=(0, 5))

        self.title_lbl = tk.Label(
            hdr, text='Thư viện Media', bg=p['main_panel_bg'], fg=p['text_primary'],
            font=('Segoe UI Semibold', -13), anchor='w',
        )
        self.tm.register(self.title_lbl, bg='main_panel_bg', fg='text_primary')
        self.title_lbl.pack(side='left')

        self.btn_more_hdr = self._mini_btn(hdr, '⋯', 'Tùy chọn thư viện', self._open_lib_menu)
        self.btn_more_hdr.pack(side='right', padx=(2, 0))
        self.btn_list = self._mini_btn(hdr, '☰', 'Hiển thị dạng danh sách (List View)', lambda: self.set_view_mode('list'))
        self.btn_list.pack(side='right', padx=2)
        self.btn_grid = self._mini_btn(hdr, '⊞', 'Hiển thị dạng lưới (Grid View)', lambda: self.set_view_mode('grid'))
        self.btn_grid.pack(side='right', padx=2)
        self._style_view_buttons()

    def _mini_btn(self, parent, text, tip, cmd):
        p = self.tm.colors
        b = tk.Button(
            parent, text=text, command=cmd, bd=0, relief='flat', width=3, pady=2,
            bg=p['main_panel_bg'], fg=p['text_secondary'],
            activebackground=p['hover_bg'], activeforeground=p['text_primary'],
            font=('Segoe UI', -12), cursor='hand2',
        )
        self.tm.register(b, bg='main_panel_bg', fg='text_secondary',
                         activebackground='hover_bg', activeforeground='text_primary')
        base_icons.hint(b, tip)
        return b

    def _style_view_buttons(self):
        for mode, btn_w in (('grid', self.btn_grid), ('list', self.btn_list)):
            active = (self.mgr.view_mode == mode)
            if active:
                self.tm.rebind(btn_w, bg='accent_bg', fg='accent',
                               activebackground='accent_bg', activeforeground='accent')
            else:
                self.tm.rebind(btn_w, bg='main_panel_bg', fg='text_secondary',
                               activebackground='hover_bg', activeforeground='text_primary')

    # ---------- ZONE 2: IMPORT TOOLBAR ----------
    def _build_import_bar(self):
        p = self.tm.colors
        row = tk.Frame(self, bg=p['main_panel_bg'])
        self.tm.register(row, bg='main_panel_bg')
        row.pack(fill='x', pady=(0, 6))

        self.btn_import = tk.Button(
            row, text='+ Nhập Media', command=self.import_files,
            bg=p['accent'], fg=p['active_button_text'],
            activebackground=p['accent_pressed'], activeforeground=p['active_button_text'],
            bd=0, relief='flat', padx=8, pady=4, cursor='hand2',
            font=('Segoe UI Semibold', -11),
        )
        self.tm.register(
            self.btn_import, bg='accent', fg='active_button_text',
            activebackground='accent_pressed', activeforeground='active_button_text',
        )
        self.btn_import.pack(side='left', fill='x', expand=True, padx=(0, 4))
        self.btn_import.bind('<Button-3>', lambda e: self._open_import_menu(e))
        base_icons.hint(self.btn_import, 'Nhập Video / Audio / Ảnh / Phụ đề · Ctrl+I (Chuột phải để chọn thêm)')

        self.btn_url = tk.Button(
            row, text='↓ Tải URL', command=self.open_url_dialog,
            bg=p['card_bg'], fg=p['status_info'],
            activebackground=p['hover_bg'], activeforeground=p['text_primary'],
            bd=0, relief='flat', padx=7, pady=4, cursor='hand2', font=('Segoe UI', -11),
        )
        self.tm.register(self.btn_url, bg='card_bg', fg='status_info',
                         activebackground='hover_bg', activeforeground='text_primary')
        self.btn_url.pack(side='left', padx=(0, 4))
        base_icons.hint(self.btn_url, 'Tải Media từ URL trực tiếp')

        self.btn_capcut = tk.Button(
            row, text='📁 CapCut', command=self._open_capcut_menu,
            bg=p['card_bg'], fg=p['status_warn'],
            activebackground=p['hover_bg'], activeforeground=p['text_primary'],
            bd=0, relief='flat', padx=7, pady=4, cursor='hand2', font=('Segoe UI', -11),
        )
        self.tm.register(self.btn_capcut, bg='card_bg', fg='status_warn',
                         activebackground='hover_bg', activeforeground='text_primary')
        self.btn_capcut.pack(side='left')
        base_icons.hint(self.btn_capcut, 'Nhập thư mục Media / video xuất từ CapCut')

    # ---------- ZONE 3: SORT BAR ----------
    def _build_sort_bar(self):
        p = self.tm.colors
        row = tk.Frame(self, bg=p['main_panel_bg'])
        self.tm.register(row, bg='main_panel_bg')
        row.pack(fill='x', pady=(0, 5))

        lbl = tk.Label(row, text='Sắp xếp:', bg=p['main_panel_bg'], fg=p['text_muted'],
                       font=('Segoe UI', -10))
        self.tm.register(lbl, bg='main_panel_bg', fg='text_muted')
        lbl.pack(side='left', padx=(0, 5))

        self.sort_var = tk.StringVar(value=self.mgr.sort_mode)
        self.sort_cb = ttk.Combobox(row, textvariable=self.sort_var, values=SORT_MODES, state='readonly')
        self.sort_cb.pack(side='left', fill='x', expand=True)
        self.sort_var.trace_add('write', self._on_sort_change)

    # ---------- ZONE 4: SELECTION & MANAGEMENT TOOLBAR ----------
    def _build_selection_bar(self):
        p = self.tm.colors
        bar = tk.Frame(self, bg=p['card_bg'], padx=5, pady=3,
                       highlightthickness=1, highlightbackground=p['border_secondary'])
        self.tm.register(bar, bg='card_bg', highlightbackground='border_secondary')
        bar.pack(fill='x', pady=(0, 5))

        self.chk_all = tk.Button(
            bar, text='☐ Chọn tất cả', command=self.toggle_select_all,
            bg=p['card_bg'], fg=p['text_secondary'],
            activebackground=p['hover_bg'], activeforeground=p['text_primary'],
            bd=0, relief='flat', padx=3, pady=1, cursor='hand2', font=('Segoe UI', -10),
        )
        self.tm.register(self.chk_all, bg='card_bg', fg='text_secondary',
                         activebackground='hover_bg', activeforeground='text_primary')
        self.chk_all.pack(side='left')
        base_icons.hint(self.chk_all, 'Chọn / Bỏ chọn tất cả tệp đang hiển thị · Ctrl+A')

        self.count_lbl = tk.Label(
            bar, text='0/0', bg=p['card_bg'], fg=p['text_muted'], font=('Segoe UI', -10, 'bold'),
        )
        self.tm.register(self.count_lbl, bg='card_bg', fg='text_muted')
        self.count_lbl.pack(side='left', padx=(6, 0))

        self.btn_sel_more = tk.Button(
            bar, text='⋯', command=self._open_lib_menu,
            bg=p['card_bg'], fg=p['text_secondary'],
            activebackground=p['hover_bg'], activeforeground=p['text_primary'],
            bd=0, relief='flat', padx=4, pady=1, cursor='hand2', font=('Segoe UI', -11),
        )
        self.tm.register(self.btn_sel_more, bg='card_bg', fg='text_secondary',
                         activebackground='hover_bg', activeforeground='text_primary')
        self.btn_sel_more.pack(side='right')
        base_icons.hint(self.btn_sel_more, 'Thao tác hàng loạt / Đảo chọn / Xóa toàn bộ')

        self.btn_del = tk.Button(
            bar, text='🗑', command=self.delete_selected,
            bg=p['card_bg'], fg=p['text_disabled'],
            activebackground=p['hover_bg'], activeforeground=p['status_err'],
            bd=0, relief='flat', padx=4, pady=1, cursor='hand2', font=('Segoe UI', -11),
            state='disabled',
        )
        self.tm.register(self.btn_del, bg='card_bg', activebackground='hover_bg')
        self.btn_del.bind('<Enter>', lambda e: self.btn_del.configure(fg=self.tm.get('status_err')) if self.btn_del['state'] == 'normal' else None)
        self.btn_del.bind('<Leave>', lambda e: self._update_selection_controls())
        self.btn_del.pack(side='right', padx=(2, 2))
        base_icons.hint(self.btn_del, 'Xóa khỏi thư viện (giữ tệp gốc) · Delete')

        self.btn_find = tk.Button(
            bar, text='🔍', command=self.toggle_search,
            bg=p['card_bg'], fg=p['text_secondary'],
            activebackground=p['hover_bg'], activeforeground=p['accent'],
            bd=0, relief='flat', padx=4, pady=1, cursor='hand2', font=('Segoe UI', -11),
        )
        self.tm.register(self.btn_find, bg='card_bg', fg='text_secondary',
                         activebackground='hover_bg', activeforeground='accent')
        self.btn_find.pack(side='right')
        base_icons.hint(self.btn_find, 'Tìm kiếm & lọc Media · Ctrl+F')

    # ---------- COLLAPSIBLE SEARCH & FILTER BAR ----------
    def _build_search_bar(self):
        p = self.tm.colors
        self.search_frame = tk.Frame(self, bg=p['main_panel_bg'])
        self.tm.register(self.search_frame, bg='main_panel_bg')

        self.search_var = tk.StringVar(value='')
        self.search_ent = tk.Entry(
            self.search_frame, textvariable=self.search_var, bd=0,
            bg=p['input_bg'], fg=p['text_primary'], insertbackground=p['text_primary'],
            highlightthickness=1, highlightbackground=p['input_border'], highlightcolor=p['focus_border'],
            font=('Segoe UI', -11),
        )
        self.tm.register(
            self.search_ent, bg='input_bg', fg='text_primary', insertbackground='text_primary',
            highlightbackground='input_border', highlightcolor='focus_border',
        )
        self.search_ent.pack(fill='x', pady=(0, 4), ipady=3)
        self.search_var.trace_add('write', self._on_search_change)

        frow = tk.Frame(self.search_frame, bg=p['main_panel_bg'])
        self.tm.register(frow, bg='main_panel_bg')
        frow.pack(fill='x', pady=(0, 4))
        fl = tk.Label(frow, text='Lọc:', bg=p['main_panel_bg'], fg=p['text_muted'], font=('Segoe UI', -10))
        self.tm.register(fl, bg='main_panel_bg', fg='text_muted')
        fl.pack(side='left', padx=(0, 4))
        self.filter_var = tk.StringVar(value=FILTER_MODES[0])
        self.filter_cb = ttk.Combobox(frow, textvariable=self.filter_var, values=FILTER_MODES, state='readonly')
        self.filter_cb.pack(side='left', fill='x', expand=True)
        self.filter_var.trace_add('write', self._on_filter_change)

    # ---------- ZONE 6: FIXED FOOTER ----------
    def _build_footer(self):
        p = self.tm.colors
        foot = tk.Frame(self, bg=p['main_panel_bg'])
        self.tm.register(foot, bg='main_panel_bg')
        foot.pack(side='bottom', fill='x', pady=(6, 0))

        row1 = tk.Frame(foot, bg=p['main_panel_bg'])
        self.tm.register(row1, bg='main_panel_bg')
        row1.pack(fill='x', pady=(0, 5))

        tl = tk.Label(row1, text='Track:', bg=p['main_panel_bg'], fg=p['text_muted'], font=('Segoe UI', -10))
        self.tm.register(tl, bg='main_panel_bg', fg='text_muted')
        tl.pack(side='left', padx=(0, 4))

        self.track_var = tk.StringVar(value='V1 Video')
        self.track_cb = ttk.Combobox(row1, textvariable=self.track_var, values=self._dynamic_tracks(), state='readonly', width=12)
        self.track_cb.pack(side='left', fill='x', expand=True, padx=(0, 4))

        for txt, tip, fn in (('+V', 'Thêm Track Video mới', self.add_video_track), ('+A', 'Thêm Track Audio mới', self.add_audio_track)):
            b = tk.Button(
                row1, text=txt, command=fn, bg=p['card_bg'], fg=p['text_secondary'],
                activebackground=p['hover_bg'], activeforeground=p['accent'],
                bd=0, relief='flat', padx=6, pady=2, cursor='hand2', font=('Segoe UI Semibold', -10),
            )
            self.tm.register(b, bg='card_bg', fg='text_secondary',
                             activebackground='hover_bg', activeforeground='accent')
            b.pack(side='left', padx=2)
            base_icons.hint(b, tip)

        row2 = tk.Frame(foot, bg=p['main_panel_bg'])
        self.tm.register(row2, bg='main_panel_bg')
        row2.pack(fill='x')

        self.btn_add_tl = tk.Button(
            row2, text='+ Thêm vào Timeline', command=self.add_selected_to_timeline,
            bg=p['card_bg'], fg=p['text_disabled'],
            activebackground=p['accent_hover'], activeforeground=p['active_button_text'],
            bd=0, relief='flat', padx=6, pady=5, cursor='hand2', font=('Segoe UI Semibold', -11),
            state='disabled',
        )
        self.tm.register(self.btn_add_tl, bg='card_bg')
        self.btn_add_tl.pack(side='left', fill='x', expand=True, padx=(0, 4))
        base_icons.hint(self.btn_add_tl, 'Thêm các tệp đã chọn vào Timeline · Ctrl+Enter')

        self.btn_add_all = tk.Button(
            row2, text='+ Tất cả', command=self.add_all_to_timeline,
            bg=p['card_bg'], fg=p['text_secondary'],
            activebackground=p['hover_bg'], activeforeground=p['text_primary'],
            bd=0, relief='flat', padx=8, pady=5, cursor='hand2', font=('Segoe UI', -11),
        )
        self.tm.register(self.btn_add_all, bg='card_bg', fg='text_secondary',
                         activebackground='hover_bg', activeforeground='text_primary')
        self.btn_add_all.pack(side='left')
        base_icons.hint(self.btn_add_all, 'Thêm toàn bộ Media đang hiển thị vào Timeline (1 bước Undo)')

    # ---------- ZONE 5: SCROLLABLE MEDIA CANVAS ----------
    def _build_canvas(self):
        p = self.tm.colors
        wrap = tk.Frame(self, bg=p['card_bg'], highlightthickness=1, highlightbackground=p['border_secondary'])
        self.tm.register(wrap, bg='card_bg', highlightbackground='border_secondary')
        wrap.pack(fill='both', expand=True)

        self.canvas = tk.Canvas(wrap, bg=p['card_bg'], highlightthickness=0, bd=0, takefocus=1)
        self.tm.register(self.canvas, bg='card_bg')
        self.vbar = ttk.Scrollbar(wrap, orient='vertical', command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=self.vbar.set)
        self.vbar.pack(side='right', fill='y')
        self.canvas.pack(side='left', fill='both', expand=True)

        # Expose pool alias for backward compatibility
        self.ui.pool = self.canvas

        self.canvas.bind('<Configure>', self._on_canvas_resize)
        self.canvas.bind('<Button-1>', self._on_press)
        self.canvas.bind('<B1-Motion>', self._on_drag)
        self.canvas.bind('<ButtonRelease-1>', self._on_release)
        self.canvas.bind('<Double-Button-1>', self._on_double_click)
        self.canvas.bind('<Button-3>', self._on_right_click)
        self.canvas.bind('<Motion>', self._on_motion)
        self.canvas.bind('<Leave>', lambda e: self._set_hover(None))
        self.canvas.bind('<MouseWheel>', lambda e: self.canvas.yview_scroll(-1 if e.delta > 0 else 1, 'units'))
        self.canvas.bind('<Button-4>', lambda e: self.canvas.yview_scroll(-1, 'units'))
        self.canvas.bind('<Button-5>', lambda e: self.canvas.yview_scroll(1, 'units'))

    def _bind_shortcuts(self):
        c = self.canvas
        c.bind('<Control-a>', lambda e: (self.mgr.select_all_visible(), self.render(), 'break')[2])
        c.bind('<Control-A>', lambda e: (self.mgr.select_all_visible(), self.render(), 'break')[2])
        c.bind('<Control-Shift-I>', lambda e: (self.mgr.invert_selection_visible(), self.render(), 'break')[2])
        c.bind('<Control-Shift-i>', lambda e: (self.mgr.invert_selection_visible(), self.render(), 'break')[2])
        c.bind('<Delete>', lambda e: (self.delete_selected(), 'break')[1])
        c.bind('<Escape>', lambda e: (self.mgr.deselect_all(), self.render(), 'break')[2])
        c.bind('<Control-z>', lambda e: (self.undo_library(), 'break')[1])
        c.bind('<Control-y>', lambda e: (self.redo_library(), 'break')[1])
        c.bind('<Control-f>', lambda e: (self.toggle_search(force_open=True), 'break')[1])
        c.bind('<F2>', lambda e: (self.rename_active(), 'break')[1])
        c.bind('<Return>', lambda e: (self.preview_active(), 'break')[1])
        c.bind('<Control-Return>', lambda e: (self.add_selected_to_timeline(), 'break')[1])
        c.bind('<Home>', lambda e: (self.canvas.yview_moveto(0.0), 'break')[1])
        c.bind('<End>', lambda e: (self.canvas.yview_moveto(1.0), 'break')[1])
        c.bind('<Prior>', lambda e: (self.canvas.yview_scroll(-4, 'units'), 'break')[1])
        c.bind('<Next>', lambda e: (self.canvas.yview_scroll(4, 'units'), 'break')[1])

    # ---------- TRACKS ----------
    def _dynamic_tracks(self):
        tracks = [f'{k} {v}' for k, v in C.TRACKS.items()]
        extra = getattr(self.ui, 'extra_tracks', [])
        return tracks + extra

    def add_video_track(self):
        extra = getattr(self.ui, 'extra_tracks', [])
        n = 3 + sum(1 for x in extra if x.startswith('V'))
        name = f'V{n} Video'
        extra.append(name)
        self.ui.extra_tracks = extra
        self.track_cb.configure(values=self._dynamic_tracks())
        self.track_var.set(name)
        self.ui.status('Đã tạo Track ' + name)

    def add_audio_track(self):
        extra = getattr(self.ui, 'extra_tracks', [])
        n = 4 + sum(1 for x in extra if x.startswith('A'))
        name = f'A{n} Audio'
        extra.append(name)
        self.ui.extra_tracks = extra
        self.track_cb.configure(values=self._dynamic_tracks())
        self.track_var.set(name)
        self.ui.status('Đã tạo Track ' + name)

    # ---------- RENDER GRID / LIST ----------
    def _on_canvas_resize(self, _e=None):
        if self._resize_after:
            try:
                self.after_cancel(self._resize_after)
            except Exception:
                pass
        self._resize_after = self.after(30, self.render)

    def set_view_mode(self, mode):
        if mode in ('grid', 'list') and mode != self.mgr.view_mode:
            self.mgr.view_mode = mode
            self._style_view_buttons()
            self.render()

    def _on_sort_change(self, *_):
        self.mgr.sort_mode = self.sort_var.get()
        self.render()

    def _on_filter_change(self, *_):
        self.mgr.filter_mode = self.filter_var.get()
        self.render()

    def _on_search_change(self, *_):
        if self._search_after:
            try:
                self.after_cancel(self._search_after)
            except Exception:
                pass
        self._search_after = self.after(80, self._apply_search)

    def _apply_search(self):
        self._search_after = None
        self.mgr.search_query = self.search_var.get()
        self.render()

    def toggle_search(self, force_open=False):
        if force_open and self._search_visible:
            self.search_ent.focus_set()
            return
        self._search_visible = not self._search_visible if not force_open else True
        if self._search_visible:
            self.search_frame.pack(fill='x', before=self.canvas.master)
            self.search_ent.focus_set()
        else:
            self.search_frame.pack_forget()
            if self.search_var.get():
                self.search_var.set('')
            if self.filter_var.get() != FILTER_MODES[0]:
                self.filter_var.set(FILTER_MODES[0])

    def _update_selection_controls(self):
        vis = self.mgr.visible_items()
        vis_ids = {x['id'] for x in vis}
        total_all = len(self.mgr.items)
        sel_vis = len(self.mgr.selected_ids & vis_ids)
        sel_hidden = len(self.mgr.selected_ids - vis_ids)
        sel_total = len(self.mgr.selected_ids)

        self.title_lbl.configure(text=f'Thư viện Media  ({total_all})' if total_all else 'Thư viện Media')
        if sel_hidden > 0:
            self.count_lbl.configure(text=f'{sel_vis}/{len(vis)} (+{sel_hidden} ẩn)')
        else:
            self.count_lbl.configure(text=f'{sel_vis}/{len(vis)}')

        if len(vis) > 0 and sel_vis == len(vis):
            self.chk_all.configure(text='☑ Chọn tất cả', fg=self.tm.get('accent'))
        elif sel_vis > 0:
            self.chk_all.configure(text='◩ Chọn tất cả', fg=self.tm.get('accent'))
        else:
            self.chk_all.configure(text='☐ Chọn tất cả', fg=self.tm.get('text_secondary'))

        if sel_total > 0:
            self.btn_del.configure(state='normal', fg=self.tm.get('text_secondary'))
            lbl = f'+ Thêm {sel_total} tệp vào Timeline' if sel_total > 1 else '+ Thêm vào Timeline'
            self.btn_add_tl.configure(
                state='normal', text=lbl,
                bg=self.tm.get('accent'), fg=self.tm.get('active_button_text'),
            )
        else:
            self.btn_del.configure(state='disabled', fg=self.tm.get('text_disabled'))
            self.btn_add_tl.configure(
                state='disabled', text='+ Thêm vào Timeline',
                bg=self.tm.get('card_bg'), fg=self.tm.get('text_disabled'),
            )

    def render(self):
        if not self.winfo_exists():
            return
        c = self.canvas
        yv = c.yview()
        c.delete('all')
        self._card_rects = []
        p = self.tm.colors
        vis = self.mgr.visible_items()
        self._update_selection_controls()

        cw = max(180, c.winfo_width())
        if not vis:
            cx, cy = cw // 2, max(120, c.winfo_height() // 2)
            c.create_image(cx, cy - 34, image=base_icons.icon(c, 'rail_media'))
            msg = 'Không tìm thấy Media phù hợp.' if (self.mgr.items and (self.mgr.search_query or self.mgr.filter_mode != FILTER_MODES[0])) else 'Chưa có tệp Media nào.'
            sub = 'Thử xóa bộ lọc hoặc từ khóa tìm kiếm.' if self.mgr.items else 'Nhấn "+ Nhập Media" để thêm video, ảnh hoặc âm thanh.'
            c.create_text(cx, cy, text=msg, fill=p['text_primary'], font=('Segoe UI Semibold', -12))
            c.create_text(cx, cy + 24, text=sub, fill=p['text_muted'], width=max(140, cw - 24), justify='center', font=('Segoe UI', -10))
            c.configure(scrollregion=(0, 0, cw, max(200, c.winfo_height())))
            return

        if self.mgr.view_mode == 'grid':
            self._render_grid(c, vis, cw, p)
        else:
            self._render_list(c, vis, cw, p)
        try:
            c.yview_moveto(yv[0])
        except Exception:
            pass

    def _render_grid(self, c, vis, cw, p):
        pad = 6
        gap_x, gap_y = 6, 7
        cols = max(1, min(4, (cw - pad * 2 + gap_x) // 116))
        if cw >= 220 and cols == 1:
            cols = 2
        card_w = max(92, (cw - pad * 2 - gap_x * (cols - 1)) // cols)
        thumb_h = max(56, round(card_w * 0.57))
        name_h = 22
        card_h = thumb_h + name_h
        multi_active = len(self.mgr.selected_ids) > 1

        for idx, it in enumerate(vis):
            mid = it['id']
            row, col = divmod(idx, cols)
            x1 = pad + col * (card_w + gap_x)
            y1 = pad + row * (card_h + gap_y)
            x2, y2 = x1 + card_w, y1 + card_h

            selected = mid in self.mgr.selected_ids
            hovered = mid == self._hover_id
            border_c = p['status_err'] if it['status'] == 'error' else (p['accent'] if selected else (p['border_primary'] if hovered else p['border_secondary']))
            border_w = 2 if selected else 1
            card_bg = p['selected_bg'] if selected else (p['hover_bg'] if hovered else p['input_bg'])

            c.create_rectangle(x1, y1, x2, y2, fill=card_bg, outline=border_c, width=border_w)
            # Thumbnail region
            thumb_bg = p['clip_audio'] if it['kind'] == 'Audio' else (p['app_bg'] if it['status'] != 'missing' else '#141414')
            c.create_rectangle(x1 + 1, y1 + 1, x2 - 1, y1 + thumb_h, fill=thumb_bg, outline='')

            photo = self.mgr.get_photo(mid, 'grid', (max(10, card_w - 2), max(10, thumb_h - 1)))
            if photo and it['status'] != 'missing':
                c.create_image(x1 + 1, y1 + 1, anchor='nw', image=photo)
            else:
                glyph = '⚠' if it['status'] in ('error', 'missing') else ('♫' if it['kind'] == 'Audio' else ('CC' if it['kind'] == 'Subtitle' else '🎬'))
                c.create_text((x1 + x2) / 2, y1 + thumb_h / 2, text=glyph, fill=p['status_err'] if it['status'] in ('error', 'missing') else p['text_muted'], font=('Segoe UI Semibold', -14))

            # Top-left badge: Resolution or Type
            tl_txt = f"{it['w']}×{it['h']}" if (it['w'] and it['h']) else (f"{it['sub_count']} câu" if it['kind'] == 'Subtitle' and it['sub_count'] else it['ext'].upper())
            if tl_txt:
                bw = min(card_w - 24, len(tl_txt) * 5 + 8)
                c.create_rectangle(x1 + 3, y1 + 3, x1 + 3 + bw, y1 + 16, fill='#111111', outline='')
                c.create_text(x1 + 6, y1 + 9, text=tl_txt, anchor='w', fill='#F2F2F2', font=('Segoe UI', -9))

            # Bottom-left badge: FPS (for Video)
            if it['kind'] == 'Video' and it['fps'] > 0:
                fps_txt = f"{it['fps']:.0f}fps"
                fw = len(fps_txt) * 5 + 8
                c.create_rectangle(x1 + 3, y1 + thumb_h - 15, x1 + 3 + fw, y1 + thumb_h - 2, fill='#111111', outline='')
                c.create_text(x1 + 6, y1 + thumb_h - 8, text=fps_txt, anchor='w', fill='#89B4FA', font=('Segoe UI Semibold', -9))

            # Bottom-right badge: Duration
            if it['dur_ms'] > 0:
                d_txt = fmt_dur(it['dur_ms'])
                dw = len(d_txt) * 5 + 8
                c.create_rectangle(x2 - 3 - dw, y1 + thumb_h - 15, x2 - 3, y1 + thumb_h - 2, fill='#111111', outline='')
                c.create_text(x2 - 6, y1 + thumb_h - 8, text=d_txt, anchor='e', fill='#FFFFFF', font=('Segoe UI Semibold', -9))

            # Top-right Checkbox (always hit-testable; visible on Hover, Selected, or Multi-select)
            cb_rect = (x2 - 19, y1 + 3, x2 - 3, y1 + 19)
            if selected or hovered or multi_active:
                c.create_rectangle(*cb_rect, fill=p['accent'] if selected else '#1C1C1C', outline=p['accent'] if selected else '#D4BE98', width=1)
                if selected:
                    c.create_text((cb_rect[0] + cb_rect[2]) / 2, (cb_rect[1] + cb_rect[3]) / 2, text='✓', fill=p['active_button_text'], font=('Segoe UI', -10, 'bold'))

            # Filename bar below thumbnail
            max_ch = max(8, int((card_w - 8) / 6.2))
            nm = it['display_name']
            shown = nm if len(nm) <= max_ch else nm[:max_ch - 1] + '…'
            c.create_text(
                x1 + 5, y1 + thumb_h + name_h / 2, text=shown, anchor='w',
                fill=p['accent'] if selected else p['text_primary'],
                font=('Segoe UI Semibold' if selected else 'Segoe UI', -10),
            )
            self._card_rects.append((x1, y1, x2, y2, cb_rect, mid))

        total_rows = (len(vis) + cols - 1) // cols
        c.configure(scrollregion=(0, 0, cw, pad * 2 + total_rows * (card_h + gap_y)))

    def _render_list(self, c, vis, cw, p):
        pad = 5
        row_h = 52
        gap = 4
        for idx, it in enumerate(vis):
            mid = it['id']
            x1, y1 = pad, pad + idx * (row_h + gap)
            x2, y2 = cw - pad, y1 + row_h
            selected = mid in self.mgr.selected_ids
            hovered = mid == self._hover_id
            bg = p['selected_bg'] if selected else (p['hover_bg'] if hovered else p['input_bg'])
            bd = p['accent'] if selected else p['border_secondary']
            c.create_rectangle(x1, y1, x2, y2, fill=bg, outline=bd, width=2 if selected else 1)

            cb_rect = (x1 + 6, y1 + 18, x1 + 22, y1 + 34)
            c.create_rectangle(*cb_rect, fill=p['accent'] if selected else p['card_bg'], outline=p['accent'] if selected else p['border_primary'])
            if selected:
                c.create_text(x1 + 14, y1 + 26, text='✓', fill=p['active_button_text'], font=('Segoe UI', -10, 'bold'))

            tx, ty = x1 + 28, y1 + 6
            tw, th = 64, 40
            c.create_rectangle(tx, ty, tx + tw, ty + th, fill=p['app_bg'], outline='')
            photo = self.mgr.get_photo(mid, 'list', (tw, th))
            if photo and it['status'] != 'missing':
                c.create_image(tx, ty, anchor='nw', image=photo)
            else:
                c.create_text(tx + tw / 2, ty + th / 2, text=it['ext'].upper()[:4], fill=p['text_muted'], font=('Segoe UI', -9))

            nx = tx + tw + 8
            max_ch = max(12, int((x2 - nx - 10) / 6.5))
            nm = it['display_name']
            shown = nm if len(nm) <= max_ch else nm[:max_ch - 1] + '…'
            c.create_text(nx, y1 + 16, text=shown, anchor='w', fill=p['accent'] if selected else p['text_primary'], font=('Segoe UI Semibold', -11))
            meta_parts = []
            if it['dur_ms']:
                meta_parts.append(fmt_dur(it['dur_ms']))
            if it['w'] and it['h']:
                meta_parts.append(f"{it['w']}×{it['h']}")
            if cw > 310 and it['fps']:
                meta_parts.append(f"{it['fps']:.0f}fps")
            if cw > 360 and it['size_bytes']:
                meta_parts.append(fmt_size(it['size_bytes']))
            if not meta_parts:
                meta_parts.append(it['kind'])
            c.create_text(nx, y1 + 35, text='  ·  '.join(meta_parts), anchor='w', fill=p['text_muted'], font=('Segoe UI', -9))
            self._card_rects.append((x1, y1, x2, y2, cb_rect, mid))

        c.configure(scrollregion=(0, 0, cw, pad * 2 + len(vis) * (row_h + gap)))

    # ---------- POINTER INTERACTIONS ----------
    def _hit_test(self, cx, cy):
        for x1, y1, x2, y2, cb, mid in self._card_rects:
            if x1 <= cx <= x2 and y1 <= cy <= y2:
                in_cb = (cb[0] - 2 <= cx <= cb[2] + 2 and cb[1] - 2 <= cy <= cb[3] + 2)
                return mid, in_cb
        return None, False

    def _set_hover(self, mid):
        if mid != self._hover_id:
            self._hover_id = mid
            self.render()

    def _on_motion(self, e):
        cx, cy = self.canvas.canvasx(e.x), self.canvas.canvasy(e.y)
        mid, _ = self._hit_test(cx, cy)
        self._set_hover(mid)

    def _on_press(self, e):
        self.canvas.focus_set()
        cx, cy = self.canvas.canvasx(e.x), self.canvas.canvasy(e.y)
        mid, in_cb = self._hit_test(cx, cy)
        ctrl = bool(e.state & 0x4)
        shift = bool(e.state & 0x1)
        if not mid:
            if not ctrl:
                self.mgr.deselect_all()
                self.render()
            rid = self.canvas.create_rectangle(cx, cy, cx, cy, outline=self.tm.get('accent'), width=1, dash=(3, 2))
            self._rubber = (cx, cy, rid)
            return
        if in_cb or (ctrl and not shift):
            self.mgr.toggle_select(mid)
        elif shift:
            self.mgr.select_range(mid, additive=ctrl)
        else:
            if mid not in self.mgr.selected_ids:
                self.mgr.select_single(mid)
            else:
                self.mgr.active_id = mid
                self.mgr.anchor_id = mid
        self._drag_media = (e.x_root, e.y_root, mid, False)
        self.render()

    def _on_drag(self, e):
        if self._rubber:
            x0, y0, rid = self._rubber
            cx, cy = self.canvas.canvasx(e.x), self.canvas.canvasy(e.y)
            self.canvas.coords(rid, x0, y0, cx, cy)
            rx1, rx2 = min(x0, cx), max(x0, cx)
            ry1, ry2 = min(y0, cy), max(y0, cy)
            hits = {mid for x1, y1, x2, y2, _, mid in self._card_rects if not (x2 < rx1 or x1 > rx2 or y2 < ry1 or y1 > ry2)}
            self.mgr.selected_ids = hits
            self.mgr._sync_legacy_studio()
            self._update_selection_controls()
            return
        if self._drag_media:
            sx, sy, mid, started = self._drag_media
            if not started and (abs(e.x_root - sx) > 8 or abs(e.y_root - sy) > 8):
                self._drag_media = (sx, sy, mid, True)
                self.canvas.configure(cursor='hand2')

    def _on_release(self, e):
        if self._rubber:
            self.canvas.delete(self._rubber[2])
            self._rubber = None
            self.render()
            return
        if self._drag_media:
            _, _, mid, started = self._drag_media
            self._drag_media = None
            self.canvas.configure(cursor='')
            if started:
                # Check if dropped onto Timeline or Player
                target = self.ui.r.winfo_containing(e.x_root, e.y_root)
                if target is self.ui.tl:
                    self.add_selected_to_timeline()
                elif target is self.ui.view:
                    self.preview_item(mid)

    def _on_double_click(self, e):
        cx, cy = self.canvas.canvasx(e.x), self.canvas.canvasy(e.y)
        mid, in_cb = self._hit_test(cx, cy)
        if mid and not in_cb:
            self.preview_item(mid)

    # ---------- ACTIONS ----------
    def toggle_select_all(self):
        vis_ids = {x['id'] for x in self.mgr.visible_items()}
        if vis_ids and vis_ids.issubset(self.mgr.selected_ids):
            self.mgr.deselect_all(only_visible=True)
        else:
            self.mgr.select_all_visible()
        self.render()

    def import_files(self, kind_filter=None):
        ft = [
            ('Tất cả Media', '*.mp4 *.mov *.mkv *.avi *.webm *.m4v *.flv *.mpeg *.ts *.mp3 *.wav *.aac *.m4a *.flac *.ogg *.png *.jpg *.jpeg *.webp *.bmp *.srt *.ass *.vtt'),
            ('Video', '*.mp4 *.mov *.mkv *.avi *.webm *.m4v *.flv *.mpeg *.ts'),
            ('Audio', '*.mp3 *.wav *.aac *.m4a *.flac *.ogg'),
            ('Hình ảnh', '*.png *.jpg *.jpeg *.webp *.bmp'),
            ('Phụ đề', '*.srt *.ass *.vtt'),
        ]
        if kind_filter == 'Audio':
            ft = [ft[2]]
        elif kind_filter == 'Subtitle':
            ft = [ft[4]]
        paths = fd.askopenfilenames(filetypes=ft)
        if paths:
            self.import_paths(paths)

    def import_folder(self, recursive=False):
        d = fd.askdirectory()
        if not d:
            return
        root = Path(d)
        it = root.rglob('*') if recursive else root.iterdir()
        paths = [p for p in sorted(it) if p.is_file() and p.suffix.lower() in ALL_EXTS]
        if not paths:
            self.ui.status('Không tìm thấy tệp Media hợp lệ trong thư mục')
            return
        self.import_paths(paths)

    def import_paths(self, paths):
        added, skipped, invalid = self.mgr.add_paths(paths, on_update=lambda _id: self.render())
        self.render()
        msg = f'Đã nhập {len(added)} tệp mới'
        if skipped:
            msg += f', bỏ qua {skipped} tệp đã tồn tại'
        if invalid:
            msg += f', {invalid} tệp không hỗ trợ'
        self.ui.status(msg)
        # Auto-open first video if workspace is completely empty
        if added and not self.ui.m.get('file'):
            first_vid = next((self.mgr.items[i]['path'] for i in added if self.mgr.items[i]['kind'] == 'Video'), None)
            if first_vid:
                self.ui.open(first_vid)

    def delete_selected(self, confirm=True):
        import workspace_reset as WR
        ids = list(self.mgr.selected_ids)
        if not ids:
            return
        vis_ids = {x['id'] for x in self.mgr.visible_items()}
        hidden_sel = [i for i in ids if i not in vis_ids]
        if hidden_sel and confirm:
            ans = mb.askyesnocancel(
                'Phạm vi xóa',
                f'Có {len(ids) - len(hidden_sel)} tệp đang hiển thị và {len(hidden_sel)} tệp đang ẩn bởi bộ lọc.\n\n'
                'Yes: Chỉ xóa tệp đang hiển thị\nNo: Xóa toàn bộ tệp đã chọn\nCancel: Hủy',
            )
            if ans is None:
                return
            if ans is True:
                ids = [i for i in ids if i in vis_ids]
                if not ids:
                    return

        del_paths = [self.mgr.items[i]['path'] for i in ids if i in self.mgr.items]
        affects_active = WR.is_media_used_in_session(self.ui, del_paths)

        if confirm:
            if affects_active:
                ok = WR.confirm_workspace_reset(self.ui)
            elif len(ids) == 1:
                it = self.mgr.items[ids[0]]
                ok = mb.askyesno(
                    'Xóa khỏi thư viện?',
                    f"Xóa '{it['display_name']}' khỏi thư viện?\n\nTệp chưa sử dụng trên Timeline — phiên làm việc hiện tại và tệp gốc trên ổ cứng vẫn được giữ nguyên.",
                )
            else:
                ok = mb.askyesno(
                    f'Xóa {len(ids)} tệp khỏi thư viện?',
                    f'Xóa {len(ids)} tệp chưa sử dụng khỏi thư viện?\n\nTệp gốc trên ổ cứng vẫn được giữ nguyên.',
                )
            if not ok:
                return

        n = self.mgr.remove_ids(ids)
        if affects_active:
            WR.reset_workspace(self.ui, clear_media=False, show_toast=True)
        else:
            self.render()
            self.ui.status(f'Đã xóa {n} tệp chưa sử dụng khỏi thư viện')

    def clear_all_library(self, confirm=True):
        import workspace_reset as WR
        n = len(self.mgr.items)
        if not n and not WR.has_active_session_content(self.ui):
            return
        if confirm:
            ok = WR.confirm_workspace_reset(
                self.ui,
                title='Xóa toàn bộ Media và làm mới phiên?',
                body=f'Xóa toàn bộ {n} tệp trong Thư viện Media và làm sạch hoàn toàn Timeline, phụ đề, bản dịch, giọng lồng tiếng & hiệu ứng?\n\nTệp gốc trên máy tính vẫn được giữ nguyên.',
            )
            if not ok:
                return
        WR.reset_workspace(self.ui, clear_media=True, show_toast=True)

    def undo_library(self):
        if self.mgr.undo():
            self.render()
            self.ui.status('Đã hoàn tác thao tác Thư viện Media')

    def redo_library(self):
        if self.mgr.redo():
            self.render()
            self.ui.status('Đã làm lại thao tác Thư viện Media')

    def rename_active(self):
        mid = self.mgr.active_id or (next(iter(self.mgr.selected_ids), None))
        if not mid or mid not in self.mgr.items:
            return
        cur = self.mgr.items[mid]['display_name']
        new_name = simpledialog.askstring('Đổi tên hiển thị', 'Tên hiển thị mới (không đổi tên tệp gốc):', initialvalue=cur, parent=self.ui.r)
        if new_name and self.mgr.rename_display(mid, new_name):
            self.render()

    def preview_active(self):
        mid = self.mgr.active_id or (next(iter(self.mgr.selected_ids), None))
        if mid:
            self.preview_item(mid)

    def preview_item(self, mid):
        it = self.mgr.items.get(mid)
        if not it:
            return
        if not Path(it['path']).is_file():
            it['status'] = 'missing'
            self.render()
            return self.ui.status('Tệp nguồn không tồn tại: ' + it['display_name'])
        self.ui.preview_source_media(it)

    def _ordered_selected(self):
        vis = self.mgr.visible_items()
        ordered = [x for x in vis if x['id'] in self.mgr.selected_ids]
        return ordered

    def add_selected_to_timeline(self, at_end=False):
        items = self._ordered_selected()
        if not items:
            return
        self._insert_items_to_timeline(items, at_end=at_end)

    def add_all_to_timeline(self):
        items = self.mgr.visible_items()
        if not items:
            return self.ui.status('Thư viện đang trống')
        self._insert_items_to_timeline(items, at_end=True)

    def _insert_items_to_timeline(self, items, at_end=False):
        if not items:
            return
        # If no base project video exists yet, open the first video as project base
        if not self.ui.m.get('file'):
            first_vid = next((x for x in items if x['kind'] == 'Video'), None)
            if first_vid:
                self.ui.open(first_vid['path'])
                items = [x for x in items if x['id'] != first_vid['id']]
                if not items:
                    return
            else:
                return self.ui.status('Hãy mở ít nhất một Video trước khi thêm lớp khác')

        self.ui.mark()
        cursor = self.ui.m['dur'] if at_end else self.ui.at
        added = 0
        target_track = (self.track_var.get() or 'V1 Video').split()[0]

        for it in items:
            fp = it['path']
            if not Path(fp).is_file():
                continue
            k = it['kind']
            if k == 'Subtitle':
                self.ui.import_sub(fp)
                added += 1
                continue
            dur = it['dur_ms'] or 3000
            if k == 'Video':
                lane = target_track if target_track.startswith('V') and target_track in C.TRACKS else 'V1'
                if lane in self.ui.m['locked']:
                    continue
                c = C.clip(lane, cursor, cursor + dur, it['display_name'], file=fp)
                self.ui.m['clips'].append(c)
                cursor += dur
                self.ui.m['dur'] = max(self.ui.m['dur'], cursor)
                added += 1
            elif k == 'Audio':
                lane = target_track if target_track.startswith('A') and target_track in C.TRACKS else 'A1'
                if lane in self.ui.m['locked']:
                    continue
                c = C.clip(lane, cursor, cursor + dur, it['display_name'], file=fp)
                self.ui.m['clips'].append(c)
                self.ui.peaks(fp)
                cursor += dur
                self.ui.m['dur'] = max(self.ui.m['dur'], cursor)
                added += 1
            elif k == 'Image':
                if 'V2' in self.ui.m['locked']:
                    continue
                c = C.clip('V2', cursor, cursor + 3000, it['display_name'], file=fp, w=30, y=10)
                self.ui.m['clips'].append(c)
                cursor += 3000
                self.ui.m['dur'] = max(self.ui.m['dur'], cursor)
                added += 1

        self.ui.update()
        self.render()
        self.ui.status(f'Đã thêm {added} tệp vào Timeline')

    # ---------- MENUS ----------
    def _styled_menu(self):
        p = self.tm.colors
        return tk.Menu(
            self.ui.r, tearoff=0, bg=p['popup_bg'], fg=p['text_primary'],
            activebackground=p['accent'], activeforeground=p['active_button_text'],
            bd=1, relief='flat', font=('Segoe UI', -11),
        )

    def _open_import_menu(self, e):
        m = self._styled_menu()
        m.add_command(label='Nhập nhiều tệp Media · Ctrl+I', command=self.import_files)
        m.add_command(label='Nhập thư mục', command=lambda: self.import_folder(False))
        m.add_command(label='Nhập cả thư mục con', command=lambda: self.import_folder(True))
        m.add_separator()
        m.add_command(label='Nhập phụ đề (SRT/ASS/VTT)', command=lambda: self.import_files('Subtitle'))
        m.add_command(label='Nhập âm thanh', command=lambda: self.import_files('Audio'))
        m.tk_popup(e.x_root, e.y_root)

    def _open_capcut_menu(self):
        m = self._styled_menu()
        m.add_command(label='Chọn thư mục Media CapCut', command=lambda: self.import_folder(False))
        m.add_command(label='Quét cả thư mục con CapCut', command=lambda: self.import_folder(True))
        m.add_separator()
        m.add_command(label='Nhập phụ đề SRT', command=lambda: self.import_files('Subtitle'))
        m.add_command(label='Nhập âm thanh', command=lambda: self.import_files('Audio'))
        m.tk_popup(self.btn_capcut.winfo_rootx(), self.btn_capcut.winfo_rooty() + self.btn_capcut.winfo_height() + 2)

    def _open_lib_menu(self):
        m = self._styled_menu()
        m.add_command(label='Chọn tất cả · Ctrl+A', command=lambda: (self.mgr.select_all_visible(), self.render()))
        m.add_command(label='Bỏ chọn tất cả · Esc', command=lambda: (self.mgr.deselect_all(), self.render()))
        m.add_command(label='Đảo ngược lựa chọn · Ctrl+Shift+I', command=lambda: (self.mgr.invert_selection_visible(), self.render()))
        m.add_separator()
        m.add_command(label='Ghép các video đã chọn…', command=self.open_episode_join_dialog)
        m.add_command(label='Xử lý hàng loạt…', command=self.open_batch_dialog)
        m.add_command(label='Kiểm tra tệp bị thiếu', command=lambda: (self.mgr.check_missing_files(), self.render()))
        m.add_separator()
        m.add_command(label='Hoàn tác xóa · Ctrl+Z', command=self.undo_library, state='normal' if self.mgr.undo_stack else 'disabled')
        m.add_command(label='Xóa toàn bộ thư viện…', command=self.clear_all_library, state='normal' if self.mgr.items else 'disabled')
        m.tk_popup(self.btn_sel_more.winfo_rootx() - 120, self.btn_sel_more.winfo_rooty() + 24)

    def _on_right_click(self, e):
        cx, cy = self.canvas.canvasx(e.x), self.canvas.canvasy(e.y)
        mid, _ = self._hit_test(cx, cy)
        if mid:
            if mid not in self.mgr.selected_ids:
                self.mgr.select_single(mid)
                self.render()
        else:
            return self._open_lib_menu()

        it = self.mgr.items[mid]
        is_vid = (it['kind'] == 'Video')
        m = self._styled_menu()
        m.add_command(label='Xem trước (không mất Timeline)', command=lambda: self.preview_item(mid))
        m.add_command(label='Mở làm video chính', command=lambda: self.ui.open(it['path']), state='normal' if is_vid else 'disabled')
        m.add_separator()
        m.add_command(label='Thêm vào Timeline (tại Playhead)', command=lambda: self.add_selected_to_timeline(False))
        m.add_command(label='Thêm vào cuối Timeline', command=lambda: self.add_selected_to_timeline(True))
        m.add_separator()
        m.add_command(label='Tách âm thanh', command=self.ui.audio_out, state='normal' if is_vid else 'disabled')
        m.add_command(label='Tách phụ đề', command=lambda: self.ui.dialog('Tách phụ đề'), state='normal' if is_vid else 'disabled')
        m.add_command(label='Dịch phụ đề', command=lambda: self.ui.dialog('Dịch'))
        m.add_command(label='Lồng tiếng', command=lambda: self.ui.dialog('Lồng tiếng'))
        m.add_command(label='Đưa vào hàng đợi xuất', command=self.ui.enqueue, state='normal' if is_vid else 'disabled')
        m.add_command(label='Ghép các video đã chọn…', command=self.open_episode_join_dialog)
        m.add_separator()
        m.add_command(label='Chọn tất cả', command=lambda: (self.mgr.select_all_visible(), self.render()))
        m.add_command(label='Bỏ chọn tất cả', command=lambda: (self.mgr.deselect_all(), self.render()))
        m.add_command(label='Đảo ngược lựa chọn', command=lambda: (self.mgr.invert_selection_visible(), self.render()))
        m.add_separator()
        m.add_command(label='Đổi tên hiển thị · F2', command=self.rename_active)
        m.add_command(label='Sao chép đường dẫn', command=lambda: (self.ui.r.clipboard_clear(), self.ui.r.clipboard_append(it['path']), self.ui.status('Đã sao chép đường dẫn')))
        m.add_command(label='Mở thư mục chứa tệp', command=lambda: self._reveal_in_explorer(it['path']))
        m.add_command(label='Xem thông tin chi tiết', command=lambda: self._show_info_dialog(it))
        m.add_command(label='Làm mới thumbnail', command=lambda: self.mgr._schedule_probe(mid, force_thumb=True, on_update=lambda _: self.render()))
        m.add_command(label='Tìm lại tệp…', command=lambda: self._relink_dialog(mid))
        m.add_separator()
        m.add_command(label='Xóa khỏi thư viện · Delete', command=self.delete_selected)
        m.tk_popup(e.x_root, e.y_root)

    def _reveal_in_explorer(self, path):
        if os.name == 'nt' and Path(path).exists():
            subprocess.Popen(['explorer', '/select,', str(Path(path))])

    def _relink_dialog(self, mid):
        new_p = fd.askopenfilename(title='Chọn lại tệp nguồn')
        if new_p and self.mgr.relink_path(mid, new_p, on_update=lambda _: self.render()):
            self.render()
            self.ui.status('Đã liên kết lại tệp: ' + Path(new_p).name)

    def _show_info_dialog(self, it):
        info = (
            f"Tên hiển thị: {it['display_name']}\n"
            f"Tên gốc: {it['orig_name']}\n"
            f"Loại: {it['kind']} ({it['ext'].upper()})\n"
            f"Độ phân giải: {it['w']}×{it['h']}\n"
            f"FPS: {it['fps']:.2f}\n"
            f"Thời lượng: {fmt_dur(it['dur_ms'])}\n"
            f"Dung lượng: {fmt_size(it['size_bytes'])}\n"
            f"Codec: {it['vcodec'] or '—'} / {it['acodec'] or '—'}\n"
            f"Đường dẫn: {it['path']}"
        )
        mb.showinfo('Thông tin chi tiết Media', info, parent=self.ui.r)

    # ---------- URL DOWNLOADER DIALOG (§4.2) ----------
    def open_url_dialog(self):
        p = self.tm.colors
        win = tk.Toplevel(self.ui.r, bg=p['modal_bg'])
        win.title('Tải Media từ URL — DM Tool')
        win.transient(self.ui.r)
        self.tm.register(win, bg='modal_bg')
        self.tm.track_window(win)
        f = tk.Frame(win, bg=p['modal_bg'], padx=14, pady=12)
        f.pack(fill='both', expand=True)

        tk.Label(f, text='Tải Media từ URL (mỗi dòng một liên kết trực tiếp)',
                 bg=p['modal_bg'], fg=p['text_primary'], font=('Segoe UI Semibold', -13)).pack(anchor='w', pady=(0, 6))
        txt = tk.Text(f, width=56, height=5, bg=p['input_bg'], fg=p['text_primary'],
                      insertbackground=p['text_primary'], bd=0, padx=8, pady=6,
                      highlightthickness=1, highlightbackground=p['input_border'])
        txt.pack(fill='x', pady=(0, 6))

        dir_var = tk.StringVar(value=str(Path.home() / 'Downloads'))
        drow = tk.Frame(f, bg=p['modal_bg'])
        drow.pack(fill='x', pady=3)
        tk.Label(drow, text='Thư mục lưu:', bg=p['modal_bg'], fg=p['text_secondary'], width=12, anchor='w').pack(side='left')
        tk.Entry(drow, textvariable=dir_var, bg=p['input_bg'], fg=p['text_primary'], bd=0).pack(side='left', fill='x', expand=True, padx=4, ipady=3)
        tk.Button(drow, text='Chọn…', command=lambda: dir_var.set(fd.askdirectory(parent=win) or dir_var.get()),
                  bg=p['card_bg'], fg=p['text_primary'], bd=0, padx=8, pady=3).pack(side='right')

        note = tk.Label(f, text='Chỉ tải các nguồn bạn có quyền truy cập. Không dùng cookie trình duyệt.',
                        bg=p['modal_bg'], fg=p['text_muted'], font=('Segoe UI', -10))
        note.pack(anchor='w', pady=(4, 6))
        bar = ttk.Progressbar(f, mode='determinate')
        bar.pack(fill='x', pady=(0, 8))

        cancel = threading.Event()
        foot = tk.Frame(f, bg=p['modal_bg'])
        foot.pack(fill='x')

        def paste_clip():
            try:
                txt.insert('end', self.ui.r.clipboard_get().strip() + '\n')
            except tk.TclError:
                pass

        def start_dl():
            urls = [u.strip() for u in txt.get('1.0', 'end-1c').splitlines() if u.strip()]
            if not urls:
                note.config(text='Vui lòng nhập ít nhất 1 URL hợp lệ.')
                return
            out_dir = Path(dir_var.get())
            if not out_dir.is_dir():
                note.config(text='Thư mục lưu không hợp lệ.')
                return
            cancel.clear()
            btn_go.config(state='disabled')
            note.config(text=f'Đang tải 0/{len(urls)}…')

            def work():
                saved = []
                errors = []
                for idx, u in enumerate(urls, 1):
                    if cancel.is_set():
                        break
                    if not (u.startswith('http://') or u.startswith('https://')):
                        errors.append('URL không hợp lệ: ' + u)
                        continue
                    fname = Path(u.split('?')[0]).name or f'media_{idx}.mp4'
                    dest = out_dir / fname
                    try:
                        urllib.request.urlretrieve(u, str(dest))
                        saved.append(str(dest))
                    except Exception as exc:
                        errors.append(f'{fname}: {exc}')
                    pct = idx * 100 / len(urls)
                    self.ui.q.put(lambda p_=pct, i_=idx: (bar.configure(value=p_), note.config(text=f'Đang tải {i_}/{len(urls)}…')))
                return saved, errors

            def done(res):
                saved, errors = res
                btn_go.config(state='normal')
                if saved:
                    self.import_paths(saved)
                msg = f'Hoàn tất: tải được {len(saved)} tệp.' + (f' Lỗi: {errors[0][:60]}' if errors else '')
                note.config(text=msg)

            self.ui.job(work, done, lambda e: (btn_go.config(state='normal'), note.config(text='Lỗi: ' + str(e))))

        tk.Button(foot, text='Dán Clipboard', command=paste_clip, bg=p['card_bg'], fg=p['text_primary'], bd=0, padx=10, pady=5).pack(side='left')
        tk.Button(foot, text='Hủy / Đóng', command=lambda: (cancel.set(), win.destroy()), bg=p['card_bg'], fg=p['text_primary'], bd=0, padx=10, pady=5).pack(side='left', padx=6)
        btn_go = tk.Button(foot, text='Bắt đầu tải', command=start_dl, bg=p['accent'], fg=p['active_button_text'], bd=0, padx=14, pady=5, font=('Segoe UI Semibold', -11))
        btn_go.pack(side='right')

    # ---------- SMART EPISODE JOIN DIALOG (§XVII) ----------
    def open_episode_join_dialog(self):
        vids = [x for x in self._ordered_selected() if x['kind'] == 'Video']
        if len(vids) < 2:
            vids = [x for x in self.mgr.visible_items() if x['kind'] == 'Video']
        if len(vids) < 2:
            return self.ui.status('Cần chọn ít nhất 2 video để ghép')

        p = self.tm.colors
        win = tk.Toplevel(self.ui.r, bg=p['modal_bg'])
        win.title('Ghép video theo thứ tự tập — DM Tool')
        win.transient(self.ui.r)
        self.tm.register(win, bg='modal_bg')
        self.tm.track_window(win)
        f = tk.Frame(win, bg=p['modal_bg'], padx=14, pady=12)
        f.pack(fill='both', expand=True)

        tk.Label(f, text=f'Ghép {len(vids)} video theo thứ tự', bg=p['modal_bg'], fg=p['text_primary'],
                 font=('Segoe UI Semibold', -13)).pack(anchor='w', pady=(0, 6))

        lb = tk.Listbox(f, width=66, height=10, bg=p['input_bg'], fg=p['text_primary'],
                        selectbackground=p['accent'], selectforeground=p['active_button_text'],
                        bd=0, highlightthickness=1, highlightbackground=p['input_border'])
        lb.pack(fill='both', expand=True)

        warn_lbl = tk.Label(f, text='', bg=p['modal_bg'], fg=p['status_warn'], font=('Segoe UI', -10), justify='left')
        warn_lbl.pack(anchor='w', pady=(6, 4))
        total_lbl = tk.Label(f, text='', bg=p['modal_bg'], fg=p['text_secondary'], font=('Segoe UI', -10))
        total_lbl.pack(anchor='w', pady=(0, 8))

        def refresh_list():
            lb.delete(0, 'end')
            tot_ms = 0
            eps = []
            for idx, v in enumerate(vids, 1):
                tot_ms += v['dur_ms']
                ep = parse_episode(v['display_name'])
                if ep:
                    eps.append((ep, v['display_name']))
                lb.insert('end', f"{idx:02d}. {v['display_name']}  •  {fmt_dur(v['dur_ms'])}  •  {v['w']}×{v['h']}  •  {v['fps']:.0f}fps")
            total_lbl.config(text=f'Tổng thời lượng dự kiến: {fmt_dur(tot_ms)}  •  {len(vids)} tệp')
            # Detect missing / duplicate episodes
            warns = []
            by_season = {}
            for (s, e), _nm in eps:
                by_season.setdefault(s, []).append(e)
            for s, elist in sorted(by_season.items()):
                seen = set()
                for e in elist:
                    if e in seen:
                        tag = f'S{s:02d}E{e:03d}' if s else f'Tập {e}'
                        warns.append(f'Phát hiện tập trùng: {tag}')
                    seen.add(e)
                if len(seen) >= 2:
                    lo, hi = min(seen), max(seen)
                    missing = [x for x in range(lo, hi + 1) if x not in seen]
                    for m_ep in missing[:5]:
                        tag = f'S{s:02d}E{m_ep:03d}' if s else f'Tập {m_ep}'
                        warns.append(f'Phát hiện thiếu tập {tag}.')
            warn_lbl.config(text='  |  '.join(warns) if warns else 'Thứ tự tập hợp lệ.')

        def move(delta):
            sel = lb.curselection()
            if not sel:
                return
            i = sel[0]
            j = max(0, min(len(vids) - 1, i + delta))
            vids[i], vids[j] = vids[j], vids[i]
            refresh_list()
            lb.selection_set(j)

        def auto_sort():
            vids.sort(key=lambda x: natural_key(x['display_name']))
            refresh_list()

        def drop_one():
            sel = lb.curselection()
            if sel and len(vids) > 2:
                vids.pop(sel[0])
                refresh_list()

        def start_join():
            if self.ui.busy:
                return self.ui.status('Đang bận')
            dest = fd.asksaveasfilename(parent=win, defaultextension='.mp4', initialfile='Ghep_Video_DM.mp4')
            if not dest:
                return
            paths = [v['path'] for v in vids]
            self.ui.busy = True
            win.destroy()
            self.ui.status('Đang ghép video…')

            def finish(msg):
                self.ui.busy = False
                self.ui.status(msg)
                if Path(dest).is_file() and msg == 'Ghép xong':
                    self.import_paths([dest])

            self.ui.job(lambda: C.join(paths, dest), finish, finish)

        refresh_list()
        ctrl = tk.Frame(f, bg=p['modal_bg'])
        ctrl.pack(fill='x')
        for txt, fn in (('Lên', lambda: move(-1)), ('Xuống', lambda: move(1)), ('Sắp theo tập', auto_sort), ('Bỏ mục', drop_one)):
            tk.Button(ctrl, text=txt, command=fn, bg=p['card_bg'], fg=p['text_primary'], bd=0, padx=8, pady=4).pack(side='left', padx=2)
        tk.Button(ctrl, text='Ghép thành MP4', command=start_join, bg=p['accent'], fg=p['active_button_text'],
                  bd=0, padx=14, pady=5, font=('Segoe UI Semibold', -11)).pack(side='right')

    # ---------- BATCH PROCESSING DIALOG (§XVIII) ----------
    def open_batch_dialog(self):
        vids = [x for x in self._ordered_selected() if x['kind'] == 'Video']
        if not vids:
            return self.ui.status('Chọn ít nhất 1 video để xử lý hàng loạt')
        p = self.tm.colors
        win = tk.Toplevel(self.ui.r, bg=p['modal_bg'])
        win.title(f'Xử lý hàng loạt ({len(vids)} video) — DM Tool')
        win.transient(self.ui.r)
        self.tm.register(win, bg='modal_bg')
        self.tm.track_window(win)
        f = tk.Frame(win, bg=p['modal_bg'], padx=14, pady=12)
        f.pack(fill='both', expand=True)

        tk.Label(f, text=f'Hàng đợi xử lý ({len(vids)} video đã chọn)', bg=p['modal_bg'], fg=p['text_primary'],
                 font=('Segoe UI Semibold', -13)).pack(anchor='w', pady=(0, 6))
        task_v = tk.StringVar(value='Tách âm thanh (WAV)')
        ttk.Combobox(f, textvariable=task_v, values=['Tách âm thanh (WAV)', 'Ghép video', 'Đưa vào hàng đợi xuất MP4'], state='readonly').pack(fill='x', pady=(0, 8))

        lb = tk.Listbox(f, width=56, height=8, bg=p['input_bg'], fg=p['text_primary'], bd=0)
        lb.pack(fill='both', expand=True, pady=(0, 8))
        for v in vids:
            lb.insert('end', f"Chờ xử lý  •  {v['display_name']}")

        def run_batch():
            act = task_v.get()
            if act == 'Ghép video':
                win.destroy()
                return self.open_episode_join_dialog()
            if act == 'Đưa vào hàng đợi xuất MP4':
                win.destroy()
                return self.ui.queue_view()
            out_dir = fd.askdirectory(parent=win, title='Chọn thư mục xuất âm thanh WAV')
            if not out_dir:
                return

            def work():
                ok_cnt = 0
                for idx, v in enumerate(vids):
                    dest = Path(out_dir) / (Path(v['path']).stem + '.wav')
                    self.ui.q.put(lambda i=idx, nm=v['display_name']: (lb.delete(i), lb.insert(i, f'Đang xử lý  •  {nm}')))
                    try:
                        C.L.run(C.base() + ['-i', v['path'], '-vn', '-y', str(dest)])
                        ok_cnt += 1
                        self.ui.q.put(lambda i=idx, nm=v['display_name']: (lb.delete(i), lb.insert(i, f'Hoàn tất  •  {nm}')))
                    except Exception as exc:
                        self.ui.q.put(lambda i=idx, nm=v['display_name'], e=str(exc): (lb.delete(i), lb.insert(i, f'Thất bại  •  {nm} ({e[:25]})')))
                return ok_cnt

            self.ui.job(work, lambda n: self.ui.status(f'Xử lý hàng loạt hoàn tất: {n}/{len(vids)}'))

        foot = tk.Frame(f, bg=p['modal_bg'])
        foot.pack(fill='x')
        tk.Button(foot, text='Đóng', command=win.destroy, bg=p['card_bg'], fg=p['text_primary'], bd=0, padx=10, pady=5).pack(side='left')
        tk.Button(foot, text='Bắt đầu', command=run_batch, bg=p['accent'], fg=p['active_button_text'],
                  bd=0, padx=14, pady=5, font=('Segoe UI Semibold', -11)).pack(side='right')
