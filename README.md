# CMD4Linux
**修复了Linux无法使用CMD的重大Bug

CMD for Linux 是面向 Linux 和 WSL 的 CMD 兼容命令解释器。它提供交互式命令行和桌面窗口，支持常用 CMD 内置命令、UTF-8 批处理脚本，以及从 CMD 会话运行 Linux 程序。

## 快速开始

Linux x86-64 发行版需要 glibc 2.35 或更新版本，可用于原生 Linux 或 WSL 2 中满足条件的发行版。单文件可执行程序包含 Python 运行时和窗口组件。

从项目的 [dist](dist/) 目录取得 [发行包](dist/cmd4linux-linux-x86_64.tar.gz)。在 Linux 中进入发行包所在目录，解压并启动。

```sh
tar -xzf cmd4linux-linux-x86_64.tar.gz
./cmd
```

也可以单独下载 [可执行文件](dist/cmd)。如果从 Windows 复制文件后丢失了执行权限，运行 `chmod +x cmd`。下载完整的 `dist` 目录后，可在该目录下运行 `sha256sum -c SHA256SUMS` 校验文件。

| 命令 | 用途 |
| --- | --- |
| `./cmd` | 进入交互式 CMD 会话 |
| `./cmd /C 'echo Hello & dir /b'` | 执行命令后退出 |
| `./cmd /K 'echo Ready'` | 执行命令后保留会话 |
| `./cmd --gui` | 打开桌面窗口 |
| `./cmd /?` | 查看启动选项 |

在 Bash 等外层 shell 中，用单引号把整条 CMD 命令传给 `/C` 或 `/K`，避免外层 shell 提前解析管道和重定向。进入 CMD 后可直接输入 `HELP` 或其他命令。

## 桌面窗口

运行 `./cmd --gui` 需要 X11 显示环境。Wayland 桌面可通过 XWayland 打开窗口。已在 WSL 的 Xfce 桌面安装启动器时，可直接点击 **CMD for Linux** 图标。

如需添加到 Linux 应用菜单，在解压目录中执行以下命令。桌面的应用启动器需能从 `PATH` 找到 `cmd`。

```sh
sudo install -m 755 cmd /usr/local/bin/cmd
install -Dm644 cmd.desktop "$HOME/.local/share/applications/cmd.desktop"
```

窗口默认优先使用 16 像素的 Consolas。WSL 可直接读取 `/mnt/c/Windows/Fonts` 中的本机字体。字体按 Consolas、Lucida Console、Liberation Mono、DejaVu Sans Mono、系统等宽字体的顺序选用。Windows 字体由宿主机提供，中文显示由系统字体补齐，例如 Noto Sans CJK。

| 快捷键或操作 | 用途 |
| --- | --- |
| `F1` 或右键选择「命令帮助 (HELP)」 | 按命令名或中文说明搜索，查看语法、选项和示例 |
| `Ctrl+Shift+C` / `Ctrl+Shift+V` | 复制选中文字或粘贴 |
| `Ctrl+C` | 有选中文字时复制，否则中断前台命令 |
| `Ctrl+L` 或右键选择「清屏」 | 清除屏幕内容 |
| `Shift+PgUp` / `Shift+PgDn` | 翻看历史输出，也可用鼠标滚轮或右侧滚动条 |

## CMD 命令和批处理

`HELP` 按字母顺序列出内置命令和别名。`HELP DIR` 和 `DIR /?` 显示同一份详细帮助。

- **文件与目录** 支持 `DIR`、`CD`、`MD`、`RD`、`COPY`、`MOVE`、`REN`、`DEL` 和 `TYPE`。`C:\` 对应 Linux 的 `/`，内置命令也接受 Linux 路径。文件名和 Linux 程序名遵循 Linux 的大小写规则。
- **命令组合** 支持 `&`、`&&`、`||`、管道 `|`、重定向 `>`、`>>`、`<` 和 `2>&1`，以及 `^` 转义。
- **批处理控制** 支持 `.bat` 和 `.cmd`，包括 `IF`、`FOR`、`FOR /D`、`FOR /L`、`FOR /R`、`GOTO`、`CALL :label`、`SHIFT` 和 `EXIT /B`。
- **变量与参数** 可通过 `SET` 设置变量，用 `%name%` 读取变量。批处理可使用 `%0` 至 `%9`、`%*` 和常见 `%~` 修饰符。`SETLOCAL ENABLEDELAYEDEXPANSION` 或启动选项 `/V:ON` 可启用 `!name!` 延迟展开。
- **Linux 程序** 可通过 `PATH` 或显式路径调用，例如 `./cmd /C '/bin/uname -s'`。传给 Linux 程序的路径和选项应使用该程序接受的格式。

将以下内容保存为 UTF-8 编码的 `demo.cmd`。

```bat
@ECHO OFF
SETLOCAL
ECHO Hello, %~1
FOR /L %%i IN (1,1,3) DO ECHO %%i
ENDLOCAL
EXIT /B 0
```

在 Linux shell 中运行 `./cmd /C 'demo.cmd "Linux user"'`，或进入 CMD 后输入 `demo.cmd "Linux user"`。批处理中的循环变量写作 `%%i`，在交互式 CMD 中输入同一条 `FOR` 时写作 `%i`。

### 兼容范围

当前的命令和选项以 `HELP` 为准。依赖 Windows 接口的脚本，例如调用 `pathping`、访问注册表或直接运行 Windows 可执行文件，需要相应的 Windows 运行环境。`FOR /F`、旧版 Windows 代码页和部分 `cmd.exe` 边缘解析规则尚未实现。

## 从源码运行、构建和测试

在项目根目录执行 `python3 cmd` 即可从源码启动命令行。需要 Python 3.10 或更新版本。桌面模式还需要 Tkinter 和 pyte。

以下是在 Ubuntu 22.04 上构建单文件发行版的命令。

```sh
sudo apt install python3-venv python3-tk libpython3.10 binutils
python3 -m venv .venv
.venv/bin/python -m pip install pyinstaller==6.16.0 pyte==0.8.2
.venv/bin/python cmd --gui
PYTHON=.venv/bin/python sh build-linux.sh
```

构建脚本应在目标架构的 Linux 上运行，输出位于 `dist/`，包括可执行文件、压缩包和 `SHA256SUMS`。

```sh
# 测试源码
.venv/bin/python -m unittest discover -s tests -v

# 测试构建后的命令行程序
CMD4LINUX_TEST_BINARY=dist/cmd .venv/bin/python -m unittest discover -s tests -p test_cmd.py -v
```

源码测试在可连接的 X11 显示环境中检查桌面窗口、剪贴板和 F1 帮助。缺少图形依赖或 `DISPLAY` 时会跳过桌面测试。无桌面的 Linux 环境可通过 `xvfb-run -a .venv/bin/python -m unittest discover -s tests -v` 运行。

## 项目结构

| 路径 | 用途 |
| --- | --- |
| [cmd](cmd) | 源码启动入口 |
| [cmdlinux/](cmdlinux/) | 命令解释器、内置命令、桌面窗口和帮助 |
| [tests/](tests/) | 命令行与桌面测试 |
| [cmd.desktop](cmd.desktop) | Linux 桌面启动器 |
| [build-linux.sh](build-linux.sh) | Linux 发行包构建脚本 |
