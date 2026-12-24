from __future__ import annotations

import math
import unicodedata
from dataclasses import dataclass

from core.text_engine.models import AnimationSpec, TextKeyframe, TextLayer


def split_unicode_graphemes(text: str) -> list[str]:
    """Tách chuỗi theo cụm ký tự Unicode (NFC) để hiệu ứng Đánh máy không bao giờ tách rời dấu tiếng Việt."""
    normalized = unicodedata.normalize("NFC", text or "")
    clusters: list[str] = []
    for ch in normalized:
        if clusters and (unicodedata.combining(ch) or ch == "\u200d"):
            clusters[-1] += ch
        else:
            clusters.append(ch)
    return clusters


def slice_unicode_typewriter(text: str, progress_ratio: float) -> str:
    """Cắt chuỗi theo tỷ lệ tiến độ 0..1 trên từng cụm ký tự Unicode hoàn chỉnh."""
    clusters = split_unicode_graphemes(text)
    if not clusters:
        return ""
    r = max(0.0, min(1.0, float(progress_ratio)))
    count = int(round(r * len(clusters)))
    return "".join(clusters[:count])

IN_ANIMATIONS: list[tuple[str, str]] = [
    ("none", "Không hiệu ứng"),
    ("fade_in", "Mờ dần hiện ra (Fade In)"),
    ("slide_left", "Trượt từ trái sang"),
    ("slide_right", "Trượt từ phải sang"),
    ("slide_up", "Trượt từ dưới lên"),
    ("slide_down", "Trượt từ trên xuống"),
    ("zoom_in", "Phóng to vào (Zoom In)"),
    ("pop_up", "Bật nảy (Pop Up)"),
    ("bounce_in", "Nảy đàn hồi (Bounce In)"),
    ("typewriter", "Đánh máy (Typewriter)"),
    ("reveal_ltr", "Quét lộ chữ trái → phải"),
    ("blur_focus", "Rõ dần (Blur to Focus)"),
    ("rotate_in", "Xoay hiện ra (Rotate In)"),
    ("flip_3d", "Lật 3D (Flip 3D)"),
    ("elastic", "Co giãn đàn hồi (Elastic)"),
    ("glitch_in", "Nhiễu sóng (Glitch In)"),
    ("char_by_char", "Xuất hiện từng ký tự"),
    ("word_by_word", "Xuất hiện từng từ"),
    ("line_by_line", "Xuất hiện từng dòng"),
    ("drop_top", "Rơi từ trên xuống"),
    ("burst_center", "Bung chữ từ trung tâm"),
    ("light_sweep_in", "Ánh sáng quét hiện chữ"),
]

LOOP_ANIMATIONS: list[tuple[str, str]] = [
    ("none", "Không hiệu ứng"),
    ("blink", "Nhấp nháy"),
    ("shake", "Rung chữ"),
    ("wobble_x", "Lắc ngang"),
    ("wobble_y", "Lắc dọc"),
    ("bounce", "Nhún nhảy"),
    ("pulse", "Phóng to thu nhỏ liên tục"),
    ("wave", "Sóng chữ"),
    ("float", "Chữ nổi lơ lửng"),
    ("spin", "Xoay liên tục"),
    ("neon_flicker", "Neon nhấp nháy"),
    ("light_sweep", "Ánh sáng chạy qua chữ"),
    ("gradient_shift", "Gradient chuyển động"),
    ("color_cycle", "Đổi màu liên tục"),
    ("glitch_random", "Glitch ngẫu nhiên"),
    ("heartbeat", "Nhịp tim (Heartbeat)"),
    ("beat_pulse", "Nhịp âm thanh"),
    ("word_highlight", "Highlight từng từ"),
]

OUT_ANIMATIONS: list[tuple[str, str]] = [
    ("none", "Không hiệu ứng"),
    ("fade_out", "Mờ dần biến mất (Fade Out)"),
    ("slide_out_left", "Trượt ra bên trái"),
    ("slide_out_right", "Trượt ra bên phải"),
    ("slide_out_up", "Trượt lên trên"),
    ("slide_out_down", "Trượt xuống dưới"),
    ("zoom_out", "Thu nhỏ biến mất (Zoom Out)"),
    ("blur_out", "Nhòe dần (Blur Out)"),
    ("rotate_out", "Xoay biến mất (Rotate Out)"),
    ("glitch_out", "Glitch tan biến"),
    ("char_dissolve", "Tan biến từng ký tự"),
    ("drop_down", "Rơi xuống"),
    ("shrink_center", "Thu nhỏ về trung tâm"),
    ("word_fade_out", "Biến mất từng từ"),
]

MARQUEE_MODES: list[tuple[str, str]] = [
    ("rtl", "Chạy phải → trái"),
    ("ltr", "Chạy trái → phải"),
    ("btt", "Chạy dưới → trên"),
    ("ttb", "Chạy trên → dưới"),
    ("diagonal", "Chạy chéo"),
    ("circle", "Chạy vòng tròn"),
    ("curve", "Chạy theo đường cong"),
    ("pingpong", "Chạy qua lại (Ping Pong)"),
    ("continuous", "Chạy liên tục không ngắt"),
    ("breaking_news", "Bản tin Breaking News"),
    ("credits", "Credit cuối phim"),
    ("led", "Bảng LED"),
    ("sequential", "Chạy từng câu nối tiếp"),
]

EASINGS: list[tuple[str, str]] = [
    ("linear", "Tuyến tính (Linear)"),
    ("ease_in", "Chậm → Nhanh (Ease In)"),
    ("ease_out", "Nhanh → Chậm (Ease Out)"),
    ("ease_in_out", "Mượt 2 đầu (Ease In Out)"),
    ("bezier", "Cubic Bezier tùy chỉnh"),
]


def _cubic_bezier_eval(t: float, x1: float, y1: float, x2: float, y2: float) -> float:
    t = max(0.0, min(1.0, t))
    # Xấp xỉ Newton-Raphson nhanh tìm tham số u cho x(u) = t
    u = t
    for _ in range(5):
        inv = 1.0 - u
        x = 3 * inv * inv * u * x1 + 3 * inv * u * u * x2 + u * u * u
        dx = 3 * inv * inv * x1 + 6 * inv * u * (x2 - x1) + 3 * u * u * (1.0 - x2)
        if abs(dx) < 1e-5:
            break
        u = max(0.0, min(1.0, u - (x - t) / dx))
    inv = 1.0 - u
    return 3 * inv * inv * u * y1 + 3 * inv * u * u * y2 + u * u * u


def apply_easing(t: float, easing: str = "ease_out", bezier: tuple[float, float, float, float] = (0.42, 0.0, 0.58, 1.0)) -> float:
    t = max(0.0, min(1.0, float(t)))
    if easing == "linear":
        return t
    if easing == "ease_in":
        return t * t * t
    if easing == "ease_out":
        return 1.0 - (1.0 - t) ** 3
    if easing == "ease_in_out":
        return 4 * t * t * t if t < 0.5 else 1.0 - ((-2 * t + 2) ** 3) / 2.0
    if easing == "bezier":
        return _cubic_bezier_eval(t, *bezier)
    return t


def interpolate_keyframes(keyframes: list[TextKeyframe], time_ms: int, default_val: float) -> float:
    if not keyframes:
        return default_val
    ordered = sorted(keyframes, key=lambda k: k.time_ms)
    if time_ms <= ordered[0].time_ms:
        return ordered[0].value
    if time_ms >= ordered[-1].time_ms:
        return ordered[-1].value
    for i in range(len(ordered) - 1):
        k1, k2 = ordered[i], ordered[i + 1]
        if k1.time_ms <= time_ms <= k2.time_ms:
            span = max(1, k2.time_ms - k1.time_ms)
            raw_t = (time_ms - k1.time_ms) / span
            eased = apply_easing(raw_t, k2.easing, k2.bezier)
            return k1.value + (k2.value - k1.value) * eased
    return default_val


@dataclass
class EvaluatedTextState:
    visible: bool = True
    pos_x: float = 0.5
    pos_y: float = 0.8
    offset_x_px: float = 0.0
    offset_y_px: float = 0.0
    scale_x: float = 1.0
    scale_y: float = 1.0
    rotation: float = 0.0
    opacity: float = 1.0
    letter_spacing: float = 0.0
    stroke_scale: float = 1.0
    blur_amount: float = 0.0
    effect_intensity: float = 1.0
    reveal_ratio: float = 1.0  # 0..1 cho typewriter / reveal / char_by_char
    visible_text: str = ""
    hue_shift_deg: float = 0.0
    sweep_phase: float = -1.0  # 0..1 cho ánh sáng quét ngang
    glitch_dx: float = 0.0
    active_word_index: int = -1
    wave_phase: float = 0.0


def evaluate_layer_at(layer: TextLayer, time_ms: int, canvas_w: int = 1920, canvas_h: int = 1080) -> EvaluatedTextState:
    """Đánh giá chính xác mọi thuộc tính (Keyframe + IN + LOOP + OUT + Karaoke) tại mốc time_ms."""
    if not layer.visible or time_ms < layer.start_ms or time_ms > layer.end_ms:
        return EvaluatedTextState(visible=False)

    rel_ms = time_ms - layer.start_ms
    clip_dur = max(1, layer.end_ms - layer.start_ms)

    # 1. Nội suy Keyframe
    kf = layer.keyframes
    st = EvaluatedTextState(
        visible=True,
        pos_x=interpolate_keyframes(kf.get("pos_x", []), time_ms, layer.pos_x),
        pos_y=interpolate_keyframes(kf.get("pos_y", []), time_ms, layer.pos_y),
        scale_x=interpolate_keyframes(kf.get("scale", []), time_ms, layer.scale_x),
        scale_y=interpolate_keyframes(kf.get("scale", []), time_ms, layer.scale_y),
        rotation=interpolate_keyframes(kf.get("rotation", []), time_ms, layer.rotation),
        opacity=max(0.0, min(1.0, interpolate_keyframes(kf.get("opacity", []), time_ms, layer.opacity) / 100.0)),
        letter_spacing=interpolate_keyframes(kf.get("letter_spacing", []), time_ms, layer.letter_spacing),
        stroke_scale=interpolate_keyframes(kf.get("stroke_width", []), time_ms, 1.0),
        blur_amount=max(0.0, interpolate_keyframes(kf.get("blur", []), time_ms, 0.0)),
        effect_intensity=interpolate_keyframes(kf.get("effect_intensity", []), time_ms, layer.effect_intensity),
        visible_text=layer.text,
    )

    # 2. Hiệu ứng XUẤT HIỆN (IN)
    ain: AnimationSpec = layer.anim_in
    if ain.name != "none":
        dur = max(1, int(ain.duration_ms / max(0.1, ain.speed)))
        t_raw = (rel_ms - ain.delay_ms) / dur
        if t_raw < 1.0:
            t_clamped = max(0.0, min(1.0, t_raw))
            if ain.reverse:
                t_clamped = 1.0 - t_clamped
            p = apply_easing(t_clamped, ain.easing, ain.bezier)
            inv = 1.0 - p
            inten = max(0.1, ain.intensity)
            name = ain.name
            if name == "fade_in":
                st.opacity *= p
            elif name == "slide_left":
                st.offset_x_px -= canvas_w * 0.28 * inv * inten
                st.opacity *= min(1.0, p * 1.4)
            elif name == "slide_right":
                st.offset_x_px += canvas_w * 0.28 * inv * inten
                st.opacity *= min(1.0, p * 1.4)
            elif name == "slide_up":
                st.offset_y_px += canvas_h * 0.22 * inv * inten
                st.opacity *= min(1.0, p * 1.4)
            elif name in ("slide_down", "drop_top"):
                st.offset_y_px -= canvas_h * 0.25 * inv * inten
                st.opacity *= min(1.0, p * 1.4)
            elif name == "zoom_in":
                s = 0.2 + 0.8 * p
                st.scale_x *= s
                st.scale_y *= s
                st.opacity *= p
            elif name in ("pop_up", "bounce_in", "elastic"):
                overshoot = math.sin(p * math.pi * 2.5) * (1.0 - p) * 0.28 * inten
                s = max(0.05, p + overshoot)
                st.scale_x *= s
                st.scale_y *= s
                st.opacity *= min(1.0, p * 2.0)
            elif name in ("typewriter", "char_by_char"):
                n_chars = max(1, int(round(len(layer.text) * p)))
                st.visible_text = layer.text[:n_chars]
            elif name == "word_by_word":
                words = layer.text.split(" ")
                n_w = max(1, int(round(len(words) * p)))
                st.visible_text = " ".join(words[:n_w])
            elif name == "line_by_line":
                lines = layer.text.splitlines()
                n_l = max(1, int(round(len(lines) * p)))
                st.visible_text = "\n".join(lines[:n_l])
            elif name == "reveal_ltr":
                st.reveal_ratio = p
            elif name == "blur_focus":
                st.blur_amount += 14.0 * inv * inten
                st.opacity *= p
            elif name == "rotate_in":
                st.rotation -= 90.0 * inv * inten
                st.scale_x *= 0.4 + 0.6 * p
                st.scale_y *= 0.4 + 0.6 * p
                st.opacity *= p
            elif name == "flip_3d":
                st.scale_x *= max(0.05, p)
                st.opacity *= p
            elif name == "glitch_in":
                st.glitch_dx = math.sin(rel_ms * 0.15) * 18.0 * inv * inten
                st.opacity *= min(1.0, p * 1.5)
            elif name == "burst_center":
                st.letter_spacing += 40.0 * inv * inten
                st.opacity *= p
            elif name == "light_sweep_in":
                st.sweep_phase = p
                st.opacity *= min(1.0, p * 1.3)

    # 3. Hiệu ứng LIÊN TỤC (LOOP)
    aloop: AnimationSpec = layer.anim_loop
    if aloop.name != "none":
        period = max(120, int(aloop.duration_ms / max(0.1, aloop.speed)))
        phase = ((rel_ms - aloop.delay_ms) % period) / period
        if aloop.reverse:
            phase = 1.0 - phase
        rad = phase * 2.0 * math.pi
        inten = max(0.1, aloop.intensity)
        name = aloop.name
        if name == "blink":
            st.opacity *= 0.25 + 0.75 * (0.5 + 0.5 * math.sin(rad))
        elif name == "shake":
            st.offset_x_px += math.sin(rad * 4) * 6.0 * inten
            st.offset_y_px += math.cos(rad * 5) * 4.0 * inten
        elif name == "wobble_x":
            st.offset_x_px += math.sin(rad) * 14.0 * inten
        elif name == "wobble_y":
            st.offset_y_px += math.sin(rad) * 12.0 * inten
        elif name == "bounce":
            st.offset_y_px -= abs(math.sin(rad)) * 18.0 * inten
        elif name in ("pulse", "beat_pulse"):
            s = 1.0 + 0.08 * math.sin(rad) * inten
            st.scale_x *= s
            st.scale_y *= s
        elif name == "heartbeat":
            beat = max(0.0, math.sin(rad * 2)) ** 4
            s = 1.0 + 0.14 * beat * inten
            st.scale_x *= s
            st.scale_y *= s
        elif name == "wave":
            st.wave_phase = rad
        elif name == "float":
            st.offset_y_px += math.sin(rad) * 10.0 * inten
            st.rotation += math.cos(rad) * 2.0 * inten
        elif name == "spin":
            st.rotation += phase * 360.0
        elif name == "neon_flicker":
            st.opacity *= 0.55 if math.sin(rad * 7) > 0.7 else 1.0
        elif name == "light_sweep":
            st.sweep_phase = phase
        elif name in ("gradient_shift", "color_cycle"):
            st.hue_shift_deg = phase * 360.0
        elif name == "glitch_random":
            if math.sin(rad * 9) > 0.65:
                st.glitch_dx = math.cos(rad * 13) * 12.0 * inten
        elif name == "word_highlight":
            words = st.visible_text.split()
            if words:
                st.active_word_index = int(phase * len(words)) % len(words)

    # 4. Hiệu ứng BIẾN MẤT (OUT)
    aout: AnimationSpec = layer.anim_out
    if aout.name != "none":
        dur = max(1, int(aout.duration_ms / max(0.1, aout.speed)))
        rem_ms = layer.end_ms - time_ms
        if rem_ms < dur:
            t_out = max(0.0, min(1.0, 1.0 - rem_ms / dur))
            if aout.reverse:
                t_out = 1.0 - t_out
            p = apply_easing(t_out, aout.easing, aout.bezier)
            inten = max(0.1, aout.intensity)
            name = aout.name
            if name == "fade_out":
                st.opacity *= 1.0 - p
            elif name == "slide_out_left":
                st.offset_x_px -= canvas_w * 0.28 * p * inten
                st.opacity *= 1.0 - p
            elif name == "slide_out_right":
                st.offset_x_px += canvas_w * 0.28 * p * inten
                st.opacity *= 1.0 - p
            elif name == "slide_out_up":
                st.offset_y_px -= canvas_h * 0.22 * p * inten
                st.opacity *= 1.0 - p
            elif name in ("slide_out_down", "drop_down"):
                st.offset_y_px += canvas_h * 0.25 * p * inten
                st.opacity *= 1.0 - p
            elif name in ("zoom_out", "shrink_center"):
                s = max(0.05, 1.0 - 0.85 * p)
                st.scale_x *= s
                st.scale_y *= s
                st.opacity *= 1.0 - p
            elif name == "blur_out":
                st.blur_amount += 14.0 * p * inten
                st.opacity *= 1.0 - p
            elif name == "rotate_out":
                st.rotation += 90.0 * p * inten
                st.opacity *= 1.0 - p
            elif name == "glitch_out":
                st.glitch_dx = math.sin(rem_ms * 0.18) * 20.0 * p * inten
                st.opacity *= 1.0 - p
            elif name == "char_dissolve":
                keep = max(0, int(round(len(st.visible_text) * (1.0 - p))))
                st.visible_text = st.visible_text[:keep]
            elif name == "word_fade_out":
                words = st.visible_text.split(" ")
                keep_w = max(0, int(round(len(words) * (1.0 - p))))
                st.visible_text = " ".join(words[:keep_w])

    # 5. Karaoke từng từ (ưu tiên timestamp từng từ nếu có, không thì ước lượng đều theo thời lượng clip)
    if layer.karaoke.enabled:
        words = st.visible_text.split()
        if layer.karaoke.word_timestamps:
            for idx, item in enumerate(layer.karaoke.word_timestamps):
                if len(item) >= 2 and int(item[0]) <= time_ms <= int(item[1]):
                    st.active_word_index = idx
                    break
        elif words:
            st.active_word_index = min(len(words) - 1, int((rel_ms / clip_dur) * len(words)))

    return st
