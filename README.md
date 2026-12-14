# 墨页

面向中文写作的本地 Markdown 编辑器，基于 Python 和 PySide6。打开和保存的都是普通文本文件。

![墨页编辑界面](docs/界面预览.png)

## 在 Windows 上使用

双击 `启动墨页.cmd` 或 `dist\墨页\墨页.exe`，也可把 Markdown 文件拖到程序图标上。首次启动会显示一份可编辑的指南，之后按 F1 可随时打开。

打包版已包含运行环境。换电脑时复制 `dist\墨页-Windows-x64.zip`，完整解压后运行文件夹中的 `墨页.exe`。请保留同目录的 `_internal` 文件夹。

- **编辑**　当前行显示 Markdown 标记，移开光标后自动呈现常见标题、加粗、斜体、行内代码、引用、删除线、列表和独立成行的本地图片。点击非编辑行的方框可完成任务。列表行末按回车继续，空列表项再按回车退出。
- **源码**　显示全部标记。编辑与源码使用同一个文本缓冲区，切换时保留撤销记录。
- **阅读**　查看完整表格、代码高亮、图片和排版。使用左侧大纲跳到对应章节。查找替换作用于 Markdown 原文，从阅读模式查找会切回编辑。
- **文件**　左上角文件夹按钮可打开目录，双击文件树中的文稿切换文件。按 Ctrl + S 保存。通过「文件」菜单可导出 PDF 和独立的 HTML，已加载的本地图片会一并嵌入。

## 表格编辑

打开 [表格编辑示例](docs/表格编辑示例.md)，在「编辑」模式下单击任意单元格即可输入文字。[查看工具栏预览](docs/表格编辑预览.png)

按 **Ctrl + T** 新建表格，在网格上移动鼠标预览大小，单击选定范围，或手动填写行数和列数后按回车。**行数包含表头**，例如 4 行 × 3 列会生成 1 行表头和 3 行数据。

编辑单元格时，表格上方会显示工具栏。点击网格图标或按 Ctrl + T 可调整当前表格大小，缩小时如果会丢失内容，墨页会先请你确认。三个对齐按钮用于设置当前列的左对齐、居中或右对齐。右键单击单元格或点击「更多」，可以插入、移动或删除行列，复制表格、格式化表格源码或删除整张表。

| 表格内的快捷键 | 操作 |
| --- | --- |
| 方向键 | 移动光标，到达单元格边界后可进入相邻单元格 |
| Tab / Shift + Tab | 前往下一格 / 上一格，在最后一格按 Tab 会新增一行 |
| Shift + Enter | 在单元格内换行 |
| Ctrl + Enter | 在当前行下方插入一行 |
| Alt + ↑ / ↓ | 上移或下移当前行 |
| Alt + ← / → | 左移或右移当前列 |
| Ctrl + Shift + Backspace | 删除当前行 |
| Esc | 退出表格，回到正文 |

可视化编辑适用于文档顶层的标准 Markdown 表格。单元格内的竖线会自动转义，换行会保存为 `<br>`。嵌套在列表或引用等结构中的表格保留源码形式。

## 代码块高亮

可直接用墨页打开 [Java、Kotlin 和 XML 示例](docs/代码高亮示例.md) 查看效果。

从「段落 → 代码块语言」选择语言可插入代码块。先选中多行代码也可以直接包成代码块。在已有代码块上右键选择「代码块语言」即可切换，选择「纯文本」可关闭高亮。

也可以直接在三个反引号或波浪号后写语言名。支持 Java、Kotlin、XML、Python、JavaScript、TypeScript、JSON、HTML、CSS、SQL、C、C++、C#、Go、Shell、YAML 等。语言名不区分大小写，Kotlin 也可写成 `kt` 或 `kts`，Android 布局文件可写成 `xml` 或 `axml`。

````markdown
```java
public class Welcome {
    public static String hello() { return "你好，墨页"; }
}
```

```kotlin
fun greet(name: String) = "你好，$name！"
```

```xml
<TextView android:text="墨页" android:textSize="18sp" />
```
````

编辑、源码和阅读模式都支持高亮，导出 HTML 或 PDF 时使用浅色配色。未标注语言、无法识别语言或超过 10 万字符的单个代码块以等宽纯文本显示。

## 常用操作

| 功能 | 快捷键 |
| --- | --- |
| 新建、打开、保存 | Ctrl + N、Ctrl + O、Ctrl + S |
| 另存为、打开文件夹 | Ctrl + Shift + S、Ctrl + Shift + O |
| 加粗、斜体、链接 | Ctrl + B、Ctrl + I、Ctrl + K |
| 正文、各级标题 | Ctrl + 0、Ctrl + 1 至 6 |
| 任务列表、代码块、表格 | Ctrl + Shift + X、Ctrl + Shift + K、Ctrl + T |
| 插入本地图片、粘贴截图 | Ctrl + Shift + I、Ctrl + V |
| 查找、替换、上下跳转 | Ctrl + F、Ctrl + H、Shift + Enter / Enter |
| 切换源码、阅读 | Ctrl + /、Ctrl + Shift + R |
| 侧栏、主题 | Ctrl + Shift + L、Ctrl + Shift + D |
| 专注模式、退出专注 | F8、Esc |
| 缩放、恢复默认 | Ctrl + 鼠标滚轮、点击右下角百分比 |
| 导出 PDF | Ctrl + P |

## 文件与恢复

- 新建和另存为默认写入 UTF-8。覆盖保存会保留原有编码和主要换行符。支持 UTF-8、GB18030、带字节序标记的 UTF-16 / UTF-32。保存前会检查原文件是否在别处更改。
- 编辑暂停约 1.2 秒后，未保存的内容会以明文写入本机的应用数据目录（通常为 `%LOCALAPPDATA%\Moye`，受限环境可能为 `%USERPROFILE%\AppData\LocalLow\Moye`）。正常保存或放弃修改时会清除对应草稿。异常退出后，直接启动墨页可选择恢复。该目录也保存显示设置和最近文件路径。
- 先保存文稿，再插入图片。来自剪贴板或文稿目录之外的图片会保存到文稿旁的 `assets` 目录。移动文稿或跨目录另存时，请同时复制相关图片，并保留原有的相对位置。
- 本地图片限文稿目录及子目录中的 PNG、JPEG、WebP、BMP 和 GIF（取静态帧），单张最多 32 MiB、4000 万像素。不自动下载外链图片，不执行原始 HTML。在阅读模式中点击 HTTP(S) 链接会交由默认浏览器打开。
- 即时排版覆盖常用语法，复杂嵌套以阅读模式或导出效果为准。当前版本没有数学公式和 Mermaid 图表渲染。

## 运行源码与打包

已在 Windows 11 x64、Python 3.14 上构建和测试。在本目录打开 PowerShell，使用已安装的 Python 3.11 或更新版本执行以下命令。

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe main.py
```

启动时可以在脚本名后追加要打开的文件路径。运行测试与重新生成 Windows 便携版可使用以下命令。

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\build.ps1
```

构建脚本会在项目内的虚拟环境安装依赖，测试通过后生成 `dist\墨页` 目录和同内容的便携压缩包。首次安装依赖需要联网，日常写作和导出可离线进行。
