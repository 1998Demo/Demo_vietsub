from __future__ import annotations

import webbrowser
from collections.abc import Callable

from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from connectors.browser.session_manager import SessionManager
from core.models import ConnectionStatus, ProviderSpec
from providers.registry import ProviderNotImplementedError, ProviderRegistry


class ConnectionsView(QWidget):
    """Màn hình Kết nối: mỗi nhà cung cấp là một thẻ với trạng thái và nút thao tác."""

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

        root = QVBoxLayout(self)
        root.addWidget(QLabel("<h2>Kết nối Nhà cung cấp</h2>"))
        note = QLabel(
            "API key được lưu an toàn bằng <b>Windows Credential Manager (keyring)</b>, không ghi ra tệp hay log. "
            "Nút <b>Kết nối</b> mở Google Chrome thật với profile cô lập riêng trong thư mục dữ liệu ứng dụng — "
            "người dùng tự đăng nhập, ứng dụng không đọc/lưu mật khẩu và không vượt CAPTCHA/2FA."
        )
        note.setWordWrap(True)
        root.addWidget(note)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        self.container = QWidget()
        self.cards_layout = QVBoxLayout(self.container)
        self.cards_layout.setSpacing(10)
        scroll.setWidget(self.container)
        root.addWidget(scroll, 1)

        self.refresh_cards()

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

    def _build_card(self, spec: ProviderSpec) -> QFrame:
        card = QFrame()
        card.setProperty("class", "Card")
        card.setObjectName("ProviderCard")
        card.setFrameShape(QFrame.Shape.StyledPanel)
        card.setStyleSheet("QFrame#ProviderCard { border: 1px solid #323949; border-radius: 8px; padding: 8px; }")

        row = QHBoxLayout(card)
        info_col = QVBoxLayout()
        status, msg = self.session_manager.get_status(spec)
        status_color = {
            ConnectionStatus.CONNECTED: "#22c55e",
            ConnectionStatus.DISCONNECTED: "#94a3b8",
            ConnectionStatus.EXPIRED: "#f59e0b",
            ConnectionStatus.ERROR: "#ef4444",
            ConnectionStatus.UNIMPLEMENTED: "#64748b",
        }.get(status, "#94a3b8")

        title = QLabel(
            f"<b>{spec.name}</b> &nbsp; "
            f"<span style='color:{status_color}; font-weight:600;'>● {status.value.upper()}</span>"
        )
        desc = QLabel(spec.description + (f" — <i>{msg}</i>" if msg else ""))
        desc.setWordWrap(True)
        info_col.addWidget(title)
        info_col.addWidget(desc)
        row.addLayout(info_col, 1)

        actions = QHBoxLayout()
        if spec.auth_type == "api_key":
            if spec.api_key_url:
                btn_open_chrome = QPushButton("Kết nối (Chrome tạo key)")
                btn_open_chrome.clicked.connect(lambda _=False, s=spec: self.on_connect_browser(s))
                actions.addWidget(btn_open_chrome)
            btn_key = QPushButton("Nhập API key")
            btn_key.clicked.connect(lambda _=False, s=spec: self._enter_api_key(s))
            actions.addWidget(btn_key)
        elif spec.auth_type == "browser_session":
            btn_conn = QPushButton("Kết nối (Chrome cô lập)")
            btn_conn.clicked.connect(lambda _=False, s=spec: self.on_connect_browser(s))
            actions.addWidget(btn_conn)

        btn_test = QPushButton("Kiểm tra")
        btn_test.setEnabled(spec.implemented)
        btn_test.clicked.connect(lambda _=False, s=spec: self._test_provider(s))
        actions.addWidget(btn_test)

        if spec.auth_type in ("api_key", "browser_session"):
            btn_disc = QPushButton("Ngắt kết nối / Xóa phiên")
            btn_disc.setProperty("danger", True)
            btn_disc.clicked.connect(lambda _=False, s=spec: self._disconnect_provider(s))
            actions.addWidget(btn_disc)

        row.addLayout(actions)
        return card

    def _enter_api_key(self, spec: ProviderSpec) -> None:
        key, ok = QInputDialog.getText(
            self,
            f"Nhập API key — {spec.name}",
            "Dán API key của bạn (được lưu vào Windows Credential Manager, không ghi ra file):",
            QLineEdit.EchoMode.Password,
        )
        if ok:
            self.session_manager.save_api_key(spec.id, key)
            if key.strip():
                self.session_manager.set_status(spec.id, ConnectionStatus.DISCONNECTED, "Đã lưu key, bấm Kiểm tra.")
            self.refresh_cards()

    def _test_provider(self, spec: ProviderSpec) -> None:
        try:
            if spec.kind == "translate":
                prov = self.registry.get_translate_provider(spec.id)
            else:
                prov = self.registry.get_tts_provider(spec.id)
            res = prov.check_connection()
            self.session_manager.set_status(spec.id, res.status, res.message)
            QMessageBox.information(self, f"Kết quả kiểm tra — {spec.name}", res.message)
        except ProviderNotImplementedError as exc:
            QMessageBox.information(self, spec.name, str(exc))
        except Exception as exc:
            self.session_manager.set_status(spec.id, ConnectionStatus.ERROR, str(exc))
            QMessageBox.warning(self, f"Lỗi kiểm tra — {spec.name}", str(exc))
        self.refresh_cards()

    def _disconnect_provider(self, spec: ProviderSpec) -> None:
        self.session_manager.disconnect(spec.id, wipe_profile=True)
        self.refresh_cards()
