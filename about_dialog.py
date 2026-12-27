"""About window for the local Markdown editor."""
from PySide6.QtCore import QSize, Qt, QUrl
from PySide6.QtGui import QDesktopServices, QLinearGradient
from PySide6.QtWidgets import (
    QDialog, QFrame, QGraphicsOpacityEffect, QGridLayout, QLabel, QLayout, QMessageBox,
    QPushButton, QWidget,
)

from branding import ABOUT_TITLE, APP_NAME, APP_VERSION
from icons import icon
from ui import Hills, column, row


WEBSITE = "https://frozenfreefall.github.io/lddev/"


class AboutDialog(QDialog):
    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle(ABOUT_TITLE)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        layout = column(self)
        layout.setSizeConstraint(QLayout.SizeConstraint.SetFixedSize)

        banner = QFrame()
        banner.setObjectName("aboutBanner")
        header = row(banner, (26, 0, 0, 0), 16)
        logo = QLabel()
        logo.setPixmap(icon("logo", size=60).pixmap(60, 60))
        header.addWidget(logo)
        product = QWidget()
        identity = column(product, spacing=3)
        title = QWidget()
        names = row(title, spacing=11)
        name = QLabel(APP_NAME)
        name.setObjectName("aboutName")
        names.addWidget(name)
        version = QLabel(f"版本 {APP_VERSION}")
        version.setObjectName("aboutVersion")
        names.addWidget(version, 0, Qt.AlignmentFlag.AlignVCenter)
        names.addStretch()
        identity.addWidget(title)
        identity.addWidget(QLabel("本地 Markdown 编辑器"))
        header.addWidget(product, 1, Qt.AlignmentFlag.AlignVCenter)
        landscape = Hills()
        landscape.setFixedSize(180, 114)
        landscape.setProperty("dark", parent.dark)
        fade = QLinearGradient(0, 0, 58, 0)
        fade.setColorAt(0, Qt.GlobalColor.transparent)
        fade.setColorAt(1, Qt.GlobalColor.black)
        effect = QGraphicsOpacityEffect(landscape)
        effect.setOpacity(1)
        effect.setOpacityMask(fade)
        landscape.setGraphicsEffect(effect)
        header.addWidget(landscape)
        layout.addWidget(banner)

        details = QGridLayout()
        details.setContentsMargins(26, 20, 26, 20)
        details.setHorizontalSpacing(24)
        details.setVerticalSpacing(12)
        details.setColumnStretch(1, 1)
        website = QPushButton(WEBSITE)
        website.setObjectName("website")
        website.setAccessibleName("访问八位一组软件开发工作室官网")
        website.setToolTip("在默认浏览器中打开工作室官网")
        website.setCursor(Qt.CursorShape.PointingHandCursor)
        website.setIcon(icon("external", "#75cfba" if parent.dark else "#16786c", 15))
        website.setIconSize(QSize(15, 15))
        website.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        website.clicked.connect(self.open_website)
        for index, (caption, value) in enumerate([
            ("开发团队", QLabel("八位一组软件开发工作室")),
            ("官方网站", website),
            ("软件许可", QLabel("Apache License 2.0")),
        ]):
            label = QLabel(caption)
            label.setObjectName("muted")
            details.addWidget(label, index, 0)
            details.addWidget(value, index, 1, Qt.AlignmentFlag.AlignAbsolute | Qt.AlignmentFlag.AlignLeft)
        layout.addLayout(details)

        footer = QFrame()
        footer.setObjectName("aboutFooter")
        buttons = row(footer, (26, 15, 26, 15), 24)
        credits = QLabel("开源致谢\nPython、PySide6、markdown-it-py 和 Pygments")
        credits.setObjectName("muted")
        buttons.addWidget(credits, 1)
        close = QPushButton("关闭")
        close.setMinimumWidth(80)
        close.setDefault(True)
        close.clicked.connect(self.accept)
        buttons.addWidget(close)
        layout.addWidget(footer)
        close.setFocus()

    def open_website(self):
        if not QDesktopServices.openUrl(QUrl(WEBSITE)):
            QMessageBox.warning(self, "无法打开官网", f"请复制以下网址到浏览器中打开。\n{WEBSITE}")
