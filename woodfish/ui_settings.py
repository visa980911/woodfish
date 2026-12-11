"""外观设置：木鱼/数字/棒槌 三条大小刻度 + 棒槌位置微调，拖动即时生效。"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSlider,
    QVBoxLayout,
)

from .config import POS_RANGES, SIZE_RANGES

DIALOG_QSS = """
QDialog { background: #17171b; }
QLabel#title   { color: #f2e9dc; font-size: 13pt; font-weight: 600; }
QLabel#section { color: #9c948a; font-size: 9pt; padding-top: 4px; }
QLabel#name    { color: #cfc6b6; font-size: 10pt; }
QLabel#val     { color: #ffb066; font-size: 10pt; font-weight: 600; }
QLabel#tip     { color: #7d776c; font-size: 8pt; }
QSlider::groove:horizontal {
    height: 4px; background: #33333d; border-radius: 2px;
}
QSlider::sub-page:horizontal {
    background: #c8823f; border-radius: 2px;
}
QSlider::add-page:horizontal {
    background: #33333d; border-radius: 2px;
}
QSlider::handle:horizontal {
    background: #ffcf9a; width: 13px; margin: -6px 0; border-radius: 6px;
}
QSlider::handle:horizontal:hover { background: #ffe0bd; }
QSlider::handle:horizontal:pressed { background: #ffffff; }
QPushButton {
    background: #26262e; color: #ddd3c4; border: 1px solid #3a3a44;
    border-radius: 6px; padding: 6px 14px; font-size: 9pt;
}
QPushButton:hover { background: #303039; border-color: #4a4a56; }
QPushButton:pressed { background: #1d1d24; }
"""


def _fmt(key: str, v: int) -> str:
    if key in ("mallet_dx", "mallet_dy"):
        return f"{v:+d}"
    return f"{v} %" if key == "mallet" else f"{v} px"


class SizeDialog(QDialog):
    """on_change(kind, value) 会被高频调用（每移动一格一次），
    所以回调里只做 set_sizes + 存盘，别加动画或弹窗。"""

    def __init__(
        self,
        body: int,
        counter: int,
        mallet_pct: int,
        mallet_dx: int,
        mallet_dy: int,
        on_change,
        on_reset,
    ):
        super().__init__(None, Qt.Window | Qt.WindowStaysOnTopHint)
        self.setWindowTitle("外观设置")
        self.setStyleSheet(DIALOG_QSS)
        self.setFixedWidth(380)
        self._on_change = on_change
        self._on_reset = on_reset
        self._sliders: dict[str, QSlider] = {}
        self._values: dict[str, QLabel] = {}

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 16, 20, 14)
        root.setSpacing(10)

        title = QLabel("外观设置")
        title.setObjectName("title")
        root.addWidget(title)

        current = {
            "body": body,
            "counter": counter,
            "mallet": mallet_pct,
            "mallet_dx": mallet_dx,
            "mallet_dy": mallet_dy,
        }

        root.addWidget(self._section("大小"))
        root.addLayout(self._group(SIZE_RANGES, current))
        root.addWidget(self._section("棒槌位置"))
        root.addLayout(self._group(POS_RANGES, current))

        tip = QLabel("拖动滑块时木鱼会实时变化，关掉窗口不会丢设置")
        tip.setObjectName("tip")
        tip.setWordWrap(True)
        root.addWidget(tip)

        btns = QHBoxLayout()
        btns.addStretch(1)
        rst = QPushButton("恢复默认")
        rst.clicked.connect(self._reset)
        ok = QPushButton("关闭")
        ok.clicked.connect(self.close)
        btns.addWidget(rst)
        btns.addWidget(ok)
        root.addLayout(btns)

    # ---------- 内部 ----------
    @staticmethod
    def _section(text: str) -> QLabel:
        lab = QLabel(text)
        lab.setObjectName("section")
        return lab

    def _group(self, ranges: dict, current: dict) -> QGridLayout:
        grid = QGridLayout()
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(10)
        for row, (key, (lo, hi, _default, name)) in enumerate(ranges.items()):
            lab = QLabel(name)
            lab.setObjectName("name")

            s = QSlider(Qt.Horizontal)
            s.setRange(lo, hi)
            s.setValue(int(current[key]))
            s.setPageStep(max(1, (hi - lo) // 10))
            s.valueChanged.connect(lambda v, k=key: self._changed(k, v))

            val = QLabel(_fmt(key, int(current[key])))
            val.setObjectName("val")
            val.setFixedWidth(54)
            val.setAlignment(Qt.AlignRight | Qt.AlignVCenter)

            grid.addWidget(lab, row, 0)
            grid.addWidget(s, row, 1)
            grid.addWidget(val, row, 2)
            self._sliders[key] = s
            self._values[key] = val

        grid.setColumnMinimumWidth(0, 44)
        grid.setColumnStretch(1, 1)
        return grid

    def _changed(self, key: str, v: int) -> None:
        self._values[key].setText(_fmt(key, v))
        self._on_change(key, v)

    def _reset(self) -> None:
        merged = {**SIZE_RANGES, **POS_RANGES}
        for key, rng in merged.items():
            self._sliders[key].setValue(rng[2])
        self._on_reset()
