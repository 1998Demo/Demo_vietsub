from __future__ import annotations

from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QObject, Qt, QThread, Signal
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from connectors.browser.session_manager import SessionManager
from core.models import ConnectionStatus, ProviderSpec
from core.provider_setup import (
    PAID_PROVIDER_IDS,
    PROVIDER_BADGES,
    RECOMMENDED_OLLAMA_MODELS,
    ProviderSetupManager,
)
from providers.registry import ProviderNotImplementedError, ProviderRegistry


class _SetupWorker(QObject):
    """Worker chạy nền cho Thiết lập tự động, Kiểm tra kết nối, Cài thư viện và Tải/Cập nhật model."""

    progress = Signal(int, int, str)
    finished = Signal(bool, object, str)

    def __init__(self, fn: Callable[..., Any]) -> None:
        super().__init__()
        self._fn = fn

    def run(self) -> None:
        try:
            res = self._fn(lambda cur, tot, msg: self.progress.emit(cur, tot, msg))
            self.finished.emit(True, res, "")
        except Exception as exc:
            self.finished.emit(False, None, str(exc))


class ConnectionsView(QWidget):
    """Màn hình Kết nối Nhà cung cấp: Thiết lập tự động, Ollama Auto-Start, Tải/Cập nhật model & 6 trạng thái."""

    models_synced = Signal()

    def __init__(
        self,
        registry: ProviderRegistry,
        session_manager: SessionManager,
        on_connect_browser: Callable[[ProviderSpec], None],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.registry = registry
        self.session_manager = session_manager
        self.on_connect_browser = on_connect_browser
        self.setup_manager = ProviderSetupManager(registry, session_manager)

        self._active_badge_overrides: dict[str, str] = {}
        self._worker_thread: QThread | None = None
        self._worker: _SetupWorker | None = None
        self._busy: bool = False

        root = QVBoxLayout(self)
        root.setContentsMargins(14, 10, 14, 10)
        root.setSpacing(8)

        header = QHBoxLayout()
        header.addWidget(QLabel("<h2 style='margin:0;'>Kết nối Nhà cung cấp</h2>"))
        header.addStretch()
        self.lbl_summary = QLabel("Sẵn sàng kiểm tra & thiết lập kết nối.")
        self.lbl_summary.setStyleSheet("color: #A1A1AA; font-size: 12px;")
        header.addWidget(self.lbl_summary)
        root.addLayout(header)

        note = QLabel(
            "API Key lưu an toàn bằng <b>Windows Credential Manager (keyring)</b>, không ghi ra file hay log. "
            "Hệ thống không tự động sử dụng dịch vụ trả phí, tự khởi động Ollama (cổng 11434) khi cần và đồng bộ model sang Dịch thuật."
        )
        note.setWordWrap(True)
        note.setStyleSheet("color: #A1A1AA; font-size: 12px;")
        root.addWidget(note)

        # ===== THANH 7 NÚT CHỨC NĂNG CHÍNH =====
        bar_frame = QFrame()
        bar_frame.setProperty("class", "Card")
        bar_lay = QHBoxLayout(bar_frame)
        bar_lay.setContentsMargins(8, 6, 8, 6)
        bar_lay.setSpacing(6)

        self.btn_auto_setup = QPushButton("Thiết lập tự động")
        self.btn_auto_setup.setProperty("primary", True)
        self.btn_auto_setup.setToolTip("Quét thư viện thiếu, tự khởi động Ollama nếu đã cài và kiểm tra toàn bộ nhà cung cấp")
        self.btn_auto_setup.clicked.connect(self.run_auto_setup)

        self.btn_check_all = QPushButton("Kiểm tra tất cả kết nối")
        self.btn_check_all.setToolTip("Kiểm tra trạng thái thực tế của toàn bộ nhà cung cấp Dịch & TTS")
        self.btn_check_all.clicked.connect(self.run_check_all_connections)

        self.btn_install_missing = QPushButton("Cài đặt thành phần còn thiếu")
        self.btn_install_missing.setToolTip("Kiểm tra và cài đặt các thư viện Python còn thiếu cho môi trường hiện tại")
        self.btn_install_missing.clicked.connect(self.run_install_missing)

        self.btn_pull_model = QPushButton("Tải model")
        self.btn_pull_model.setToolTip("Tải model Ollama local (Q4_K_M 3B–7B tối ưu 4 GB VRAM, bỏ qua nếu đã có)")
        self.btn_pull_model.clicked.connect(lambda: self.open_ollama_model_dialog(force_update=False))

        self.btn_update_model = QPushButton("Cập nhật model")
        self.btn_update_model.setToolTip("Cập nhật phiên bản mới nhất cho model Ollama đã cài trên máy")
        self.btn_update_model.clicked.connect(lambda: self.open_ollama_model_dialog(force_update=True))

        self.btn_reconnect = QPushButton("Kết nối lại")
        self.btn_reconnect.setToolTip("Khởi động lại dịch vụ Ollama (11434) và kiểm tra kết nối lại các nguồn")
        self.btn_reconnect.clicked.connect(self.run_check_all_connections)

        self.btn_disconnect_all = QPushButton("Ngắt kết nối")
        self.btn_disconnect_all.setProperty("danger", True)
        self.btn_disconnect_all.setToolTip("Ngắt kết nối và xóa phiên đăng nhập của nhà cung cấp được chọn")
        self.btn_disconnect_all.clicked.connect(self.open_disconnect_dialog)

        self._toolbar_buttons = [
            self.btn_auto_setup,
            self.btn_check_all,
            self.btn_install_missing,
            self.btn_pull_model,
            self.btn_update_model,
            self.btn_reconnect,
            self.btn_disconnect_all,
        ]
        for b in self._toolbar_buttons:
            bar_lay.addWidget(b)
        bar_lay.addStretch()
        root.addWidget(bar_frame)

        # ===== THANH TIẾN TRÌNH & DUNG LƯỢNG TẢI NỀN (KHÔNG ĐƠ UI) =====
        prog_row = QHBoxLayout()
        self.lbl_op_status = QLabel("Trạng thái: Sẵn sàng.")
        self.lbl_op_status.setStyleSheet("font-size: 12px;")
        self.op_progress = QProgressBar()
        self.op_progress.setRange(0, 100)
        self.op_progress.setValue(0)
        self.op_progress.setFixedWidth(260)
        self.op_progress.setVisible(False)
        prog_row.addWidget(self.lbl_op_status, 1)
        prog_row.addWidget(self.op_progress)
        root.addLayout(prog_row)

        # ===== DANH SÁCH THẺ NHÀ CUNG CẤP =====
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        scroll.setStyleSheet("QScrollArea, QScrollArea > QWidget > QWidget { background: transparent; }")
        self.container = QWidget()
        self.cards_layout = QVBoxLayout(self.container)
        self.cards_layout.setSpacing(8)
        scroll.setWidget(self.container)
        root.addWidget(scroll, 1)

        self.refresh_cards()

    # ------------------------------------------------------------------
    # Trợ giúp chạy tác vụ nền QThread (không treo giao diện)
    # ------------------------------------------------------------------
    def _set_busy(self, busy: bool, status_text: str = "") -> None:
        self._busy = busy
        for b in self._toolbar_buttons:
            b.setEnabled(not busy)
        self.op_progress.setVisible(busy)
        if busy:
            self.op_progress.setValue(0)
        if status_text:
            self.lbl_op_status.setText(status_text)

    def _run_background(
        self,
        title: str,
        fn: Callable[[Callable[[int, int, str], None]], Any],
        on_done: Callable[[bool, Any, str], None],
        badge_override_ids: dict[str, str] | None = None,
    ) -> None:
        if self._busy:
            QMessageBox.information(self, "Đang xử lý", "Đang có một tác vụ thiết lập/tải xuống chạy nền. Vui lòng đợi hoàn tất.")
            return

        if badge_override_ids:
            self._active_badge_overrides.update(badge_override_ids)
            self.refresh_cards()

        self._set_busy(True, title)
        th = QThread(self)
        worker = _SetupWorker(fn)
        worker.moveToThread(th)
        th.started.connect(worker.run)

        def _on_prog(cur: int, tot: int, msg: str) -> None:
            pct = int(round((cur / tot) * 100)) if tot > 0 else 0
            self.op_progress.setValue(max(0, min(100, pct)))
            self.lbl_op_status.setText(msg)

        def _on_fin(ok: bool, res: Any, err: str) -> None:
            if badge_override_ids:
                for k in badge_override_ids:
                    self._active_badge_overrides.pop(k, None)
            self._set_busy(False, "Hoàn tất." if ok else f"Lỗi: {err}")
            th.quit()
            worker.deleteLater()
            th.deleteLater()
            self._worker_thread = None
            self._worker = None
            on_done(ok, res, err)
            self.refresh_cards()
            self.models_synced.emit()

        worker.progress.connect(_on_prog)
        worker.finished.connect(_on_fin)
        self._worker_thread = th
        self._worker = worker
        th.start()

    # ------------------------------------------------------------------
    # Các nút chức năng chính trên thanh công cụ
    # ------------------------------------------------------------------
    def run_auto_setup(self) -> None:
        overrides = {
            s.id: "setting_up"
            for s in (list(self.registry.list_specs(kind="translate")) + list(self.registry.list_specs(kind="tts")))
            if s.implemented
        }

        def _work(progress_cb):
            return self.setup_manager.auto_setup(install_missing=True, on_progress=progress_cb)

        def _done(ok: bool, report: Any, err: str) -> None:
            if not ok:
                QMessageBox.warning(self, "Lỗi thiết lập tự động", err)
                return
            ready = sum(1 for d in report.diagnostics.values() if d.badge_key == "ready")
            total = len(report.diagnostics)
            ollama_txt = (
                f"Đã bật ({len(report.ollama_models)} model)"
                if report.ollama_running
                else ("Đã cài nhưng chưa phản hồi" if report.ollama_installed else "Chưa cài đặt")
            )
            self.lbl_summary.setText(f"🟢 {ready}/{total} sẵn sàng · Ollama: {ollama_txt}")
            self.lbl_op_status.setText(f"Thiết lập tự động hoàn tất: {ready}/{total} nhà cung cấp sẵn sàng.")

        self._run_background("🟡 Đang thiết lập tự động...", _work, _done, badge_override_ids=overrides)

    def run_check_all_connections(self) -> None:
        overrides = {
            s.id: "setting_up"
            for s in (list(self.registry.list_specs(kind="translate")) + list(self.registry.list_specs(kind="tts")))
            if s.implemented
        }

        def _work(progress_cb):
            return self.setup_manager.check_all_connections(auto_start_ollama=True, on_progress=progress_cb)

        def _done(ok: bool, report: Any, err: str) -> None:
            if not ok:
                QMessageBox.warning(self, "Lỗi kiểm tra kết nối", err)
                return
            ready = sum(1 for d in report.diagnostics.values() if d.badge_key == "ready")
            total = len(report.diagnostics)
            self.lbl_summary.setText(f"🟢 {ready}/{total} sẵn sàng · Model Ollama: {len(report.ollama_models)}")
            self.lbl_op_status.setText(f"Đã kiểm tra xong {total} nhà cung cấp ({ready} sẵn sàng dịch).")

        self._run_background("🟡 Đang kiểm tra tất cả kết nối...", _work, _done, badge_override_ids=overrides)

    def run_install_missing(self) -> None:
        missing = self.setup_manager.find_missing_packages()
        if not missing:
            QMessageBox.information(self, "Đầy đủ thành phần", "Tất cả thư viện Python cốt lõi đã được cài đặt đầy đủ.")
            return
        ans = QMessageBox.question(
            self,
            "Cài đặt thành phần còn thiếu",
            f"Phát hiện {len(missing)} thư viện còn thiếu:\n• " + "\n• ".join(missing) + "\n\nBạn có muốn cài đặt tự động ngay không?",
        )
        if ans != QMessageBox.StandardButton.Yes:
            return

        def _work(progress_cb):
            return self.setup_manager.install_missing_components(missing, on_progress=progress_cb)

        def _done(ok: bool, res: Any, err: str) -> None:
            if not ok:
                QMessageBox.warning(self, "Lỗi cài đặt", err)
                return
            succ, msg = res
            if succ:
                QMessageBox.information(self, "Cài đặt thành công", msg)
            else:
                QMessageBox.warning(self, "Cài đặt có lỗi", msg)

        self._run_background("🟡 Đang cài đặt thành phần còn thiếu...", _work, _done)

    def open_ollama_model_dialog(self, force_update: bool = False) -> None:
        if force_update:
            installed = [str(m.get("name", "")) for m in self.setup_manager.list_ollama_installed_models() if m.get("name")]
            if not installed:
                QMessageBox.information(
                    self,
                    "Chưa có model để cập nhật",
                    "Không tìm thấy model Ollama nào đang cài trên máy (hoặc Ollama chưa chạy). Hãy bấm 'Tải model' trước.",
                )
                return
            items = installed
            title = "Cập nhật model Ollama"
            prompt = "Chọn model đã cài muốn cập nhật bản mới nhất:"
        else:
            items = [f"{mid} — {desc}" for mid, desc in RECOMMENDED_OLLAMA_MODELS]
            title = "Tải model Ollama (Local 4 GB VRAM)"
            prompt = "Chọn hoặc nhập tên model Ollama muốn tải xuống (model đã có sẽ tự động bỏ qua):"

        chosen, ok = QInputDialog.getItem(self, title, prompt, items, 0, True)
        if not ok or not chosen.strip():
            return
        model_name = chosen.split("—")[0].strip()

        def _work(progress_cb):
            return self.setup_manager.pull_ollama_model(
                model_name,
                force_update=force_update,
                on_progress=progress_cb,
            )

        def _done(ok_run: bool, res: Any, err: str) -> None:
            if not ok_run:
                QMessageBox.warning(self, "Lỗi tải model", err)
                return
            succ, msg = res
            if succ:
                # Tự động kiểm tra lại Ollama để cập nhật trạng thái Sẵn sàng & đồng bộ sang Dịch thuật
                spec = next((s for s in self.registry.list_specs(kind="translate") if s.id == "ollama"), None)
                if spec is not None:
                    self.setup_manager.check_single_provider(spec, auto_start_ollama=False)
                QMessageBox.information(self, "Hoàn tất model Ollama", msg)
            else:
                QMessageBox.warning(self, "Không thể tải model", msg)

        lbl = f"🔵 Đang {'cập nhật' if force_update else 'tải xuống'} model {model_name}..."
        self._run_background(lbl, _work, _done, badge_override_ids={"ollama": "downloading"})

    def open_disconnect_dialog(self) -> None:
        specs = [
            s
            for s in (list(self.registry.list_specs(kind="translate")) + list(self.registry.list_specs(kind="tts")))
            if s.auth_type in ("api_key", "browser_session")
        ]
        if not specs:
            return
        names = [f"{s.name} ({s.id})" for s in specs]
        chosen, ok = QInputDialog.getItem(
            self,
            "Ngắt kết nối nhà cung cấp",
            "Chọn nhà cung cấp muốn ngắt kết nối và xóa API key / phiên trình duyệt:",
            names,
            0,
            False,
        )
        if not ok or not chosen:
            return
        idx = names.index(chosen)
        self._disconnect_provider(specs[idx])

    # ------------------------------------------------------------------
    # Hiển thị danh sách thẻ nhà cung cấp với 6 trạng thái chuẩn
    # ------------------------------------------------------------------
    def refresh_cards(self) -> None:
        while self.cards_layout.count():
            item = self.cards_layout.takeAt(0)
            w = item.widget()
            if w:
                w.deleteLater()

        self.cards_layout.addWidget(QLabel("<h3>Nguồn Dịch thuật</h3>"))
        for spec in self.registry.list_specs(kind="translate"):
            self.cards_layout.addWidget(self._build_card(spec))

        self.cards_layout.addWidget(QLabel("<h3>Nguồn Lồng tiếng TTS</h3>"))
        for spec in self.registry.list_specs(kind="tts"):
            self.cards_layout.addWidget(self._build_card(spec))

        self.cards_layout.addStretch()

    def _badge_for_spec(self, spec: ProviderSpec, status: ConnectionStatus, msg: str) -> tuple[str, str]:
        override = self._active_badge_overrides.get(spec.id)
        if override and override in PROVIDER_BADGES:
            return PROVIDER_BADGES[override]
        key = self.setup_manager.classify_provider_badge(spec, status, msg)
        return PROVIDER_BADGES.get(key, PROVIDER_BADGES["error"])

    def _build_card(self, spec: ProviderSpec) -> QFrame:
        card = QFrame()
        card.setProperty("class", "Card")
        card.setObjectName("ProviderCard")

        row = QHBoxLayout(card)
        row.setContentsMargins(10, 8, 10, 8)
        info_col = QVBoxLayout()
        info_col.setSpacing(2)

        status, msg = self.session_manager.get_status(spec)
        badge_text, badge_color = self._badge_for_spec(spec, status, msg)
        paid_tag = (
            " &nbsp;<span style='color:#f59e0b; font-size:11px;'>[Trả phí · Thủ công]</span>"
            if spec.id in PAID_PROVIDER_IDS
            else ""
        )

        title = QLabel(
            f"<b>{spec.name}</b>{paid_tag} &nbsp; "
            f"<span style='color:{badge_color}; font-weight:600;'>{badge_text}</span>"
        )
        desc = QLabel(spec.description + (f" — <i>{msg}</i>" if msg else ""))
        desc.setWordWrap(True)
        desc.setStyleSheet("color: #A1A1AA; font-size: 12px;")
        info_col.addWidget(title)
        info_col.addWidget(desc)
        row.addLayout(info_col, 1)

        actions = QHBoxLayout()
        actions.setSpacing(5)
        if spec.auth_type == "api_key":
            if spec.api_key_url:
                btn_open_chrome = QPushButton("Lấy API Key")
                btn_open_chrome.clicked.connect(lambda _=False, s=spec: self.on_connect_browser(s))
                actions.addWidget(btn_open_chrome)
            btn_key = QPushButton("Nhập API key")
            btn_key.clicked.connect(lambda _=False, s=spec: self._enter_api_key(s))
            actions.addWidget(btn_key)
        elif spec.auth_type == "browser_session":
            btn_conn = QPushButton("Kết nối (Chrome)")
            btn_conn.clicked.connect(lambda _=False, s=spec: self.on_connect_browser(s))
            actions.addWidget(btn_conn)
        elif spec.id == "ollama":
            btn_dl = QPushButton("Tải model")
            btn_dl.clicked.connect(lambda: self.open_ollama_model_dialog(force_update=False))
            btn_up = QPushButton("Cập nhật")
            btn_up.clicked.connect(lambda: self.open_ollama_model_dialog(force_update=True))
            actions.addWidget(btn_dl)
            actions.addWidget(btn_up)

        btn_reconn = QPushButton("Kết nối lại")
        btn_reconn.setEnabled(spec.implemented)
        btn_reconn.clicked.connect(lambda _=False, s=spec: self._test_provider(s))
        actions.addWidget(btn_reconn)

        if spec.auth_type in ("api_key", "browser_session"):
            btn_disc = QPushButton("Ngắt kết nối")
            btn_disc.setProperty("danger", True)
            btn_disc.clicked.connect(lambda _=False, s=spec: self._disconnect_provider(s))
            actions.addWidget(btn_disc)

        row.addLayout(actions)
        return card

    def _enter_api_key(self, spec: ProviderSpec) -> None:
        key, ok = QInputDialog.getText(
            self,
            f"Nhập API key — {spec.name}",
            "Dán API key của bạn (được lưu an toàn bằng Windows Credential Manager, không ghi ra file):",
            QLineEdit.EchoMode.Password,
        )
        if ok:
            self.session_manager.save_api_key(spec.id, key)
            if key.strip():
                self.session_manager.set_status(spec.id, ConnectionStatus.DISCONNECTED, "Đã lưu key vào Credential Manager, bấm Kết nối lại để xác minh.")
            self.refresh_cards()

    def _test_provider(self, spec: ProviderSpec) -> None:
        def _work(_progress_cb):
            return self.setup_manager.check_single_provider(spec, auto_start_ollama=True)

        def _done(ok: bool, diag: Any, err: str) -> None:
            if not ok:
                QMessageBox.warning(self, f"Lỗi kiểm tra — {spec.name}", err)
                return
            badge_text, _ = PROVIDER_BADGES.get(diag.badge_key, PROVIDER_BADGES["error"])
            if diag.badge_key == "ready":
                QMessageBox.information(self, f"{spec.name} — {badge_text}", diag.message)
            else:
                QMessageBox.warning(self, f"{spec.name} — {badge_text}", diag.message)

        self._run_background(
            f"🟡 Đang kiểm tra kết nối {spec.name}...",
            _work,
            _done,
            badge_override_ids={spec.id: "setting_up"},
        )

    def _disconnect_provider(self, spec: ProviderSpec) -> None:
        self.session_manager.disconnect(spec.id, wipe_profile=True)
        self.refresh_cards()
        self.models_synced.emit()
