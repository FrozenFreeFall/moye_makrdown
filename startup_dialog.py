"""Window preferences shared by the launcher and the settings menu."""
from PySide6.QtCore import QSettings, Qt
from PySide6.QtWidgets import QDialog, QDialogButtonBox, QLabel, QMessageBox, QRadioButton

SINGLE_INSTANCE = "singleInstance"


def single_instance_enabled(settings: QSettings) -> bool:
    # Another running window may have changed this preference.
    settings.sync()
    return settings.value(SINGLE_INSTANCE, True, type=bool)


class StartupDialog(QDialog):
    def __init__(self, parent):
        from ui import column

        super().__init__(parent)
        self.settings = parent.settings
        self.setWindowTitle("启动设置")
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        accent = "#75cfba" if parent.dark else "#16786c"
        self.setStyleSheet(f"""
            QRadioButton {{ spacing:8px; font-weight:bold; }}
            QRadioButton::indicator {{ width:12px; height:12px; border:1px solid #829591;
                                      border-radius:7px; }}
            QRadioButton::indicator:checked {{ width:6px; height:6px; border:4px solid {accent}; }}
            QPushButton {{ min-width:64px; }}
            QPushButton:default {{ color:white; background:#16786c; border-color:#16786c; }}
            QPushButton:default:hover {{ background:#116559; }}
        """)
        layout = column(self, (24, 22, 24, 18), 8)
        title = QLabel("启动模式")
        title.setObjectName("brand")
        layout.addWidget(title)

        def option(text, description):
            layout.addSpacing(6)
            button = QRadioButton(text)
            button.setAccessibleDescription(description)
            layout.addWidget(button)
            detail = QLabel(description)
            detail.setObjectName("muted")
            detail.setIndent(22)
            detail.setWordWrap(True)
            detail.setMinimumWidth(400)
            layout.addWidget(detail)
            return button

        self.single = option("单实例模式（推荐）",
                             "再次启动时激活已有窗口，若已最小化则自动恢复。\n"
                             "双击文稿时，优先切换到已有标签，否则新建标签。")
        self.multiple = option("多实例模式",
                               "每次启动或双击文稿都会打开新窗口。\n"
                               "每个窗口都支持多个标签，可以分别打开不同的知识库。")
        selected = self.single if single_instance_enabled(self.settings) else self.multiple
        selected.setChecked(True)
        selected.setFocus()

        layout.addStretch()
        layout.addSpacing(8)
        note = QLabel("下次启动时生效。当前窗口和未保存的文稿都会保留。")
        note.setWordWrap(True)
        layout.addWidget(note)
        layout.addSpacing(6)
        self.buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.buttons.button(QDialogButtonBox.Ok).setText("确定")
        self.buttons.button(QDialogButtonBox.Cancel).setText("取消")
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)

    def accept(self):
        self.settings.setValue(SINGLE_INSTANCE, self.single.isChecked())
        self.settings.sync()
        if self.settings.status() != QSettings.Status.NoError:
            QMessageBox.warning(self, "无法保存启动设置", "请检查应用数据目录是否可写，再重试。")
            return
        super().accept()
