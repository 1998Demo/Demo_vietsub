from __future__ import annotations

import json
import shutil
import subprocess
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from core.gpu_acceleration import probe_nvidia_gpu_telemetry
from core.perf_profiler import PerfSnapshot, get_perf_profiler
from core.resource_manager.resource_governor import (
    PREVIEW_QUALITY_MODES,
    RESOURCE_MODES,
    get_resource_governor,
)
from core.subprocess_utils import list_active_subprocesses, no_window_kwargs, terminate_managed_processes


def _fmt_pct(val: float | None) -> str:
    return f"{val:.1f}%" if val is not None else "Không khả dụng"


def _fmt_ms(val: float | None) -> str:
    return f"{val:.1f} ms" if val is not None else "Không khả dụng"


class SystemPerformancePanel(QFrame):
    """Bảng giám sát 'HIỆU NĂNG HỆ THỐNG' thu gọn thời gian thực (§16).

    - Hiển thị đủ 14 thông số thực tế (CPU, RAM, GPU, VRAM, Preview FPS, Dropped Frames, UI Latency,
      AI Engine, Thiết bị, Worker, Tác vụ chờ, Cache, Tốc độ xử lý, ETA).
    - Tự tạm dừng timer khi đang thu gọn hoặc ẩn widget -> tiêu thụ ~0% CPU.
    - Không bao giờ hiển thị số liệu giả lập: thiếu dữ liệu ghi rõ 'Không khả dụng'.
    """

    resource_mode_changed = Signal(str)
    preview_quality_changed = Signal(str)
    _async_result_sig = Signal(str, str)  # (title, body)

    def __init__(
        self,
        *,
        ffmpeg_path: str = "ffmpeg",
        data_root: Path | None = None,
        on_clear_cache: Callable[[], int] | None = None,
        start_expanded: bool = False,
        compact: bool = False,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("DM_SystemPerfPanel")
        self._ffmpeg_path = ffmpeg_path or "ffmpeg"
        self._data_root = Path(data_root) if data_root else Path(__file__).resolve().parent.parent.parent
        self._on_clear_cache = on_clear_cache
        self._expanded = bool(start_expanded)
        self._compact = bool(compact)

        self._async_result_sig.connect(self._show_info_dialog, Qt.ConnectionType.QueuedConnection)

        self.setStyleSheet(
            "QFrame#DM_SystemPerfPanel { background-color: #111218; border: 1px solid #262733; border-radius: 10px; }"
            "QPushButton[perfBtn='true'] { background-color: #1A1C26; border: 1px solid #2D3040; border-radius: 6px; "
            "color: #E5E7EB; font-size: 10.5px; font-weight: 600; padding: 4px 8px; min-height: 24px; }"
            "QPushButton[perfBtn='true']:hover { border-color: #FF1744; background-color: #2A131C; color: #FFFFFF; }"
            "QComboBox[perfCombo='true'] { background-color: #171923; border: 1px solid #2D3040; border-radius: 6px; "
            "color: #F3F4F6; font-size: 11px; padding: 2px 6px; min-height: 24px; }"
        )

        root = QVBoxLayout(self)
        root.setContentsMargins(10, 8, 10, 8)
        root.setSpacing(6)

        # Header thu gọn / mở rộng + Badge màu Xanh / Vàng / Đỏ
        hdr = QHBoxLayout()
        hdr.setSpacing(6)
        self.btn_toggle = QPushButton("▾ HIỆU NĂNG HỆ THỐNG" if self._expanded else "▸ HIỆU NĂNG HỆ THỐNG")
        self.btn_toggle.setFlat(True)
        self.btn_toggle.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_toggle.setStyleSheet(
            "QPushButton { text-align: left; color: #F5F6FA; font-size: 11.5px; font-weight: 800; "
            "letter-spacing: 0.6px; background: transparent; border: none; padding: 2px 0; }"
        )
        self.btn_toggle.clicked.connect(self.toggle_expanded)

        self.lbl_health = QLabel("● Ổn định")
        self.lbl_health.setStyleSheet(
            "color: #22C55E; background-color: rgba(34, 197, 94, 0.14); border: 1px solid rgba(34, 197, 94, 0.35); "
            "border-radius: 8px; padding: 1px 7px; font-size: 10px; font-weight: 700;"
        )
        hdr.addWidget(self.btn_toggle, 1)
        hdr.addWidget(self.lbl_health)
        root.addLayout(hdr)

        # Thân bảng thu gọn
        self.body = QWidget()
        self.body.setVisible(self._expanded)
        body_lay = QVBoxLayout(self.body)
        body_lay.setContentsMargins(0, 4, 0, 0)
        body_lay.setSpacing(6)

        # 14 thông số thực tế dạng lưới
        grid = QGridLayout()
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(4)
        self._val_labels: dict[str, QLabel] = {}
        metrics = [
            ("cpu", "CPU"),
            ("ram", "RAM"),
            ("gpu", "GPU"),
            ("vram", "VRAM"),
            ("fps", "Preview FPS"),
            ("dropped", "Dropped Frames"),
            ("ui_lat", "UI Latency"),
            ("ai_engine", "AI Engine"),
            ("device", "Thiết bị xử lý"),
            ("workers", "Worker đang chạy"),
            ("queued", "Tác vụ đang chờ"),
            ("cache", "Dung lượng cache"),
            ("speed", "Tốc độ xử lý"),
            ("eta", "Ước tính còn lại"),
        ]
        cols = 1 if self._compact else 2
        for idx, (key, label) in enumerate(metrics):
            r = idx // cols
            c = (idx % cols) * 2
            lk = QLabel(f"{label}:")
            lk.setStyleSheet("color: #9CA3AF; font-size: 10.5px; background: transparent;")
            lv = QLabel("Không khả dụng")
            lv.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            lv.setStyleSheet("color: #F3F4F6; font-size: 10.5px; font-weight: 600; font-family: Consolas, monospace; background: transparent;")
            grid.addWidget(lk, r, c)
            grid.addWidget(lv, r, c + 1)
            self._val_labels[key] = lv
        body_lay.addLayout(grid)

        # Bộ chọn 4 chế độ tài nguyên (§13) & 5 chế độ chất lượng Preview (§08)
        ctrl_grid = QGridLayout()
        ctrl_grid.setSpacing(6)
        lbl_m = QLabel("Chế độ tài nguyên:")
        lbl_m.setStyleSheet("color: #A1A1AA; font-size: 10.5px;")
        self.cmb_mode = QComboBox()
        self.cmb_mode.setProperty("perfCombo", True)
        for code, title in RESOURCE_MODES:
            self.cmb_mode.addItem(title, code)
        idx_m = self.cmb_mode.findData(get_resource_governor().get_mode())
        if idx_m >= 0:
            self.cmb_mode.setCurrentIndex(idx_m)
        self.cmb_mode.currentIndexChanged.connect(self._on_mode_changed)

        lbl_q = QLabel("Chất lượng Preview:")
        lbl_q.setStyleSheet("color: #A1A1AA; font-size: 10.5px;")
        self.cmb_preview_q = QComboBox()
        self.cmb_preview_q.setProperty("perfCombo", True)
        for code, title in PREVIEW_QUALITY_MODES:
            self.cmb_preview_q.addItem(title, code)
        idx_q = self.cmb_preview_q.findData(get_resource_governor().get_preview_quality())
        if idx_q >= 0:
            self.cmb_preview_q.setCurrentIndex(idx_q)
        self.cmb_preview_q.currentIndexChanged.connect(self._on_preview_q_changed)

        ctrl_grid.addWidget(lbl_m, 0, 0)
        ctrl_grid.addWidget(self.cmb_mode, 0, 1)
        ctrl_grid.addWidget(lbl_q, 1, 0)
        ctrl_grid.addWidget(self.cmb_preview_q, 1, 1)
        body_lay.addLayout(ctrl_grid)

        # 7 nút chẩn đoán & dọn dẹp thực tế (§16)
        btn_grid = QGridLayout()
        btn_grid.setSpacing(5)
        actions = [
            ("Xem chi tiết hiệu năng", self._open_details_dialog),
            ("Kiểm tra tăng tốc GPU", self._check_gpu_async),
            ("Kiểm tra FFmpeg", self._check_ffmpeg_async),
            ("Kiểm tra engine AI", self._check_ai_engines_async),
            ("Xuất báo cáo chẩn đoán", self._export_report),
            ("Dọn cache không sử dụng", self._clean_unused_cache),
            ("Kiểm tra tiến trình nền", self._check_background_processes),
        ]
        b_cols = 2 if self._compact else 4
        for i, (text, fn) in enumerate(actions):
            b = QPushButton(text)
            b.setProperty("perfBtn", True)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.clicked.connect(fn)
            btn_grid.addWidget(b, i // b_cols, i % b_cols)
        body_lay.addLayout(btn_grid)

        root.addWidget(self.body)

        # Timer 1 Hz (tự tắt hoàn toàn khi thu gọn hoặc ẩn widget · §14)
        self._timer = QTimer(self)
        self._timer.setInterval(1000)
        self._timer.timeout.connect(self.refresh_metrics)

    def toggle_expanded(self) -> None:
        self._expanded = not self._expanded
        self.body.setVisible(self._expanded)
        self.btn_toggle.setText("▾ HIỆU NĂNG HỆ THỐNG" if self._expanded else "▸ HIỆU NĂNG HỆ THỐNG")
        self._sync_timer()
        if self._expanded:
            self.refresh_metrics()

    def _sync_timer(self) -> None:
        should_run = self._expanded and self.isVisible() and not self.window().isMinimized()
        if should_run:
            if not self._timer.isActive():
                self._timer.start()
        else:
            if self._timer.isActive():
                self._timer.stop()

    def showEvent(self, event) -> None:  # type: ignore[override]
        super().showEvent(event)
        self._sync_timer()
        if self._expanded:
            self.refresh_metrics()

    def hideEvent(self, event) -> None:  # type: ignore[override]
        self._timer.stop()
        super().hideEvent(event)

    def _on_mode_changed(self) -> None:
        code = str(self.cmb_mode.currentData() or "auto")
        get_resource_governor().set_mode(code)
        self.resource_mode_changed.emit(code)

    def _on_preview_q_changed(self) -> None:
        code = str(self.cmb_preview_q.currentData() or "auto")
        get_resource_governor().set_preview_quality(code)
        self.preview_quality_changed.emit(code)

    def refresh_metrics(self) -> PerfSnapshot:
        snap = get_perf_profiler().snapshot(poll_gpu=True)
        self._val_labels["cpu"].setText(_fmt_pct(snap.cpu_pct))
        if snap.ram_used_gb is not None and snap.ram_total_gb is not None:
            proc_txt = f" · App {snap.process_rss_mb:.0f} MB" if snap.process_rss_mb is not None else ""
            self._val_labels["ram"].setText(f"{snap.ram_used_gb:.1f}/{snap.ram_total_gb:.1f} GB{proc_txt}")
        else:
            self._val_labels["ram"].setText("Không khả dụng")

        if snap.gpu_util_pct is not None:
            self._val_labels["gpu"].setText(f"{snap.gpu_name[:22]} ({snap.gpu_util_pct:.0f}%)")
        else:
            self._val_labels["gpu"].setText(snap.gpu_name)

        if snap.vram_used_mb is not None and snap.vram_total_mb is not None:
            self._val_labels["vram"].setText(f"{snap.vram_used_mb}/{snap.vram_total_mb} MB")
        else:
            self._val_labels["vram"].setText("Không khả dụng")

        self._val_labels["fps"].setText(f"{snap.preview_fps:.1f} FPS" if snap.preview_fps is not None else "Đang dừng")
        self._val_labels["dropped"].setText(str(snap.dropped_frames))
        if snap.ui_latency_p95_ms is not None:
            self._val_labels["ui_lat"].setText(f"{snap.ui_latency_ms:.1f} ms (P95 {snap.ui_latency_p95_ms:.1f})")
        else:
            self._val_labels["ui_lat"].setText("Không khả dụng")

        self._val_labels["ai_engine"].setText(snap.ai_engine)
        self._val_labels["device"].setText(snap.active_device)
        self._val_labels["workers"].setText(f"{snap.active_workers} (proc: {snap.active_subprocesses})")
        self._val_labels["queued"].setText(str(snap.queued_tasks))
        self._val_labels["cache"].setText(f"{snap.cache_size_mb:.1f} MB" if snap.cache_size_mb is not None else "Không khả dụng")
        self._val_labels["speed"].setText(snap.processing_speed)
        self._val_labels["eta"].setText(snap.eta_text)

        # Màu trạng thái Xanh / Vàng / Đỏ
        if snap.health_level == "red":
            self.lbl_health.setText(f"● Quá tải · {snap.health_reason}")
            self.lbl_health.setStyleSheet(
                "color: #EF4444; background-color: rgba(239, 68, 68, 0.16); border: 1px solid rgba(239, 68, 68, 0.4); "
                "border-radius: 8px; padding: 1px 7px; font-size: 10px; font-weight: 700;"
            )
        elif snap.health_level == "yellow":
            self.lbl_health.setText(f"● Tải cao · {snap.health_reason}")
            self.lbl_health.setStyleSheet(
                "color: #F59E0B; background-color: rgba(245, 158, 11, 0.16); border: 1px solid rgba(245, 158, 11, 0.4); "
                "border-radius: 8px; padding: 1px 7px; font-size: 10px; font-weight: 700;"
            )
        else:
            self.lbl_health.setText("● Ổn định")
            self.lbl_health.setStyleSheet(
                "color: #22C55E; background-color: rgba(34, 197, 94, 0.14); border: 1px solid rgba(34, 197, 94, 0.35); "
                "border-radius: 8px; padding: 1px 7px; font-size: 10px; font-weight: 700;"
            )
        return snap

    # ------------------------------------------------------------------
    # 7 Nút hành động thực tế (chạy nền, KHÔNG chặn UI Thread)
    # ------------------------------------------------------------------
    def _show_info_dialog(self, title: str, body: str) -> None:
        dlg = QDialog(self)
        dlg.setWindowTitle(title)
        dlg.resize(620, 420)
        lay = QVBoxLayout(dlg)
        txt = QTextEdit()
        txt.setReadOnly(True)
        txt.setPlainText(body)
        txt.setStyleSheet("QTextEdit { background: #0C0D12; color: #E5E7EB; font-family: Consolas, monospace; font-size: 11.5px; }")
        lay.addWidget(txt, 1)
        btn = QPushButton("Đóng")
        btn.clicked.connect(dlg.accept)
        lay.addWidget(btn, alignment=Qt.AlignmentFlag.AlignRight)
        dlg.exec()

    def _open_details_dialog(self) -> None:
        snap = self.refresh_metrics()
        pol = get_resource_governor().to_dict()
        lines = [
            f"Trạng thái sức khỏe: {snap.health_level.upper()} — {snap.health_reason}",
            f"CPU: {_fmt_pct(snap.cpu_pct)} | RAM: {snap.ram_used_gb}/{snap.ram_total_gb} GB (App RSS: {snap.process_rss_mb} MB)",
            f"GPU: {snap.gpu_name} ({_fmt_pct(snap.gpu_util_pct)}) | VRAM: {snap.vram_used_mb}/{snap.vram_total_mb} MB",
            f"Preview FPS: {snap.preview_fps} | Dropped Frames: {snap.dropped_frames}",
            f"UI Latency Avg/P95/P99: {snap.ui_latency_ms} / {snap.ui_latency_p95_ms} / {snap.ui_latency_p99_ms} ms",
            f"Số lần đứng hình (>=500ms): {snap.freeze_count} | Dài nhất: {snap.max_freeze_ms} ms",
            f"Chính sách tài nguyên: {json.dumps(pol, ensure_ascii=False)}",
            "",
            "=== ĐỘ TRỄ CHI TIẾT THEO MODULE ===",
        ]
        if snap.module_stats:
            for k, st in sorted(snap.module_stats.items()):
                lines.append(f"- {k}: n={st['count']} | avg={st['avg_ms']}ms | P95={st['p95_ms']}ms | P99={st['p99_ms']}ms | max={st['max_ms']}ms")
        else:
            lines.append("(Chưa có dữ liệu đo module trong phiên này.)")
        self._show_info_dialog("Chi tiết hiệu năng DM Tool", "\n".join(lines))

    def _check_gpu_async(self) -> None:
        ff = self._ffmpeg_path

        def _bg() -> None:
            tel = probe_nvidia_gpu_telemetry(ffmpeg_path=ff, check_nvenc=True)
            body = "\n".join([
                f"Card đồ họa: {tel.gpu_name}",
                f"Driver NVIDIA: {tel.driver_version}",
                f"Compute Capability: {tel.compute_capability or 'Không khả dụng'}",
                f"VRAM: {tel.vram_used_mb} / {tel.vram_total_mb} MB (Trống: {tel.vram_free_mb} MB)",
                f"Tải GPU: {tel.gpu_util_pct}% | Nhiệt độ: {tel.temperature_c}°C" if tel.temperature_c is not None else f"Tải GPU: {tel.gpu_util_pct}%",
                "",
                "=== KHẢ NĂNG THỰC THI THỰC TẾ ===",
                f"- FFmpeg H.264 NVENC: {'Hỗ trợ' if tel.nvenc_h264 else 'Không khả dụng'}",
                f"- FFmpeg HEVC NVENC: {'Hỗ trợ' if tel.nvenc_hevc else 'Không khả dụng'}",
                f"- FFmpeg NVDEC CUDA: {'Hỗ trợ' if tel.nvdec_cuda else 'Không khả dụng'}",
                f"- CTranslate2 CUDA (Faster-Whisper): {'Hỗ trợ (GPU)' if tel.ct2_cuda_available else 'Chỉ CPU'}",
                f"- ONNX Runtime CUDA: {'Hỗ trợ' if tel.onnx_cuda_available else 'Chỉ CPU'}",
                f"- ONNX Runtime DirectML: {'Hỗ trợ' if tel.onnx_directml_available else 'Không khả dụng'}",
                f"- PyTorch CUDA (đã nạp): {'Hỗ trợ' if tel.torch_cuda_available else 'CPU / Chưa nạp'}",
            ])
            self._async_result_sig.emit("Kiểm tra tăng tốc GPU thực tế", body)

        threading.Thread(target=_bg, name="dm-check-gpu", daemon=True).start()

    def _check_ffmpeg_async(self) -> None:
        ff = self._ffmpeg_path

        def _bg() -> None:
            resolved = shutil.which(ff) or (ff if Path(ff).is_file() else "")
            if not resolved:
                self._async_result_sig.emit("Kiểm tra FFmpeg", f"Không tìm thấy FFmpeg tại: {ff}")
                return
            try:
                v = subprocess.run([resolved, "-version"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=5, **no_window_kwargs())
                hw = subprocess.run([resolved, "-hide_banner", "-hwaccels"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=5, **no_window_kwargs())
                enc = subprocess.run([resolved, "-hide_banner", "-encoders"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=5, **no_window_kwargs())
                hw_encs = [ln.strip() for ln in (enc.stdout or "").splitlines() if any(k in ln.lower() for k in ("nvenc", "qsv", "amf"))]
                body = "\n".join([
                    f"Đường dẫn: {resolved}",
                    f"Phiên bản: {(v.stdout or '').splitlines()[0] if v.stdout else 'Không xác định'}",
                    "",
                    "Hardware Decoders:",
                    (hw.stdout or "").strip(),
                    "",
                    "Hardware Encoders:",
                    "\n".join(hw_encs[:16]) or "Không phát hiện encoder phần cứng.",
                ])
            except Exception as exc:
                body = f"Lỗi khi kiểm tra FFmpeg: {exc}"
            self._async_result_sig.emit("Kiểm tra FFmpeg", body)

        threading.Thread(target=_bg, name="dm-check-ffmpeg", daemon=True).start()

    def _check_ai_engines_async(self) -> None:
        def _bg() -> None:
            lines = ["=== TRẠNG THÁI ENGINE AI THỰC TẾ ==="]
            try:
                import ctranslate2

                ct2_n = ctranslate2.get_cuda_device_count()
                lines.append(f"- Faster-Whisper (CTranslate2 {ctranslate2.__version__}): {'CUDA GPU' if ct2_n > 0 else 'CPU'} (devices={ct2_n})")
            except Exception as exc:
                lines.append(f"- Faster-Whisper: Không khả dụng ({exc})")
            try:
                import onnxruntime as ort

                lines.append(f"- ONNX Runtime ({ort.__version__}): {', '.join(ort.get_available_providers())}")
            except Exception as exc:
                lines.append(f"- ONNX Runtime: Không khả dụng ({exc})")
            try:
                import importlib.util

                has_torch = importlib.util.find_spec("torch") is not None
                lines.append(f"- PyTorch: {'Đã cài trên ổ đĩa (Lazy-load)' if has_torch else 'Chưa cài'}")
            except Exception:
                pass
            models_dir = self._data_root / "models"
            for label, rel in (
                ("Whisper STT", "stt_whisper"),
                ("Piper TTS", "tts_piper"),
                ("Kokoro / VieNeu", "tts_vieneu"),
                ("Audio Separation", "audio_sep"),
            ):
                p = models_dir / rel
                exists = p.is_dir() and any(p.iterdir())
                lines.append(f"- Thư mục {label}: {'Đã sẵn sàng' if exists else 'Chưa tải'}")
            self._async_result_sig.emit("Kiểm tra Engine AI", "\n".join(lines))

        threading.Thread(target=_bg, name="dm-check-ai", daemon=True).start()

    def _export_report(self) -> None:
        default_file = self._data_root / "logs" / f"dm_perf_report_{time.strftime('%Y%m%d_%H%M%S')}.json"
        path_str, _ = QFileDialog.getSaveFileName(
            self, "Xuất báo cáo chẩn đoán hiệu năng", str(default_file), "JSON (*.json)"
        )
        if not path_str:
            return
        saved = get_perf_profiler().export_diagnostic_report(Path(path_str))
        QMessageBox.information(self, "Xuất báo cáo thành công", f"Đã lưu báo cáo chẩn đoán (không chứa API key/mật khẩu) tại:\n{saved}")

    def _clean_unused_cache(self) -> None:
        removed = 0
        if self._on_clear_cache is not None:
            try:
                removed += int(self._on_clear_cache() or 0)
            except Exception:
                pass
        # Dọn cache tạm cũ (> 24h) trong data/cache/timeline mà không xóa tệp đang mở
        tl_cache = self._data_root / "data" / "cache" / "timeline"
        cutoff = time.time() - 86400
        if tl_cache.is_dir():
            for child in list(tl_cache.iterdir()):
                try:
                    if child.stat().st_mtime < cutoff:
                        if child.is_dir():
                            shutil.rmtree(child, ignore_errors=True)
                        else:
                            child.unlink(missing_ok=True)
                        removed += 1
                except Exception:
                    pass
        get_perf_profiler()._cache_last_scan_mono = 0.0
        self.refresh_metrics()
        QMessageBox.information(self, "Dọn cache hoàn tất", f"Đã dọn {removed} mục cache không còn sử dụng.")

    def _check_background_processes(self) -> None:
        procs = list_active_subprocesses()
        threads = [t.name for t in threading.enumerate()]
        lines = [
            f"Tổng luồng Python đang hoạt động: {len(threads)}",
            f"Tiến trình con (FFmpeg/FFprobe) do DM Tool quản lý: {len(procs)}",
        ]
        for sp in procs:
            lines.append(f"  - PID {sp['pid']} · {sp['label']} ({sp['age_sec']}s)")
        lines.append("")
        lines.append("Danh sách luồng:")
        for tn in threads[:25]:
            lines.append(f"  • {tn}")
        self._show_info_dialog("Kiểm tra tiến trình nền", "\n".join(lines))
