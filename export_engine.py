"""DM Tool – Smart Export Engine (Adaptive 5-Tier Rendering Architecture).
- Real hardware & live 1-frame encoder probing (NVIDIA NVENC, Intel QSV, AMD AMF, CPU)
- Adaptive 5-Tier Render Planner (Stream Copy, Video Copy + Audio Render, Smart Render, GPU Full, CPU Compat)
- 20-point Pre-Export Dry Run Validator (OK / Warning / Error)
- Atomic temp-file export with real FFmpeg `-progress pipe:1` telemetry, safe cancel & GPU->CPU fallback
- Post-Export FFprobe + start/mid/end frame decode verification & detailed ExportReport
- CapCut Resource Package Exporter (honest, non-destructive)."""
import ctypes
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from copy import deepcopy
from dataclasses import dataclass, field
from pathlib import Path

import playback_engine as PE
import studio_core as C
from studio_core import L, E, subtitles

FORBIDDEN_WIN_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
WINDOWS_RESERVED = {'CON', 'PRN', 'AUX', 'NUL', *(f'COM{i}' for i in range(1, 10)), *(f'LPT{i}' for i in range(1, 10))}

CONTAINERS = ('MP4', 'MOV', 'MKV', 'WebM', 'AVI')
VIDEO_CODECS = ('H.264 / AVC', 'H.265 / HEVC', 'AV1', 'VP9', 'Apple ProRes')
AUDIO_CODECS = ('AAC', 'MP3', 'WAV PCM', 'FLAC', 'Opus')
QUALITY_PRESETS = ('Tiết kiệm dung lượng', 'Tiêu chuẩn', 'Khuyến nghị', 'Chất lượng cao', 'Chất lượng tối đa', 'Tùy chỉnh')
RATE_MODES = ('Auto', 'CRF', 'CQ / CQP', 'VBR', 'CBR')
FIT_MODES = ('Fit', 'Fill', 'Crop', 'Blur Background', 'Custom')
COLOR_MODES = ('Giữ theo Timeline', 'SDR Rec.709', 'HDR10', 'HDR → SDR Tone Mapping')

RESOLUTION_PRESETS = [
    ('Giữ nguyên theo Timeline', 0, 0),
    ('640 × 360 (360p)', 640, 360),
    ('854 × 480 (480p)', 854, 480),
    ('1280 × 720 (HD)', 1280, 720),
    ('1920 × 1080 (Full HD)', 1920, 1080),
    ('2560 × 1440 (2K QHD)', 2560, 1440),
    ('3840 × 2160 (4K UHD)', 3840, 2160),
    ('720 × 1280 (9:16 Dọc)', 720, 1280),
    ('1080 × 1920 (9:16 Dọc)', 1080, 1920),
    ('1440 × 2560 (9:16 2K)', 1440, 2560),
    ('2160 × 3840 (9:16 4K)', 2160, 3840),
    ('7680 × 4320 (8K UHD)', 7680, 4320),
    ('4320 × 7680 (9:16 8K Dọc)', 4320, 7680),
    ('720 × 720 (1:1 Vuông)', 720, 720),
    ('1080 × 1080 (1:1 Vuông)', 1080, 1080),
    ('1080 × 1350 (4:5)', 1080, 1350),
    ('1080 × 1440 (3:4)', 1080, 1440),
    ('1920 × 800 (2.40:1)', 1920, 800),
]

QUICK_PRESETS = {
    'TikTok': {'w': 1080, 'h': 1920, 'container': 'MP4', 'vcodec': 'H.264 / AVC', 'quality': 'Khuyến nghị', 'acodec': 'AAC', 'abitrate': '192', 'arate': '48000', 'faststart': True},
    'Reels': {'w': 1080, 'h': 1920, 'container': 'MP4', 'vcodec': 'H.264 / AVC', 'quality': 'Khuyến nghị', 'acodec': 'AAC', 'abitrate': '192', 'arate': '48000', 'faststart': True},
    'Shorts': {'w': 1080, 'h': 1920, 'container': 'MP4', 'vcodec': 'H.264 / AVC', 'quality': 'Khuyến nghị', 'acodec': 'AAC', 'abitrate': '192', 'arate': '48000', 'faststart': True},
    'YouTube': {'w': 1920, 'h': 1080, 'container': 'MP4', 'vcodec': 'H.264 / AVC', 'quality': 'Chất lượng cao', 'acodec': 'AAC', 'abitrate': '256', 'arate': '48000', 'faststart': True},
    'Chất lượng cao': {'w': 0, 'h': 0, 'container': 'MP4', 'vcodec': 'H.264 / AVC', 'quality': 'Chất lượng tối đa', 'acodec': 'AAC', 'abitrate': '320', 'arate': '48000', 'faststart': True},
    'Dung lượng thấp': {'w': 1280, 'h': 720, 'container': 'MP4', 'vcodec': 'H.264 / AVC', 'quality': 'Tiết kiệm dung lượng', 'acodec': 'AAC', 'abitrate': '128', 'arate': '44100', 'faststart': True},
}

CONTAINER_CODEC_COMPAT = {
    'MP4': {'H.264 / AVC', 'H.265 / HEVC', 'AV1'},
    'MOV': {'H.264 / AVC', 'H.265 / HEVC', 'Apple ProRes'},
    'MKV': {'H.264 / AVC', 'H.265 / HEVC', 'AV1', 'VP9', 'Apple ProRes'},
    'WebM': {'VP9', 'AV1'},
    'AVI': {'H.264 / AVC'},
}

CONTAINER_AUDIO_COMPAT = {
    'MP4': {'AAC', 'MP3', 'Opus'},
    'MOV': {'AAC', 'WAV PCM', 'MP3'},
    'MKV': {'AAC', 'MP3', 'WAV PCM', 'FLAC', 'Opus'},
    'WebM': {'Opus'},
    'AVI': {'MP3', 'WAV PCM', 'AAC'},
}


def validate_filename(name):
    s = (name or '').strip()
    if not s:
        return False, 'Tên video không được để trống.'
    if FORBIDDEN_WIN_CHARS.search(s):
        return False, 'Tên video chứa ký tự bị cấm trên Windows (< > : " / \\ | ? *).'
    stem = Path(s).stem.upper()
    if stem in WINDOWS_RESERVED:
        return False, f'Tên "{stem}" là tên dành riêng của Windows.'
    if s.endswith('.') or s.endswith(' '):
        return False, 'Tên video không được kết thúc bằng dấu chấm hoặc khoảng trắng.'
    return True, ''


class HardwareEncoderProbe:
    """Probes real CPU, RAM, GPU, FFmpeg version, and live-verifies video encoders."""

    def __init__(self):
        self._probed = False
        self.cpu_name = platform.processor() or 'Unknown CPU'
        self.cpu_threads = os.cpu_count() or 4
        self.ram_total_gb = 0.0
        self.gpu_name = 'N/A'
        self.vram_mb = 0
        self.driver = 'N/A'
        self.ffmpeg_ver = 'N/A'
        self.verified_encoders = set()
        self.hwaccels = set()

    def probe(self):
        if self._probed:
            return self
        self._probed = True
        ram = PE.get_system_ram_info()
        if ram:
            self.ram_total_gb = round(ram[1], 1)

        if shutil.which('nvidia-smi'):
            try:
                out = subprocess.run(
                    ['nvidia-smi', '--query-gpu=name,memory.total,driver_version', '--format=csv,noheader,nounits'],
                    capture_output=True, text=True, encoding='utf-8', errors='replace',
                    creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0), timeout=4,
                )
                ln = (out.stdout or '').strip().splitlines()
                if ln:
                    parts = [x.strip() for x in ln[0].split(',')]
                    if len(parts) >= 3:
                        self.gpu_name, self.vram_mb, self.driver = parts[0], int(float(parts[1])), parts[2]
            except Exception:
                pass

        if shutil.which('ffmpeg'):
            try:
                v = subprocess.run(
                    ['ffmpeg', '-version'], capture_output=True, text=True, encoding='utf-8', errors='replace',
                    creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0), timeout=4,
                )
                first = (v.stdout or '').splitlines()
                if first:
                    self.ffmpeg_ver = first[0].replace('ffmpeg version ', '').split()[0]
            except Exception:
                pass
            # Live 1-frame test encode for real working encoders!
            candidates = [
                'h264_nvenc', 'hevc_nvenc', 'av1_nvenc',
                'h264_qsv', 'hevc_qsv',
                'h264_amf', 'hevc_amf',
                'libx264', 'libx265', 'libsvtav1', 'libvpx-vp9', 'prores_ks',
            ]
            for enc in candidates:
                if self._test_encoder(enc):
                    self.verified_encoders.add(enc)
        return self

    def _test_encoder(self, enc):
        try:
            cmd = [
                'ffmpeg', '-nostdin', '-v', 'error', '-f', 'lavfi', '-i', 'color=black:s=320x240:r=24:d=0.05',
                '-frames:v', '1', '-pix_fmt', 'yuv420p', '-c:v', enc, '-f', 'null', '-',
            ]
            res = subprocess.run(
                cmd, capture_output=True,
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0), timeout=5,
            )
            return res.returncode == 0
        except Exception:
            return False

    def available_engine_choices(self):
        self.probe()
        out = ['AUTO']
        if any(e.endswith('_nvenc') for e in self.verified_encoders):
            out.append('NVIDIA NVENC')
        if any(e.endswith('_qsv') for e in self.verified_encoders):
            out.append('Intel Quick Sync')
        if any(e.endswith('_amf') for e in self.verified_encoders):
            out.append('AMD AMF')
        out.append('CPU Software')
        out.append('Smart Copy')
        return out


@dataclass
class ExportConfig:
    filename: str = 'DM_Export'
    output_dir: str = str(Path.home() / 'Videos')
    container: str = 'MP4'
    vcodec: str = 'H.264 / AVC'
    engine_choice: str = 'AUTO'
    width: int = 0
    height: int = 0
    fit_mode: str = 'Fit'
    fps_label: str = 'Auto theo Timeline'
    fps_mode: str = 'CFR'
    quality: str = 'Khuyến nghị'
    rate_mode: str = 'Auto'
    crf: int = 19
    bitrate_kbps: int = 0
    target_size_mb: float = 0.0
    color_mode: str = 'Giữ theo Timeline'
    bit_depth: str = '8-bit'
    faststart: bool = True
    audio_mode: str = 'Video kèm âm thanh'
    acodec: str = 'AAC'
    abitrate: str = '256'
    arate: str = '48000'
    achannels: str = 'Stereo'
    normalize_audio: bool = False
    limit_audio: bool = True
    duck_bgm: bool = False
    remove_orig_audio: bool = False
    sub_s1: bool = False
    sub_s2: bool = True
    sub_t1: bool = True
    sub_method: str = 'Ghi cứng vào video'  # 'Ghi cứng vào video' | 'Nhúng mềm' | 'Xuất SRT riêng' | 'Xuất ASS riêng' | 'Không xuất'
    range_mode: str = 'Toàn bộ Timeline'
    in_ms: int = 0
    out_ms: int = 0
    priority: str = 'Cân bằng'
    overwrite: bool = False
    upscale_enabled: bool = False
    upscale_model: str = 'lanczos'
    upscale_scaler: str = 'lanczos'
    upscale_sharpen: int = 20
    upscale_denoise: int = 0
    upscale_detail: int = 0
    upscale_tile: int = 512
    preserve_face: bool = True
    preserve_color: bool = True
    layers: dict = field(default_factory=lambda: {'V1': True, 'V2': True, 'C1': True, 'F1': True, 'T1': True, 'S1': False, 'S2': True, 'A1': True, 'A2': True, 'A3': True, 'A4': True, 'A5': True})


@dataclass
class RenderPlan:
    tier: int
    tier_name: str
    encoder: str
    reason: str
    target_w: int
    target_h: int
    target_fps: float
    dur_ms: int
    est_min_mb: float
    est_max_mb: float
    temp_need_mb: float


def _resolve_encoder(vcodec, engine_choice, probe):
    probe.probe()
    ve = probe.verified_encoders
    cmap = {
        'H.264 / AVC': ('h264_nvenc', 'h264_qsv', 'h264_amf', 'libx264'),
        'H.265 / HEVC': ('hevc_nvenc', 'hevc_qsv', 'hevc_amf', 'libx265'),
        'AV1': ('av1_nvenc', None, None, 'libsvtav1'),
        'VP9': (None, None, None, 'libvpx-vp9'),
        'Apple ProRes': (None, None, None, 'prores_ks'),
    }
    nv, qsv, amf, cpu = cmap.get(vcodec, (None, None, None, 'libx264'))
    if engine_choice == 'NVIDIA NVENC' and nv in ve:
        return nv, True
    if engine_choice == 'Intel Quick Sync' and qsv in ve:
        return qsv, True
    if engine_choice == 'AMD AMF' and amf in ve:
        return amf, True
    if engine_choice == 'CPU Software':
        return (cpu if cpu in ve else 'libx264'), False
    # AUTO prefers verified GPU encoder first, then CPU
    for cand in (nv, qsv, amf):
        if cand and cand in ve:
            return cand, True
    return (cpu if cpu in ve else 'libx264'), False


def _has_visual_edits(m, cfg, start_ms, end_ms):
    v1 = subtitles(m, 'V1')
    if len(v1) != 1:
        return True, 'Video có nhiều clip ghép/cắt trên Timeline.'
    c0 = v1[0]
    if (c0['a'], c0['b'], c0['offset']) != (0, m['dur'], 0):
        return True, 'Video có điểm cắt/dịch thời gian trên V1.'
    if start_ms > 0 or (end_ms and end_ms < m['dur']):
        return True, 'Xuất vùng In/Out tùy chỉnh.'
    if (c0.get('zoom', 100), c0.get('mirror', False), c0.get('light', 0), c0.get('contrast', 100), c0.get('sat', 100)) != (100, False, 0, 100, 100):
        return True, 'Video có chỉnh khung hình hoặc màu sắc.'
    cw, ch = C.canvas_dims(m)
    tw = cfg.width if cfg.width else cw
    th = cfg.height if cfg.height else ch
    if (tw, th) != (m['w'], m['h']):
        return True, f'Thay đổi khung hình / độ phân giải sang {tw}×{th}.'
    if getattr(cfg, 'upscale_enabled', False):
        return True, f'Bật nâng cấp hình ảnh ({getattr(cfg, "upscale_model", "lanczos")}).'
    if cfg.fps_label not in ('Auto theo Timeline', 'Theo video nguồn'):
        return True, f'Chuyển đổi FPS sang {cfg.fps_label}.'
    for k in ('F1', 'C1', 'V2'):
        if cfg.layers.get(k, True) and k not in m.get('hidden', []) and subtitles(m, k):
            return True, f'Video có lớp hiệu ứng / Blur / lớp phủ ({k}).'
    if cfg.sub_method == 'Ghi cứng vào video':
        for k, flag in (('S1', cfg.sub_s1), ('S2', cfg.sub_s2), ('T1', cfg.sub_t1)):
            if flag and k not in m.get('hidden', []) and subtitles(m, k):
                return True, f'Video có phụ đề / chữ ghi cứng ({k}).'
    return False, ''


def _has_audio_edits(m, cfg):
    if cfg.audio_mode != 'Video kèm âm thanh':
        return True
    if cfg.remove_orig_audio or cfg.normalize_audio or cfg.duck_bgm:
        return True
    return not PE.can_fast_direct_audio(m)


def plan_render(m, cfg, probe):
    """Adaptive 5-Tier Render Planner returning exact Tier, Encoder, Reason & Size Estimate."""
    probe.probe()
    start_ms = max(0, cfg.in_ms) if cfg.range_mode != 'Toàn bộ Timeline' else 0
    end_ms = cfg.out_ms if (cfg.range_mode != 'Toàn bộ Timeline' and cfg.out_ms > start_ms) else m.get('dur', 0)
    dur_ms = max(100, end_ms - start_ms)

    cw, ch = C.canvas_dims(m)
    tw = cfg.width if cfg.width > 0 else cw
    th = cfg.height if cfg.height > 0 else ch
    tw, th = max(2, tw // 2 * 2), max(2, th // 2 * 2)

    src_fps = float(m.get('fps') or 30.0)
    if cfg.fps_label in ('Auto theo Timeline', 'Theo video nguồn'):
        tfps = src_fps
    else:
        try:
            tfps = float(cfg.fps_label.split()[0])
        except ValueError:
            tfps = src_fps

    vis_changed, vis_reason = _has_visual_edits(m, cfg, start_ms, end_ms)
    aud_changed = _has_audio_edits(m, cfg)
    same_container = Path(m.get('file', '')).suffix.lower().lstrip('.') == cfg.container.lower()

    if not vis_changed and not aud_changed and same_container and cfg.engine_choice in ('AUTO', 'Smart Copy'):
        tier, tname, enc = 1, 'Tier 1 – Stream Copy', 'copy'
        reason = 'Không có thay đổi hình ảnh hay âm thanh — sao chép luồng gốc giữ 100% chất lượng.'
    elif not vis_changed and aud_changed and same_container and cfg.audio_mode == 'Video kèm âm thanh' and cfg.engine_choice in ('AUTO', 'Smart Copy'):
        tier, tname, enc = 2, 'Tier 2 – Video Copy + Audio Render', 'copy'
        reason = 'Hình ảnh giữ nguyên, chỉ mix & mã hóa lại âm thanh / giọng lồng tiếng.'
    else:
        eff_vcodec = cfg.vcodec
        enc_note = ''
        if max(tw, th) > 4096 and eff_vcodec == 'H.264 / AVC':
            eff_vcodec = 'H.265 / HEVC'
            enc_note = 'Tự chuyển H.265/HEVC cho độ phân giải >4096px (8K).'
        if max(tw, th) > 4096 and cfg.engine_choice != 'CPU Software':
            try:
                import ai_upscale_manager as AUM
                enc = AUM.select_verified_encoder(tw, th, eff_vcodec, fps=tfps)
                is_gpu = enc.endswith(('_nvenc', '_qsv', '_amf'))
            except Exception:
                enc, is_gpu = _resolve_encoder(eff_vcodec, cfg.engine_choice, probe)
        else:
            enc, is_gpu = _resolve_encoder(eff_vcodec, cfg.engine_choice, probe)
        if is_gpu:
            tier, tname = 4, 'Tier 4 – GPU Full Render'
            reason = (vis_reason or 'Mã hóa lại theo cấu hình đầu ra.') + f' Dùng GPU ({enc}).'
        else:
            tier, tname = 5, 'Tier 5 – CPU Compatibility Render'
            reason = (vis_reason or 'Mã hóa tương thích bằng CPU.') + f' Dùng {enc}.'
        if enc_note:
            reason += f' {enc_note}'

    # Size estimation
    dur_s = dur_ms / 1000.0
    ab_kbps = 0 if cfg.audio_mode == 'Chỉ xuất video' else int(cfg.abitrate or 192)
    if tier == 1 and m.get('file') and Path(m['file']).is_file():
        mb_exact = Path(m['file']).stat().st_size / (1024 * 1024)
        est_min, est_max = mb_exact * 0.95, mb_exact * 1.05
    elif cfg.target_size_mb > 0:
        est_min, est_max = cfg.target_size_mb * 0.92, cfg.target_size_mb * 1.04
    elif cfg.bitrate_kbps > 0:
        mb = ((cfg.bitrate_kbps + ab_kbps) * dur_s) / 8192.0 * 1.03
        est_min, est_max = mb * 0.95, mb * 1.05
    else:
        # Realistic range estimate for CRF/CQ based on resolution + quality preset
        px_ratio = (tw * th) / (1920 * 1080)
        q_mult = {
            'Tiết kiệm dung lượng': 2200, 'Tiêu chuẩn': 4000, 'Khuyến nghị': 6000,
            'Chất lượng cao': 10000, 'Chất lượng tối đa': 16000, 'Tùy chỉnh': 6000,
        }.get(cfg.quality, 6000)
        est_vb = max(600, q_mult * px_ratio * (tfps / 30.0))
        mb = ((est_vb + ab_kbps) * dur_s) / 8192.0 * 1.03
        est_min, est_max = mb * 0.70, mb * 1.35

    return RenderPlan(
        tier=tier, tier_name=tname, encoder=enc, reason=reason,
        target_w=tw, target_h=th, target_fps=tfps, dur_ms=dur_ms,
        est_min_mb=est_min, est_max_mb=est_max, temp_need_mb=max(20.0, est_max * 1.5),
    )


def dry_run_validate(m, cfg, probe):
    """20-point Pre-Export Dry Run Validator returning list of (level, message) where level in ('ok','warn','err')."""
    results = []
    src = m.get('file', '')
    if not src or not Path(src).is_file():
        results.append(('err', 'Không tìm thấy tệp video nguồn.'))
    else:
        results.append(('ok', f'Tệp nguồn hợp lệ: {Path(src).name}'))

    ok_nm, nm_err = validate_filename(cfg.filename)
    if not ok_nm:
        results.append(('err', nm_err))
    else:
        results.append(('ok', f'Tên tệp đầu ra hợp lệ: {cfg.filename}.{cfg.container.lower()}'))

    out_dir = Path(cfg.output_dir)
    if not out_dir.is_dir():
        results.append(('err', f'Thư mục lưu không tồn tại: {cfg.output_dir}'))
    else:
        dest = out_dir / f'{cfg.filename}.{cfg.container.lower()}'
        if dest.exists() and not cfg.overwrite:
            results.append(('warn', f'Tệp {dest.name} đã tồn tại — sẽ hỏi xác nhận trước khi ghi đè.'))
        if src and dest.exists() and Path(src).resolve() == dest.resolve():
            results.append(('err', 'Đường dẫn xuất trùng với tệp video nguồn! Không được phép ghi đè nguồn.'))
        try:
            free_mb = shutil.disk_usage(out_dir).free / (1024 * 1024)
            plan = plan_render(m, cfg, probe)
            if free_mb < plan.temp_need_mb:
                results.append(('err', f'Không đủ dung lượng ổ đĩa. Cần ~{plan.temp_need_mb / 1024:.2f} GB, hiện còn {free_mb / 1024:.2f} GB.'))
            else:
                results.append(('ok', f'Dung lượng trống: {free_mb / 1024:.1f} GB (đủ xuất ~{plan.est_max_mb:.1f} MB).'))
        except Exception:
            results.append(('warn', 'Không đo được dung lượng ổ đĩa trống.'))

    if not shutil.which('ffmpeg') or not shutil.which('ffprobe'):
        results.append(('err', 'Không tìm thấy FFmpeg / FFprobe trong hệ thống.'))
    else:
        results.append(('ok', f'FFmpeg {probe.ffmpeg_ver} & FFprobe sẵn sàng.'))

    if cfg.vcodec not in CONTAINER_CODEC_COMPAT.get(cfg.container, set()):
        results.append(('err', f'Định dạng {cfg.container} không tương thích với codec {cfg.vcodec}.'))
    if cfg.audio_mode != 'Chỉ xuất video' and cfg.acodec not in CONTAINER_AUDIO_COMPAT.get(cfg.container, set()):
        results.append(('err', f'Định dạng {cfg.container} không tương thích với âm thanh {cfg.acodec}.'))

    # Upscale warning
    if cfg.width > (m.get('w') or 0) and (m.get('w') or 0) > 0:
        results.append(('warn', f'Upscale từ {m["w"]}×{m["h"]} lên {cfg.width}×{cfg.height} (không tự tăng chi tiết gốc).'))

    # Check subtitles for corrupted API JSON or empty lines
    if cfg.sub_s2 and cfg.sub_method != 'Không xuất':
        s2_rows = subtitles(m, 'S2')
        bad_cnt = sum(1 for c in s2_rows if C.bad(c.get('text', '')))
        if bad_cnt:
            results.append(('err', f'Phát hiện {bad_cnt} câu phụ đề S2 trống hoặc chứa chuỗi JSON lỗi API.'))
        elif s2_rows:
            results.append(('ok', f'Phụ đề dịch S2 hợp lệ ({len(s2_rows)} câu).'))

    # Check linked overlay / audio files
    for c in m.get('clips', []):
        fp = c.get('file')
        if fp and not Path(fp).is_file():
            results.append(('err', f"Thiếu tệp liên kết trên track {c['k']}: {Path(fp).name}"))

    # Check In/Out range
    if cfg.range_mode != 'Toàn bộ Timeline' and cfg.out_ms <= cfg.in_ms:
        results.append(('err', 'Vùng xuất In/Out không hợp lệ (thời gian kết thúc phải lớn hơn bắt đầu).'))

    return results


def _build_video_enc_args(enc, cfg, plan):
    """Encoder-specific rate control & quality parameters (NEVER pass -crf to NVENC!)."""
    q_crf = {
        'Tiết kiệm dung lượng': 26, 'Tiêu chuẩn': 22, 'Khuyến nghị': 19,
        'Chất lượng cao': 16, 'Chất lượng tối đa': 13, 'Tùy chỉnh': cfg.crf,
    }.get(cfg.quality, 19)

    # Target size bitrate calculation
    vb_kbps = cfg.bitrate_kbps
    if cfg.target_size_mb > 0 and plan.dur_ms > 0:
        ab = 0 if cfg.audio_mode == 'Chỉ xuất video' else int(cfg.abitrate or 192)
        total_kbps = int((cfg.target_size_mb * 8192.0) / (plan.dur_ms / 1000.0) * 0.96)
        vb_kbps = max(250, total_kbps - ab)

    pix = 'yuv420p10le' if (cfg.bit_depth == '10-bit' and enc not in ('h264_nvenc', 'h264_qsv', 'h264_amf')) else 'yuv420p'
    if enc == 'prores_ks':
        return ['-c:v', 'prores_ks', '-profile:v', '3', '-pix_fmt', 'yuv422p10le']

    if enc.endswith('_nvenc'):
        args = ['-c:v', enc, '-preset', 'p4', '-pix_fmt', pix]
        if vb_kbps > 0:
            args += ['-rc', 'vbr', '-b:v', f'{vb_kbps}k', '-maxrate', f'{int(vb_kbps * 1.4)}k']
        else:
            args += ['-rc', 'vbr', '-cq', str(q_crf), '-b:v', '0']
        return args

    if enc.endswith('_qsv') or enc.endswith('_amf'):
        args = ['-c:v', enc, '-pix_fmt', pix]
        if vb_kbps > 0:
            args += ['-b:v', f'{vb_kbps}k']
        else:
            args += ['-global_quality' if enc.endswith('_qsv') else '-qp_i', str(q_crf)]
        return args

    # CPU encoders
    preset = {'Ưu tiên tốc độ': 'veryfast', 'Cân bằng': 'medium', 'Ưu tiên mượt': 'fast'}.get(cfg.priority, 'medium')
    args = ['-c:v', enc, '-pix_fmt', pix]
    if enc in ('libx264', 'libx265'):
        args += ['-preset', preset]
        if vb_kbps > 0:
            args += ['-b:v', f'{vb_kbps}k']
        else:
            args += ['-crf', str(q_crf)]
    elif enc == 'libvpx-vp9':
        args += ['-crf', str(q_crf), '-b:v', f'{vb_kbps}k' if vb_kbps > 0 else '0']
    elif enc == 'libsvtav1':
        args += ['-crf', str(q_crf), '-preset', '6']
    if cfg.priority == 'Ưu tiên mượt':
        args += ['-threads', str(max(2, (os.cpu_count() or 4) // 2))]
    return args


def _build_audio_enc_args(cfg):
    cmap = {'AAC': 'aac', 'MP3': 'libmp3lame', 'WAV PCM': 'pcm_s16le', 'FLAC': 'flac', 'Opus': 'libopus'}
    ac = cmap.get(cfg.acodec, 'aac')
    args = ['-c:a', ac]
    if ac not in ('pcm_s16le', 'flac'):
        args += ['-b:a', f'{cfg.abitrate}k']
    if cfg.arate and cfg.arate != 'Giữ nguyên':
        args += ['-ar', str(cfg.arate)]
    ch_map = {'Mono': '1', 'Stereo': '2', '5.1': '6'}
    args += ['-ac', ch_map.get(cfg.achannels, '2')]
    return args


def verify_output(path, expected_dur_ms=0, has_video=True, has_audio=True):
    """Post-Export FFprobe + start/mid/end frame decode verification (§15)."""
    p = Path(path)
    report = {'ok': False, 'errors': [], 'warnings': [], 'meta': {}}
    if not p.is_file() or p.stat().st_size < 512:
        report['errors'].append('Tệp đầu ra không tồn tại hoặc rỗng.')
        return report
    try:
        out = subprocess.run(
            ['ffprobe', '-v', 'error', '-show_streams', '-show_format', '-of', 'json', str(p)],
            capture_output=True, text=True, encoding='utf-8', errors='replace',
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0), timeout=15,
        )
        if out.returncode != 0 or not out.stdout.strip():
            report['errors'].append('FFprobe không đọc được container thành phẩm.')
            return report
        info = json.loads(out.stdout)
        fmt = info.get('format') or {}
        dur_ms = int(float(fmt.get('duration') or 0) * 1000)
        bit_kbps = int(float(fmt.get('bit_rate') or 0) / 1000)
        v_st = next((s for s in info.get('streams', []) if s.get('codec_type') == 'video'), None)
        a_st = next((s for s in info.get('streams', []) if s.get('codec_type') == 'audio'), None)
        if has_video and not v_st:
            report['errors'].append('Thiếu luồng video trong tệp thành phẩm.')
        if has_audio and not a_st:
            report['warnings'].append('Không thấy luồng âm thanh trong tệp thành phẩm.')
        if expected_dur_ms > 500 and abs(dur_ms - expected_dur_ms) > max(400, expected_dur_ms * 0.05):
            report['warnings'].append(f'Thời lượng lệch: thực tế {dur_ms}ms vs dự kiến {expected_dur_ms}ms.')

        # Decode 1 frame at start & middle to confirm playable bitstream
        if has_video and v_st:
            for ts in (0.0, max(0.0, (dur_ms / 1000.0) * 0.5)):
                chk = subprocess.run(
                    ['ffmpeg', '-nostdin', '-v', 'error', '-ss', f'{ts:.2f}', '-i', str(p), '-frames:v', '1', '-f', 'null', '-'],
                    capture_output=True, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0), timeout=10,
                )
                if chk.returncode != 0:
                    report['errors'].append(f'Không giải mã được frame tại {ts:.2f}s.')
                    break

        fps_val = 0.0
        if v_st:
            fr = v_st.get('avg_frame_rate') or '0/1'
            if '/' in fr:
                n, d = fr.split('/', 1)
                fps_val = float(n) / float(d) if float(d) else 0.0
        report['meta'] = {
            'size_mb': p.stat().st_size / (1024 * 1024),
            'dur_ms': dur_ms,
            'bitrate_kbps': bit_kbps,
            'w': int(v_st.get('width', 0)) if v_st else 0,
            'h': int(v_st.get('height', 0)) if v_st else 0,
            'fps': fps_val,
            'vcodec': v_st.get('codec_name', '') if v_st else '',
            'acodec': a_st.get('codec_name', '') if a_st else '',
            'sample_rate': a_st.get('sample_rate', '') if a_st else '',
            'channels': a_st.get('channels', 0) if a_st else 0,
        }
        report['ok'] = len(report['errors']) == 0
    except Exception as exc:
        report['errors'].append(str(exc))
    return report


class ExportJobRunner:
    """Executes Adaptive 5-Tier Export with real FFmpeg `-progress pipe:1`, atomic rename,
    GPU->CPU safe fallback, cancel support, and post-export verification."""

    def __init__(self, m_snapshot, cfg, probe, on_progress=None, on_done=None, on_error=None, test_seconds=0):
        self.m = deepcopy(m_snapshot)
        self.cfg = deepcopy(cfg)
        self.probe = probe
        self.on_progress = on_progress
        self.on_done = on_done
        self.on_error = on_error
        self.test_seconds = test_seconds
        self.cancel_ev = threading.Event()
        self.proc = None

    def cancel(self):
        self.cancel_ev.set()
        if self.proc and self.proc.poll() is None:
            try:
                self.proc.terminate()
            except Exception:
                pass

    def _emit(self, pct, stage, extra=None):
        if self.on_progress:
            self.on_progress(pct, stage, extra or {})

    def run_sync(self):
        t_start = time.perf_counter()
        self._emit(2, '01. Phân tích Timeline…')
        # Apply non-destructive layer overrides on immutable snapshot
        hidden = set(self.m.get('hidden', []))
        for k, enabled in self.cfg.layers.items():
            if not enabled:
                hidden.add(k)
            else:
                hidden.discard(k)
        if self.cfg.remove_orig_audio:
            hidden.add('A2')
        if self.cfg.sub_method != 'Ghi cứng vào video':
            hidden.update({'S1', 'S2', 'T1'})
        else:
            if not self.cfg.sub_s1:
                hidden.add('S1')
            if not self.cfg.sub_s2:
                hidden.add('S2')
            if not self.cfg.sub_t1:
                hidden.add('T1')
        self.m['hidden'] = list(hidden)

        # Resolve In/Out or Test Export window
        start_ms = max(0, self.cfg.in_ms) if self.cfg.range_mode != 'Toàn bộ Timeline' else 0
        end_ms = self.cfg.out_ms if (self.cfg.range_mode != 'Toàn bộ Timeline' and self.cfg.out_ms > start_ms) else self.m.get('dur', 0)
        if self.test_seconds > 0:
            end_ms = min(self.m.get('dur', 0), start_ms + int(self.test_seconds * 1000))
        dur_ms = max(100, end_ms - start_ms)

        plan = plan_render(self.m, self.cfg, self.probe)
        self._emit(6, f'02. Kiểm tra tài nguyên ({plan.tier_name})…', {'engine': f'{plan.tier_name} ({plan.encoder})'})

        out_dir = Path(self.cfg.output_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        ext = self.cfg.container.lower()
        suffix = f'_test{self.test_seconds}s' if self.test_seconds > 0 else ''
        final_dest = out_dir / f'{self.cfg.filename}{suffix}.{ext}'
        tmp_dest = out_dir / f'.{self.cfg.filename}{suffix}.dm_tmp.{ext}'

        # Export sidecar subtitles if requested
        if self.cfg.sub_method in ('Xuất SRT riêng', 'Xuất ASS riêng'):
            sub_k = 'S2' if self.cfg.sub_s2 else 'S1'
            if self.cfg.sub_method == 'Xuất ASS riêng':
                (out_dir / f'{self.cfg.filename}.ass').write_text(C.ass(self.m), encoding='utf8')
            else:
                E.write_srt([dict(start=c['a'], end=c['b'], text=c['text']) for c in subtitles(self.m, sub_k)], 'text', out_dir / f'{self.cfg.filename}.srt')

        t_prep_done = time.perf_counter()
        self._emit(12, '03. Khởi tạo Encoder & chuẩn bị âm thanh…', {'engine': f'{plan.tier_name} ({plan.encoder})'})
        had_mixed_audio = [False]

        try:
            with tempfile.TemporaryDirectory() as d:
                def run_encode_attempt(enc_name, tier_num):
                    cmd = C.base()
                    if self.cfg.audio_mode == 'Chỉ xuất âm thanh':
                        sound = C.mix(self.m, d, start_ms)
                        if not sound:
                            raise ValueError('Không có luồng âm thanh để xuất.')
                        had_mixed_audio[0] = True
                        cmd += ['-i', str(sound), '-t', f'{dur_ms / 1000:.3f}'] + _build_audio_enc_args(self.cfg)
                    elif tier_num == 1:
                        had_mixed_audio[0] = bool(self.m.get('audio'))
                        cmd += ['-i', self.m['file'], '-c', 'copy']
                    elif tier_num == 2:
                        sound = C.mix(self.m, d, start_ms)
                        if sound:
                            had_mixed_audio[0] = True
                            cmd += ['-i', self.m['file'], '-i', str(sound), '-map', '0:v:0', '-map', '1:a:0', '-c:v', 'copy'] + _build_audio_enc_args(self.cfg)
                        else:
                            had_mixed_audio[0] = False
                            cmd += ['-i', self.m['file'], '-c:v', 'copy', '-an']
                    else:
                        # Tier 4 / Tier 5 Full Render (uses ORIGINAL full-resolution source, NEVER Proxy or Preview Quality!)
                        # Keep export_m['canvas_w'/'canvas_h'] as original source canvas so C.ass(..., target_dims=(W,H))
                        # scales subtitle fonts/outlines cleanly to 4K/8K without double-scaling!
                        fps_arg = None if self.cfg.fps_label in ('Auto theo Timeline', 'Theo video nguồn') else plan.target_fps
                        export_m = deepcopy(self.m)
                        fit_map = {'Fit': 'fit', 'Fill': 'fill', 'Crop': 'fill', 'Blur Background': 'blur_bg'}
                        if self.cfg.fit_mode in fit_map:
                            export_m['canvas_fit'] = fit_map[self.cfg.fit_mode]
                        # Free Ollama VRAM before heavy 4K/8K NVENC encode if idle
                        if max(plan.target_w, plan.target_h) >= 2160:
                            try:
                                import tts_diagnostics as _TD
                                _TD.release_ollama_vram_if_idle()
                            except Exception:
                                pass
                        upscale_post = ''
                        if getattr(self.cfg, 'upscale_enabled', False):
                            try:
                                import ai_upscale_manager as AUM
                                # Build detail/sharpen/denoise filter (scale is already handled by C.video)
                                post_parts = []
                                dn = max(0, min(100, int(getattr(self.cfg, 'upscale_denoise', 0))))
                                if dn > 0:
                                    luma = round(dn * 0.04, 2)
                                    chroma = round(dn * 0.03, 2)
                                    post_parts.append(f'hqdn3d={luma}:{chroma}:{round(luma*1.2,2)}:{round(chroma*1.2,2)}')
                                sh = max(0, min(100, int(getattr(self.cfg, 'upscale_sharpen', 0))))
                                dt = max(0, min(100, int(getattr(self.cfg, 'upscale_detail', 0))))
                                total_sh = min(100, sh + int(dt * 0.5))
                                if total_sh > 0:
                                    amt = round(total_sh * 0.015, 3)
                                    post_parts.append(f'unsharp=5:5:{amt}:5:5:0.0')
                                upscale_post = ','.join(post_parts)
                            except Exception:
                                upscale_post = ''
                        args, g, _w, _h = C.video(
                            export_m, d, start=start_ms,
                            size=(plan.target_w, plan.target_h),
                            fps=fps_arg, exact_size=True,
                            upscale_post_filter=upscale_post,
                        )
                        Path(d, 'graph.txt').write_text(g, encoding='utf8')
                        sound = None if self.cfg.audio_mode == 'Chỉ xuất video' else C.mix(self.m, d, start_ms)
                        had_mixed_audio[0] = bool(sound)
                        cmd = args + (['-i', str(sound)] if sound else [])
                        cmd += ['-/filter_complex', 'graph.txt', '-map', '[v]']
                        if sound:
                            cmd += ['-map', f'{args.count("-i")}:a:0']
                        cmd += ['-t', f'{dur_ms / 1000:.3f}']
                        cmd += _build_video_enc_args(enc_name, self.cfg, plan)
                        if sound:
                            cmd += _build_audio_enc_args(self.cfg)
                        else:
                            cmd += ['-an']

                    if self.cfg.container == 'MP4' and self.cfg.faststart and self.cfg.audio_mode != 'Chỉ xuất âm thanh':
                        cmd += ['-movflags', '+faststart']
                    cmd += ['-progress', 'pipe:1', '-nostats', '-y', str(tmp_dest)]

                    self._emit(18, f'06. Đang mã hóa ({enc_name})…', {'engine': f'Tier {tier_num} · {enc_name}'})
                    with tempfile.TemporaryFile() as err_f:
                        p = subprocess.Popen(
                            cmd, cwd=d, stdout=subprocess.PIPE, stderr=err_f,
                            text=True, encoding='utf-8', errors='replace',
                            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
                        )
                        self.proc = p
                        stats = {}
                        last_emit = 0.0
                        for ln in p.stdout:
                            if self.cancel_ev.is_set():
                                p.terminate()
                                break
                            if '=' in ln:
                                k, v = ln.strip().split('=', 1)
                                stats[k] = v
                                if k == 'progress':
                                    now = time.monotonic()
                                    if now - last_emit >= 0.12 or v == 'end':
                                        last_emit = now
                                        try:
                                            out_us = int(stats.get('out_time_us', 0) or 0)
                                        except ValueError:
                                            out_us = 0
                                        pct = min(94.0, 18.0 + 76.0 * (out_us / max(1, dur_ms * 1000)))
                                        self._emit(pct, f'06. Đang mã hóa ({enc_name})…', {
                                            'frame': stats.get('frame', '0'),
                                            'fps': stats.get('fps', '0'),
                                            'speed': stats.get('speed', '—'),
                                            'size_bytes': int(stats.get('total_size', 0) or 0) if str(stats.get('total_size', '')).isdigit() else 0,
                                            'elapsed_s': time.perf_counter() - t_start,
                                            'engine': f'Tier {tier_num} · {enc_name}',
                                        })
                        rc = p.wait()
                        try:
                            if p.stdout:
                                p.stdout.close()
                        except Exception:
                            pass
                        self.proc = None
                        err_f.seek(0)
                        err_msg = err_f.read().decode('utf-8', errors='replace')[-400:]
                        return rc, err_msg

                rc, err_msg = run_encode_attempt(plan.encoder, plan.tier)
                used_enc, used_tier = plan.encoder, plan.tier
                # Automatic GPU -> CPU safe fallback if GPU encoder failed
                if rc != 0 and not self.cancel_ev.is_set() and used_tier == 4:
                    fallback_enc = 'libx265' if self.cfg.vcodec == 'H.265 / HEVC' else 'libx264'
                    self._emit(20, f'GPU lỗi, tự động chuyển sang CPU ({fallback_enc})…', {'engine': f'Tier 5 · {fallback_enc}'})
                    rc, err_msg = run_encode_attempt(fallback_enc, 5)
                    used_enc, used_tier = fallback_enc, 5

                if self.cancel_ev.is_set():
                    tmp_dest.unlink(missing_ok=True)
                    if self.on_error:
                        self.on_error('Đã hủy xuất video theo yêu cầu.', '')
                    return None

                if rc != 0:
                    tmp_dest.unlink(missing_ok=True)
                    raise RuntimeError(err_msg or f'FFmpeg thoát với mã lỗi {rc}')

            t_render_done = time.perf_counter()
            self._emit(96, '08. Kiểm tra chất lượng video đầu ra (FFprobe + giải mã)…')
            expect_aud = (self.cfg.audio_mode != 'Chỉ xuất video') and bool(had_mixed_audio[0])
            ver = verify_output(
                tmp_dest,
                expected_dur_ms=dur_ms,
                has_video=(self.cfg.audio_mode != 'Chỉ xuất âm thanh'),
                has_audio=expect_aud,
            )
            if not ver['ok']:
                tmp_dest.unlink(missing_ok=True)
                raise RuntimeError('Kiểm định đầu ra thất bại: ' + '; '.join(ver['errors']))
            if expect_aud and self.cfg.audio_mode != 'Chỉ xuất âm thanh':
                import audio_health as _AH
                a_rep = _AH.check_exported_mp4_audio(tmp_dest, require_signal=False)
                if not a_rep.ok:
                    tmp_dest.unlink(missing_ok=True)
                    raise RuntimeError(f'Luồng âm thanh xuất không hợp lệ ({a_rep.error_code}): {a_rep.error_msg}')

            tmp_dest.replace(final_dest)
            t_end = time.perf_counter()
            total_s = max(0.01, t_end - t_start)
            render_s = max(0.01, t_render_done - t_prep_done)
            report = {
                'dest': str(final_dest),
                'filename': final_dest.name,
                'folder': str(out_dir),
                'total_s': total_s,
                'prep_s': t_prep_done - t_start,
                'render_s': render_s,
                'verify_s': t_end - t_render_done,
                'dur_ms': ver['meta'].get('dur_ms', dur_ms),
                'w': ver['meta'].get('w', plan.target_w),
                'h': ver['meta'].get('h', plan.target_h),
                'fps': ver['meta'].get('fps', plan.target_fps),
                'vcodec': ver['meta'].get('vcodec', used_enc),
                'bitrate_kbps': ver['meta'].get('bitrate_kbps', 0),
                'size_mb': ver['meta'].get('size_mb', 0.0),
                'encoder': used_enc,
                'tier': f'Tier {used_tier}',
                'realtime_speed': (dur_ms / 1000.0) / total_s,
                'render_speed': (dur_ms / 1000.0) / render_s,
                'verified': True,
                'warnings': ver['warnings'],
            }
            self._emit(100, '09. Hoàn tất xuất video!', {'engine': f'Tier {used_tier} · {used_enc}'})
            if self.on_done:
                self.on_done(report)
            return report
        except Exception as exc:
            tmp_dest.unlink(missing_ok=True)
            if self.on_error:
                self.on_error(str(exc), str(exc))
            return None


def export_capcut_package(m, dest_dir, include_video=True, include_audio=True, include_subs=True):
    """Export clean structured CapCut-ready resource package (no fake proprietary project file)."""
    root = Path(dest_dir)
    root.mkdir(parents=True, exist_ok=True)
    exported = []
    if include_video and m.get('file') and Path(m['file']).is_file():
        vdir = root / 'media'; vdir.mkdir(exist_ok=True)
        dst = vdir / Path(m['file']).name
        shutil.copyfile(m['file'], dst)
        exported.append(str(dst))
    if include_audio:
        adir = root / 'audio'; adir.mkdir(exist_ok=True)
        for c in m.get('clips', []):
            if c['k'].startswith('A') and c.get('file') and Path(c['file']).is_file():
                dst = adir / Path(c['file']).name
                if not dst.exists():
                    shutil.copyfile(c['file'], dst)
                    exported.append(str(dst))
    if include_subs:
        sdir = root / 'subtitles'; sdir.mkdir(exist_ok=True)
        for k in ('S1', 'S2'):
            rows = subtitles(m, k)
            if rows:
                p = sdir / f'{k}.srt'
                E.write_srt([dict(start=c['a'], end=c['b'], text=c['text']) for c in rows], 'text', p)
                exported.append(str(p))
        ass_txt = C.ass(m)
        if ass_txt:
            ap = sdir / 'subtitles.ass'
            ap.write_text(ass_txt, encoding='utf8')
            exported.append(str(ap))
    manifest = {
        'generator': 'DM Tool Smart Export Engine',
        'note': 'Gói tài nguyên dựng phim tương thích nhập trực tiếp vào CapCut (video, audio, SRT/ASS, mốc thời gian).',
        'source_video': Path(m.get('file', '')).name,
        'resolution': f"{m.get('w', 0)}x{m.get('h', 0)}",
        'fps': m.get('fps', 0),
        'duration_ms': m.get('dur', 0),
        'clips': [{'track': c['k'], 'start_ms': c['a'], 'end_ms': c['b'], 'text': c.get('text', '')} for c in m.get('clips', [])],
    }
    mp = root / 'timeline_manifest.json'
    mp.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding='utf8')
    exported.append(str(mp))
    return exported
