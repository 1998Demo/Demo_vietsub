from __future__ import annotations

from pathlib import Path

from PySide6.QtGui import QFont, QFontDatabase, QFontMetrics

PRIORITY_VI_FONTS: list[str] = [
    "UTM HelvetIns",
    "UTM Cooper Black",
    "UTM Avo",
    "UTM Eremitage",
    "UTM Impact",
    "SVN-Gilroy",
    "Be Vietnam Pro",
    "Montserrat",
    "Roboto",
    "Arial",
    "Anton",
    "Bangers",
    "Oswald",
    "Baloo 2",
    "Lexend",
    "Dancing Script",
    "Playfair Display",
    "Segoe UI",
    "Tahoma",
    "Times New Roman",
]

FONT_CATEGORIES: list[tuple[str, str]] = [
    ("all", "Tất cả danh mục"),
    ("modern", "Hiện đại"),
    ("classic", "Cổ điển"),
    ("handwriting", "Chữ viết tay"),
    ("calligraphy", "Thư pháp"),
    ("art", "Chữ nghệ thuật"),
    ("title", "Chữ tiêu đề"),
    ("cartoon", "Chữ hoạt hình"),
    ("cinema", "Chữ điện ảnh"),
    ("subtitle", "Chữ phụ đề"),
    ("ads", "Chữ quảng cáo"),
]

_VI_PROBE_CHARS = "ắằẳẵặếềểễệốồổỗộứừửữựđĐ"


class FontLibraryManager:
    """Quản lý thư viện font Windows + nhập TTF/OTF/WOFF/WOFF2 + kiểm tra dấu tiếng Việt + yêu thích/gần đây."""

    def __init__(self, custom_fonts_dir: Path | None = None) -> None:
        self.custom_fonts_dir = Path(custom_fonts_dir) if custom_fonts_dir else None
        self.favorites: list[str] = ["Be Vietnam Pro", "Montserrat", "Roboto", "Arial"]
        self.recent: list[str] = []
        self._imported_families: list[str] = []
        self._vi_support_cache: dict[str, bool] = {}
        if self.custom_fonts_dir and self.custom_fonts_dir.exists():
            self._load_directory(self.custom_fonts_dir)

    def _load_directory(self, folder: Path) -> None:
        for ext in ("*.ttf", "*.otf", "*.ttc", "*.woff", "*.woff2"):
            for p in folder.glob(ext):
                self.import_font_file(p)

    def import_font_file(self, font_path: Path) -> list[str]:
        p = Path(font_path)
        if not p.is_file():
            return []
        fid = QFontDatabase.addApplicationFont(str(p))
        if fid < 0:
            return []
        fams = list(QFontDatabase.applicationFontFamilies(fid))
        for f in fams:
            if f not in self._imported_families:
                self._imported_families.append(f)
        return fams

    def list_all_families(self) -> list[str]:
        installed = set(QFontDatabase.families())
        ordered: list[str] = []
        # Đưa font ưu tiên tiếng Việt có sẵn trên máy lên đầu
        for pf in PRIORITY_VI_FONTS:
            if pf in installed and pf not in ordered:
                ordered.append(pf)
        for imp in self._imported_families:
            if imp not in ordered:
                ordered.append(imp)
        for fam in sorted(installed):
            if fam not in ordered:
                ordered.append(fam)
        return ordered

    def supports_vietnamese(self, family: str) -> bool:
        if family in self._vi_support_cache:
            return self._vi_support_cache[family]
        fm = QFontMetrics(QFont(family, 16))
        ok = all(fm.inFont(ch) for ch in _VI_PROBE_CHARS[:10])
        self._vi_support_cache[family] = ok
        return ok

    @staticmethod
    def classify_font(family: str) -> str:
        low = family.lower()
        if any(k in low for k in ("script", "hand", "cursive", "dancing", "comic", "caveat")):
            return "handwriting"
        if any(k in low for k in ("callig", "brush", "ong do", "thu phap")):
            return "calligraphy"
        if any(k in low for k in ("serif", "times", "georgia", "playfair", "garamond", "cambria")):
            return "classic"
        if any(k in low for k in ("bangers", "baloo", "cooper", "bubble", "cartoon")):
            return "cartoon"
        if any(k in low for k in ("impact", "anton", "oswald", "bebas", "helvetins", "black")):
            return "title"
        if any(k in low for k in ("cinzel", "cinema", "eremitage", "trajan")):
            return "cinema"
        if any(k in low for k in ("be vietnam", "roboto", "arial", "tahoma", "segoe", "noto")):
            return "subtitle"
        if any(k in low for k in ("montserrat", "gilroy", "lexend", "avo", "inter", "poppins")):
            return "modern"
        return "ads"

    def filter_fonts(
        self,
        query: str = "",
        category: str = "all",
        only_vietnamese: bool = False,
        only_favorites: bool = False,
    ) -> list[str]:
        fams = self.list_all_families()
        q = query.strip().lower()
        out: list[str] = []
        for f in fams:
            if q and q not in f.lower():
                continue
            if only_favorites and f not in self.favorites:
                continue
            if category != "all" and self.classify_font(f) != category:
                continue
            if only_vietnamese and not self.supports_vietnamese(f):
                continue
            out.append(f)
        return out

    def mark_used(self, family: str) -> None:
        if family in self.recent:
            self.recent.remove(family)
        self.recent.insert(0, family)
        self.recent = self.recent[:12]

    def toggle_favorite(self, family: str) -> bool:
        if family in self.favorites:
            self.favorites.remove(family)
            return False
        self.favorites.append(family)
        return True

    def resolve_safe_font(self, requested: str) -> str:
        installed = set(QFontDatabase.families()) | set(self._imported_families)
        if requested in installed:
            return requested
        for fallback in ("Be Vietnam Pro", "Segoe UI", "Arial", "Tahoma"):
            if fallback in installed:
                return fallback
        return requested or "Arial"

    def resolve_qfont(
        self,
        family: str,
        pixel_size: float = 48.0,
        weight: int = 700,
        bold: bool = False,
        italic: bool = False,
        underline: bool = False,
        strikeout: bool = False,
        letter_spacing: float = 0.0,
        word_spacing: float = 0.0,
    ) -> QFont:
        safe_fam = self.resolve_safe_font(family)
        font = QFont(safe_fam)
        font.setPixelSize(max(6, int(round(pixel_size))))
        if bold or weight >= 700:
            font.setWeight(QFont.Weight.Bold)
        elif weight >= 600:
            font.setWeight(QFont.Weight.DemiBold)
        elif weight <= 300:
            font.setWeight(QFont.Weight.Light)
        else:
            font.setWeight(QFont.Weight.Normal)
        font.setItalic(italic)
        font.setUnderline(underline)
        font.setStrikeOut(strikeout)
        if abs(letter_spacing) > 0.01:
            font.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, letter_spacing)
        if abs(word_spacing) > 0.01:
            font.setWordSpacing(word_spacing)
        return font

    def check_vietnamese_support(self, family: str) -> bool:
        return self.supports_vietnamese(family)

    def mark_recent(self, family: str) -> None:
        self.mark_used(family)
