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
        '<rect x="6" y="5" width="12" height="14" rx="3"/>'
        '<path d="M2.5 8v8"/>'
        '<path d="M21.5 8v8"/>'
        '<path d="M10.5 9.5l4 2.5-4 2.5v-5Z"/>'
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
        '<path d="M4 10v4"/>'
        '<path d="M8 7v10"/>'
        '<path d="M12 4v16"/>'
        '<path d="M16 7v10"/>'
        '<path d="M20 10v4"/>'
    ),
    "review": (
        '<rect x="3" y="5" width="18" height="14" rx="2.5"/>'
        '<path d="M7 5v14"/>'
        '<path d="M17 5v14"/>'
        '<path d="M10.5 9.5l4 2.5-4 2.5v-5Z"/>'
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
        '<path d="M12 4v11"/>'
        '<path d="M7.5 10.5L12 15l4.5-4.5"/>'
        '<path d="M4 17v1a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-1"/>'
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


def make_svg_icon(name: str, color: str = "#c8c0da", size: int = 20, gradient: bool = False) -> QIcon:
    """Tạo QIcon sắc nét từ SVG vector (hỗ trợ màu đơn hoặc gradient hồng-tím khi đang chọn)."""
    cache_key = (name, "grad" if gradient else color, size)
    if cache_key in _ICON_CACHE:
        return _ICON_CACHE[cache_key]

    body = _SVG_PATHS.get(name, _SVG_PATHS["projects"])
    if gradient:
        defs = (
            '<defs>'
            '<linearGradient id="hvGrad" x1="0%" y1="0%" x2="100%" y2="100%">'
            '<stop offset="0%" stop-color="#f43f5e"/>'
            '<stop offset="55%" stop-color="#c026d3"/>'
            '<stop offset="100%" stop-color="#818cf8"/>'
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
    # Render 2x để hiển thị sắc nét trên màn hình HiDPI Windows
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
    grad_start: str = "#f43f5e",
    grad_end: str = "#a855f7",
    size: int = 24,
) -> QIcon:
    """Tạo icon 3D nổi khối có đổ bóng chiều sâu, gradient mặt trước và ánh sáng phản chiếu kính."""
    cache_key = (f"3d:{name}", f"{grad_start}:{grad_end}", size)
    if cache_key in _ICON_CACHE:
        return _ICON_CACHE[cache_key]

    body = _SVG_PATHS.get(name, _SVG_PATHS["projects"])
    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" width="{size}" height="{size}">'
        '<defs>'
        f'<linearGradient id="gFront" x1="0%" y1="0%" x2="100%" y2="100%">'
        f'<stop offset="0%" stop-color="{grad_start}"/>'
        f'<stop offset="100%" stop-color="{grad_end}"/>'
        '</linearGradient>'
        '<linearGradient id="gHighlight" x1="0%" y1="0%" x2="0%" y2="100%">'
        '<stop offset="0%" stop-color="#ffffff" stop-opacity="0.72"/>'
        '<stop offset="60%" stop-color="#ffffff" stop-opacity="0.0"/>'
        '</linearGradient>'
        '</defs>'
        # Lớp đế nổi 3D (đổ bóng đậm lệch xuống phải)
        '<g transform="translate(1.1, 1.5)" fill="none" stroke="#090712" stroke-opacity="0.65" '
        'stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round">'
        f"{body}</g>"
        # Lớp chiều sâu màu tím tối tạo khối 3D
        '<g transform="translate(0.55, 0.8)" fill="none" stroke="#3b1d5e" stroke-opacity="0.85" '
        'stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round">'
        f"{body}</g>"
        # Mặt trước gradient rực rỡ
        '<g fill="none" stroke="url(#gFront)" stroke-width="2.0" '
        'stroke-linecap="round" stroke-linejoin="round">'
        f"{body}</g>"
        # Lớp viền bóng kính (specular sheen) phía trên trái
        '<g transform="translate(-0.35, -0.45)" fill="none" stroke="url(#gHighlight)" '
        'stroke-width="1.0" stroke-linecap="round" stroke-linejoin="round">'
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
