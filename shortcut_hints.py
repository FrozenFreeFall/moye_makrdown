"""Keep shortcuts in toolbar hints in sync with the window's menu actions."""
from PySide6.QtWidgets import QToolButton


_COMMANDS = {
    "收起侧栏": "切换侧栏", "展开侧栏": "切换侧栏",
    "切换源码": "切换源码模式", "切换阅读": "切换阅读模式",
    "新建文稿": "新建", "打开文件夹": "打开文件夹…", "查找命令": "查找命令…",
    "显示或隐藏替换栏": "替换", "刷新页面": "刷新知识库", "切换主题": "切换明暗主题",
    "打开使用指南": "使用指南", "恢复默认字号": "默认字号",
}


def _bind_button(button, caption, action):
    def refresh():
        key = action.shortcut().toString()
        key = {"Alt+Left": "Alt+←", "Alt+Right": "Alt+→"}.get(key, key)
        hint = f"{caption}  {key}" if key else caption
        # The Git status button can also carry a live repository message.
        if button.toolTip() == button.accessibleName():
            button.setToolTip(hint)
        button.setAccessibleName(hint)

    action.changed.connect(refresh)
    refresh()


def bind_hints(window):
    actions = {action.text(): action for action in window.actions()}
    for button in window.findChildren(QToolButton):
        caption = button.accessibleName().partition("  ")[0].partition(" (")[0]
        action = actions.get(_COMMANDS.get(caption, caption))
        if action:
            _bind_button(button, caption, action)

    search = actions["搜索知识库"]
    field = window.sidebar.library.search

    def refresh_search():
        key = search.shortcut().toString()
        field.setPlaceholderText(f"搜索标题和正文   {key}" if key else "搜索标题和正文")

    search.changed.connect(refresh_search)
    refresh_search()
