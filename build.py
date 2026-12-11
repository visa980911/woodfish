"""一键打包成单文件 exe。

用法：
    .venv\\Scripts\\python.exe build.py

产物在 dist\\Woodfish.exe，双击即可运行，不含控制台窗口。
"""
from __future__ import annotations

import struct
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PY = ROOT / ".venv" / "Scripts" / "python.exe"
BUILD = ROOT / "build"
ICON = BUILD / "woodfish.ico"


def _make_ico(path: Path) -> None:
    """把 make_icon() 渲染成多尺寸 PNG，再包成 ICO 容器。

    不依赖 Pillow：ICO 从 Vista 起允许直接嵌入 PNG 数据。
    """
    sys.path.insert(0, str(ROOT))
    from PySide6.QtCore import QBuffer, QByteArray
    from PySide6.QtWidgets import QApplication

    from woodfish.app import make_icon

    app = QApplication.instance() or QApplication([])
    icon = make_icon()
    sizes = [16, 24, 32, 48, 64, 128, 256]

    blobs = []
    for s in sizes:
        pm = icon.pixmap(s, s)
        ba = QByteArray()
        buf = QBuffer(ba)
        buf.open(QBuffer.WriteOnly)
        pm.save(buf, "PNG")
        buf.close()
        blobs.append((s, bytes(ba)))

    header = struct.pack("<HHH", 0, 1, len(blobs))
    offset = 6 + 16 * len(blobs)
    entries = b""
    for s, data in blobs:
        dim = 0 if s >= 256 else s
        entries += struct.pack(
            "<BBBBHHII", dim, dim, 0, 0, 1, 32, len(data), offset
        )
        offset += len(data)

    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "wb") as f:
        f.write(header + entries)
        for _, data in blobs:
            f.write(data)
    del app


def main() -> int:
    if not PY.exists():
        print(f"venv 不存在: {PY}")
        return 1

    print("[1/2] 生成图标 ...")
    _make_ico(ICON)
    print(f"      -> {ICON}")

    print("[2/2] PyInstaller 打包（按 build.spec 裁剪）...")
    cmd = [
        str(PY),
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--distpath",
        str(ROOT / "dist"),
        "--workpath",
        str(BUILD / "work"),
        str(ROOT / "build.spec"),
    ]
    print("      " + " ".join(cmd))
    r = subprocess.run(cmd, cwd=str(ROOT))
    if r.returncode != 0:
        print("打包失败")
        return r.returncode

    out = ROOT / "dist" / "Woodfish.exe"
    print(f"完成: {out}  ({out.stat().st_size / 1048576:.1f} MB)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
