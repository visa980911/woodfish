"""功德账簿：指标卡 + 14 天柱状图。"""
from __future__ import annotations

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import (
    QColor,
    QFont,
    QLinearGradient,
    QPainter,
    QPen,
)
from PySide6.QtWidgets import QDialog, QFrame, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from .stats import Stats

INK = "#f2e9dc"
DIM = "#8b8578"
ACCENT = "#ffb066"
BAR = "#d69454"
CARD_BG = "#22222a"
BG = "#17171b"

DIALOG_QSS = f"""
QDialog {{ background: {BG}; }}
QLabel#title {{ color: {INK}; font-size: 16pt; font-weight: 600; }}
QLabel#sub {{ color: {DIM}; font-size: 9pt; }}
QFrame#card {{ background: {CARD_BG}; border-radius: 10px; }}
QLabel#num {{ color: {ACCENT}; font-size: 17pt; font-weight: 700; }}
QLabel#cap {{ color: {DIM}; font-size: 8pt; }}
QFrame#rule {{ background: #2c2c36; max-height: 1px; border: none; }}
"""


def _ui_font(px: int, bold: bool = False) -> QFont:
    f = QFont()
    f.setFamilies(
        ["Microsoft YaHei UI", "Microsoft YaHei", "PingFang SC", "Segoe UI", "Arial"]
    )
    f.setPixelSize(max(6, px))
    if bold:
        f.setWeight(QFont.DemiBold)
    return f


class StatCard(QFrame):
    def __init__(self, caption: str, value: str, parent=None):
        super().__init__(parent)
        self.setObjectName("card")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 11, 14, 11)
        lay.setSpacing(2)

        self.num = QLabel(value)
        self.num.setObjectName("num")
        self.cap = QLabel(caption)
        self.cap.setObjectName("cap")

        lay.addWidget(self.num)
        lay.addWidget(self.cap)
        self.setMinimumHeight(66)


class BarChart(QWidget):
    """14 天柱状图。今天那根高亮，柱顶标数值，其余只在高于日均时标。"""

    def __init__(self, stats: Stats, parent=None):
        super().__init__(parent)
        self.stats = stats
        self.data = stats.recent(14)
        self.setMinimumHeight(168)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)

        w, h = self.width(), self.height()
        pad_l, pad_r, pad_t, pad_b = 8, 8, 22, 26
        plot_w = w - pad_l - pad_r
        plot_h = h - pad_t - pad_b

        peak = max([v for _, v in self.data] + [1])
        top = peak * 1.18
        avg = sum(v for _, v in self.data) / max(len(self.data), 1)

        # 平均线（虚线）。标签留到最后画，否则会被柱子盖住
        avg_y = None
        if avg > 0:
            avg_y = pad_t + plot_h * (1.0 - avg / top)
            p.setPen(QPen(QColor(255, 255, 255, 34), 1, Qt.DashLine))
            p.drawLine(int(pad_l), int(avg_y), int(w - pad_r), int(avg_y))

        # 基线
        p.setPen(QPen(QColor(255, 255, 255, 22), 1))
        p.drawLine(
            int(pad_l), int(pad_t + plot_h), int(w - pad_r), int(pad_t + plot_h)
        )

        n = len(self.data)
        slot = plot_w / n
        bar_w = max(6.0, slot * 0.54)

        for i, (day, val) in enumerate(self.data):
            is_today = i == n - 1
            bh = plot_h * (val / top)
            x = pad_l + slot * i + (slot - bar_w) / 2
            y = pad_t + plot_h - bh

            if val > 0:
                g = QLinearGradient(x, y, x, pad_t + plot_h)
                if is_today:
                    g.setColorAt(0.0, QColor(255, 186, 118))
                    g.setColorAt(1.0, QColor(198, 118, 58))
                else:
                    g.setColorAt(0.0, QColor(BAR))
                    g.setColorAt(1.0, QColor(150, 96, 52))
                p.setPen(Qt.NoPen)
                p.setBrush(g)
                p.drawRoundedRect(
                    QRectF(x, y, bar_w, max(bh, 2.0)),
                    min(4.0, bar_w / 2),
                    min(4.0, bar_w / 2),
                )
            else:
                p.setPen(Qt.NoPen)
                p.setBrush(QColor(255, 255, 255, 18))
                p.drawRoundedRect(QRectF(x, pad_t + plot_h - 3, bar_w, 3.0), 1.5, 1.5)

            # 日期：今天加粗高亮
            p.setFont(_ui_font(9, bold=is_today))
            p.setPen(
                QColor(ACCENT) if is_today else QColor(118, 112, 100, 230)
            )
            p.drawText(
                QRectF(x - 12, h - pad_b + 5, bar_w + 24, 14),
                Qt.AlignHCenter | Qt.AlignTop,
                "今天" if is_today else day[5:],
            )

            # 数值：今天和高于日均的才标，避免 14 个数字挤在一起
            if val > 0 and (is_today or val >= avg):
                p.setFont(_ui_font(9, bold=is_today))
                p.setPen(
                    QColor(255, 214, 170, 240)
                    if is_today
                    else QColor(170, 160, 144, 210)
                )
                p.drawText(
                    QRectF(x - 14, y - 17, bar_w + 28, 14),
                    Qt.AlignHCenter | Qt.AlignBottom,
                    f"{val:,}",
                )

        # 平均线标签：所有柱子画完之后再画，否则会被柱子压住
        if avg_y is not None:
            label = f"日均 {avg:.0f}"
            p.setFont(_ui_font(9))
            tw = p.fontMetrics().horizontalAdvance(label) + 12
            lx, ly = pad_l + 2.0, avg_y - 17.0
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(23, 23, 27, 225))
            p.drawRoundedRect(QRectF(lx, ly, tw, 16), 4, 4)
            p.setPen(QColor(150, 144, 130, 235))
            p.drawText(QRectF(lx, ly, tw, 16), Qt.AlignCenter, label)


class StatsDialog(QDialog):
    def __init__(self, stats: Stats, parent=None):
        super().__init__(parent)
        self.setWindowTitle("功德账簿")
        self.setStyleSheet(DIALOG_QSS)
        self.setMinimumSize(470, 400)
        self.resize(470, 400)

        days = stats.recent(14)
        recent_sum = sum(v for _, v in days)
        avg7 = sum(v for _, v in days[-7:]) / 7.0
        streak = stats.streak()

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 16)
        root.setSpacing(14)

        head = QHBoxLayout()
        title = QLabel("功德账簿")
        title.setObjectName("title")
        sub = QLabel(f"{days[0][0]} — {days[-1][0]}")
        sub.setObjectName("sub")
        head.addWidget(title)
        head.addStretch(1)
        head.addWidget(sub)
        root.addLayout(head)

        cards = QHBoxLayout()
        cards.setSpacing(10)
        cards.addWidget(StatCard("今日功德", f"{stats.today:,}"))
        cards.addWidget(StatCard("总计功德", f"{stats.total:,}"))
        cards.addWidget(StatCard("近 7 天日均", f"{avg7:.0f}"))
        cards.addWidget(StatCard("连续天数", f"{streak} 天"))
        root.addLayout(cards)

        chart = BarChart(stats, self)
        root.addWidget(chart, 1)

        rule = QFrame()
        rule.setObjectName("rule")
        root.addWidget(rule)

        best_day, best_val = stats.best_day()
        foot_parts = []
        if best_val:
            foot_parts.append(f"单日最高 {best_val:,}（{best_day[5:]}）")
        foot_parts.append(f"近 14 天共 {recent_sum:,}")
        foot = QLabel("　·　".join(foot_parts))
        foot.setObjectName("sub")
        root.addWidget(foot)
