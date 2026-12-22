from __future__ import annotations

from PySide6.QtCore import QByteArray, QRectF, Qt
from PySide6.QtGui import QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer

# Bộ icon vector SVG nét mảnh bo tròn (phong cách studio hiện đại)
_SVG_PATHS: dict[str, str] = {
    "projects": (
        '<path d="M4 9h16v9a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V9Z"/>'
        '<path d="M4 9l2.5-4.5h9L14 9"/>'
        '<path d="M8.5 4.5 7 9"/>'
        '<path d="M18.5 3.5l.6 1.9 1.9.6-1.9.6-.6 1.9-.6-1.9-1.9-.6 1.9-.6.6-1.9Z"/>'
    ),
    "video_srt": (
        '<path d="M6 3.5h8.5L19 8v11.5a1.5 1.5 0 0 1-1.5 1.5h-11A1.5 1.5 0 0 1 5 19.5V5A1.5 1.5 0 0 1 6.5 3.5Z"/>'
        '<path d="M14 3.5V8h5"/>'
        '<path d="M8 12h8M8 15.5h5.5"/>'
    ),
    "translate": (
        '<path d="M4 6h9"/>'
        '<path d="M8.5 4v2"/>'
        '<path d="M6 6c0 3.5 2.2 6.3 5.5 7.5"/>'
        '<path d="M11 6c-.6 3.2-2.6 5.8-6 7.5"/>'
        '<path d="M13.5 19l3.2-8 3.3 8"/>'
        '<path d="M14.7 16.5h4.1"/>'
    ),
    "tts": (
        '<rect x="9" y="3.5" width="6" height="10" rx="3"/>'
        '<path d="M6 10.5a6 6 0 0 0 12 0"/>'
        '<path d="M12 16.5v4"/>'
        '<path d="M9 20.5h6"/>'
    ),
    "dubbing": (
        '<rect x="8.5" y="3.5" width="5" height="9.5" rx="2.5"/>'
        '<path d="M6 10a5 5 0 0 0 10 0"/>'
        '<path d="M11 15v5M8.5 20h5"/>'
        '<path d="M18.5 8v5M21 6.5v8"/>'
    ),
    "voice_clone": (
        '<path d="M4 10v4"/>'
        '<path d="M8 7v10"/>'
        '<path d="M12 4v16"/>'
        '<path d="M16 7v10"/>'
        '<path d="M20 10v4"/>'
    ),
    "review": (
        '<rect x="3" y="5.5" width="13.5" height="13" rx="2.5"/>'
        '<path d="M16.5 10l4.5-2.5v9L16.5 14"/>'
        '<path d="M8 9.5l4 2.5-4 2.5v-5Z"/>'
    ),
    "gemini": (
        '<path d="M12 2.5C12.8 7.8 16.2 11.2 21.5 12C16.2 12.8 12.8 16.2 12 21.5C11.2 16.2 7.8 12.8 2.5 12C7.8 11.2 11.2 7.8 12 2.5Z"/>'
    ),
    "history": (
        '<circle cx="12" cy="12" r="8.5"/>'
        '<path d="M12 7.5V12l3.2 2"/>'
    ),
    "queue": (
        '<rect x="4" y="4.5" width="16" height="4" rx="1.5"/>'
        '<rect x="4" y="10.2" width="16" height="4" rx="1.5"/>'
        '<rect x="4" y="16" width="16" height="4" rx="1.5"/>'
    ),
    "sliders": (
        '<path d="M4 7h16"/>'
        '<path d="M4 12h16"/>'
        '<path d="M4 17h16"/>'
        '<circle cx="9" cy="7" r="2"/>'
        '<circle cx="15" cy="12" r="2"/>'
        '<circle cx="10" cy="17" r="2"/>'
    ),
    "music": (
        '<path d="M9 18V6l11-2v12"/>'
        '<circle cx="6.5" cy="18" r="2.5"/>'
        '<circle cx="17.5" cy="16" r="2.5"/>'
    ),
    "connections": (
        '<path d="M13 2L4.5 13h6.5L10 22l9.5-11H13l0-9Z"/>'
    ),
    "models": (
        '<path d="M12 3L4.5 7.2v9.6L12 21l7.5-4.2V7.2L12 3Z"/>'
        '<path d="M4.5 7.2L12 11.5l7.5-4.3"/>'
        '<path d="M12 11.5V21"/>'
    ),
    "settings": (
        '<circle cx="12" cy="12" r="3"/>'
        '<path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 1 1-4 0v-.09a1.65 1.65 0 0 0-1-1.51 1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 1 1 0-4h.09a1.65 1.65 0 0 0 1.51-1 1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06a1.65 1.65 0 0 0 1.82.33h.01a1.65 1.65 0 0 0 1-1.51V3a2 2 0 1 1 4 0v.09a1.65 1.65 0 0 0 1 1.51h.01a1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82v.01a1.65 1.65 0 0 0 1.51 1H21a2 2 0 1 1 0 4h-.09a1.65 1.65 0 0 0-1.51 1Z"/>'
    ),
    "book": (
        '<path d="M3 5.5A2.5 2.5 0 0 1 5.5 3H12v16H5.5A2.5 2.5 0 0 0 3 21V5.5Z"/>'
        '<path d="M21 5.5A2.5 2.5 0 0 0 18.5 3H12v16h6.5a2.5 2.5 0 0 1 2.5 2V5.5Z"/>'
    ),
    "export": (
        '<path d="M12 15V4"/>'
        '<path d="M7.5 8.5L12 4l4.5 4.5"/>'
        '<path d="M4 17v1a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-1"/>'
    ),
    "import": (
        '<path d="M12 4v11"/>'
        '<path d="M7.5 10.5L12 15l4.5-4.5"/>'
        '<path d="M4 17v1a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-1"/>'
    ),
    "play": (
        '<polygon points="7,5 19,12 7,19"/>'
    ),
    "pause": (
        '<rect x="6" y="5" width="4" height="14" rx="1"/>'
        '<rect x="14" y="5" width="4" height="14" rx="1"/>'
    ),
    "stop": (
        '<rect x="6" y="6" width="12" height="12" rx="2"/>'
    ),
    "refresh": (
        '<path d="M20 12a8 8 0 1 1-2.3-5.6L20 8.5"/>'
        '<path d="M20 4v4.5h-4.5"/>'
    ),
    "folder": (
        '<path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V7Z"/>'
    ),
    "trash": (
        '<path d="M4 7h16"/>'
        '<path d="M9 7V4h6v3"/>'
        '<path d="M6 7l1 13h10l1-13"/>'
    ),
    "theme": (
        '<circle cx="12" cy="12" r="4"/>'
        '<path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/>'
    ),
    "palette": (
        '<path d="M12 3a9 9 0 0 0 0 18h1.5a2.5 2.5 0 0 0 0-5H12a2 2 0 0 1 0-4h4.5A4.5 4.5 0 0 0 12 3Z"/>'
        '<circle cx="7.5" cy="10.5" r="1"/>'
        '<circle cx="10.5" cy="7.5" r="1"/>'
        '<circle cx="15" cy="8" r="1"/>'
    ),
    "undo": (
        '<path d="M9 14L4 9l5-5"/>'
        '<path d="M20 20v-5a6 6 0 0 0-6-6H4"/>'
    ),
    "redo": (
        '<path d="M15 14l5-5-5-5"/>'
        '<path d="M4 20v-5a6 6 0 0 1 6-6h10"/>'
    ),
    "scissors": (
        '<circle cx="6" cy="6" r="2.5"/>'
        '<circle cx="6" cy="18" r="2.5"/>'
        '<path d="M20 4L8.2 15.8"/>'
        '<path d="M14.5 14.5L20 20"/>'
        '<path d="M8.2 8.2L12 12"/>'
    ),
    "copy": (
        '<rect x="9" y="9" width="11" height="11" rx="2"/>'
        '<path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/>'
    ),
    "clipboard": (
        '<rect x="8" y="2.5" width="8" height="3.5" rx="1"/>'
        '<path d="M16 4h2a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2h2"/>'
    ),
    "pin": (
        '<path d="M12 17v5"/>'
        '<path d="M9 4h6l1 6 2 2v2H6v-2l2-2 1-6Z"/>'
    ),
    "group": (
        '<rect x="3" y="4" width="7" height="7" rx="1.5"/>'
        '<rect x="14" y="4" width="7" height="7" rx="1.5"/>'
        '<rect x="8.5" y="13" width="7" height="7" rx="1.5"/>'
        '<path d="M10 7.5h4"/>'
    ),
    "ungroup": (
        '<rect x="3" y="4" width="7" height="7" rx="1.5"/>'
        '<rect x="14" y="13" width="7" height="7" rx="1.5"/>'
        '<path d="M15 4l5 5M20 4l-5 5"/>'
    ),
    "close_gaps": (
        '<path d="M3 12h6"/>'
        '<path d="M6.5 9.5L9 12l-2.5 2.5"/>'
        '<path d="M21 12h-6"/>'
        '<path d="M17.5 9.5L15 12l2.5 2.5"/>'
        '<path d="M12 5v14"/>'
    ),
    "volume_on": (
        '<path d="M11 5L6 9H3v6h3l5 4V5Z"/>'
        '<path d="M15.5 8.5a5 5 0 0 1 0 7"/>'
        '<path d="M18.5 5.5a9 9 0 0 1 0 13"/>'
    ),
    "volume_off": (
        '<path d="M11 5L6 9H3v6h3l5 4V5Z"/>'
        '<path d="M16 9l5 6"/>'
        '<path d="M21 9l-5 6"/>'
    ),
    "magnet": (
        '<path d="M6 4v7a6 6 0 0 0 12 0V4"/>'
        '<path d="M6 4h3v4H6Z"/>'
        '<path d="M15 4h3v4h-3Z"/>'
    ),
    "arrow_up": '<path d="M12 18V6M7 11l5-5 5 5"/>',
    "arrow_down": '<path d="M12 6v12M7 13l5 5 5-5"/>',
    "close_x": '<path d="M6 6l12 12M18 6L6 18"/>',
    "fit_view": (
        '<path d="M4 9V4h5M20 9V4h-5M4 15v5h5M20 15v5h-5"/>'
    ),
    "height_resize": (
        '<path d="M12 4v16"/>'
        '<path d="M8.5 7.5L12 4l3.5 3.5"/>'
        '<path d="M8.5 16.5L12 20l3.5-3.5"/>'
    ),
    "skip_back": (
        '<path d="M11 17l-5-5 5-5"/>'
        '<path d="M18 17l-5-5 5-5"/>'
    ),
    "skip_fwd": (
        '<path d="M13 17l5-5-5-5"/>'
        '<path d="M6 17l5-5-5-5"/>'
    ),
}

_ICON_CACHE: dict[tuple[str, str, int], QIcon] = {}


def make_svg_icon(name: str, color: str = "#D4D4D8", size: int = 20, gradient: bool = False) -> QIcon:
    """Tạo QIcon sắc nét từ SVG vector (màu đơn bạc/trắng hoặc gradient đỏ tươi #FF0033 -> #FF4455)."""
    cache_key = (name, "grad" if gradient else color, size)
    if cache_key in _ICON_CACHE:
        return _ICON_CACHE[cache_key]

    body = _SVG_PATHS.get(name, _SVG_PATHS["projects"])
    if gradient:
        defs = (
            '<defs>'
            '<linearGradient id="hvGrad" x1="0%" y1="0%" x2="100%" y2="100%">'
            '<stop offset="0%" stop-color="#FF0033"/>'
            '<stop offset="100%" stop-color="#FF4455"/>'
            '</linearGradient>'
            '</defs>'
        )
        stroke = "url(#hvGrad)"
    else:
        defs = ""
        stroke = color

    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" width="{size}" height="{size}" '
        f'fill="none" stroke="{stroke}" stroke-width="1.85" stroke-linecap="round" stroke-linejoin="round">'
        f"{defs}{body}</svg>"
    )

    renderer = QSvgRenderer(QByteArray(svg.encode("utf-8")))
    px = size * 2
    pixmap = QPixmap(px, px)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    renderer.render(painter, QRectF(0, 0, px, px))
    painter.end()
    pixmap.setDevicePixelRatio(2.0)

    icon = QIcon(pixmap)
    _ICON_CACHE[cache_key] = icon
    return icon


def make_3d_icon(
    name: str,
    grad_start: str = "#FF0033",
    grad_end: str = "#FF4455",
    size: int = 26,
) -> QIcon:
    """Tạo icon 3D Soft-Depth chất liệu kim loại & kính mờ (bo mềm, chiều sâu, bóng đổ nhẹ, sắc nét 2x HiDPI)."""
    cache_key = (f"3d:{name}", f"{grad_start}:{grad_end}", size)
    if cache_key in _ICON_CACHE:
        return _ICON_CACHE[cache_key]

    body = _SVG_PATHS.get(name, _SVG_PATHS["projects"])
    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 28 28" width="{size}" height="{size}">'
        '<defs>'
        '<linearGradient id="gGlass" x1="0%" y1="0%" x2="100%" y2="100%">'
        '<stop offset="0%" stop-color="#292930" stop-opacity="0.92"/>'
        '<stop offset="100%" stop-color="#121216" stop-opacity="0.96"/>'
        '</linearGradient>'
        '<linearGradient id="gRim" x1="0%" y1="0%" x2="0%" y2="100%">'
        '<stop offset="0%" stop-color="#FFFFFF" stop-opacity="0.28"/>'
        '<stop offset="100%" stop-color="#FFFFFF" stop-opacity="0.03"/>'
        '</linearGradient>'
        f'<linearGradient id="gFront" x1="0%" y1="0%" x2="100%" y2="100%">'
        f'<stop offset="0%" stop-color="{grad_start}"/>'
        f'<stop offset="100%" stop-color="{grad_end}"/>'
        '</linearGradient>'
        '<linearGradient id="gHighlight" x1="0%" y1="0%" x2="0%" y2="100%">'
        '<stop offset="0%" stop-color="#FFFFFF" stop-opacity="0.68"/>'
        '<stop offset="58%" stop-color="#FFFFFF" stop-opacity="0.0"/>'
        '</linearGradient>'
        '</defs>'
        '<rect x="2.2" y="3.0" width="24" height="24" rx="7" fill="#000000" fill-opacity="0.45"/>'
        '<rect x="1.5" y="1.5" width="24.5" height="24.5" rx="7" fill="url(#gGlass)" stroke="url(#gRim)" stroke-width="1"/>'
        '<g transform="translate(4.6, 5.1) scale(0.78)" fill="none" stroke="#000000" stroke-opacity="0.65" '
        'stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round">'
        f"{body}</g>"
        '<g transform="translate(4.0, 4.2) scale(0.78)" fill="url(#gFront)" fill-opacity="0.16" '
        'stroke="url(#gFront)" stroke-width="2.15" stroke-linecap="round" stroke-linejoin="round">'
        f"{body}</g>"
        '<g transform="translate(3.8, 3.8) scale(0.78)" fill="none" stroke="url(#gHighlight)" '
        'stroke-width="1.05" stroke-linecap="round" stroke-linejoin="round">'
        f"{body}</g>"
        "</svg>"
    )

    renderer = QSvgRenderer(QByteArray(svg.encode("utf-8")))
    px = size * 2
    pixmap = QPixmap(px, px)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    renderer.render(painter, QRectF(0, 0, px, px))
    painter.end()
    pixmap.setDevicePixelRatio(2.0)

    icon = QIcon(pixmap)
    _ICON_CACHE[cache_key] = icon
    return icon
