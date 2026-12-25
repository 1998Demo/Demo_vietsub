from __future__ import annotations

import math
from pathlib import Path
from typing import Any

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QFontMetricsF,
    QImage,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QRadialGradient,
    QTransform,
)

from core.text_engine.animation import EvaluatedTextState, evaluate_layer_at
from core.text_engine.font_manager import FontLibraryManager
from core.text_engine.models import BackgroundSpec, GlowSpec, MarqueeSpec, ShadowSpec, StrokeSpec, TextLayer


def default_subtitle_style_dict(track_kind: str = "S2") -> dict[str, Any]:
    """Trả về từ điển kiểu mặc định độc lập cho phụ đề dịch (S2) hoặc phụ đề gốc (S1)."""
    is_orig = str(track_kind).upper() in ("S1", "SUB_ORIG", "ORIGINAL_SUBTITLE")
    base = TextLayer(
        name="Phụ đề gốc (S1)" if is_orig else "Phụ đề dịch (S2)",
        text="",
        font_family="Be Vietnam Pro",
        font_size=36.0 if is_orig else 48.0,
        font_weight=600 if is_orig else 700,
        bold=not is_orig,
        color1="#E2E8F0" if is_orig else "#FFFFFF",
        pos_x=0.5,
        pos_y=0.78 if is_orig else 0.88,
        box_w=0.88,
        box_h=0.18,
        strokes=[StrokeSpec(enabled=True, color="#000000", width=2.5 if is_orig else 3.5)],
        shadow=ShadowSpec(enabled=True, color="#000000", distance=3.0, blur=5.0, opacity=0.72),
        glow=GlowSpec(enabled=False, color="#FF1744", radius=12.0, intensity=0.7),
        background=BackgroundSpec(enabled=True, style="block", color="#000000", radius=8.0, opacity=0.42, pad_top=6.0, pad_bottom=6.0, pad_left=14.0, pad_right=14.0),
    )
    return base.extract_style_dict()


def build_subtitle_layer_from_cue(
    cue: Any,
    track_kind: str = "S2",
    default_style: dict[str, Any] | None = None,
) -> TextLayer | None:
    """Chuyển đổi 1 AutoTrackCue/Segment thành TextLayer đầy đủ thuộc tính cho Preview & Render (100% thống nhất)."""
    is_orig = str(track_kind).upper() in ("S1", "SUB_ORIG", "ORIGINAL_SUBTITLE")
    if is_orig:
        if hasattr(cue, "s1_visible") and not getattr(cue, "s1_visible", True):
            return None
        txt = str(getattr(cue, "source_text", "") or "").strip()
        cue_override = getattr(cue, "s1_style", None) or {}
    else:
        if hasattr(cue, "s2_visible") and not getattr(cue, "s2_visible", True):
            return None
        txt = str(getattr(cue, "translated_text", "") or "").strip()
        if not txt:
            txt = str(getattr(cue, "source_text", "") or "").strip()
        cue_override = getattr(cue, "s2_style", None) or {}

    if not txt:
        return None

    s_ms = int(getattr(cue, "sub_start_ms", getattr(cue, "start_ms", 0)) or 0)
    e_ms = int(getattr(cue, "sub_end_ms", getattr(cue, "end_ms", s_ms + 1000)) or (s_ms + 1000))
    cid = str(getattr(cue, "cue_id", "") or getattr(cue, "index", "1"))

    layer = TextLayer(
        layer_id=f"{'s1' if is_orig else 's2'}_{cid}",
        name=f"{'S1' if is_orig else 'S2'} #{getattr(cue, 'index', '')}",
        text=txt,
        start_ms=s_ms,
        end_ms=max(s_ms + 100, e_ms),
        track_id="S1" if is_orig else "S2",
        layer_type="original_subtitle" if is_orig else "translated_subtitle",
        z_index=90 if is_orig else 100,
    )
    layer.apply_style_dict(default_subtitle_style_dict("S1" if is_orig else "S2"))
    if isinstance(default_style, dict) and default_style:
        layer.apply_style_dict(default_style)
    if isinstance(cue_override, dict) and cue_override:
        layer.apply_style_dict(cue_override)
    layer.style_overridden = bool(cue_override)
    layer.revision = int(getattr(cue, "revision", 1) or 1)
    return layer


def _qcolor(hex_str: str, alpha: float = 1.0) -> QColor:
    c = QColor(hex_str or "#ffffff")
    if not c.isValid():
        c = QColor("#ffffff")
    c.setAlphaF(max(0.0, min(1.0, alpha)))
    return c


def _shift_hue(color: QColor, deg: float) -> QColor:
    if abs(deg) < 0.1:
        return color
    h, s, v, a = color.getHsvF()
    if h < 0:
        return color
    nh = (h + (deg / 360.0)) % 1.0
    out = QColor.fromHsvF(nh, s, v, a)
    return out


class TextRenderer:
    """Bộ render văn bản hợp nhất (Preview & Export dùng chung 100% logic và tọa độ).

    Mọi kích thước font, viền, bóng, khoảng đệm đều được chuẩn hóa theo chiều cao 1080p
    nên khi chuyển đổi giữa 720p / 1080p / 2K / 4K hoặc 16:9 / 9:16 / 1:1 / 4:5,
    vị trí và tỷ lệ chữ luôn giữ nguyên tuyệt đối.
    """

    def __init__(self, font_manager: FontLibraryManager | None = None) -> None:
        self.font_manager = font_manager or FontLibraryManager()
        self._texture_cache: dict[str, QImage] = {}

    def clear_cache(self) -> None:
        self._texture_cache.clear()

    def _load_texture(self, path_str: str) -> QImage | None:
        if not path_str:
            return None
        if path_str in self._texture_cache:
            return self._texture_cache[path_str]
        p = Path(path_str)
        if not p.exists():
            return None
        img = QImage(str(p))
        if img.isNull():
            return None
        self._texture_cache[path_str] = img
        return img

    # ------------------------------------------------------------------
    # Public render entry points
    # ------------------------------------------------------------------

    def render_layers(
        self,
        painter: QPainter,
        layers: list[TextLayer],
        time_ms: int,
        canvas_w: int,
        canvas_h: int,
    ) -> None:
        if not layers or canvas_w <= 0 or canvas_h <= 0:
            return
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        ordered = sorted(layers, key=lambda item: item.z_index)
        for layer in ordered:
            self.render_single_layer(painter, layer, time_ms, canvas_w, canvas_h)
        painter.restore()

    def render_rgba_image(
        self,
        layers: list[TextLayer],
        time_ms: int,
        canvas_w: int,
        canvas_h: int,
    ) -> QImage:
        img = QImage(max(2, int(canvas_w)), max(2, int(canvas_h)), QImage.Format.Format_RGBA8888)
        img.fill(Qt.GlobalColor.transparent)
        painter = QPainter(img)
        try:
            self.render_layers(painter, layers, time_ms, img.width(), img.height())
        finally:
            painter.end()
        return img

    def render_preset_thumbnail(self, preset: Any, w: int = 152, h: int = 64) -> QPixmap:
        img = QImage(w, h, QImage.Format.Format_RGBA8888)
        img.fill(QColor("#141022"))
        painter = QPainter(img)
        try:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            bg_grad = QLinearGradient(0, 0, w, h)
            bg_grad.setColorAt(0.0, QColor("#18122b"))
            bg_grad.setColorAt(1.0, QColor("#0d0a16"))
            painter.fillRect(0, 0, w, h, bg_grad)

            sample = TextLayer(
                name=preset.name,
                text=preset.name if len(preset.name) <= 18 else preset.name[:16] + "…",
                start_ms=0,
                end_ms=10_000,
                pos_x=0.5,
                pos_y=0.52,
                box_w=0.94,
                box_h=0.86,
            )
            preset.apply_to(sample)
            sample.font_size = min(max(sample.font_size * 4.2, 180.0), 310.0)
            sample.marquee.enabled = False
            sample.anim_in.name = "none"
            sample.anim_out.name = "none"
            self.render_single_layer(painter, sample, 1500, w, h)
        finally:
            painter.end()
        return QPixmap.fromImage(img)

    def compute_layer_rect(
        self,
        layer: TextLayer,
        time_ms: int,
        canvas_w: int,
        canvas_h: int,
    ) -> QRectF:
        """Tính khung bao trực quan của lớp chữ trên canvas (dùng cho chọn & Transform Box)."""
        if layer.marquee.enabled:
            rx, ry, rw, rh = self._marquee_region_px(layer.marquee, canvas_w, canvas_h)
            return QRectF(rx, ry, rw, rh)

        state = evaluate_layer_at(layer, time_ms, canvas_w, canvas_h)
        cx = state.pos_x * canvas_w + state.offset_x_px
        cy = state.pos_y * canvas_h + state.offset_y_px
        scale_unit = canvas_h / 1080.0
        font = self._build_font(layer, state, scale_unit)
        max_w = max(40.0, layer.box_w * canvas_w)
        lines = self._wrap_lines(state.visible_text or layer.text or " ", font, max_w, layer.auto_wrap)
        metrics = QFontMetricsF(font)
        line_h = max(8.0, metrics.height() * max(0.6, layer.line_height))
        total_w = max((metrics.horizontalAdvance(ln) for ln in lines), default=80.0)
        total_h = max(line_h, line_h * len(lines))
        bw = max(total_w + 28.0 * scale_unit, min(max_w, total_w + 40.0 * scale_unit))
        bh = max(total_h + 18.0 * scale_unit, layer.box_h * canvas_h * 0.35)
        bw *= abs(state.scale_x)
        bh *= abs(state.scale_y)
        return QRectF(cx - bw * layer.anchor_x, cy - bh * layer.anchor_y, bw, bh)

    # ------------------------------------------------------------------
    # Internal layer rendering
    # ------------------------------------------------------------------

    def render_single_layer(
        self,
        painter: QPainter,
        layer: TextLayer,
        time_ms: int,
        canvas_w: int,
        canvas_h: int,
    ) -> None:
        state = evaluate_layer_at(layer, time_ms, canvas_w, canvas_h)
        if not state.visible or state.opacity <= 0.004:
            return

        if layer.marquee.enabled:
            self._render_marquee(painter, layer, state, time_ms, canvas_w, canvas_h)
            return

        scale_unit = canvas_h / 1080.0
        font = self._build_font(layer, state, scale_unit)
        box_w_px = max(40.0, layer.box_w * canvas_w)
        box_h_px = max(24.0, layer.box_h * canvas_h)

        # Auto-fit giảm cỡ chữ nếu tràn khung
        text_to_draw = state.visible_text
        if layer.auto_fit and text_to_draw.strip():
            font = self._autofit_font(font, text_to_draw, box_w_px, box_h_px, layer.line_height, layer.auto_wrap)

        lines = self._wrap_lines(text_to_draw, font, box_w_px, layer.auto_wrap)
        if not lines:
            return

        metrics = QFontMetricsF(font)
        ascent = metrics.ascent()
        line_h = max(6.0, metrics.height() * max(0.6, layer.line_height))
        line_widths = [metrics.horizontalAdvance(ln) for ln in lines]
        block_w = max(line_widths) if line_widths else 10.0
        block_h = line_h * len(lines)

        # Thêm dòng phụ đề song ngữ (nếu bật)
        sec_lines: list[str] = []
        sec_font: QFont | None = None
        sec_h = 0.0
        if layer.karaoke.bilingual_enabled and layer.karaoke.secondary_text.strip():
            sec_font = self.font_manager.resolve_qfont(
                layer.karaoke.secondary_font or layer.font_family,
                max(10.0, font.pixelSize() * 0.62),
                bold=False,
            )
            sec_lines = self._wrap_lines(layer.karaoke.secondary_text, sec_font, box_w_px, True)
            sec_h = QFontMetricsF(sec_font).height() * 1.15 * len(sec_lines) + 6.0 * scale_unit

        total_h = block_h + sec_h

        painter.save()
        painter.setOpacity(max(0.0, min(1.0, state.opacity)))

        cx = state.pos_x * canvas_w + state.offset_x_px
        cy = state.pos_y * canvas_h + state.offset_y_px
        painter.translate(cx, cy)

        # Transform: Rotation + Scale + Flip + Skew
        if abs(state.rotation) > 0.01:
            painter.rotate(state.rotation)
        sx = state.scale_x * (-1.0 if layer.flip_h else 1.0)
        sy = state.scale_y * (-1.0 if layer.flip_v else 1.0)
        if abs(sx - 1.0) > 0.001 or abs(sy - 1.0) > 0.001:
            painter.scale(sx, sy)
        if abs(layer.skew_x) > 0.01 or abs(layer.skew_y) > 0.01:
            sh = QTransform()
            sh.shear(math.tan(math.radians(layer.skew_x)), math.tan(math.radians(layer.skew_y)))
            painter.setTransform(sh, combine=True)

        # Gốc khối chữ theo anchor_x / anchor_y
        origin_x = -block_w * layer.anchor_x
        origin_y = -total_h * layer.anchor_y

        # Clip theo reveal_ratio (cho hiệu ứng reveal_ltr)
        if state.reveal_ratio < 0.999:
            clip_w = max(1.0, (block_w + 80.0 * scale_unit) * state.reveal_ratio)
            painter.setClipRect(QRectF(origin_x - 40.0 * scale_unit, origin_y - 40.0 * scale_unit, clip_w, total_h + 80.0 * scale_unit))

        # 1. Nền sau chữ (Background)
        if layer.background.enabled:
            self._draw_background(painter, layer.background, origin_x, origin_y, block_w, total_h, lines, line_widths, line_h, layer.align_h, scale_unit)

        # 2. Kiểm tra hiệu ứng uốn cong (arc / circle / wave)
        if layer.art_effect in {"arc", "circle", "wave"}:
            self._draw_curved_text(painter, layer, state, font, " ".join(lines), time_ms, scale_unit)
            painter.restore()
            return

        # 3. Karaoke theo từng từ (nếu bật)
        if layer.karaoke.enabled:
            self._draw_karaoke_lines(
                painter, layer, state, font, lines, origin_x, origin_y, block_w, line_h, ascent, time_ms, scale_unit
            )
        else:
            # 4. Tạo QPainterPath cho toàn bộ chữ (chất lượng vector sắc nét, không răng cưa)
            path = self._build_text_path(font, lines, origin_x, origin_y, block_w, line_h, ascent, layer.align_h, layer.underline, layer.strikethrough, scale_unit)
            bounds = path.boundingRect()
            self._draw_styled_path(painter, path, bounds, layer, state, time_ms, scale_unit)

        # 5. Dòng phụ đề song ngữ phía dưới
        if sec_lines and sec_font is not None:
            sec_metrics = QFontMetricsF(sec_font)
            sec_lh = sec_metrics.height() * 1.15
            sec_path = self._build_text_path(
                sec_font,
                sec_lines,
                origin_x,
                origin_y + block_h + 6.0 * scale_unit,
                block_w,
                sec_lh,
                sec_metrics.ascent(),
                layer.align_h,
                False,
                False,
                scale_unit,
            )
            painter.setPen(QPen(QColor("#000000"), max(1.0, 2.5 * scale_unit), Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPath(sec_path)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(_qcolor(layer.karaoke.secondary_color, 0.95))
            painter.drawPath(sec_path)

        painter.restore()

    # ------------------------------------------------------------------
    # Typography & Path helpers
    # ------------------------------------------------------------------

    def _build_font(self, layer: TextLayer, state: EvaluatedTextState, scale_unit: float) -> QFont:
        px = max(6.0, layer.font_size * scale_unit)
        return self.font_manager.resolve_qfont(
            family=layer.font_family,
            pixel_size=px,
            weight=layer.font_weight,
            bold=layer.bold,
            italic=layer.italic,
            underline=layer.underline,
            strikeout=layer.strikethrough,
            letter_spacing=state.letter_spacing * scale_unit,
            word_spacing=layer.word_spacing * scale_unit,
        )

    def _autofit_font(
        self,
        font: QFont,
        text: str,
        max_w: float,
        max_h: float,
        line_height: float,
        auto_wrap: bool,
    ) -> QFont:
        fitted = QFont(font)
        px = max(8, fitted.pixelSize())
        while px > 10:
            fitted.setPixelSize(px)
            lines = self._wrap_lines(text, fitted, max_w, auto_wrap)
            m = QFontMetricsF(fitted)
            total_h = m.height() * max(0.6, line_height) * len(lines)
            max_line_w = max((m.horizontalAdvance(ln) for ln in lines), default=0.0)
            if total_h <= max_h and max_line_w <= max_w:
                break
            px = max(10, int(px * 0.9))
        return fitted

    def _wrap_lines(self, text: str, font: QFont, max_w: float, auto_wrap: bool) -> list[str]:
        raw_lines = text.splitlines() if text else [""]
        if not auto_wrap:
            return raw_lines
        metrics = QFontMetricsF(font)
        result: list[str] = []
        for para in raw_lines:
            if not para.strip():
                result.append("")
                continue
            words = para.split(" ")
            current = ""
            for word in words:
                candidate = f"{current} {word}".strip() if current else word
                if current and metrics.horizontalAdvance(candidate) > max_w:
                    result.append(current)
                    current = word
                else:
                    current = candidate
            if current:
                result.append(current)
        return result or [""]

    def _build_text_path(
        self,
        font: QFont,
        lines: list[str],
        origin_x: float,
        origin_y: float,
        block_w: float,
        line_h: float,
        ascent: float,
        align_h: str,
        underline: bool,
        strikethrough: bool,
        scale_unit: float,
    ) -> QPainterPath:
        metrics = QFontMetricsF(font)
        path = QPainterPath()
        for idx, line in enumerate(lines):
            lw = metrics.horizontalAdvance(line)
            if align_h == "left":
                lx = origin_x
            elif align_h == "right":
                lx = origin_x + (block_w - lw)
            else:
                lx = origin_x + (block_w - lw) * 0.5
            baseline_y = origin_y + idx * line_h + ascent
            path.addText(QPointF(lx, baseline_y), font, line)
            if underline and line.strip():
                path.addRect(QRectF(lx, baseline_y + 3.0 * scale_unit, lw, max(1.5, 2.5 * scale_unit)))
            if strikethrough and line.strip():
                path.addRect(QRectF(lx, baseline_y - ascent * 0.34, lw, max(1.5, 2.5 * scale_unit)))
        return path

    # ------------------------------------------------------------------
    # Background, Shadow, Fill, Stroke, Art Effects
    # ------------------------------------------------------------------

    def _draw_background(
        self,
        painter: QPainter,
        bg: BackgroundSpec,
        origin_x: float,
        origin_y: float,
        block_w: float,
        total_h: float,
        lines: list[str],
        line_widths: list[float],
        line_h: float,
        align_h: str,
        scale_unit: float,
    ) -> None:
        pt = bg.pad_top * scale_unit
        pr = bg.pad_right * scale_unit
        pb = bg.pad_bottom * scale_unit
        pl = bg.pad_left * scale_unit

        def _make_brush(rect: QRectF) -> QBrush:
            if bg.gradient:
                grad = QLinearGradient(rect.topLeft(), rect.bottomRight())
                grad.setColorAt(0.0, _qcolor(bg.color, bg.opacity))
                grad.setColorAt(1.0, _qcolor(bg.color2, bg.opacity))
                return QBrush(grad)
            return QBrush(_qcolor(bg.color, bg.opacity))

        painter.save()
        if bg.style == "line":
            for idx, lw in enumerate(line_widths):
                if not lines[idx].strip():
                    continue
                if align_h == "left":
                    lx = origin_x
                elif align_h == "right":
                    lx = origin_x + (block_w - lw)
                else:
                    lx = origin_x + (block_w - lw) * 0.5
                rect = QRectF(lx - pl, origin_y + idx * line_h - pt * 0.5, lw + pl + pr, line_h + (pt + pb) * 0.5)
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(_make_brush(rect))
                painter.drawRoundedRect(rect, bg.radius * scale_unit, bg.radius * scale_unit)
        elif bg.style == "highlight":
            for idx, lw in enumerate(line_widths):
                if not lines[idx].strip():
                    continue
                lx = origin_x if align_h == "left" else (origin_x + block_w - lw if align_h == "right" else origin_x + (block_w - lw) * 0.5)
                rect = QRectF(lx - pl * 0.5, origin_y + idx * line_h + line_h * 0.45, lw + (pl + pr) * 0.5, line_h * 0.52)
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(_make_brush(rect))
                painter.drawRoundedRect(rect, 4.0 * scale_unit, 4.0 * scale_unit)
        else:
            rect = QRectF(origin_x - pl, origin_y - pt, block_w + pl + pr, total_h + pt + pb)
            radius = rect.height() * 0.5 if bg.style == "pill" else bg.radius * scale_unit
            painter.setBrush(_make_brush(rect))
            if bg.style == "glass":
                painter.setPen(QPen(QColor(255, 255, 255, 85), max(1.0, 1.5 * scale_unit)))
            else:
                painter.setPen(Qt.PenStyle.NoPen)
            painter.drawRoundedRect(rect, radius, radius)
            if bg.style == "glass":
                # Lớp ánh sáng kính mờ phía trên
                gloss = QLinearGradient(rect.topLeft(), QPointF(rect.left(), rect.top() + rect.height() * 0.48))
                gloss.setColorAt(0.0, QColor(255, 255, 255, 58))
                gloss.setColorAt(1.0, QColor(255, 255, 255, 0))
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(gloss)
                painter.drawRoundedRect(rect.adjusted(1, 1, -1, -rect.height() * 0.5), radius, radius)
        painter.restore()

    def _build_fill_brush(
        self,
        layer: TextLayer,
        state: EvaluatedTextState,
        bounds: QRectF,
        time_ms: int,
    ) -> QBrush:
        # 1. Chất liệu ảnh (Texture Image)
        if layer.texture_image_path:
            tex = self._load_texture(layer.texture_image_path)
            if tex is not None:
                return QBrush(tex)

        # 2. Các hiệu ứng chất liệu nghệ thuật đặc trưng
        eff = layer.art_effect
        if eff == "gold":
            g = QLinearGradient(bounds.topLeft(), bounds.bottomLeft())
            g.setColorAt(0.0, QColor("#fff7cc"))
            g.setColorAt(0.32, QColor("#facc15"))
            g.setColorAt(0.65, QColor("#b45309"))
            g.setColorAt(1.0, QColor("#fef08a"))
            return QBrush(g)
        if eff == "silver":
            g = QLinearGradient(bounds.topLeft(), bounds.bottomLeft())
            g.setColorAt(0.0, QColor("#ffffff"))
            g.setColorAt(0.42, QColor("#cbd5e1"))
            g.setColorAt(0.70, QColor("#64748b"))
            g.setColorAt(1.0, QColor("#f1f5f9"))
            return QBrush(g)
        if eff == "chrome":
            g = QLinearGradient(bounds.topLeft(), bounds.bottomLeft())
            g.setColorAt(0.0, QColor("#f8fafc"))
            g.setColorAt(0.45, QColor("#38bdf8"))
            g.setColorAt(0.52, QColor("#1e293b"))
            g.setColorAt(0.82, QColor("#e2e8f0"))
            g.setColorAt(1.0, QColor("#94a3b8"))
            return QBrush(g)
        if eff == "fire":
            g = QLinearGradient(bounds.topLeft(), bounds.bottomLeft())
            g.setColorAt(0.0, QColor("#fef08a"))
            g.setColorAt(0.45, QColor("#f97316"))
            g.setColorAt(1.0, QColor("#b91c1c"))
            return QBrush(g)
        if eff == "ice":
            g = QLinearGradient(bounds.topLeft(), bounds.bottomLeft())
            g.setColorAt(0.0, QColor("#ffffff"))
            g.setColorAt(0.45, QColor("#7dd3fc"))
            g.setColorAt(1.0, QColor("#0284c7"))
            return QBrush(g)

        if eff == "cinematic":
            g = QLinearGradient(bounds.topLeft(), bounds.bottomLeft())
            g.setColorAt(0.0, QColor("#FFFBEB"))
            g.setColorAt(0.55, QColor("#FDE68A"))
            g.setColorAt(1.0, QColor("#D97706"))
            return QBrush(g)
        if eff == "highlight":
            return QBrush(QColor("#111827"))
        if eff == "glass":
            g = QLinearGradient(bounds.topLeft(), bounds.bottomRight())
            g.setColorAt(0.0, QColor(255, 255, 255, 245))
            g.setColorAt(0.5, QColor(226, 232, 240, 215))
            g.setColorAt(1.0, QColor(255, 255, 255, 240))
            return QBrush(g)

        c1 = _shift_hue(_qcolor(layer.color1), state.hue_shift_deg)
        c2 = _shift_hue(_qcolor(layer.color2), state.hue_shift_deg)
        c3 = _shift_hue(_qcolor(layer.color3), state.hue_shift_deg)

        if layer.color_mode == "rainbow":
            g = QLinearGradient(bounds.left(), bounds.top(), bounds.right(), bounds.top())
            phase = ((time_ms / 2200.0) + state.wave_phase * 0.1) % 1.0
            stops = ["#ff0055", "#ff9900", "#ffee00", "#00e676", "#00b0ff", "#a855f7", "#ff0055"]
            for i, col in enumerate(stops):
                pos = (i / (len(stops) - 1) + phase) % 1.0
                g.setColorAt(pos, QColor(col))
            return QBrush(g)

        if layer.color_mode in {"linear", "animated"}:
            rad = math.radians(layer.gradient_angle)
            dx = math.cos(rad) * bounds.width() * 0.5
            dy = math.sin(rad) * bounds.height() * 0.5
            center = bounds.center()
            g = QLinearGradient(center.x() - dx, center.y() - dy, center.x() + dx, center.y() + dy)
            shift = ((time_ms / 1800.0) if layer.color_mode == "animated" else 0.0) + (state.hue_shift_deg / 360.0)
            if abs(shift) > 0.001:
                p = shift % 1.0
                g.setColorAt(0.0, c1)
                g.setColorAt(max(0.05, min(0.95, p)), c2)
                g.setColorAt(1.0, c3)
            else:
                g.setColorAt(0.0, c1)
                g.setColorAt(0.55, c2)
                g.setColorAt(1.0, c3)
            return QBrush(g)

        if layer.color_mode == "radial":
            g = QRadialGradient(bounds.center(), max(10.0, max(bounds.width(), bounds.height()) * 0.6))
            g.setColorAt(0.0, c1)
            g.setColorAt(0.65, c2)
            g.setColorAt(1.0, c3)
            return QBrush(g)

        return QBrush(c1)

    def _draw_styled_path(
        self,
        painter: QPainter,
        path: QPainterPath,
        bounds: QRectF,
        layer: TextLayer,
        state: EvaluatedTextState,
        time_ms: int,
        scale_unit: float,
    ) -> None:
        eff = layer.art_effect
        intensity = max(0.1, state.effect_intensity)

        # A. Hiệu ứng phản chiếu dưới chân chữ
        if eff == "reflection":
            painter.save()
            painter.setOpacity(painter.opacity() * 0.28)
            painter.translate(0, bounds.bottom() * 2 + 4 * scale_unit)
            painter.scale(1.0, -0.58)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(self._build_fill_brush(layer, state, bounds, time_ms))
            painter.drawPath(path)
            painter.restore()

        # B. Hiệu ứng phối cảnh (Perspective shadow)
        if eff == "perspective":
            painter.save()
            t = QTransform()
            t.translate(bounds.center().x(), bounds.bottom())
            t.shear(-0.55 * intensity, 0.0)
            t.scale(1.0, 0.45)
            t.translate(-bounds.center().x(), -bounds.bottom())
            painter.setTransform(t, combine=True)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(0, 0, 0, 120))
            painter.drawPath(path)
            painter.restore()

        # C. Bóng chữ (Shadow) & Phát sáng (Glow)
        if layer.glow.enabled and layer.glow.radius > 0.1 and layer.glow.intensity > 0.01:
            g_rad = max(2.0, float(layer.glow.radius) * scale_unit)
            g_op = max(0.05, min(1.0, float(layer.glow.opacity) * float(layer.glow.intensity)))
            painter.save()
            for step_i, mult in enumerate((1.8, 1.25, 0.75)):
                gc = _qcolor(layer.glow.color, g_op * (0.22 if step_i == 0 else (0.36 if step_i == 1 else 0.52)))
                pen = QPen(gc, g_rad * mult, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
                painter.setPen(pen)
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawPath(path)
            painter.restore()

        if eff == "double_stroke":
            painter.save()
            outer_w = max(4.0, (layer.strokes[0].width if layer.strokes else 4.0) * 2.2) * scale_unit
            pen_out = QPen(_qcolor(layer.color2 or "#FF1744", 0.95), outer_w, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
            painter.setPen(pen_out)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPath(path)
            painter.restore()

        if layer.shadow.enabled:
            self._draw_shadow(painter, path, layer.shadow, scale_unit)

        # D. Hiệu ứng 3D Extrude / Retro / Comic (đẩy lớp chiều sâu)
        if eff in {"3d_extrude", "retro", "comic"}:
            depth = int(max(3, min(18, 9 * intensity)))
            step_x = 1.4 * scale_unit
            step_y = 1.6 * scale_unit
            ext_color = QColor("#1e1b4b") if eff == "3d_extrude" else (QColor("#b91c1c") if eff == "retro" else QColor("#000000"))
            painter.save()
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(ext_color)
            for i in range(depth, 0, -1):
                painter.save()
                painter.translate(i * step_x, i * step_y)
                painter.drawPath(path)
                painter.restore()
            painter.restore()

        # E. Hiệu ứng Neon / LED / Fire / Ice Glow ngoài chữ
        if eff in {"neon", "led", "fire", "ice"}:
            glow_col = QColor(layer.color2 if eff == "neon" else ("#f97316" if eff == "fire" else ("#38bdf8" if eff == "ice" else layer.color1)))
            for mult, alpha in ((5.5, 0.14), (3.2, 0.25), (1.7, 0.42)):
                c = QColor(glow_col)
                c.setAlphaF(min(1.0, alpha * intensity))
                pen = QPen(c, max(2.0, mult * 4.0 * scale_unit), Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
                painter.setPen(pen)
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawPath(path)

        # F. Hiệu ứng RGB Split / Glitch (tách kênh đỏ-xanh)
        if eff in {"rgb_split", "glitch"} or abs(state.glitch_dx) > 0.5:
            amp = max(2.5, (5.5 if eff == "rgb_split" else 7.5) * intensity) * scale_unit
            jitter = state.glitch_dx if abs(state.glitch_dx) > 0.5 else (math.sin(time_ms * 0.045) * amp if eff == "glitch" else amp)
            painter.save()
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(255, 0, 80, 175))
            painter.translate(-jitter, -jitter * 0.2)
            painter.drawPath(path)
            painter.restore()
            painter.save()
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(0, 240, 255, 175))
            painter.translate(jitter, jitter * 0.2)
            painter.drawPath(path)
            painter.restore()

        # G. Viền ngoài & viền giữa (Outer / Center strokes — vẽ từ dày đến mỏng)
        outer_strokes = [s for s in layer.strokes if s.enabled and s.position in {"outer", "center"}]
        for stroke in reversed(outer_strokes):
            self._draw_stroke(painter, path, bounds, stroke, state.stroke_scale, scale_unit)

        # H. Tô thân chữ (Fill) — bỏ qua nếu là outline_only
        if eff != "outline_only":
            fill_brush = self._build_fill_brush(layer, state, bounds, time_ms)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(fill_brush)
            if state.blur_amount > 0.05:
                # Giả lập blur nhẹ an toàn trên QPainter bằng đa lớp mờ lệch nhỏ
                b_px = state.blur_amount * 4.5 * scale_unit
                painter.save()
                painter.setOpacity(painter.opacity() * 0.35)
                for dx, dy in ((-b_px, 0), (b_px, 0), (0, -b_px), (0, b_px)):
                    painter.save()
                    painter.translate(dx, dy)
                    painter.drawPath(path)
                    painter.restore()
                painter.restore()
            painter.drawPath(path)

        # I. Viền trong (Inner strokes — clip bên trong path)
        inner_strokes = [s for s in layer.strokes if s.enabled and s.position == "inner"]
        if inner_strokes:
            painter.save()
            painter.setClipPath(path)
            for stroke in inner_strokes:
                self._draw_stroke(painter, path, bounds, stroke, state.stroke_scale, scale_unit)
            painter.restore()

        # J. Hiệu ứng Ánh sáng quét ngang (Light Sweep) hoặc Liquid highlight
        sweep_pos = state.sweep_phase
        if eff == "light_sweep" and sweep_pos < -0.5:
            sweep_pos = ((time_ms % 2000) / 2000.0) * 1.6 - 0.3
        if sweep_pos >= -0.4:
            painter.save()
            painter.setClipPath(path)
            sx = bounds.left() + bounds.width() * sweep_pos
            band_w = max(24.0, bounds.width() * 0.22)
            sg = QLinearGradient(sx - band_w, bounds.top(), sx + band_w, bounds.bottom())
            sg.setColorAt(0.0, QColor(255, 255, 255, 0))
            sg.setColorAt(0.5, QColor(255, 255, 255, int(210 * min(1.0, intensity))))
            sg.setColorAt(1.0, QColor(255, 255, 255, 0))
            painter.fillRect(bounds.adjusted(-10, -10, 10, 10), sg)
            painter.restore()

        if eff == "led":
            # Lưới chấm LED tinh tế trên chữ
            painter.save()
            painter.setClipPath(path)
            painter.setPen(QPen(QColor(0, 0, 0, 95), max(1.0, 1.2 * scale_unit)))
            step = max(4.0, 5.0 * scale_unit)
            y = bounds.top()
            while y <= bounds.bottom():
                painter.drawLine(QPointF(bounds.left(), y), QPointF(bounds.right(), y))
                y += step
            painter.restore()

    def _draw_stroke(
        self,
        painter: QPainter,
        path: QPainterPath,
        bounds: QRectF,
        stroke: StrokeSpec,
        stroke_scale: float,
        scale_unit: float,
    ) -> None:
        w = max(0.5, stroke.width * stroke_scale * scale_unit * (2.0 if stroke.position == "outer" else 1.0))
        if stroke.glow:
            gc = _qcolor(stroke.color, 0.32)
            gpen = QPen(gc, w * 2.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
            painter.setPen(gpen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPath(path)

        if stroke.gradient:
            grad = QLinearGradient(bounds.topLeft(), bounds.bottomRight())
            grad.setColorAt(0.0, _qcolor(stroke.color))
            grad.setColorAt(1.0, _qcolor(stroke.color2))
            pen = QPen(QBrush(grad), w, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
        else:
            pen = QPen(_qcolor(stroke.color), w, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(path)

    def _draw_shadow(self, painter: QPainter, path: QPainterPath, shadow: ShadowSpec, scale_unit: float) -> None:
        rad = math.radians(shadow.angle_deg)
        dx = math.cos(rad) * shadow.distance * scale_unit
        dy = math.sin(rad) * shadow.distance * scale_unit

        painter.save()
        painter.setPen(Qt.PenStyle.NoPen)
        if shadow.style == "hard":
            painter.translate(dx, dy)
            painter.setBrush(_qcolor(shadow.color, shadow.opacity))
            painter.drawPath(path)
        elif shadow.style == "long":
            steps = max(4, int(shadow.distance * 1.4))
            for i in range(steps, 0, -1):
                ratio = i / steps
                painter.save()
                painter.translate(dx * ratio * 2.2, dy * ratio * 2.2)
                painter.setBrush(_qcolor(shadow.color, shadow.opacity * (1.0 - ratio * 0.75) * 0.55))
                painter.drawPath(path)
                painter.restore()
        elif shadow.style == "multi":
            for mult, alpha in ((1.0, shadow.opacity * 0.7), (2.2, shadow.opacity * 0.35)):
                painter.save()
                painter.translate(dx * mult, dy * mult)
                painter.setBrush(_qcolor(shadow.color, alpha))
                painter.drawPath(path)
                painter.restore()
        else:  # soft
            blur = max(1.0, shadow.blur * scale_unit)
            offsets = [(0, 0), (-blur * 0.35, 0), (blur * 0.35, 0), (0, -blur * 0.35), (0, blur * 0.35)]
            each_alpha = shadow.opacity / len(offsets) * 1.35
            painter.setBrush(_qcolor(shadow.color, min(1.0, each_alpha)))
            for ox, oy in offsets:
                painter.save()
                painter.translate(dx + ox, dy + oy)
                painter.drawPath(path)
                painter.restore()
        painter.restore()

    # ------------------------------------------------------------------
    # Curved Text (Arc / Circle / Wave)
    # ------------------------------------------------------------------

    def _draw_curved_text(
        self,
        painter: QPainter,
        layer: TextLayer,
        state: EvaluatedTextState,
        font: QFont,
        text: str,
        time_ms: int,
        scale_unit: float,
    ) -> None:
        if not text:
            return
        metrics = QFontMetricsF(font)
        chars = list(text)
        n = len(chars)
        total_adv = sum(metrics.horizontalAdvance(ch) for ch in chars)
        radius = max(80.0 * scale_unit, total_adv / (math.pi * 0.85 if layer.art_effect == "arc" else math.pi * 1.85))
        phase = time_ms / 450.0

        for idx, ch in enumerate(chars):
            cw = metrics.horizontalAdvance(ch)
            frac = (idx / max(1, n - 1)) - 0.5
            painter.save()
            if layer.art_effect == "wave":
                x = (idx - n / 2.0) * (total_adv / max(1, n))
                y = math.sin(idx * 0.55 + phase) * 18.0 * scale_unit * state.effect_intensity
                painter.translate(x, y)
            else:
                span_deg = 120.0 * state.effect_intensity if layer.art_effect == "arc" else 330.0
                angle_deg = frac * span_deg
                rad = math.radians(angle_deg - 90.0)
                x = math.cos(rad) * radius
                y = math.sin(rad) * radius + (radius * 0.7 if layer.art_effect == "arc" else 0.0)
                painter.translate(x, y)
                painter.rotate(angle_deg)
            ch_path = QPainterPath()
            ch_path.addText(QPointF(-cw * 0.5, metrics.ascent() * 0.5), font, ch)
            self._draw_styled_path(painter, ch_path, ch_path.boundingRect(), layer, state, time_ms, scale_unit)
            painter.restore()

    # ------------------------------------------------------------------
    # Karaoke per-word highlight
    # ------------------------------------------------------------------

    def _draw_karaoke_lines(
        self,
        painter: QPainter,
        layer: TextLayer,
        state: EvaluatedTextState,
        font: QFont,
        lines: list[str],
        origin_x: float,
        origin_y: float,
        block_w: float,
        line_h: float,
        ascent: float,
        time_ms: int,
        scale_unit: float,
    ) -> None:
        metrics = QFontMetricsF(font)
        all_words: list[str] = []
        for ln in lines:
            all_words.extend(ln.split())
        total_words = max(1, len(all_words))

        # Xác định chỉ số từ đang đọc (ưu tiên timestamp thật, nếu không có thì ước lượng đều)
        active_idx = -1
        if layer.karaoke.word_timestamps:
            for i, item in enumerate(layer.karaoke.word_timestamps):
                if len(item) >= 2 and int(item[0]) <= time_ms <= int(item[1]):
                    active_idx = i
                    break
        else:
            dur = max(1, layer.end_ms - layer.start_ms)
            rel = max(0.0, min(0.999, (time_ms - layer.start_ms) / dur))
            active_idx = int(rel * total_words)

        word_cursor = 0
        space_w = metrics.horizontalAdvance(" ")
        for idx, line in enumerate(lines):
            words = line.split()
            lw = metrics.horizontalAdvance(line)
            lx = origin_x if layer.align_h == "left" else (origin_x + block_w - lw if layer.align_h == "right" else origin_x + (block_w - lw) * 0.5)
            baseline_y = origin_y + idx * line_h + ascent
            cx = lx
            for w in words:
                ww = metrics.horizontalAdvance(w)
                is_active = word_cursor == active_idx
                is_passed = word_cursor < active_idx
                painter.save()
                w_path = QPainterPath()
                if is_active:
                    painter.translate(cx + ww * 0.5, baseline_y - ascent * 0.35)
                    sc = max(1.0, layer.karaoke.highlight_scale)
                    painter.scale(sc, sc)
                    w_path.addText(QPointF(-ww * 0.5, ascent * 0.35), font, w)
                else:
                    w_path.addText(QPointF(cx, baseline_y), font, w)

                # Vẽ viền + tô màu theo trạng thái Karaoke
                for stroke in reversed([s for s in layer.strokes if s.enabled]):
                    self._draw_stroke(painter, w_path, w_path.boundingRect(), stroke, state.stroke_scale, scale_unit)
                color_hex = layer.karaoke.active_color if (is_active or is_passed) else layer.karaoke.inactive_color
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(_qcolor(color_hex))
                painter.drawPath(w_path)
                painter.restore()
                cx += ww + space_w
                word_cursor += 1

    # ------------------------------------------------------------------
    # Marquee / Scrolling Text (13 modes)
    # ------------------------------------------------------------------

    def _marquee_region_px(self, mq: MarqueeSpec, canvas_w: int, canvas_h: int) -> tuple[float, float, float, float]:
        if mq.preset_pos == "top":
            return 0.0, canvas_h * 0.03, float(canvas_w), max(42.0, canvas_h * mq.region_h)
        if mq.preset_pos == "center":
            rh = max(42.0, canvas_h * mq.region_h)
            return 0.0, (canvas_h - rh) * 0.5, float(canvas_w), rh
        if mq.preset_pos == "bottom":
            rh = max(42.0, canvas_h * mq.region_h)
            return 0.0, canvas_h * 0.87, float(canvas_w), rh
        return mq.region_x * canvas_w, mq.region_y * canvas_h, max(40.0, mq.region_w * canvas_w), max(30.0, mq.region_h * canvas_h)

    def _render_marquee(
        self,
        painter: QPainter,
        layer: TextLayer,
        state: EvaluatedTextState,
        time_ms: int,
        canvas_w: int,
        canvas_h: int,
    ) -> None:
        mq = layer.marquee
        scale_unit = canvas_h / 1080.0
        rx, ry, rw, rh = self._marquee_region_px(mq, canvas_w, canvas_h)

        painter.save()
        painter.setOpacity(max(0.0, min(1.0, state.opacity)))

        # Thanh nền riêng cho chữ chạy (Breaking News / LED / Ticker)
        if mq.bar_enabled:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(_qcolor(mq.bar_color, mq.bar_opacity))
            painter.drawRect(QRectF(rx, ry, rw, rh))

        # Vùng tiêu đề cố định bên trái (nếu Breaking News hoặc có bar_title)
        title_w = 0.0
        if mq.bar_enabled and mq.bar_title.strip() and mq.mode in {"breaking_news", "rtl", "continuous", "led"}:
            t_font = self.font_manager.resolve_qfont(layer.font_family, max(14.0, layer.font_size * scale_unit * 0.72), bold=True)
            tm = QFontMetricsF(t_font)
            title_w = tm.horizontalAdvance(mq.bar_title.strip()) + 28.0 * scale_unit
            # Vẽ vùng chữ chạy tránh đè tiêu đề
            clip_rect = QRectF(rx + title_w, ry, max(20.0, rw - title_w), rh)
        else:
            clip_rect = QRectF(rx, ry, rw, rh)

        if mq.mask_clip:
            painter.save()
            painter.setClipRect(clip_rect)

        font = self._build_font(layer, state, scale_unit)
        metrics = QFontMetricsF(font)
        text = layer.text.replace("\n", "   •   ") if mq.mode not in {"btt", "ttb", "credits", "sequential"} else layer.text
        text_w = max(20.0, metrics.horizontalAdvance(text))
        lines = text.splitlines() or [text]
        line_h = max(10.0, metrics.height() * max(0.7, layer.line_height))
        block_h = line_h * len(lines)

        elapsed_s = max(0.0, (time_ms - layer.start_ms) / 1000.0)
        clip_dur_s = max(0.2, (layer.end_ms - layer.start_ms) / 1000.0)

        # Tự động tính tốc độ vừa khít thời lượng clip
        if mq.auto_speed:
            dist = (rw + text_w) if mq.mode not in {"btt", "ttb", "credits"} else (rh + block_h)
            speed = dist / clip_dur_s
        else:
            speed = max(1.0, min(2000.0, mq.speed_px_s)) * scale_unit

        gap = max(20.0, mq.gap_px * scale_unit)
        mode = mq.mode

        # Xử lý các kiểu chữ chạy
        if mode in {"rtl", "continuous", "breaking_news", "led"}:
            cycle_w = text_w + (gap if mode in {"continuous", "led"} else rw + gap)
            offset = (elapsed_s * speed) % max(1.0, cycle_w)
            if mq.pause_at_center:
                center_x = clip_rect.left() + (clip_rect.width() - text_w) * 0.5
                raw_x = clip_rect.right() - elapsed_s * speed
                if raw_x <= center_x and elapsed_s * speed < (clip_rect.right() - center_x) + speed * 1.2:
                    x = center_x
                else:
                    x = clip_rect.right() - offset
            else:
                x = clip_rect.right() - offset
            baseline_y = ry + (rh + metrics.ascent() - metrics.descent()) * 0.5
            positions = [x]
            if mode in {"continuous", "led", "breaking_news"}:
                nx = x + text_w + gap
                while nx < clip_rect.right() + text_w:
                    positions.append(nx)
                    nx += text_w + gap
            for px in positions:
                p = QPainterPath()
                p.addText(QPointF(px, baseline_y), font, text)
                self._draw_styled_path(painter, p, p.boundingRect(), layer, state, time_ms, scale_unit)

        elif mode == "ltr":
            cycle_w = rw + text_w + gap
            offset = (elapsed_s * speed) % max(1.0, cycle_w)
            x = clip_rect.left() - text_w + offset
            baseline_y = ry + (rh + metrics.ascent() - metrics.descent()) * 0.5
            p = QPainterPath()
            p.addText(QPointF(x, baseline_y), font, text)
            self._draw_styled_path(painter, p, p.boundingRect(), layer, state, time_ms, scale_unit)

        elif mode == "pingpong":
            travel = max(20.0, clip_rect.width() - text_w)
            phase = (elapsed_s * speed) % (travel * 2.0)
            x = clip_rect.left() + (phase if phase <= travel else travel * 2.0 - phase)
            baseline_y = ry + (rh + metrics.ascent() - metrics.descent()) * 0.5
            p = QPainterPath()
            p.addText(QPointF(x, baseline_y), font, text)
            self._draw_styled_path(painter, p, p.boundingRect(), layer, state, time_ms, scale_unit)

        elif mode in {"btt", "credits"}:
            cycle_h = rh + block_h + gap
            offset = (elapsed_s * speed) % max(1.0, cycle_h)
            y0 = ry + rh - offset
            p = self._build_text_path(font, lines, clip_rect.left(), y0, clip_rect.width(), line_h, metrics.ascent(), layer.align_h, False, False, scale_unit)
            self._draw_styled_path(painter, p, p.boundingRect(), layer, state, time_ms, scale_unit)

        elif mode == "ttb":
            cycle_h = rh + block_h + gap
            offset = (elapsed_s * speed) % max(1.0, cycle_h)
            y0 = ry - block_h + offset
            p = self._build_text_path(font, lines, clip_rect.left(), y0, clip_rect.width(), line_h, metrics.ascent(), layer.align_h, False, False, scale_unit)
            self._draw_styled_path(painter, p, p.boundingRect(), layer, state, time_ms, scale_unit)

        elif mode == "diagonal":
            cycle = rw + text_w + gap
            offset = (elapsed_s * speed) % max(1.0, cycle)
            x = clip_rect.right() - offset
            y = ry + rh - (offset / max(1.0, cycle)) * rh
            p = QPainterPath()
            p.addText(QPointF(x, y), font, text)
            self._draw_styled_path(painter, p, p.boundingRect(), layer, state, time_ms, scale_unit)

        elif mode == "circle":
            cx_c = clip_rect.center().x()
            cy_c = clip_rect.center().y()
            rad_c = min(clip_rect.width(), clip_rect.height()) * 0.38
            ang = elapsed_s * (speed / max(40.0, rad_c))
            x = cx_c + math.cos(ang) * rad_c - text_w * 0.5
            y = cy_c + math.sin(ang) * rad_c + metrics.ascent() * 0.4
            p = QPainterPath()
            p.addText(QPointF(x, y), font, text)
            self._draw_styled_path(painter, p, p.boundingRect(), layer, state, time_ms, scale_unit)

        elif mode == "curve":
            cycle = rw + text_w + gap
            offset = (elapsed_s * speed) % max(1.0, cycle)
            x = clip_rect.right() - offset
            y = ry + rh * 0.55 + math.sin(elapsed_s * 3.0) * (rh * 0.25)
            p = QPainterPath()
            p.addText(QPointF(x, y), font, text)
            self._draw_styled_path(painter, p, p.boundingRect(), layer, state, time_ms, scale_unit)

        elif mode == "sequential":
            # Chạy nối tiếp từng dòng trong danh sách
            seg_s = max(0.8, clip_dur_s / max(1, len(lines)))
            idx = int(elapsed_s / seg_s) % max(1, len(lines))
            cur_line = lines[idx]
            cw = metrics.horizontalAdvance(cur_line)
            local_t = (elapsed_s % seg_s) / seg_s
            x = clip_rect.right() - local_t * (clip_rect.width() + cw)
            baseline_y = ry + (rh + metrics.ascent() - metrics.descent()) * 0.5
            p = QPainterPath()
            p.addText(QPointF(x, baseline_y), font, cur_line)
            self._draw_styled_path(painter, p, p.boundingRect(), layer, state, time_ms, scale_unit)

        if mq.mask_clip:
            painter.restore()

        # Vẽ hộp tiêu đề cố định bên trái (Breaking News badge) đè lên mép trái
        if title_w > 0:
            badge_rect = QRectF(rx, ry, title_w, rh)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(_qcolor(mq.bar_title_bg, 0.96))
            painter.drawRect(badge_rect)
            t_font = self.font_manager.resolve_qfont(layer.font_family, max(14.0, layer.font_size * scale_unit * 0.72), bold=True)
            painter.setFont(t_font)
            painter.setPen(QColor("#ffffff"))
            painter.drawText(badge_rect, Qt.AlignmentFlag.AlignCenter, mq.bar_title.strip())

        painter.restore()
