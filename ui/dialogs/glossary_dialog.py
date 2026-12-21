from __future__ import annotations

from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from core.models import GlossaryEntry, PronounRule


class GlossaryPronounDialog(QDialog):
    """Hộp thoại quản lý Từ điển khóa & Bảng xưng hô nhân vật cho dự án."""

    def __init__(
        self,
        glossary: list[GlossaryEntry],
        pronouns: list[PronounRule],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Từ điển khóa & Bảng xưng hô nhân vật")
        self.resize(740, 480)

        layout = QVBoxLayout(self)
        self.tabs = QTabWidget()
        layout.addWidget(self.tabs)

        # Tab 1: Từ điển khóa
        glossary_tab = QWidget()
        g_layout = QVBoxLayout(glossary_tab)
        self.glossary_table = QTableWidget(0, 3)
        self.glossary_table.setHorizontalHeaderLabels(["Thuật ngữ gốc", "Bản dịch khóa", "Ghi chú"])
        self.glossary_table.horizontalHeader().setStretchLastSection(True)
        for entry in glossary:
            self._add_glossary_row(entry.source_term, entry.target_term, entry.note)
        g_layout.addWidget(self.glossary_table)

        g_btns = QHBoxLayout()
        btn_add_g = QPushButton("+ Thêm từ")
        btn_del_g = QPushButton("Xóa dòng chọn")
        btn_add_g.clicked.connect(lambda: self._add_glossary_row("", "", ""))
        btn_del_g.clicked.connect(lambda: self._remove_selected_row(self.glossary_table))
        g_btns.addWidget(btn_add_g)
        g_btns.addWidget(btn_del_g)
        g_btns.addStretch()
        g_layout.addLayout(g_btns)
        self.tabs.addTab(glossary_tab, "Từ điển khóa")

        # Tab 2: Bảng xưng hô
        pronoun_tab = QWidget()
        p_layout = QVBoxLayout(pronoun_tab)
        self.pronoun_table = QTableWidget(0, 5)
        self.pronoun_table.setHorizontalHeaderLabels(
            ["Người nói", "Người nghe", "Tự xưng", "Gọi đối phương", "Ghi chú"]
        )
        self.pronoun_table.horizontalHeader().setStretchLastSection(True)
        for rule in pronouns:
            self._add_pronoun_row(rule.speaker, rule.listener, rule.self_pronoun, rule.other_pronoun, rule.note)
        p_layout.addWidget(self.pronoun_table)

        p_btns = QHBoxLayout()
        btn_add_p = QPushButton("+ Thêm quy tắc xưng hô")
        btn_del_p = QPushButton("Xóa dòng chọn")
        btn_add_p.clicked.connect(lambda: self._add_pronoun_row("", "", "", "", ""))
        btn_del_p.clicked.connect(lambda: self._remove_selected_row(self.pronoun_table))
        p_btns.addWidget(btn_add_p)
        p_btns.addWidget(btn_del_p)
        p_btns.addStretch()
        p_layout.addLayout(p_btns)
        self.tabs.addTab(pronoun_tab, "Bảng xưng hô nhân vật")

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Save).setText("Lưu thay đổi")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("Đóng")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _add_glossary_row(self, src: str, tgt: str, note: str) -> None:
        r = self.glossary_table.rowCount()
        self.glossary_table.insertRow(r)
        self.glossary_table.setItem(r, 0, QTableWidgetItem(src))
        self.glossary_table.setItem(r, 1, QTableWidgetItem(tgt))
        self.glossary_table.setItem(r, 2, QTableWidgetItem(note))

    def _add_pronoun_row(self, spk: str, lst: str, self_p: str, other_p: str, note: str) -> None:
        r = self.pronoun_table.rowCount()
        self.pronoun_table.insertRow(r)
        self.pronoun_table.setItem(r, 0, QTableWidgetItem(spk))
        self.pronoun_table.setItem(r, 1, QTableWidgetItem(lst))
        self.pronoun_table.setItem(r, 2, QTableWidgetItem(self_p))
        self.pronoun_table.setItem(r, 3, QTableWidgetItem(other_p))
        self.pronoun_table.setItem(r, 4, QTableWidgetItem(note))

    @staticmethod
    def _remove_selected_row(table: QTableWidget) -> None:
        row = table.currentRow()
        if row >= 0:
            table.removeRow(row)

    def get_glossary(self) -> list[GlossaryEntry]:
        entries: list[GlossaryEntry] = []
        for r in range(self.glossary_table.rowCount()):
            src = (self.glossary_table.item(r, 0).text() if self.glossary_table.item(r, 0) else "").strip()
            tgt = (self.glossary_table.item(r, 1).text() if self.glossary_table.item(r, 1) else "").strip()
            note = (self.glossary_table.item(r, 2).text() if self.glossary_table.item(r, 2) else "").strip()
            if src and tgt:
                entries.append(GlossaryEntry(source_term=src, target_term=tgt, note=note))
        return entries

    def get_pronouns(self) -> list[PronounRule]:
        rules: list[PronounRule] = []
        for r in range(self.pronoun_table.rowCount()):
            spk = (self.pronoun_table.item(r, 0).text() if self.pronoun_table.item(r, 0) else "").strip()
            lst = (self.pronoun_table.item(r, 1).text() if self.pronoun_table.item(r, 1) else "").strip()
            self_p = (self.pronoun_table.item(r, 2).text() if self.pronoun_table.item(r, 2) else "").strip()
            other_p = (self.pronoun_table.item(r, 3).text() if self.pronoun_table.item(r, 3) else "").strip()
            note = (self.pronoun_table.item(r, 4).text() if self.pronoun_table.item(r, 4) else "").strip()
            if spk and (self_p or other_p):
                rules.append(
                    PronounRule(
                        speaker=spk,
                        listener=lst or "Mọi người",
                        self_pronoun=self_p,
                        other_pronoun=other_p,
                        note=note,
                    )
                )
        return rules
