from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

logger = logging.getLogger(__name__)


@dataclass
class CubeLUT3D:
    """Bộ bảng tra màu 3D LUT chuẩn .cube / .3dl với nội suy tam tuyến tính (trilinear) trên numpy."""

    title: str
    size: int
    table: np.ndarray  # shape (size, size, size, 3) float32 in [0..1] indexed [R, G, B]
    domain_min: tuple[float, float, float] = (0.0, 0.0, 0.0)
    domain_max: tuple[float, float, float] = (1.0, 1.0, 1.0)

    def apply(self, rgb_float: np.ndarray, intensity: float = 1.0) -> np.ndarray:
        """Áp dụng 3D LUT lên ảnh float32 [H, W, 3] trong [0..1] bằng nội suy tam tuyến tính."""
        alpha = max(0.0, min(1.0, float(intensity)))
        if alpha <= 0.001:
            return rgb_float

        s = self.size
        dmin = np.array(self.domain_min, dtype=np.float32)
        dmax = np.array(self.domain_max, dtype=np.float32)
        norm = np.clip((rgb_float - dmin) / np.maximum(1e-5, dmax - dmin), 0.0, 1.0) * (s - 1)

        r = norm[:, :, 0]
        g = norm[:, :, 1]
        b = norm[:, :, 2]

        r0 = np.floor(r).astype(np.int32)
        g0 = np.floor(g).astype(np.int32)
        b0 = np.floor(b).astype(np.int32)
        r1 = np.minimum(r0 + 1, s - 1)
        g1 = np.minimum(g0 + 1, s - 1)
        b1 = np.minimum(b0 + 1, s - 1)

        dr = (r - r0)[:, :, None]
        dg = (g - g0)[:, :, None]
        db = (b - b0)[:, :, None]

        t = self.table
        c000 = t[r0, g0, b0]
        c100 = t[r1, g0, b0]
        c010 = t[r0, g1, b0]
        c110 = t[r1, g1, b0]
        c001 = t[r0, g0, b1]
        c101 = t[r1, g0, b1]
        c011 = t[r0, g1, b1]
        c111 = t[r1, g1, b1]

        c00 = c000 * (1.0 - dr) + c100 * dr
        c01 = c001 * (1.0 - dr) + c101 * dr
        c10 = c010 * (1.0 - dr) + c110 * dr
        c11 = c011 * (1.0 - dr) + c111 * dr

        c0 = c00 * (1.0 - dg) + c10 * dg
        c1 = c01 * (1.0 - dg) + c11 * dg

        out = np.clip(c0 * (1.0 - db) + c1 * db, 0.0, 1.0)
        if alpha < 0.999:
            return rgb_float * (1.0 - alpha) + out * alpha
        return out


def load_lut_file(path: Path) -> CubeLUT3D:
    """Đọc tệp LUT định dạng .cube hoặc .3dl."""
    p = Path(path)
    if not p.is_file():
        raise FileNotFoundError(f"Không tìm thấy tệp LUT: {p}")

    ext = p.suffix.lower()
    lines = p.read_text(encoding="utf-8", errors="ignore").splitlines()
    if ext == ".3dl":
        return _parse_3dl(lines, p.stem)
    return _parse_cube(lines, p.stem)


def _parse_cube(lines: list[str], fallback_title: str) -> CubeLUT3D:
    title = fallback_title
    size = 0
    dmin = (0.0, 0.0, 0.0)
    dmax = (1.0, 1.0, 1.0)
    values: list[list[float]] = []

    for raw in lines:
        ln = raw.strip()
        if not ln or ln.startswith("#"):
            continue
        up = ln.upper()
        if up.startswith("TITLE"):
            title = ln.split(None, 1)[1].strip().strip('"') if " " in ln else title
        elif up.startswith("LUT_3D_SIZE"):
            size = int(ln.split()[1])
        elif up.startswith("DOMAIN_MIN"):
            parts = ln.split()[1:4]
            dmin = (float(parts[0]), float(parts[1]), float(parts[2]))
        elif up.startswith("DOMAIN_MAX"):
            parts = ln.split()[1:4]
            dmax = (float(parts[0]), float(parts[1]), float(parts[2]))
        else:
            parts = ln.split()
            if len(parts) == 3:
                try:
                    values.append([float(parts[0]), float(parts[1]), float(parts[2])])
                except ValueError:
                    continue

    if size <= 1 or len(values) < size ** 3:
        raise ValueError(f"Tệp .cube không hợp lệ (size={size}, entries={len(values)})")

    # Chuẩn .cube: R chạy nhanh nhất, rồi G, rồi B -> reshape(B, G, R, 3) rồi transpose về (R, G, B, 3)
    arr = np.array(values[: size ** 3], dtype=np.float32).reshape((size, size, size, 3))
    table = np.transpose(arr, (2, 1, 0, 3)).copy()
    return CubeLUT3D(title=title, size=size, table=table, domain_min=dmin, domain_max=dmax)


def _parse_3dl(lines: list[str], fallback_title: str) -> CubeLUT3D:
    values: list[list[float]] = []
    for raw in lines:
        ln = raw.strip()
        if not ln or ln.startswith("#"):
            continue
        parts = ln.split()
        if len(parts) == 3:
            try:
                values.append([float(parts[0]), float(parts[1]), float(parts[2])])
            except ValueError:
                continue
    n = len(values)
    size = int(round(n ** (1.0 / 3.0)))
    if size <= 1 or size ** 3 != n:
        raise ValueError(f"Tệp .3dl không hợp lệ (entries={n})")
    arr = np.array(values, dtype=np.float32)
    max_v = float(arr.max())
    if max_v > 1.5:
        arr = arr / (4095.0 if max_v > 1024 else 1023.0)
    table = np.clip(arr.reshape((size, size, size, 3)), 0.0, 1.0)
    return CubeLUT3D(title=fallback_title, size=size, table=table)


def export_cube_lut(transform_fn, out_path: Path, title: str = "HVSub Custom LUT", size: int = 17) -> Path:
    """Xuất tệp 3D LUT (.cube) thật từ chuỗi chỉnh màu hiện tại."""
    p = Path(out_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    grid = np.linspace(0.0, 1.0, size, dtype=np.float32)
    # Xây ảnh 2D chứa toàn bộ size^3 điểm màu chuẩn .cube (R nhanh nhất, G, B)
    bb, gg, rr = np.meshgrid(grid, grid, grid, indexing="ij")
    pts = np.stack([rr, gg, bb], axis=-1).reshape((size * size, size, 3))
    transformed = np.clip(transform_fn(pts), 0.0, 1.0).reshape((-1, 3))

    lines = [
        f'TITLE "{title}"',
        f"LUT_3D_SIZE {size}",
        "DOMAIN_MIN 0.0 0.0 0.0",
        "DOMAIN_MAX 1.0 1.0 1.0",
    ]
    for r, g, b in transformed:
        lines.append(f"{r:.6f} {g:.6f} {b:.6f}")
    p.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return p


class LUTLibraryManager:
    """Quản lý thư viện LUT cá nhân (lưu danh sách đường dẫn, yêu thích, đổi tên, xóa)."""

    def __init__(self, storage_path: Path | None = None) -> None:
        self.storage_path = Path(storage_path) if storage_path else None
        self.entries: list[dict[str, Any]] = []
        self._load()

    def _load(self) -> None:
        if self.storage_path and self.storage_path.exists():
            try:
                self.entries = json.loads(self.storage_path.read_text(encoding="utf-8"))
            except Exception:
                self.entries = []

    def save(self) -> None:
        if not self.storage_path:
            return
        self.storage_path.parent.mkdir(parents=True, exist_ok=True)
        self.storage_path.write_text(json.dumps(self.entries, ensure_ascii=False, indent=2), encoding="utf-8")

    def add_lut(self, path: Path) -> dict[str, Any]:
        lut = load_lut_file(path)
        entry = {"path": str(Path(path).resolve()), "name": lut.title or Path(path).stem, "favorite": False}
        self.entries = [e for e in self.entries if e["path"] != entry["path"]]
        self.entries.insert(0, entry)
        self.save()
        return entry

    def toggle_favorite(self, path_str: str) -> None:
        for e in self.entries:
            if e["path"] == path_str:
                e["favorite"] = not bool(e.get("favorite", False))
                self.save()
                return

    def rename(self, path_str: str, new_name: str) -> None:
        for e in self.entries:
            if e["path"] == path_str and new_name.strip():
                e["name"] = new_name.strip()
                self.save()
                return

    def remove(self, path_str: str) -> None:
        self.entries = [e for e in self.entries if e["path"] != path_str]
        self.save()
