from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (
    QColor,
    QIcon,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QRadialGradient,
)

from ui.icons import make_svg_icon

_ASSETS_DIR = Path(__file__).resolve().parent / "assets" / "icons3d"
_MEM_CACHE: dict[tuple[str, str, int], QPixmap] = {}


# Ánh xạ các icon chức năng của Cửa sổ Cấu hình Review Phim sang glyph vector sắc nét
REVIEW_ICON_GLYPH_MAP: dict[str, str] = {
    "build_section": "review",
    "fixed_frame": "review",
    "stretch_to_voice": "tts",
    "cumulative_segments": "models",
    "smart_cut": "sparkles",
    "ai_section": "connections",
    "voice_section": "dubbing",
    "style_section": "translate",
    "demo98_review": "sparkles",
    "auto_detect": "connections",
    "reviewer": "dubbing",
    "storytelling": "projects",
    "cinematic": "review",
    "funny": "sparkles",
    "historical": "models",
    "reviewer_funny": "sparkles",
    "anime_hype": "sparkles",
    "anime_romcom": "dubbing",
    "cultivation": "connections",
    "short_drama": "review",
    "mystery_horror": "settings",
    "ceo_romance": "sparkles",
    "rebirth_revenge": "connections",
    "action_martial": "review",
    "psychological": "projects",
    "tiktok_review": "review",
    "youtube_review": "review",
    "deep_analysis": "models",
    "custom_style": "settings",
}


def get_3d_png_pixmap(
    icon_key: str,
    accent_hex: str = "#FF7900",
    size: int = 24,
    active: bool = False,
) -> QPixmap:
    """Tạo & cache icon 3D PNG nền trong suốt độ phân giải cao (64x64@2x -> sắc nét Full HD & 4K)."""
    acc = (accent_hex or "#FF7900").strip().upper()
    cache_key = (icon_key, f"{acc}_{1 if active else 0}", size)
    if cache_key in _MEM_CACHE:
        return _MEM_CACHE[cache_key]

    safe_acc = acc.lstrip("#")
    png_name = f"{icon_key}_{safe_acc}_{'on' if active else 'off'}_64.png"
    png_path = _ASSETS_DIR / png_name

    if png_path.is_file():
        pm64 = QPixmap(str(png_path))
    else:
        pm64 = _render_3d_png_64(icon_key, acc, active)
        try:
            _ASSETS_DIR.mkdir(parents=True, exist_ok=True)
            pm64.save(str(png_path), "PNG")
        except Exception:
            pass

    if size == 64:
        out = pm64
    else:
        out = pm64.scaled(
            size,
            size,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
    _MEM_CACHE[cache_key] = out
    return out


def get_3d_png_icon(
    icon_key: str,
    accent_hex: str = "#FF7900",
    size: int = 24,
    active: bool = False,
) -> QIcon:
    return QIcon(get_3d_png_pixmap(icon_key, accent_hex, size=size, active=active))


def _render_3d_png_64(icon_key: str, accent_hex: str, active: bool) -> QPixmap:
    """Vẽ icon 3D Soft-Depth nền trong suốt 64x64: đổ bóng mềm + khối kính kim loại + ánh sáng cạnh trên + glyph."""
    s = 64
    pm = QPixmap(s, s)
    pm.fill(Qt.GlobalColor.transparent)

    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

    ac = QColor(accent_hex)
    # 1. Soft drop shadow phía dưới khối 3D
    shadow_grad = QRadialGradient(QPointF(32, 54), 26)
    shadow_grad.setColorAt(0.0, QColor(0, 0, 0, 140))
    shadow_grad.setColorAt(1.0, QColor(0, 0, 0, 0))
    p.setBrush(shadow_grad)
    p.setPen(Qt.PenStyle.NoPen)
    p.drawEllipse(QRectF(6, 42, 52, 18))

    # 2. Thân khối 3D bo tròn mềm (Soft-Depth metallic/glass tile)
    tile_rect = QRectF(7, 5, 50, 50)
    tile_path = QPainterPath()
    tile_path.addRoundedRect(tile_rect, 15, 15)

    body_grad = QLinearGradient(7, 5, 57, 55)
    if active:
        c_top = ac.lighter(128)
        c_mid = ac
        c_bot = ac.darker(155)
        body_grad.setColorAt(0.0, c_top)
        body_grad.setColorAt(0.55, c_mid)
        body_grad.setColorAt(1.0, c_bot)
    else:
        body_grad.setColorAt(0.0, QColor(58, 56, 66, 238))
        body_grad.setColorAt(0.55, QColor(34, 33, 40, 244))
        body_grad.setColorAt(1.0, QColor(20, 19, 25, 250))

    p.fillPath(tile_path, body_grad)

    # 3. Ánh sáng phản chiếu kính mờ phía trên (specular highlight)
    gloss_rect = QRectF(10, 7, 44, 20)
    gloss_path = QPainterPath()
    gloss_path.addRoundedRect(gloss_rect, 11, 11)
    gloss_grad = QLinearGradient(10, 7, 10, 27)
    gloss_grad.setColorAt(0.0, QColor(255, 255, 255, 85 if active else 48))
    gloss_grad.setColorAt(1.0, QColor(255, 255, 255, 0))
    p.fillPath(gloss_path, gloss_grad)

    # 4. Viền kim loại nổi khối 1.5px
    rim_color = QColor(255, 255, 255, 130) if active else QColor(ac.red(), ac.green(), ac.blue(), 110)
    p.setPen(QPen(rim_color, 1.5))
    p.drawPath(tile_path)

    # 5. Glyph vector trung tâm độ phân giải cao
    glyph_name = REVIEW_ICON_GLYPH_MAP.get(icon_key, "sparkles")
    glyph_color = "#FFFFFF" if active else accent_hex
    glyph_icon = make_svg_icon(glyph_name, glyph_color, 28)
    glyph_pm = glyph_icon.pixmap(28, 28)
    p.drawPixmap(18, 16, glyph_pm)

    p.end()
    return pm
