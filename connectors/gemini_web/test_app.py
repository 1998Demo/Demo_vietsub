from __future__ import annotations

import base64
import mimetypes
import sys
import threading
from pathlib import Path
from typing import Any

import httpx
from PySide6.QtCore import QObject, Qt, QThread, QTimer, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

API_BASE = "http://127.0.0.1:2052"

TARGET_LANGUAGES = [
    "Tiếng Việt",
    "Tiếng Anh",
    "Tiếng Trung (Giản thể)",
    "Tiếng Nhật",
    "Tiếng Hàn",
]

DARK_QSS = """
QMainWindow, QWidget {
    background-color: #101012;
    color: #F5F5F5;
    font-family: 'Segoe UI', 'Inter';
    font-size: 13px;
}
QPlainTextEdit, QComboBox {
    background-color: #171719;
    border: 1px solid #343438;
    border-radius: 8px;
    padding: 8px;
    color: #F5F5F5;
}
QPlainTextEdit:focus, QComboBox:focus {
    border-color: #FF1744;
}
QPushButton {
    background-color: #242428;
    border: 1px solid #343438;
    border-radius: 8px;
    padding: 6px 14px;
    color: #F5F5F5;
    font-weight: 600;
}
QPushButton:hover {
    background-color: #2e2e34;
    border-color: #FF405F;
}
QPushButton#PrimaryBtn {
    background-color: #FF1744;
    border: none;
    color: #FFFFFF;
}
QPushButton#PrimaryBtn:hover {
    background-color: #FF405F;
}
QPushButton#PrimaryBtn:disabled {
    background-color: #52232c;
    color: #a1a1aa;
}
"""


class _ApiWorker(QObject):
    finished = Signal(object)
    failed = Signal(str)

    def __init__(self, method: str, url: str, payload: dict[str, Any] | None = None, timeout: float = 110.0) -> None:
        super().__init__()
        self._method = method
        self._url = url
        self._payload = payload
        self._timeout = timeout

    def run(self) -> None:
        try:
            with httpx.Client(timeout=self._timeout) as cli:
                if self._method == "GET":
                    resp = cli.get(self._url)
                else:
                    resp = cli.post(self._url, json=self._payload or {})
                if resp.status_code >= 400:
                    try:
                        detail = resp.json().get("detail", resp.text)
                    except Exception:
                        detail = resp.text
                    self.failed.emit(f"HTTP {resp.status_code}: {detail}")
                    return
                self.finished.emit(resp.json())
        except Exception as exc:
            self.failed.emit(str(exc))


def _ensure_local_server_running() -> bool:
    """Tự động khởi chạy Local FastAPI server trên luồng nền an toàn cho pythonw.exe."""
    global API_BASE
    from connectors.gemini_web.server import get_active_base_url, start_background_server

    ok = start_background_server()
    API_BASE = get_active_base_url()
    return ok


class GeminiBridgeTestWindow(QMainWindow):
    """Giao diện test nhanh: Đăng nhập Google -> Gửi văn bản/ảnh lên Gemini AI Studio -> Nhận bản dịch."""

    logged_in_changed = Signal(bool)

    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("Demo98 VietSub — Test nhanh Dịch Google AI Studio (Gemini Web Bridge)")
        self.resize(1060, 680)
        self.setStyleSheet(DARK_QSS)

        self._image_path: Path | None = None
        self._threads: list[QThread] = []
        self._was_logged_in: bool = False

        central = QWidget()
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(14, 12, 14, 12)
        root.setSpacing(10)

        # Cảnh báo điều khoản rõ ràng
        warn = QLabel(
            "⚠ Chế độ phiên web: Tự đăng nhập Google bằng cửa sổ Chrome cô lập (./data/google_profile). "
            "Không lưu mật khẩu, không vượt 2FA/CAPTCHA."
        )
        warn.setWordWrap(True)
        warn.setStyleSheet(
            "background-color: rgba(245, 158, 11, 0.14); border: 1px solid #b45309; "
            "border-radius: 8px; padding: 6px 10px; color: #fde68a; font-size: 12px;"
        )
        root.addWidget(warn)

        # Thanh công cụ trên: [Đăng nhập Google] + Đèn trạng thái + Ngôn ngữ đích + [Gửi lên Gemini dịch]
        bar = QHBoxLayout()
        bar.setSpacing(10)

        self.btn_login = QPushButton("Mở cửa sổ đăng nhập Google AI Studio")
        self.btn_login.clicked.connect(self._on_login_clicked)
        bar.addWidget(self.btn_login)

        self.led = QLabel("●")
        self.led.setStyleSheet("color: #71717a; font-size: 16px;")
        self.lbl_status = QLabel("Đang kiểm tra kết nối (127.0.0.1:2052)...")
        self.lbl_status.setStyleSheet("color: #A1A1AA; font-size: 12px;")
        bar.addWidget(self.led)
        bar.addWidget(self.lbl_status)
        bar.addStretch()

        bar.addWidget(QLabel("Dịch sang:"))
        self.cmb_lang = QComboBox()
        self.cmb_lang.addItems(TARGET_LANGUAGES)
        self.cmb_lang.setFixedWidth(165)
        bar.addWidget(self.cmb_lang)

        self.btn_send = QPushButton("✦ Gửi lên Gemini dịch")
        self.btn_send.setObjectName("PrimaryBtn")
        self.btn_send.setFixedHeight(34)
        self.btn_send.clicked.connect(self._on_send_clicked)
        bar.addWidget(self.btn_send)
        root.addLayout(bar)

        # Thân chính 2 cột: Trái (Văn bản gốc + Ảnh đính kèm) | Phải (Kết quả dịch)
        splitter = QSplitter(Qt.Orientation.Horizontal)

        left_box = QFrame()
        ll = QVBoxLayout(left_box)
        ll.setContentsMargins(0, 0, 6, 0)
        ll.setSpacing(6)
        ll.addWidget(QLabel("Văn bản gốc (hoặc ghi chú kèm ảnh):"))
        self.txt_src = QPlainTextEdit()
        self.txt_src.setPlaceholderText("Nhập đoạn thoại / phụ đề tiếng Trung, Anh, Nhật... hoặc chọn ảnh truyện bên dưới.")
        ll.addWidget(self.txt_src, 1)

        img_row = QHBoxLayout()
        self.btn_pick_img = QPushButton("🖼 Chọn ảnh truyện / phụ đề")
        self.btn_pick_img.clicked.connect(self._pick_image)
        self.btn_clear_img = QPushButton("Bỏ ảnh")
        self.btn_clear_img.setVisible(False)
        self.btn_clear_img.clicked.connect(self._clear_image)
        self.lbl_img_name = QLabel("Chưa đính kèm ảnh")
        self.lbl_img_name.setStyleSheet("color: #A1A1AA; font-size: 12px;")
        img_row.addWidget(self.btn_pick_img)
        img_row.addWidget(self.btn_clear_img)
        img_row.addWidget(self.lbl_img_name, 1)
        ll.addLayout(img_row)

        self.lbl_img_preview = QLabel()
        self.lbl_img_preview.setFixedHeight(110)
        self.lbl_img_preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_img_preview.setStyleSheet("background: #171719; border: 1px dashed #343438; border-radius: 8px;")
        self.lbl_img_preview.hide()
        ll.addWidget(self.lbl_img_preview)

        right_box = QFrame()
        rl = QVBoxLayout(right_box)
        rl.setContentsMargins(6, 0, 0, 0)
        rl.setSpacing(6)
        rh = QHBoxLayout()
        rh.addWidget(QLabel("Kết quả dịch từ Gemini:"))
        rh.addStretch()
        btn_copy = QPushButton("Sao chép")
        btn_copy.clicked.connect(lambda: QApplication.clipboard().setText(self.txt_out.toPlainText()))
        rh.addWidget(btn_copy)
        rl.addLayout(rh)

        self.txt_out = QPlainTextEdit()
        self.txt_out.setReadOnly(True)
        self.txt_out.setPlaceholderText("Bản dịch từ Google AI Studio sẽ hiển thị tại đây...")
        rl.addWidget(self.txt_out, 1)

        splitter.addWidget(left_box)
        splitter.addWidget(right_box)
        splitter.setSizes([510, 510])
        root.addWidget(splitter, 1)

        # Kiểm tra trạng thái server định kỳ mỗi 2.5 giây
        self._poll_timer = QTimer(self)
        self._poll_timer.timeout.connect(self._poll_status)
        self._poll_timer.start(2500)
        QTimer.singleShot(400, self._poll_status)

    def _run_api(self, method: str, endpoint: str, payload: dict[str, Any] | None, on_ok, on_err, timeout: float = 110.0) -> None:
        th = QThread(self)
        worker = _ApiWorker(method, f"{API_BASE}{endpoint}", payload, timeout=timeout)
        worker.moveToThread(th)
        th.started.connect(worker.run)

        def _cleanup() -> None:
            th.quit()
            worker.deleteLater()
            if th in self._threads:
                self._threads.remove(th)

        worker.finished.connect(lambda data: (on_ok(data), _cleanup()))
        worker.failed.connect(lambda err: (on_err(err), _cleanup()))
        self._threads.append(th)
        th.start()

    def _poll_status(self) -> None:
        self._run_api("GET", "/api/status", None, self._apply_status, self._on_status_err, timeout=3.0)

    def _apply_status(self, st: dict[str, Any]) -> None:
        is_in = bool(st.get("logged_in"))
        if is_in != self._was_logged_in:
            self._was_logged_in = is_in
            self.logged_in_changed.emit(is_in)
        if st.get("busy"):
            self.led.setStyleSheet("color: #f59e0b; font-size: 16px;")
            self.lbl_status.setText("Đang bận xử lý yêu cầu dịch...")
        elif st.get("logged_in"):
            self.led.setStyleSheet("color: #22c55e; font-size: 16px;")
            self.lbl_status.setText("Đã đăng nhập Google AI Studio · Sẵn sàng")
        elif st.get("browser_running"):
            self.led.setStyleSheet("color: #38bdf8; font-size: 16px;")
            self.lbl_status.setText("Đã mở trình duyệt · Chờ bạn đăng nhập Google")
        else:
            self.led.setStyleSheet("color: #ef4444; font-size: 16px;")
            self.lbl_status.setText("Chưa đăng nhập · Bấm 'Mở cửa sổ đăng nhập Google AI Studio'")

    def _on_status_err(self, _err: str) -> None:
        self.led.setStyleSheet("color: #71717a; font-size: 16px;")
        self.lbl_status.setText("Đang khởi động Local API Server (127.0.0.1:2052)...")

    def _on_login_clicked(self) -> None:
        _ensure_local_server_running()
        self.btn_login.setEnabled(False)
        self.lbl_status.setText("Đang mở Google Chrome tới AI Studio...")

        def _ok(data: dict[str, Any]) -> None:
            self.btn_login.setEnabled(True)
            if isinstance(data, dict) and isinstance(data.get("status"), dict):
                self._apply_status(data["status"])

        def _err(msg: str) -> None:
            self.btn_login.setEnabled(True)
            QMessageBox.warning(self, "Lỗi mở trình duyệt", msg)

        self._run_api("POST", "/api/login", {}, _ok, _err, timeout=45.0)

    def _pick_image(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Chọn ảnh truyện / phụ đề", "", "Ảnh (*.png *.jpg *.jpeg *.webp *.bmp)")
        if not path:
            return
        p = Path(path)
        self._image_path = p
        self.lbl_img_name.setText(p.name)
        self.btn_clear_img.setVisible(True)
        pm = QPixmap(str(p))
        if not pm.isNull():
            self.lbl_img_preview.setPixmap(pm.scaled(360, 102, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))
            self.lbl_img_preview.show()

    def _clear_image(self) -> None:
        self._image_path = None
        self.lbl_img_name.setText("Chưa đính kèm ảnh")
        self.btn_clear_img.setVisible(False)
        self.lbl_img_preview.hide()

    def _on_send_clicked(self) -> None:
        src_text = self.txt_src.toPlainText().strip()
        if not src_text and self._image_path is None:
            QMessageBox.information(self, "Chưa có nội dung", "Vui lòng nhập văn bản gốc hoặc chọn ảnh cần dịch.")
            return

        target_lang = self.cmb_lang.currentText()
        instruction = (
            f"Hãy dịch chính xác và tự nhiên sang {target_lang}. "
            "Chỉ trả về phần bản dịch sạch, không thêm lời giải thích hay ghi chú thừa."
        )
        content: list[dict[str, Any]] = []
        if self._image_path is not None and self._image_path.is_file():
            mime, _ = mimetypes.guess_type(str(self._image_path))
            mime = mime or "image/png"
            b64 = base64.b64encode(self._image_path.read_bytes()).decode("ascii")
            content.append({"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}"}})
            prompt = f"{instruction}\n\nĐọc toàn bộ chữ trong ảnh và dịch sang {target_lang}."
            if src_text:
                prompt += f"\nGhi chú thêm: {src_text}"
            content.append({"type": "text", "text": prompt})
        else:
            content.append({"type": "text", "text": f"{instruction}\n\n{src_text}"})

        payload = {
            "model": "gemini-web-default",
            "messages": [{"role": "user", "content": content}],
            "timeout_sec": 90.0,
        }

        self.btn_send.setEnabled(False)
        self.btn_send.setText("Đang dịch qua Gemini...")
        self.txt_out.setPlainText("Đang gửi yêu cầu lên Google AI Studio và chờ phản hồi...")

        def _ok(data: dict[str, Any]) -> None:
            self.btn_send.setEnabled(True)
            self.btn_send.setText("✦ Gửi lên Gemini dịch")
            try:
                ans = data["choices"][0]["message"]["content"]
            except Exception:
                ans = str(data)
            self.txt_out.setPlainText(ans)

        def _err(msg: str) -> None:
            self.btn_send.setEnabled(True)
            self.btn_send.setText("✦ Gửi lên Gemini dịch")
            self.txt_out.setPlainText(f"Lỗi: {msg}")
            QMessageBox.warning(self, "Dịch thất bại", msg)

        self._run_api("POST", "/v1/chat/completions", payload, _ok, _err, timeout=115.0)


def main() -> int:
    _ensure_local_server_running()
    app = QApplication(sys.argv)
    win = GeminiBridgeTestWindow()
    win.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
