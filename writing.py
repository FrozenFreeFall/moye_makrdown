"""Local templates, Markdown clipboard conversion and reversible prose cleanup."""
from datetime import datetime
from pathlib import Path
import csv
import io
import json
import re

from PySide6.QtGui import QTextCursor
from PySide6.QtWidgets import (QApplication, QComboBox, QDialog, QDialogButtonBox, QFormLayout,
    QHBoxLayout, QInputDialog, QLabel, QLineEdit, QMessageBox, QPlainTextEdit, QPushButton,
    QVBoxLayout)

from highlight import next_state
from md_table import encode_cell
from storage import atomic_write


def outline(*sections):
    return "# {{标题}}\n\n{{日期}}　{{作者}}\n\n" + "\n\n".join("## " + s + "\n" for s in sections)


TEMPLATES = {
    "日记": "# {{日期}} · {{星期}}\n\n## 今天发生了什么\n\n## 心情\n\n## 明天\n\n- [ ] ",
    "工作日报": outline("今日完成", "阻塞事项", "明日计划"),
    "周报": outline("本周进展", "数据与变化", "问题及解决方案", "下周计划"),
    "月度总结": outline("目标回顾", "成果与数据", "经验教训", "下月重点"),
    "需求文档": outline("{{项目名称}} · 目标用户", "使用场景", "功能范围", "交互流程", "异常与边界", "验收条件"),
    "技术方案": outline("背景与约束", "架构设计", "数据流", "关键接口", "兼容与迁移", "测试与回滚"),
    "接口文档": outline("请求方法与路径", "请求参数", "响应示例", "错误码"),
    "项目计划": outline("目标与范围", "交付物", "里程碑", "分工", "风险"),
    "任务清单": "# {{项目名称}} · {{标题}}\n\n- [ ] 待办\n- [ ] 待确认\n",
    "会议纪要": outline("参会人", "讨论事项", "决议", "负责人和截止时间"),
    "技术博客": outline("问题背景", "复现步骤", "实现思路", "示例代码", "验证结果", "参考文档"),
    "科普文章": outline("从一个问题说起", "原理", "常见误区", "生活实例", "参考资料"),
    "读书笔记": outline("书目信息", "摘录与页码", "核心观点", "我的理解"),
    "学习笔记": outline("学习目标", "知识点", "练习", "待解决的问题"),
    "市场调研": outline("目标人群", "样本和方法", "发现", "证据和局限", "行动建议"),
    "竞品分析": outline("使用场景", "核心流程", "功能与定价", "优势与不足", "建议"),
    "商业计划": outline("用户与问题", "产品方案", "收费方式", "成本与收益假设", "验证计划"),
}


def expand(text, title, author="", project="", selection=""):
    now = datetime.now()
    values = {"标题": title, "作者": author, "项目名称": project, "选区": selection,
              "日期": now.strftime("%Y-%m-%d"), "时间": now.strftime("%H:%M"),
              "星期": "星期" + "一二三四五六日"[now.weekday()]}
    return re.sub(r"\{\{(\w+)\}\}", lambda m: values.get(m[1], m[0]), text)


def tsv_table(text):
    rows = list(csv.reader(io.StringIO(text), delimiter="\t"))
    width = max((len(r) for r in rows), default=0)
    if width < 2 or len(rows) * width > 100000:
        raise ValueError("请复制至少两列，且总数不超过十万个单元格。")
    result = ["| " + " | ".join(encode_cell(v.replace("\r", "")) for v in r + [""]*(width-len(r))) + " |"
              for r in rows]
    result.insert(1, "| " + " | ".join(["---"] * width) + " |")
    return "\n".join(result)


def clipboard_md(mime):
    if "\t" in mime.text() and ("<table" in mime.html().lower() or not mime.hasHtml()):
        return tsv_table(mime.text())
    if not mime.hasHtml():
        return mime.text()
    from bs4 import BeautifulSoup
    from markdownify import markdownify
    markup = BeautifulSoup(mime.html(), "html.parser")
    for tag in markup.find_all(["script", "style", "iframe", "object", "embed", "link", "base", "head"]):
        tag.decompose()
    for tag in markup.find_all(["a", "img"]):
        key = "href" if tag.name == "a" else "src"
        raw = str(tag.get(key, "")).strip()
        if not raw.lower().startswith(("https://", "http://", "#")):
            tag.attrs.pop(key, None)
    return markdownify(str(markup), heading_style="ATX", bullets="-", escape_underscores=False).strip()


def replace_all(editor, text):
    if text == editor.markdown():
        return
    editor.tables.to_source()
    c = editor.textCursor()
    cursor = c.position()
    c.select(QTextCursor.Document)
    c.insertText(text)
    c.setPosition(min(cursor, editor.document().characterCount()-1))
    editor.setTextCursor(c)


def normalize(text, spaces=True, punctuation=True, words=True):
    # Leave YAML, links, code, math, tables and inline verbatim spans alone.
    output, state, yaml = [], 0, text.startswith("---\n")
    corrections = {"帐户": "账户", "登陆账号": "登录账号", "文档夹": "文件夹", "按装": "安装",
                   "部属应用": "部署应用", "一但": "一旦", "即然": "既然", "必竟": "毕竟",
                   "迫不急待": "迫不及待", "再接再励": "再接再厉", "不知所错": "不知所措"}
    def fix(s):
        if spaces:
            s = re.sub(r"(?<=[一-鿿])(?=[a-zA-Z0-9])|(?<=[a-zA-Z0-9])(?=[一-鿿])", " ", s)
        if punctuation:
            s = re.sub(r"(?<=[一-鿿])[,?!:;](?=[一-鿿]|$)", lambda m: m[0].translate(
                str.maketrans(",?!:;", "，？！：；")), s)
        if words:
            for a, b in corrections.items():
                s = s.replace(a, b)
        return s
    math = False
    for i, line in enumerate(text.split("\n")):
        old, state = state, next_state(line, state)
        if yaml:
            if i and line.strip() in ("---", "..."):
                yaml = False
        elif not old and not state:
            if line.strip() == "$$":
                math = not math
            elif not math and not line.startswith(("    ", "\t", "|")):
                tokens = re.split(r"(`+[^`]*`+|!?\[[^\]]*\]\([^)]+\)|https?://\S+|<[^>]*>|\$[^$]+\$)", line)
                line = "".join(fix(t) if n%2 == 0 else t for n, t in enumerate(tokens))
        output.append(line)
    return "\n".join(output)


class Writing:
    def __init__(self, w):
        self.win = w
        self.file = w.data_dir / "templates.json"
        self.custom = {}
        try:
            data = json.loads(self.file.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                self.custom = {k: v for k,v in data.items() if isinstance(v, str)}
        except (OSError, ValueError):
            pass

    def save(self, name, text):
        try:
            data = {**self.custom, name: text}
            atomic_write(self.file, json.dumps(data, ensure_ascii=False, indent=2).encode())
            self.custom = data
            return True
        except OSError as error:
            QMessageBox.warning(self.win, "保存模板失败", str(error))
            return False

    def capture(self):
        name, ok = QInputDialog.getText(self.win, "保存为模板", "名称（可用 {{标题}}、{{日期}} 等变量）")
        if ok and name.strip() and self.confirm(name.strip()):
            self.save(name.strip(), self.win.editor.markdown())

    def confirm(self, name):
        return name not in self.custom or QMessageBox.question(
            self.win, "保存模板", "覆盖同名的自定义模板？", QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No) == QMessageBox.Yes

    def templates(self):
        w = self.win
        box = QDialog(w)
        box.setWindowTitle("从模板新建")
        box.resize(650, 600)
        lay = QVBoxLayout(box)
        form = QFormLayout()
        lay.addLayout(form)
        choices = QComboBox()
        templates = {**{f"我的 · {k}": v for k,v in self.custom.items()}, **TEMPLATES}
        choices.addItems(templates.keys())
        form.addRow("模板", choices)
        title, author, project = QLineEdit(), QLineEdit(), QLineEdit()
        title.setPlaceholderText("默认使用模板名")
        author.setText(w.settings.value("author", ""))
        if w.workspace.store:
            project.setText(w.workspace.store.root.name)
        form.addRow("标题", title)
        form.addRow("作者", author)
        form.addRow("项目名称", project)
        lay.addWidget(QLabel("可直接编辑模板正文，支持 {{日期}}、{{时间}}、{{星期}}、{{标题}}、{{作者}}、{{项目名称}}。"))
        body = QPlainTextEdit()
        lay.addWidget(body)
        choices.currentTextChanged.connect(lambda key: body.setPlainText(templates[key]))
        body.setPlainText(templates[choices.currentText()])
        controls = QDialogButtonBox(QDialogButtonBox.Cancel)
        save = controls.addButton("另存模板", QDialogButtonBox.ActionRole)
        controls.addButton("新建文稿", QDialogButtonBox.AcceptRole)
        lay.addWidget(controls)
        def save_template():
            name, ok = QInputDialog.getText(box, "另存模板", "模板名称")
            name = name.strip()
            if ok and name and self.confirm(name) and self.save(name, body.toPlainText()):
                key = "我的 · " + name
                if key not in templates:
                    choices.addItem(key)
                templates[key] = body.toPlainText()
                choices.setCurrentText(key)
        save.clicked.connect(save_template)
        controls.accepted.connect(box.accept)
        controls.rejected.connect(box.reject)
        if box.exec():
            w.settings.setValue("author", author.text())
            w.new()
            w.editor.insertPlainText(expand(body.toPlainText(), title.text() or
                choices.currentText().removeprefix("我的 · "), author.text(), project.text()))

    def clean(self):
        from PySide6.QtWidgets import QCheckBox
        import difflib
        w = self.win
        text = w.editor.markdown()
        box = QDialog(w)
        box.resize(740, 540)
        box.setWindowTitle("中文排版检查")
        lay = QVBoxLayout(box)
        options = QHBoxLayout()
        lay.addLayout(options)
        checks = [QCheckBox(k) for k in ("中英文间距", "中文标点", "常见错别字")]
        preview = QPlainTextEdit()
        preview.setReadOnly(True)
        def result():
            return normalize(text, *(c.isChecked() for c in checks))
        def display():
            lines = difflib.unified_diff(text.split("\n"), result().split("\n"), "当前", "建议", lineterm="")
            preview.setPlainText("\n".join(lines) or "未发现匹配的问题。")
        for check in checks:
            options.addWidget(check)
            check.setChecked(True)
            check.toggled.connect(display)
        lay.addWidget(preview)
        buttons = QDialogButtonBox(QDialogButtonBox.Cancel)
        buttons.addButton("应用建议", QDialogButtonBox.AcceptRole)
        buttons.accepted.connect(box.accept)
        buttons.rejected.connect(box.reject)
        lay.addWidget(buttons)
        display()
        if box.exec() and w.editor.markdown() == text:
            w.set_mode(0)
            replace_all(w.editor, result())
