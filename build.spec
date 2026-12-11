# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller 构建配置：精确裁剪，只保留用得到的部分。

默认 hook 会把整个 PySide6 + pygame 全打进去，其中大头是根本不会加载的
opengl32sw.dll（7.3MB 的软件 OpenGL 回退）和一堆没用到的 Qt 模块。
"""
import os
from pathlib import Path

ROOT = Path(os.path.abspath(SPECPATH))   # SPECPATH 就是 spec 所在目录（项目根）
ICON = str(ROOT / "build" / "woodfish.ico")

# 用不到的 Qt 模块：少打一个 DLL 就少几 MB
EXCLUDES = [
    "tkinter",
    "PySide6.QtWebEngineCore",
    "PySide6.QtWebEngineWidgets",
    "PySide6.QtWebChannel",
    "PySide6.QtWebSockets",
    "PySide6.Qt3DCore",
    "PySide6.Qt3DRender",
    "PySide6.Qt3DInput",
    "PySide6.Qt3DLogic",
    "PySide6.Qt3DAnimation",
    "PySide6.Qt3DExtras",
    "PySide6.QtMultimedia",
    "PySide6.QtMultimediaWidgets",
    "PySide6.QtQml",
    "PySide6.QtQuick",
    "PySide6.QtQuickWidgets",
    "PySide6.QtQuickControls2",
    "PySide6.QtSql",
    "PySide6.QtTest",
    "PySide6.QtXml",
    "PySide6.QtNetwork",
    "PySide6.QtOpenGL",
    "PySide6.QtOpenGLWidgets",
    "PySide6.QtPrintSupport",
    "PySide6.QtSvg",
    "PySide6.QtSvgWidgets",
    "PySide6.QtDBus",
    "PySide6.QtConcurrent",
    "PySide6.QtUiTools",
    "PySide6.QtDesigner",
    "PySide6.QtHelp",
    "PySide6.QtSerialPort",
    "PySide6.QtPositioning",
    "PySide6.QtBluetooth",
    "PySide6.QtNfc",
    "PySide6.QtPdf",
    "PySide6.QtPdfWidgets",
    # 程序不联网、不算哈希，连带省掉 libcrypto/libssl（约 2MB）
    "ssl",
    "_ssl",
    "hashlib",
    "_hashlib",
]

# 按文件名片段剔除的二进制/数据。
#   opengl32sw          —— 软件 OpenGL 回退，Qt Widgets 走 raster 引擎，用不到
#   sdl2_ttf / freetype —— pygame 只用来放音，不渲染文字
#   sdl2_image / libjpeg / libpng —— 不放图
#   libcrypto / libssl  —— 只有 QtNetwork / hashlib 依赖，两者都不用
DROP = (
    "opengl32sw",
    "qdirect2d",
    "qminimal",
    "qoffscreen",
    "qt6network",
    "qt6qml",
    "qt6quick",
    "qt6quickcontrols",
    "qt6quickwidgets",
    "qt6sql",
    "qt6test",
    "qt6svg",
    "qt6opengl",
    "qt6printsupport",
    "qt6dbus",
    "qt6concurrent",
    "qt6uitools",
    "qt6designer",
    "qt6pdf",
    "qt6serialport",
    "qt6positioning",
    "qt6bluetooth",
    "qt6nfc",
    "qt6web",
    # 用不到的 Qt 图像/输入插件
    "qtiff",
    "qtga",
    "qicns",
    "qwbmp",
    "qsvg",
    "qtuiotouch",
    # pygame 里与"只放音"无关的部分
    "sdl2_ttf",
    "sdl2_image",
    "freetype",
    "freesansbold",
    "libjpeg",
    "libpng",
    # 加密库（无网络、无哈希需求）
    "libcrypto",
    "libssl",
)


def _keep(entry) -> bool:
    name = entry[0].lower().replace("\\", "/")

    # pygame 的 __init__ 会 add_dll_directory 到自己的包目录，所以只保留
    # pygame/ 下那一份 SDL；根目录那份是 PyInstaller 复制的副本，纯冗余。
    if name in ("sdl2.dll", "sdl2_mixer.dll") and not name.startswith("pygame/"):
        return False

    # mixer 只播 WAV，opus/ogg 是给 mp3/ogg 用的 codec，用不到
    if "libopus" in name or "libogg" in name:
        return False

    if any(p in name for p in DROP):
        # pygame/ 下的 SDL2.dll 与 SDL2_mixer.dll 是放音本体，必须留
        if name.startswith("pygame/") and name.endswith(("sdl2.dll", "sdl2_mixer.dll")):
            return True
        return False
    return True


a = Analysis(
    [str(ROOT / "run.pyw")],
    pathex=[str(ROOT)],
    binaries=[],
    datas=[],
    hiddenimports=["pynput.keyboard._win32", "pynput.mouse._win32"],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=EXCLUDES,
    noarchive=False,
)

# 过滤要在 Analysis 之后、PYZ 构建之前做
a.binaries = [b for b in a.binaries if _keep(b)]
a.datas = [d for d in a.datas if _keep(d)]

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="Woodfish",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=ICON,
)
