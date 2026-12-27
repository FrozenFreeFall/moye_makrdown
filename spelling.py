"""On-demand, offline English dictionary. No document is sent to a service."""
from functools import lru_cache
import re

from PySide6.QtWidgets import (QComboBox, QDialog, QHBoxLayout, QLabel, QListWidget, QMessageBox,
                               QPushButton, QVBoxLayout)

from highlight import units


@lru_cache(maxsize=1)
def dictionary():
    from spellchecker import SpellChecker
    return SpellChecker(language="en", distance=1)


def unknown_words(w):
    source = w.editor.markdown()
    skip = set()
    for token in w.markdown_parser.parse(source):
        if token.type in ("fence", "code_block", "math_block", "front_matter", "metadata") and token.map:
            skip.update(range(*token.map))
    ignore = set(w.settings.value("knownWords", [], type=list))
    ignore.update("android git github kotlin markdown mermaid html pdf ios linux jetpack windows python latex".split())
    words = []
    checker = dictionary()
    ignored = re.compile(r"`+[^`]*`+|https?://\S+|\]\([^)]+\)|\S+@\S+|\$[^$]*\$")
    for i, row in enumerate(source.split("\n")):
        if i in skip:
            continue
        cleaned = ignored.sub(lambda m: " " * len(m[0]), row)
        for match in re.finditer(r"(?<![a-zA-Z_0-9])[A-Za-z][a-z]{2,30}(?![a-zA-Z_0-9])", cleaned):
            word = match[0]
            if word.lower() in ignore or word in checker:
                continue
            words.append((word, i, units(row[:match.start()])))
    return words


def check(w):
    try:
        words = unknown_words(w)
    except (OSError, ValueError) as err:
        QMessageBox.warning(w, "无法载入英文词典", str(err))
        return
    if not words:
        QMessageBox.information(w, "英文拼写", "未发现词典外的英文单词。")
        return
    if w.mode == 2:
        w.set_mode(0)
    dlg = QDialog(w)
    dlg.setWindowTitle("英文拼写检查")
    dlg.resize(590, 430)
    layout = QVBoxLayout(dlg)
    layout.addWidget(QLabel("请核对专有名词。可选择建议或输入替换词，逐处修改。"))
    listing = QListWidget()
    layout.addWidget(listing)
    combo = QComboBox()
    combo.setEditable(True)
    layout.addWidget(combo)
    row = QHBoxLayout()
    layout.addLayout(row)
    def focus(n):
        combo.clear()
        if n < 0:
            return
        word, line, pos = words[n]
        w.editor.jump(line)
        at = w.editor.textCursor().block().position() + pos
        w.editor._select(at, at+len(word))
        engine = dictionary()
        options = sorted(engine.candidates(word) or [], key=lambda v: (-engine[v], v))
        combo.addItems([s.capitalize() if word[0].isupper() else s for s in options[:10]])
    listing.currentRowChanged.connect(focus)
    def refresh():
        listing.clear()
        for word, line, pos in words:
            listing.addItem(f"第 {line+1} 行    {word}")
        if words:
            listing.setCurrentRow(0)
        else:
            dlg.accept()
    def apply(ignore):
        n = listing.currentRow()
        if n < 0:
            return
        word = words[n][0]
        if ignore:
            known = w.settings.value("knownWords", [], type=list)
            w.settings.setValue("knownWords", known+[word.lower()])
        else:
            replacement = combo.currentText().strip()
            if not replacement or w.editor.textCursor().selectedText() != word:
                return
            w.editor.insertPlainText(replacement)
        words[:] = unknown_words(w)
        refresh()
    for label, fn in [("加入个人词典", lambda: apply(True)), ("替换此处", lambda: apply(False)), ("完成", dlg.accept)]:
        b = QPushButton(label)
        b.clicked.connect(fn)
        row.addWidget(b)
    refresh()
    dlg.exec()
