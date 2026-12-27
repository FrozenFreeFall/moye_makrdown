"""Windows file association preferences."""
from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QDialog, QLabel, QMessageBox, QPushButton, QWidget

import md_association as association
from md_association import NAME, Registration
from ui import column, row


class AssociationDialog(QDialog):
    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle("文件关联")
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        layout = column(self, (24, 22, 24, 20), 16)
        heading = QWidget()
        header = row(heading, spacing=14)
        art = QLabel()
        art.setPixmap(QIcon(str(association.DOC_ICON)).pixmap(48, 48))
        header.addWidget(art)
        title = QLabel("Markdown 文稿（.md）")
        title.setObjectName("brand")
        header.addWidget(title, 1)
        layout.addWidget(heading)

        def setting(action):
            line = QWidget()
            bar = row(line, spacing=20)
            label, button = QLabel(), QPushButton()
            button.clicked.connect(action)
            button.setMinimumWidth(150)
            button.setAutoDefault(False)
            bar.addWidget(label, 1)
            bar.addWidget(button)
            layout.addWidget(line)
            return label, button

        self.status, self.toggle = setting(self.toggle_registration)
        self.default, self.choose = setting(self.choose_default)
        self.hint = QLabel()
        self.hint.setObjectName("muted")
        self.hint.setWordWrap(True)
        self.hint.setMinimumWidth(390)
        layout.addWidget(self.hint)
        self.refresh()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.ActivationChange and self.isActiveWindow():
            self.refresh()

    def refresh(self):
        try:
            state = association.registration()
            active = association.is_default()
        except OSError:
            self.status.setText("无法读取打开方式")
            self.default.setText("默认应用未知")
            self.hint.setText("请检查 Windows 账户权限，或右键点击 .md 文件选择「打开方式」。")
            self.toggle.setText("重新检测")
            self.choose.setText("设置默认应用…")
            self.choose.setEnabled(False)
            return
        label, button = {
            Registration.ABSENT: ("未加入「打开方式」", "添加到打开方式"),
            Registration.OUTDATED: ("打开方式与此版本不符", "更新打开方式"),
            Registration.CURRENT: ("已加入「打开方式」", "移除打开方式"),
        }[state]
        self.status.setText(label)
        self.toggle.setText(button)
        self.choose.setEnabled(True)
        self.default.setText(f"双击打开 · {NAME}" if active else "当前版本未设为默认应用")
        self.choose.setText("更改默认应用…" if active else "设为默认应用…")
        if state == Registration.OUTDATED:
            self.hint.setText(f"更新后，「打开方式」将指向当前目录中的 {NAME}。")
        elif active:
            self.hint.setText(f"移除 {NAME} 前，建议先在 Windows 中更改默认应用。")
        else:
            self.hint.setText(f"在 Windows 默认应用设置中找到 .md，选择「{NAME}」。")

    def toggle_registration(self):
        try:
            if not self.choose.isEnabled():
                return
            if association.registration() == Registration.CURRENT:
                if association.is_default() and QMessageBox.question(
                    self, "移除打开方式", f"当前双击 .md 会打开 {NAME}。移除后，Windows 可能需要你重新选择应用。\n"
                    f"仍要从「打开方式」移除 {NAME} 吗？", QMessageBox.Yes | QMessageBox.No, QMessageBox.No
                ) != QMessageBox.Yes:
                    return
                association.unregister()
            else:
                association.register()
            self.parent().settings.setValue(association.INITIALIZED, True)
        except OSError as error:
            QMessageBox.warning(self, "无法更新打开方式", str(error))
        finally:
            self.refresh()

    def choose_default(self):
        try:
            if not association.is_default():
                association.register()
                self.parent().settings.setValue(association.INITIALIZED, True)
            association.open_defaults()
        except OSError as error:
            QMessageBox.warning(self, "无法设置默认应用", f"{error}\n也可右键点击 .md 文件，选择「打开方式」。")
        finally:
            self.refresh()
