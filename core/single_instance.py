from __future__ import annotations

import datetime
import json
import shutil
from pathlib import Path

from PySide6.QtCore import QObject, Signal
from PySide6.QtNetwork import QLocalServer, QLocalSocket


class SingleInstanceGuard(QObject):
    """Đảm bảo chỉ có 1 phiên bản Demo98 VietSub chạy cùng lúc; lần mở thứ 2 sẽ kích hoạt cửa sổ đang chạy."""

    activate_requested = Signal()

    def __init__(self, key: str = "Demo98_VietSub_SingleInstance_v1", parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.key = key
        self._server: QLocalServer | None = None

    def try_acquire(self) -> bool:
        """Trả về True nếu là phiên bản duy nhất; False nếu đã có cửa sổ đang chạy (và đã gửi tín hiệu mở lên)."""
        sock = QLocalSocket()
        sock.connectToServer(self.key)
        if sock.waitForConnected(250):
            try:
                sock.write(b"ACTIVATE")
                sock.flush()
                sock.waitForBytesWritten(250)
            except Exception:
                pass
            sock.disconnectFromServer()
            return False

        # Không có tiến trình sống -> dọn socket cũ (nếu lần trước crash) và khởi tạo server
        QLocalServer.removeServer(self.key)
        srv = QLocalServer(self)
        if not srv.listen(self.key):
            return True  # Fallback an toàn nếu OS chặn pipe
        srv.newConnection.connect(self._on_new_connection)
        self._server = srv
        return True

    def _on_new_connection(self) -> None:
        if self._server is None:
            return
        while self._server.hasPendingConnections():
            conn = self._server.nextPendingConnection()
            if conn is not None:
                conn.waitForReadyRead(200)
                conn.readAll()
                conn.disconnectFromServer()
                conn.deleteLater()
        self.activate_requested.emit()

    def release(self) -> None:
        if self._server is not None:
            try:
                self._server.close()
            except Exception:
                pass
            self._server = None


def recover_corrupt_json_config(config_path: Path) -> tuple[bool, str]:
    """
    Kiểm tra tệp cấu hình JSON khi khởi động.
    Nếu bị lỗi cú pháp: sao lưu bản lỗi (.corrupt.<timestamp>.bak) và khôi phục `{}` an toàn — KHÔNG xóa dữ liệu dự án!
    """
    p = Path(config_path)
    if not p.exists():
        return True, "OK"
    try:
        raw = p.read_text(encoding="utf-8")
        if raw.strip():
            data = json.loads(raw)
            if not isinstance(data, dict):
                raise ValueError("Root JSON phải là object")
        return True, "OK"
    except Exception as exc:
        stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        bak = p.with_suffix(f".corrupt.{stamp}.bak")
        try:
            shutil.copy2(p, bak)
            p.write_text("{}", encoding="utf-8")
            return False, f"Phát hiện cấu hình lỗi ({exc}). Đã sao lưu tại {bak.name} và khôi phục mặc định."
        except Exception as bak_exc:
            return False, f"Không thể sao lưu cấu hình lỗi: {bak_exc}"
