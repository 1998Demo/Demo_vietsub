from __future__ import annotations

from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QLabel,
    QVBoxLayout,
    QWidget,
)


class CloneConsentDialog(QDialog):
    """Hộp thoại bắt buộc xác nhận đã được chủ giọng cho phép trước khi clone giọng."""

    def __init__(self, speaker_label: str, reference_path: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Xác nhận quyền sử dụng giọng mẫu (Clone giọng)")
        self.setMinimumWidth(480)

        layout = QVBoxLayout(self)
        info = QLabel(
            f"Bạn đang yêu cầu nhân bản giọng nói (Voice Clone) cho nhân vật <b>{speaker_label}</b> "
            f"từ tệp mẫu:<br><code>{reference_path}</code><br><br>"
            "Để bảo vệ quyền nhân thân và tuân thủ pháp luật, bạn bắt buộc xác nhận:"
        )
        info.setWordWrap(True)
        layout.addWidget(info)

        self.checkbox = QCheckBox(
            "Tôi xác nhận đã có sự đồng ý rõ ràng từ chủ nhân giọng nói mẫu này và chịu trách nhiệm sử dụng."
        )
        layout.addWidget(self.checkbox)

        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        ok_btn = self.buttons.button(QDialogButtonBox.StandardButton.Ok)
        ok_btn.setText("Xác nhận & Tiếp tục")
        ok_btn.setEnabled(False)
        self.buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("Hủy")

        self.checkbox.toggled.connect(ok_btn.setEnabled)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)

    @property
    def is_confirmed(self) -> bool:
        return self.checkbox.isChecked()
