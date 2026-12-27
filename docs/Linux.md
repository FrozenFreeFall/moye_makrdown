# Markleaf Linux x64 便携版

适用于 x86-64 桌面系统，需要 glibc 2.34 或更高版本。程序自带 Python、PySide6 和编辑器依赖，解压后可以离线使用。请把整个文件夹放在允许执行程序的磁盘上。

在压缩包所在目录打开终端，运行以下命令。

```sh
tar -xzf Markleaf-Linux-x64.tar.gz
./Markleaf/Markleaf
```

也可以把文稿路径传给启动器，例如 `./Markleaf/Markleaf "我的笔记.md"`。进入编辑器后按 `F1` 查看使用指南。设置和本地快照默认保存在 `~/.local/share/Markleaf/`，也会遵循 `XDG_DATA_HOME`。

## 启动问题

- 如果中文显示为方框，请安装中文字体，例如 Noto Sans CJK SC。
- 如果终端提示缺少 `libGL.so.1` 或无法加载 Qt 的 `xcb` 插件，请检查桌面运行库。Debian 12 和 Ubuntu 24.04 可以用以下命令补齐常见依赖。

```sh
sudo apt install fonts-noto-cjk libgl1 libegl1 libx11-xcb1 libxkbcommon-x11-0 libxcb-cursor0 libxcb-icccm4 libxcb-keysyms1 libxcb-randr0 libxcb-shape0 libxcb-sync1 libxcb-xfixes0
```

- 在无图形界面的终端中，可用 `QT_QPA_PLATFORM=offscreen ./Markleaf/Markleaf --self-test` 检查编辑器、词典、公式、流程图和导出功能。退出码为 0 表示通过。
- 需要版本管理时，请另外安装 Git。Linux 上的默认打开方式由桌面环境管理。

## 包内组件

启动器使用 [CPython 3.12](https://github.com/astral-sh/python-build-standalone) 和动态加载的 [Qt for Python](https://pyside.org/)（LGPLv3）。Markleaf 的许可见 `LICENSE`。Python 及各依赖的版本、许可和项目地址可在 `python/lib/python3.12/LICENSE.txt` 和 `python/lib/python3.12/site-packages/*.dist-info/` 中查看。
