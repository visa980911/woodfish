"""全局配置与路径管理。

所有可变状态都落在 %APPDATA%\\Woodfish\\ 下，卸载时删这个目录即可。
"""
from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field
from pathlib import Path

APP_NAME = "Woodfish"
VERSION = "1.0.0"

# --- 触发行为参数（改这里比改逻辑安全）---
MIN_INTERVAL_MS = 65
"""最短触发间隔。低于这个值的连续按键直接丢弃，不计功德、不出声。

为什么要 65ms：木鱼音效本身 ~340ms，若每 10ms 触发一次会叠成噪音。
65ms ≈ 每秒最多 15 声，是"密集但还能分辨每一次"的上限。"""

BURST_WINDOW_MS = 260
"""连击判定窗口。两次敲击间隔小于此值视为同一段连击，用于自动压低音量。"""

MIN_GAIN = 0.52
"""连击状态下音量的最低衰减系数。再低就听不清了。"""

GAIN_STEP = 0.055
"""连击中每多敲一次，音量额外衰减的幅度。"""

EXCLUDE_MODIFIERS = True
"""Ctrl/Shift/Alt/Win 是否不计功德。

默认 True：Ctrl+C 只敲一声，而不是 Ctrl、C 各一声。
在托盘菜单里可以改。"""

MUTE_HOTKEY = ("ctrl", "alt", "m")
"""全局静音热键：Ctrl+Alt+M。"""


def app_dir() -> Path:
    base = os.environ.get("APPDATA") or str(Path.home())
    p = Path(base) / APP_NAME
    p.mkdir(parents=True, exist_ok=True)
    return p


CONFIG_PATH = app_dir() / "config.json"
STATS_PATH = app_dir() / "stats.json"
WAV_PATH = app_dir() / "wood.wav"
SKIN_DIR = app_dir() / "skins"

SIZE_RANGES = {
    "body": (56, 200, 100, "木鱼"),
    "counter": (9, 46, 15, "数字"),
    "mallet": (50, 180, 100, "棒槌"),
}
"""三部分各自的滑块范围：(最小, 最大, 默认, 标签)。棒槌用百分比整数存。"""

POS_RANGES = {
    "mallet_dx": (-45, 45, 0, "左右"),
    "mallet_dy": (-45, 45, 0, "上下"),
}
"""棒槌支点微调，单位是木鱼半径的百分比。"""


@dataclass
class Config:
    # 窗口
    pos_x: int = -1
    pos_y: int = -1
    locked: bool = True          # True = 点击穿透，不挡任何操作
    visible: bool = True

    # 三部分各自独立调大小
    body_size: int = 100         # 木鱼高度（像素）
    counter_size: int = 15       # 数字字号（像素）
    mallet_pct: int = 100        # 棒槌大小（百分比，100 = 标准）
    mallet_dx: int = 0           # 棒槌支点水平偏移（木鱼半径的百分比）
    mallet_dy: int = 0           # 棒槌支点垂直偏移

    skin: str = ""               # 第一帧（静止）贴图，空 = 内置绘制
    skin_hit: str = ""           # 第二帧（被敲）贴图，空 = 第一帧加缩放反馈

    # 行为
    volume: float = 0.80         # 0.0 ~ 1.0
    muted: bool = False
    exclude_modifiers: bool = EXCLUDE_MODIFIERS
    auto_start: bool = False

    # 统计
    show_counter: bool = True

    @classmethod
    def load(cls) -> "Config":
        cfg = cls()
        try:
            data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        except Exception:
            return cfg
        for k, v in data.items():
            if hasattr(cfg, k):
                setattr(cfg, k, v)
        return cfg

    def save(self) -> None:
        tmp = CONFIG_PATH.with_suffix(".tmp")
        try:
            tmp.write_text(
                json.dumps(asdict(self), ensure_ascii=False, indent=2), encoding="utf-8"
            )
            tmp.replace(CONFIG_PATH)
        except Exception:
            pass
