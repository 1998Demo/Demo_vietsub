from __future__ import annotations

import os
import shutil
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from core.mdx_model_manager import MDXModelConfigManager, ResolvedModelRecord
from core.vr_model_manager import VRModelConfigManager
from ui.icons import make_svg_icon
from ui.theme import apply_dark_table_theme, get_theme_manager

FILTER_OPTIONS: list[tuple[str, str]] = [
    ("all", "Tất cả model"),
    ("recommended", "Model đề xuất"),
    ("installed", "Model đã cài đặt"),
    ("not_installed", "Model chưa tải"),
    ("arch_vr", "VR Architecture"),
    ("arch_mdx", "MDX-Net"),
    ("arch_mdx23c", "MDX23C"),
    ("arch_roformer", "RoFormer"),
    ("arch_demucs", "Demucs"),
    ("arch_bandit", "Bandit"),
    ("denoise", "Lọc nhiễu"),
    ("dereverb", "Khử vang"),
    ("cinematic_dialogue", "Tách giọng phim"),
    ("incompatible", "Model không tương thích"),
]


class AIModelCenterDialog(QDialog):
    """DEMO98 AI MODEL CENTER — Hợp nhất mdx_model_data.json + vr_model_data.json, Hash UVR5 & YAML/ModelParam."""

    def __init__(self, models_root: Path, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.manager = MDXModelConfigManager(models_root=models_root)
        self.vr_manager = VRModelConfigManager(models_root=models_root)
        self.selected_model_name: str = ""
        self._all_records: list[ResolvedModelRecord] = []
        self._visible_records: list[ResolvedModelRecord] = []

        self.setWindowTitle("DEMO98 AI MODEL CENTER — VR · MDX · RoFormer · Demucs · Bandit")
        self.resize(1160, 640)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(10)

        # Header + Thống kê metadata thật
        top = QHBoxLayout()
        self.lbl_stats = QLabel("")
        self.lbl_stats.setStyleSheet("font-size: 13px; color: #FFFFFF; font-weight: 600;")
        top.addWidget(self.lbl_stats, 1)

        top.addWidget(QLabel("Bộ lọc:"))
        self.cmb_filter = QComboBox()
        for code, lbl in FILTER_OPTIONS:
            self.cmb_filter.addItem(lbl, code)
        self.cmb_filter.currentIndexChanged.connect(self._apply_filter)
        top.addWidget(self.cmb_filter)

        self.edt_search = QLineEdit()
        self.edt_search.setPlaceholderText("Tìm theo tên model, kiến trúc, YAML...")
        self.edt_search.setFixedWidth(220)
        self.edt_search.textChanged.connect(self._apply_filter)
        top.addWidget(self.edt_search)
        lay.addLayout(top)

        # Thanh nút chức năng
        bar = QHBoxLayout()
        bar.setSpacing(6)
        btn_import_json = QPushButton(" Nạp mdx_model_data.json...")
        btn_import_json.setProperty("primary", True)
        btn_import_json.setIcon(make_svg_icon("folder_open", "#FFFFFF", 15))
        btn_import_json.clicked.connect(self._import_mdx_json)

        btn_import_vr = QPushButton(" Nạp vr_model_data.json...")
        btn_import_vr.setIcon(make_svg_icon("folder_open", "#E4E4E7", 15))
        btn_import_vr.clicked.connect(self._import_vr_json)

        btn_import_model = QPushButton(" Nhập model từ máy tính...")
        btn_import_model.setIcon(make_svg_icon("plus", "#E4E4E7", 15))
        btn_import_model.clicked.connect(self._import_model_file)

        btn_scan = QPushButton(" Quét thư mục model")
        btn_scan.setIcon(make_svg_icon("refresh_cw", "#E4E4E7", 15))
        btn_scan.clicked.connect(self.refresh_records)

        btn_manual = QPushButton(" Bổ sung cấu hình thủ công")
        btn_manual.setIcon(make_svg_icon("settings", "#E4E4E7", 15))
        btn_manual.clicked.connect(self._edit_manual_config)

        btn_open = QPushButton(" Mở thư mục model")
        btn_open.setIcon(make_svg_icon("folder_open", "#E4E4E7", 15))
        btn_open.clicked.connect(self._open_models_dir)

        for b in (btn_import_json, btn_import_vr, btn_import_model, btn_scan, btn_manual, btn_open):
            b.setFixedHeight(34)
            bar.addWidget(b)
        bar.addStretch(1)
        lay.addLayout(bar)

        # Bảng AI MODEL CENTER
        self.table = QTableWidget(0, 10)
        self.table.setHorizontalHeaderLabels([
            "Tên model",
            "Kiến trúc",
            "Loại âm thanh",
            "Model ID",
            "File cấu hình",
            "Dung lượng",
            "Cài đặt",
            "CPU/GPU",
            "Trạng thái kiểm tra",
            "Ghi chú",
        ])
        self.table.setAlternatingRowColors(True)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.verticalHeader().setVisible(False)
        self.table.setColumnWidth(0, 200)
        self.table.setColumnWidth(1, 105)
        self.table.setColumnWidth(2, 100)
        self.table.setColumnWidth(3, 95)
        self.table.setColumnWidth(4, 150)
        self.table.setColumnWidth(5, 75)
        self.table.setColumnWidth(6, 85)
        self.table.setColumnWidth(7, 95)
        self.table.setColumnWidth(8, 130)
        apply_dark_table_theme(self.table, get_theme_manager().tokens())
        lay.addWidget(self.table, 1)

        # Footer
        bot = QHBoxLayout()
        btn_use = QPushButton(" Đặt làm mặc định / Sử dụng")
        btn_use.setProperty("primary", True)
        btn_use.setIcon(make_svg_icon("check", "#FFFFFF", 15))
        btn_use.setFixedHeight(34)
        btn_use.clicked.connect(self._select_default)

        btn_close = QPushButton("Đóng")
        btn_close.setFixedHeight(34)
        btn_close.clicked.connect(self.reject)
        bot.addStretch(1)
        bot.addWidget(btn_use)
        bot.addWidget(btn_close)
        lay.addLayout(bot)

        self.refresh_records()

    def refresh_records(self) -> None:
        stats = self.manager.get_metadata_stats()
        vr_stats = self.vr_manager.get_stats()
        self._all_records = self.manager.build_model_center_records() + self.vr_manager.build_vr_records()
        ready_cnt = sum(1 for r in self._all_records if r.compat_status == "ready")
        self.lbl_stats.setText(
            f"DEMO98 AI MODEL CENTER · MDX: {stats['total_records']} ({stats['direct_mdx_count']} trực tiếp · {stats['yaml_ref_count']} YAML) "
            f"| VR: {vr_stats['total_vr_records']} ({vr_stats['unique_vr_params']} modelparams) "
            f"| Sẵn sàng: {ready_cnt}"
        )
        self._apply_filter()

    def _apply_filter(self) -> None:
        fcode = str(self.cmb_filter.currentData() or "all")
        q = self.edt_search.text().strip().lower()
        out: list[ResolvedModelRecord] = []
        for r in self._all_records:
            arch_l = r.architecture.lower()
            if fcode == "recommended" and r.compat_status != "ready":
                continue
            elif fcode == "installed" and r.install_status != "installed":
                continue
            elif fcode == "not_installed" and r.install_status != "not_installed":
                continue
            elif fcode == "arch_vr" and "vr" not in arch_l:
                continue
            elif fcode == "arch_mdx" and arch_l != "mdx-net":
                continue
            elif fcode == "arch_mdx23c" and "mdx23c" not in arch_l:
                continue
            elif fcode == "arch_roformer" and "roformer" not in arch_l:
                continue
            elif fcode == "arch_demucs" and "demucs" not in arch_l:
                continue
            elif fcode == "arch_bandit" and "bandit" not in arch_l:
                continue
            elif fcode == "incompatible" and r.compat_status not in ("incompatible", "missing_yaml", "unconfigured"):
                continue
            elif fcode in ("denoise", "dereverb", "cinematic_dialogue"):
                if r.role_category != fcode:
                    continue
            if q and q not in f"{r.name} {r.architecture} {r.primary_stem} {r.config_yaml} {r.model_id}".lower():
                continue
            out.append(r)

        self._visible_records = out
        self.table.setRowCount(0)
        for r in out:
            row = self.table.rowCount()
            self.table.insertRow(row)
            vals = (
                r.name,
                r.architecture,
                r.primary_stem,
                r.model_id,
                r.config_yaml,
                f"{r.size_mb:.1f} MB" if r.size_mb > 0 else "—",
                "Đã cài đặt" if r.install_status == "installed" else "Chưa cài",
                r.device_support,
                r.compat_label,
                r.note,
            )
            for c, v in enumerate(vals):
                it = QTableWidgetItem(str(v))
                it.setFlags(it.flags() & ~Qt.ItemFlag.ItemIsEditable)
                self.table.setItem(row, c, it)

    def _import_mdx_json(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Chọn file mdx_model_data.json", "", "JSON (*.json)")
        if not path:
            return
        try:
            stats = self.manager.import_mdx_model_data_json(Path(path))
            self.refresh_records()
            QMessageBox.information(
                self,
                "Đã nạp mdx_model_data.json",
                f"Đã đọc {stats['total_records']} bản ghi metadata:\n"
                f"• {stats['direct_mdx_count']} cấu hình MDX trực tiếp\n"
                f"• {stats['yaml_ref_count']} cấu hình tham chiếu YAML ({stats['unique_yaml_count']} file YAML khác nhau)",
            )
        except Exception as exc:
            QMessageBox.warning(self, "Lỗi đọc mdx_model_data.json", str(exc))

    def _import_vr_json(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Chọn file vr_model_data.json", "", "JSON (*.json)")
        if not path:
            return
        try:
            st = self.vr_manager.import_vr_model_data_json(Path(path))
            self.refresh_records()
            QMessageBox.information(
                self,
                "Đã nạp vr_model_data.json",
                f"Đã đọc {st['total_vr_records']} cấu hình VR Architecture:\n"
                f"• {st['unique_vr_params']} bộ vr_model_param\n"
                f"• {st['unique_primary_stems']} loại primary_stem",
            )
        except Exception as exc:
            QMessageBox.warning(self, "Lỗi đọc vr_model_data.json", str(exc))

    def _import_model_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Chọn file trọng số model AI",
            "",
            "AI Model (*.onnx *.ckpt *.pth *.th *.safetensors)",
        )
        if not path:
            return
        src = Path(path)
        mhash, meta, msg = self.manager.resolve_file_metadata(src)
        dest_sub = "MDX-Net" if src.suffix.lower() == ".onnx" else (meta.architecture.split()[0] if meta else "MDX23C")
        dest_dir = self.manager.models_root / dest_sub
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest = dest_dir / src.name
        if src.resolve() != dest.resolve():
            shutil.copy2(src, dest)
        self.refresh_records()

        if meta is None:
            QMessageBox.warning(
                self,
                "Chưa có cấu hình tương thích",
                f"Chưa tìm thấy cấu hình tương thích cho model này.\n"
                f"Mã nhận diện UVR5: {mhash}\n\n"
                "Hãy chọn model vừa nhập trong bảng và bấm 'Bổ sung cấu hình thủ công'.",
            )
        else:
            QMessageBox.information(
                self,
                "Nhận diện model thành công",
                f"Model: {src.name}\nKiến trúc: {meta.architecture} · Primary Stem: {meta.primary_stem}\n{msg}",
            )

    def _edit_manual_config(self) -> None:
        row = self.table.currentRow()
        if not (0 <= row < len(self._visible_records)):
            QMessageBox.information(self, "Chưa chọn model", "Hãy chọn một model trong bảng để bổ sung cấu hình thủ công.")
            return
        rec = self._visible_records[row]
        if rec.local_path is None:
            QMessageBox.information(self, "Model chưa có trên đĩa", "Chỉ bổ sung cấu hình thủ công cho file model đã có trên đĩa.")
            return
        mhash, _, _ = self.manager.resolve_file_metadata(rec.local_path)

        dlg = QDialog(self)
        dlg.setWindowTitle(f"Bổ sung cấu hình thủ công — {rec.name}")
        fl = QFormLayout(dlg)
        sp_fft = QSpinBox()
        sp_fft.setRange(1024, 32768)
        sp_fft.setValue(6144)
        sp_f = QSpinBox()
        sp_f.setRange(512, 8192)
        sp_f.setValue(3072)
        sp_t = QSpinBox()
        sp_t.setRange(6, 12)
        sp_t.setValue(8)
        sp_comp = QDoubleSpinBox()
        sp_comp.setRange(0.5, 2.0)
        sp_comp.setDecimals(3)
        sp_comp.setValue(1.035)
        cmb_stem = QComboBox()
        for s in ("Vocals", "Instrumental", "Dialogue", "Reverb", "No Crowd"):
            cmb_stem.addItem(s)

        fl.addRow("Model Hash (UVR5):", QLabel(mhash))
        fl.addRow("mdx_n_fft_scale_set:", sp_fft)
        fl.addRow("mdx_dim_f_set:", sp_f)
        fl.addRow("mdx_dim_t_set (lũy thừa 2):", sp_t)
        fl.addRow("compensate:", sp_comp)
        fl.addRow("primary_stem:", cmb_stem)
        btns = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        btns.accepted.connect(dlg.accept)
        btns.rejected.connect(dlg.reject)
        fl.addRow(btns)

        if dlg.exec() == QDialog.DialogCode.Accepted:
            self.manager.save_user_custom_config(
                mhash,
                {
                    "display_name": rec.name,
                    "mdx_n_fft_scale_set": int(sp_fft.value()),
                    "mdx_dim_f_set": int(sp_f.value()),
                    "mdx_dim_t_set": int(sp_t.value()),
                    "compensate": float(sp_comp.value()),
                    "primary_stem": cmb_stem.currentText(),
                },
            )
            self.refresh_records()

    def _open_models_dir(self) -> None:
        self.manager.models_root.mkdir(parents=True, exist_ok=True)
        if hasattr(os, "startfile"):
            os.startfile(str(self.manager.models_root))  # type: ignore[attr-defined]

    def _select_default(self) -> None:
        row = self.table.currentRow()
        if not (0 <= row < len(self._visible_records)):
            return
        rec = self._visible_records[row]
        if rec.compat_status != "ready":
            QMessageBox.warning(
                self,
                "Model chưa sẵn sàng",
                f"Model '{rec.name}' hiện đang ở trạng thái: {rec.compat_label}.\n"
                "Không thể đặt làm mặc định khi model chưa sẵn sàng chạy inference.",
            )
            return
        self.selected_model_name = rec.name
        self.accept()
