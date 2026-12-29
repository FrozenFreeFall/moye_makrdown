"""Menu-only HTML authoring commands for the main, compact and context menus."""
from PySide6.QtGui import QColor, QIcon, QPixmap
from PySide6.QtWidgets import QInputDialog, QMenu, QMessageBox


_COLORS = (("红色", "red"), ("橙色", "orange"), ("黄色", "yellow"), ("绿色", "green"),
           ("蓝色", "blue"), ("紫色", "purple"), ("灰色", "gray"), ("黑色", "black"),
           ("白色", "white"))


class HtmlMenu(QMenu):
    def __init__(self, window):
        super().__init__("HTML", window.menus)
        self.win = window
        window.menus.addMenu(self)
        self.menuAction().setProperty("menuOnly", True)
        window.edit_actions.append(self.menuAction())
        self.aboutToShow.connect(self._populate)

    def actions(self):
        # The command palette can enumerate this menu before it is opened.
        self._populate()
        return super().actions()

    def _populate(self):
        if not self.isEmpty():
            return
        from html_edit import HtmlEdit

        images = self.addMenu("图片")
        for title, kind in (("插入图片…", "img"), ("响应式图片…", "picture"), ("图片与图注…", "figure")):
            self._action(images, title, self._media, kind)

        text = self.addMenu("文字格式")
        self._tags(text, (("加粗", "strong"), ("斜体", "em"), ("下划线", "u"), ("删除线", "del"),
                          ("高亮", "mark"), ("上标", "sup"), ("下标", "sub"),
                          ("行内容器", "span"), ("字体标签", "font")))
        self._tags(text.addMenu("更多文字标签"), (
            ("粗体", "b"), ("倾斜", "i"), ("插入文字", "ins"), ("失效文字", "s"),
            ("删除文字", "strike"), ("大号文字", "big"), ("小号文字", "small"),
            ("缩写", "abbr"), ("作品名", "cite"), ("时间", "time"),
            ("方向隔离", "bdi"), ("方向覆盖", "bdo")))
        self._action(text, "注音（ruby）", HtmlEdit.wrap, "<ruby>",
                     "<rp>（</rp><rt>拼音</rt><rp>）</rp></ruby>", "汉字")

        titles = self.addMenu("标题")
        for n in range(1, 7):
            self._action(titles, f"{n} 级标题（h{n}）", HtmlEdit.format, f"h{n}", "标题")

        layout = self.addMenu("段落与布局")
        self._tags(layout, (("段落", "p"), ("容器", "div"), ("居中", "center")))
        self._action(layout, "换行（br）", HtmlEdit.insert, "<br />")
        self._action(layout, "可选换行（wbr）", HtmlEdit.insert, "<wbr />")
        self._action(layout, "分隔线（hr）", lambda edit: edit.insert("<hr />", block=True))
        self._tags(layout.addMenu("语义布局"), (("章节", "section"), ("文章", "article"),
                   ("主体", "main"), ("旁注", "aside"), ("页眉", "header"),
                   ("页脚", "footer"), ("联系信息", "address")))

        links = self.addMenu("超链接")
        self._action(links, "插入链接…", self._structure, "a")
        self._action(links, "页面锚点…", self._structure, "anchor")

        lists = self.addMenu("列表")
        for title, name in (("无序列表", "ul"), ("有序列表", "ol"), ("定义列表", "dl")):
            self._action(lists, f"{title}（{name}）", HtmlEdit.listing, name)
        self._tags(lists, (("列表项", "li"), ("术语", "dt"), ("说明", "dd")))

        table = self.addMenu("表格")
        for label, kind in (("插入表格…", "table"), ("合并列（colspan）…", "colspan"),
                            ("合并行（rowspan）…", "rowspan")):
            self._action(table, label, self._structure, kind)
        self._tags(table.addMenu("表格标签"), (("表格标题", "caption"), ("表头", "thead"),
                   ("表格主体", "tbody"), ("表尾", "tfoot"), ("行", "tr"),
                   ("表头单元格", "th"), ("数据单元格", "td")))

        details = self.addMenu("折叠内容")
        for title, flag in (("默认折叠", ""), ("默认展开", " open")):
            self._action(details, title, HtmlEdit.wrap, f"<details{flag}>\n<summary>详细内容</summary>\n",
                         "\n</details>", "折叠内容", block=True)
        self._tags(details, (("摘要", "summary"),))

        code = self.addMenu("代码")
        self._action(code, "行内代码（code）", HtmlEdit.format, "code", "代码")
        self._action(code, "代码块（pre + code）", HtmlEdit.wrap, "<pre><code>", "</code></pre>",
                     "代码", block=True, literal=True)
        self._action(code, "键盘按键（kbd）", HtmlEdit.format, "kbd", "按键")
        self._tags(code, (("预格式文本", "pre"), ("示例输出", "samp"), ("变量", "var"), ("等宽文本", "tt")))
        self._tags(self.addMenu("引用"), (("块引用", "blockquote"), ("行内引用", "q")))

        media = self.addMenu("多媒体")
        for title, kind in (("视频…", "video"), ("音频…", "audio"), ("媒体源（source）…", "source")):
            self._action(media, title, self._media, kind)

        chars = self.addMenu("特殊字符")
        for title, entity in (("不换行空格", "nbsp"), ("小于号", "lt"), ("大于号", "gt"),
                              ("和号", "amp"), ("双引号", "quot"), ("单引号", "apos"),
                              ("版权符号", "copy"), ("注册商标", "reg"), ("长破折号", "mdash")):
            self._action(chars, f"{title}（&&{entity};）", HtmlEdit.insert, f"&{entity};")
        comment = self.addMenu("注释")
        self._action(comment, "插入注释", HtmlEdit.comment)
        self._action(comment, "取消注释", HtmlEdit.comment, True)

        self.addSeparator()
        self._css(self.addMenu("CSS 样式"))

    def _action(self, menu, title, command, *args, **kwargs):
        from html_edit import HtmlEdit

        action = menu.addAction(title)
        action.setEnabled(self.win.mode != 2)

        def run():
            if self.win.mode != 2 and not self.win.editor.isReadOnly():
                command(HtmlEdit(self.win.editor), *args, **kwargs)

        action.triggered.connect(run)
        self.win.edit_actions.append(action)
        return action

    def _tags(self, menu, tags):
        from html_edit import HtmlEdit

        for title, name in tags:
            self._action(menu, f"{title}（{name}）", HtmlEdit.format, name)

    def _media(self, edit, kind):
        from html_media_dialog import MediaDialog

        tag = edit.find(kind) if kind in ("img", "audio", "video", "source") else None
        dialog = MediaDialog(self.win, kind, base=self.win.editor.highlighter.base,
                             attrs=tag.attrs if tag else None, text="" if tag else edit.text)
        if dialog.exec():
            value = dialog.markup()
            if tag and tag.body:
                value = value.removesuffix(f"</{kind}>") + tag.body + tag.closing
            edit.insert(value, tag=tag, block=kind in ("picture", "figure", "audio", "video"))
        dialog.deleteLater()

    def _structure(self, edit, kind):
        from markdown_it.common.html_re import HTML_TAG_RE
        from html_edit import text_index
        from html_structure_dialog import StructureDialog
        from html_table_edit import change_span

        if kind in ("colspan", "rowspan") and (cell := edit.find("td", "th")):
            columns = kind == "colspan"
            label = "列" if columns else "行"
            current = cell.attrs.get(kind, "2")
            count, ok = QInputDialog.getInt(
                self.win, "设置单元格跨度", f"跨{label}数（1 表示取消跨{label}）",
                int(current) if current.isdecimal() and len(current) <= 3 else 2,
                1, 128 if columns else 256)
            if not ok:
                return
            table = edit.find("table")
            if not table:
                edit.attribute(cell, kind, str(count) if count > 1 else "")
                return
            source = table.markup
            offset = text_index(source, cell.start - table.start)
            try:
                value, pos = change_span(source, offset, kind, count)
            except ValueError as error:
                QMessageBox.information(self.win, "无法合并单元格", str(error))
                return
            start = HTML_TAG_RE.match(value, pos).end()
            edit.insert(value, tag=table, select=(start, cell.body))
            return
        link = kind in ("a", "anchor")
        tag = edit.find("a") if link else None
        dialog = StructureDialog(self.win, kind, text=tag.body if tag else edit.text,
                                 attrs=tag.attrs if tag else None)
        if dialog.exec():
            value = dialog.markup()
            selection = None
            if link:
                start = value.index(">") + 1
                selection = (start, value[start:-4])
            elif not edit.text:
                selection = (value.index("内容"), "内容")
            edit.insert(value, tag=tag, select=selection, block=not link)
        dialog.deleteLater()

    def _custom(self, edit, section):
        from html_style_dialog import StyleDialog

        initial = edit.styles()
        dialog = StyleDialog(self.win, initial, section)
        if dialog.exec() and dialog.styles() != initial:
            edit.set_styles(dialog.styles())
        dialog.deleteLater()

    def _presets(self, menu, label, key, choices):
        from html_edit import HtmlEdit

        group = menu.addMenu(label)
        for title, value in choices:
            action = self._action(group, title, HtmlEdit.style, key, value)
            if key in ("color", "background-color"):
                sample = QPixmap(16, 16)
                sample.fill(QColor(value))
                action.setIcon(QIcon(sample))
        group.addSeparator()
        self._action(group, "自定义…", self._custom, key)
        return group

    def _css(self, css):
        from html_edit import HtmlEdit

        self._presets(css, "字体", "font-family", (("微软雅黑", "Microsoft YaHei"), ("宋体", "SimSun"),
                      ("楷体", "KaiTi"), ("黑体", "SimHei"), ("等宽字体", "monospace")))
        self._presets(css, "字号", "font-size", [(f"{n}px", f"{n}px") for n in (12, 14, 16, 18, 20, 24, 28, 32, 40, 48)])
        face = css.addMenu("字形")
        self._action(face, "加粗", HtmlEdit.style, "font-weight", "bold")
        self._action(face, "斜体", HtmlEdit.style, "font-style", "italic")
        self._action(face, "自定义字重…", self._custom, "font-weight")
        self._presets(css, "文字颜色", "color", _COLORS)
        self._presets(css, "背景颜色", "background-color", _COLORS)
        self._presets(css, "文字装饰", "text-decoration", (("下划线", "underline"), ("删除线", "line-through"),
                       ("上划线", "overline"), ("无", "none")))
        self._presets(css, "对齐方式", "text-align", (("左对齐", "left"), ("居中", "center"),
                      ("右对齐", "right"), ("两端对齐", "justify")))
        self._presets(css, "行间距", "line-height", [(v + " 倍", v) for v in ("1", "1.2", "1.5", "1.75", "2")])
        css.addSeparator()
        for label, fields in (
                ("尺寸", (("宽度", "width"), ("高度", "height"), ("最大宽度", "max-width"),
                          ("最大高度", "max-height"), ("最小宽度", "min-width"), ("最小高度", "min-height"))),
                ("边框", (("边框样式", "border-style"), ("宽度", "border-width"),
                          ("颜色", "border-color"), ("圆角", "border-radius")))):
            group = css.addMenu(label)
            if label == "尺寸":
                for width in ("25%", "50%", "60%", "75%", "100%"):
                    self._action(group, "宽度 " + width, HtmlEdit.style, "width", width)
            else:
                for title, value in (("实线", "1px solid #999"), ("虚线", "1px dashed #999"),
                                     ("点线", "1px dotted #999"), ("无边框", "none")):
                    self._action(group, title, HtmlEdit.style, "border", value)
            group.addSeparator()
            for title, key in fields:
                self._action(group, title + "…", self._custom, key)
        for label, key in (("内边距", "padding"), ("外边距", "margin")):
            group = self._presets(css, label, key, [(v, v) for v in ("0", "4px", "8px", "12px", "16px", "24px")])
            for side, suffix in (("上", "top"), ("右", "right"), ("下", "bottom"), ("左", "left")):
                self._action(group, side + label + "…", self._custom, f"{key}-{suffix}")
        self._presets(css, "图片样式", "object-fit", (("完整显示", "contain"), ("裁剪填满", "cover"),
                      ("拉伸填满", "fill"), ("仅缩小", "scale-down"), ("原始大小", "none")))
        self._action(css, "列表与表格…", self._custom, "列表与表格")
        css.addSeparator()
        self._action(css, "自定义样式…", self._custom, "全部")
        self._action(css, "清除样式", HtmlEdit.set_styles, {})
