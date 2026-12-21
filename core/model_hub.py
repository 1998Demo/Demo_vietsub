from __future__ import annotations

import json
import shutil
import zipfile
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx

from core.config_manager import ConfigManager
from core.task_queue import TaskControl


@dataclass
class ModelAsset:
    id: str
    name: str
    category: str
    category_label: str
    url: str
    archive_type: str = "zip"  # "zip" | "external_repo"
    vram_note: str = ""
    description: str = ""


class ModelHubManager:
    """Quản lý danh mục, tải về (có tiến độ/hủy) và giải nén an toàn các model AI offline cho HVSub."""

    def __init__(
        self,
        config: ConfigManager,
        models_root: Path | None = None,
        http_client: httpx.Client | None = None,
    ) -> None:
        self.config = config
        self.catalog_path = self.config.root_dir / "config" / "models.json"
        if models_root is not None:
            self.models_root = Path(models_root)
        else:
            configured = self.config.get("models_dir")
            if configured:
                p = Path(str(configured))
                self.models_root = p if p.is_absolute() else (self.config.data_root / p)
            else:
                import sys

                candidates: list[Path] = []
                if getattr(sys, "frozen", False):
                    exe_dir = Path(sys.executable).resolve().parent
                    candidates.extend([exe_dir / "models", exe_dir.parent.parent / "models"])
                candidates.append(self.config.data_root / "models")
                found = next((c for c in candidates if c.exists() and any(c.iterdir())), None)
                self.models_root = found or (self.config.data_root / "models")
        self._client = http_client
        self.hub_url: str = ""
        self._assets: list[ModelAsset] = []
        self.reload()

    def reload(self) -> None:
        self._assets.clear()
        if not self.catalog_path.exists():
            return
        raw = json.loads(self.catalog_path.read_text(encoding="utf-8"))
        self.hub_url = str(raw.get("hub_url", ""))
        for item in raw.get("models", []):
            self._assets.append(
                ModelAsset(
                    id=item["id"],
                    name=item["name"],
                    category=item["category"],
                    category_label=item.get("category_label", item["category"]),
                    url=item["url"],
                    archive_type=item.get("archive_type", "zip"),
                    vram_note=item.get("vram_note", ""),
                    description=item.get("description", ""),
                )
            )

    def list_assets(self, category: str | None = None) -> list[ModelAsset]:
        if not category or category == "all":
            return list(self._assets)
        return [a for a in self._assets if a.category == category]

    def list_categories(self) -> list[tuple[str, str]]:
        seen: dict[str, str] = {}
        for a in self._assets:
            if a.category not in seen:
                seen[a.category] = a.category_label
        return list(seen.items())

    def get_asset(self, asset_id: str) -> ModelAsset:
        for a in self._assets:
            if a.id == asset_id:
                return a
        raise KeyError(f"Không tìm thấy model '{asset_id}' trong danh mục.")

    def asset_dir(self, asset: ModelAsset) -> Path:
        return self.models_root / asset.category / asset.id

    def is_installed(self, asset: ModelAsset) -> bool:
        target = self.asset_dir(asset)
        if not target.exists():
            return False
        if (target / ".installed.json").is_file():
            return True
        return any(target.iterdir())

    @staticmethod
    def _safe_extract_zip(zip_path: Path, dest_dir: Path) -> None:
        dest_resolved = dest_dir.resolve()
        dest_dir.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(zip_path, "r") as zf:
            for member in zf.infolist():
                member_target = (dest_dir / member.filename).resolve()
                try:
                    member_target.relative_to(dest_resolved)
                except ValueError as exc:
                    raise ValueError(f"Phát hiện đường dẫn không an toàn trong tệp nén: {member.filename}") from exc
                zf.extract(member, dest_dir)

    def download_and_extract(
        self,
        asset: ModelAsset,
        control: TaskControl | None = None,
        on_progress: Callable[[int, int, str], None] | None = None,
    ) -> Path:
        if asset.archive_type != "zip":
            raise ValueError(f"Model '{asset.name}' là kho ngoài ({asset.url}), không phải tệp .zip tải trực tiếp.")

        target_dir = self.asset_dir(asset)
        target_dir.parent.mkdir(parents=True, exist_ok=True)
        tmp_zip = target_dir.parent / f"{asset.id}.download.zip"

        client = self._client if self._client is not None else httpx.Client(timeout=120.0, follow_redirects=True)
        should_close = self._client is None
        try:
            with client.stream("GET", asset.url) as resp:
                resp.raise_for_status()
                total_bytes = int(resp.headers.get("content-length") or 0)
                downloaded = 0
                with tmp_zip.open("wb") as fh:
                    for chunk in resp.iter_bytes(chunk_size=1024 * 256):
                        if control:
                            control.check_point()
                        if not chunk:
                            continue
                        fh.write(chunk)
                        downloaded += len(chunk)
                        if on_progress:
                            mb_done = downloaded / (1024 * 1024)
                            if total_bytes > 0:
                                mb_tot = total_bytes / (1024 * 1024)
                                on_progress(
                                    downloaded,
                                    total_bytes,
                                    f"Đang tải {asset.name}: {mb_done:.1f} / {mb_tot:.1f} MB",
                                )
                            else:
                                on_progress(1, 2, f"Đang tải {asset.name}: {mb_done:.1f} MB...")

            if control:
                control.check_point()
            if on_progress:
                on_progress(95, 100, f"Đang giải nén {asset.name}...")

            if target_dir.exists():
                shutil.rmtree(target_dir, ignore_errors=True)
            self._safe_extract_zip(tmp_zip, target_dir)
            (target_dir / ".installed.json").write_text(
                json.dumps(
                    {
                        "id": asset.id,
                        "name": asset.name,
                        "url": asset.url,
                        "installed_at": datetime.now(timezone.utc).isoformat(),
                    },
                    ensure_ascii=False,
                    indent=2,
                ),
                encoding="utf-8",
            )
            if on_progress:
                on_progress(100, 100, f"Đã cài đặt xong {asset.name}.")
            return target_dir
        finally:
            tmp_zip.unlink(missing_ok=True)
            if should_close:
                client.close()

    def remove_asset(self, asset: ModelAsset) -> None:
        target = self.asset_dir(asset)
        if target.exists():
            shutil.rmtree(target, ignore_errors=True)
