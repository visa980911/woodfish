"""桌面悬浮木鱼：无边框、置顶、可点击穿透、自绘、支持贴图皮肤。

几何约定（d = 木鱼直径）：
    窗口宽 = 1.30d，高 = 1.50d
    圆心 y = 0.65d，半径 0.5d
顶部留 0.025d 余量，正好装下敲击扩散环（1.25r），不会被窗口边界切掉。

穿透用 Windows 的 WS_EX_TRANSPARENT 扩展样式实现（ctypes 直调，不依赖
pywin32）。锁定态下窗口对鼠标完全透明，鼠标事件直接落到下面的程序上。
"""
from __future__ import annotations

import ctypes
import math
import time
from collections import deque
from ctypes import wintypes

from PySide6.QtCore import QPoint, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetricsF,
    QImage,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QRadialGradient,
)
from PySide6.QtWidgets import QWidget

# ---------- Win32 扩展样式 ----------
_GWL_EXSTYLE = -20
_WS_EX_LAYERED = 0x00080000
_WS_EX_TRANSPARENT = 0x00000020
_WS_EX_TOOLWINDOW = 0x00000080

_user32 = ctypes.windll.user32
_GetLong = getattr(_user32, "GetWindowLongPtrW", _user32.GetWindowLongW)
_GetLong.restype = ctypes.c_ssize_t
_GetLong.argtypes = [wintypes.HWND, ctypes.c_int]
_SetLong = getattr(_user32, "SetWindowLongPtrW", _user32.SetWindowLongW)
_SetLong.restype = ctypes.c_ssize_t
_SetLong.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]


def apply_click_through(hwnd: int, enable: bool) -> None:
    try:
        style = _GetLong(hwnd, _GWL_EXSTYLE)
        if enable:
            style |= _WS_EX_LAYERED | _WS_EX_TRANSPARENT | _WS_EX_TOOLWINDOW
        else:
            style &= ~_WS_EX_TRANSPARENT
        _SetLong(hwnd, _GWL_EXSTYLE, style)
    except Exception:
        pass


_HWND_TOPMOST = -1
_SWP_NOSIZE = 0x0001
_SWP_NOMOVE = 0x0002
_SWP_NOACTIVATE = 0x0010


def reassert_topmost(hwnd: int) -> None:
    """把窗口重新按回最顶层。

    Qt 的 WindowStaysOnTopHint 只在创建时生效一次。之后只要别的东西动过
    z-order（全屏程序退出、其他置顶窗、UAC 切换桌面、显示器休眠唤醒），
    本窗口就可能被压下去，而且不会自己回来。So 定期重按一次。

    NOACTIVATE 保证不会把焦点从用户正在用的窗口抢走。
    """
    try:
        _user32.SetWindowPos(
            hwnd,
            _HWND_TOPMOST,
            0,
            0,
            0,
            0,
            _SWP_NOMOVE | _SWP_NOSIZE | _SWP_NOACTIVATE,
        )
    except Exception:
        pass


class WoodfishOverlay(QWidget):
    moved = Signal(int, int)
    clicked = Signal()

    def __init__(
        self,
        locked: bool = True,
        body: int = 100,
        counter: int = 15,
        mallet_pct: int = 100,
        mallet_dx: int = 0,
        mallet_dy: int = 0,
    ):
        super().__init__(
            None,
            Qt.FramelessWindowHint
            | Qt.WindowStaysOnTopHint
            | Qt.Tool
            | Qt.NoDropShadowWindowHint,
        )
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setWindowTitle("Woodfish")

        self._locked = locked
        self._body = max(48, int(body))
        self._counter = max(8, int(counter))
        self._mallet_pct = max(40, min(200, int(mallet_pct)))
        self._mallet_dx = max(-45, min(45, int(mallet_dx)))
        self._mallet_dy = max(-45, min(45, int(mallet_dy)))
        self._pulse = 0.0        # 敲击缩放，1.0 -> 0.0
        self._ring = 0.0         # 扩散环进度 0.0 -> 1.0
        self._num_phase = 0.0    # 数字跳动进度 1.0 -> 0.0
        self.today = 0
        self.show_counter = True
        self._toast = ""
        self._toast_until = 0.0
        self._skin: QPixmap | None = None        # 第一帧：静止
        self._skin_hit: QPixmap | None = None    # 第二帧：被敲
        self._skin_cache_still: QPixmap = QPixmap()
        self._skin_hit_cache: QPixmap = QPixmap()
        self._skin_cache_key = (-1, False)
        self._sil: QPixmap = QPixmap()          # 皮肤剪影，用于扩散光晕
        self._sil_key = None
        self._skin_has_alpha = True             # 最近一次加载的图是否带透明通道
        self._drag_pos: QPoint | None = None
        self._press_pos: QPoint | None = None

        self._timer = QTimer(self)
        self._timer.setInterval(16)
        self._timer.timeout.connect(self._tick)
        self._apply_size()

        self._holding = False

        # 定期重申置顶：Qt 的 WindowStaysOnTopHint 只生效一次，
        # 别的东西动过 z-order 之后窗口会掉下去且不会自己回来。
        self._top_timer = QTimer(self)
        self._top_timer.setInterval(4000)
        self._top_timer.timeout.connect(self._keep_topmost)
        self._top_timer.start()

    # ---------- 尺寸 ----------
    def _metrics(self) -> tuple[float, float]:
        """(顶部留白, 窗口宽度)。两者都随棒槌大小变化。"""
        d = self._body
        r = d / 2.0
        ms = self._mallet_pct / 100.0
        # 槌头抬到最高时到圆心的距离 ≈1.61r*ms，顶部必须装得下
        top_pad = r * max(0.74, 1.62 * ms - 1.0) + 6.0
        # 支点被往上调时，顶部还得再加同样的位移，否则槌头会顶出窗口
        if self._mallet_dy < 0:
            top_pad += r * (-self._mallet_dy / 100.0)
        # 支点在 cx+1.10r*ms 处，右侧也要留出槌头
        need_w = (0.95 + 0.62 * ms) * d + 0.20 * d
        if self._mallet_dx > 0:
            need_w += r * (self._mallet_dx / 100.0)
        return top_pad, max(d * 1.90, need_w)

    def _apply_size(self) -> None:
        top_pad, w = self._metrics()
        d = self._body
        h = top_pad + d + self._counter * 1.45 + 12
        self.setFixedSize(int(w), int(h))
        self._skin_cache_key = (-1, False)
        self.update()

    def set_sizes(
        self,
        body: int | None = None,
        counter: int | None = None,
        mallet_pct: int | None = None,
        mallet_dx: int | None = None,
        mallet_dy: int | None = None,
    ) -> None:
        """三部分独立改大小 + 棒槌位置微调，以窗口中心为基准，木鱼不跳位。"""
        changed = False
        if body is not None and int(body) != self._body:
            self._body = max(48, int(body))
            changed = True
        if counter is not None and int(counter) != self._counter:
            self._counter = max(8, int(counter))
            changed = True
        if mallet_pct is not None and int(mallet_pct) != self._mallet_pct:
            self._mallet_pct = max(40, min(200, int(mallet_pct)))
            changed = True
        if mallet_dx is not None:
            v = max(-45, min(45, int(mallet_dx)))
            if v != self._mallet_dx:
                self._mallet_dx = v
                changed = True
        if mallet_dy is not None:
            v = max(-45, min(45, int(mallet_dy)))
            if v != self._mallet_dy:
                self._mallet_dy = v
                changed = True
        if not changed:
            return

        old_center = self.frameGeometry().center()
        self._apply_size()
        if self.isVisible():
            self.move(
                old_center.x() - self.width() // 2,
                old_center.y() - self.height() // 2,
            )

    @property
    def body_size(self) -> int:
        return self._body

    @property
    def counter_size(self) -> int:
        return self._counter

    @property
    def mallet_pct(self) -> int:
        return self._mallet_pct

    # ---------- 皮肤 ----------
    def set_skin(self, path: str, hit: bool = False) -> bool:
        """加载贴图帧。hit=False 是静止帧，hit=True 是被敲帧。

        传空字符串清空该帧。返回是否成功。
        """
        attr = "_skin_hit" if hit else "_skin"
        if not path:
            setattr(self, attr, None)
            self._skin_cache_key = (-1, False)
            self.update()
            return True
        pm = QPixmap(path)
        if pm.isNull():
            return False
        # 原样使用：用户传的是已经抠好的透明图，不做任何像素级改动。
        # 自动去白底会把主体里的白色、浅色边缘一起吃掉，得不偿失。
        setattr(self, attr, pm)
        self._skin_has_alpha = pm.hasAlphaChannel()
        self._skin_cache_key = (-1, False)
        self._sil_key = None
        self.update()
        return True

    def has_hit_frame(self) -> bool:
        return self._skin_hit is not None

    def _skin_for_paint(self, hit: bool) -> QPixmap:
        key = (self._body, hit)
        if self._skin_cache_key == key:
            # 注意：这里曾经错写成 self._skin_cache（不存在的属性），
            # 导致第二帧命中缓存时抛 AttributeError，整帧绘制中断、画面卡住。
            return self._skin_hit_cache if hit else self._skin_cache_still
        src = self._skin_hit if (hit and self._skin_hit is not None) else self._skin
        if src is None:
            return QPixmap()
        # 缓存一份缩放到目标尺寸的图，避免每帧都做平滑缩放
        side = max(8, int(self._body * 1.16))
        scaled = src.scaled(side, side, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        if hit:
            self._skin_hit_cache = scaled
        else:
            self._skin_cache_still = scaled
        self._skin_cache_key = key
        return scaled

    # ---------- 生命周期 ----------
    def showEvent(self, e):
        super().showEvent(e)
        self.apply_lock(self._locked)

    def apply_lock(self, locked: bool) -> None:
        self._locked = locked
        if self.isVisible():
            apply_click_through(int(self.winId()), locked)

    def _keep_topmost(self) -> None:
        if self.isVisible():
            reassert_topmost(int(self.winId()))

    # ---------- 外部状态 ----------
    def set_today(self, n: int) -> None:
        if n != self.today:
            self.today = n
            self._num_phase = 1.0     # 触发数字跳动
            self._wake()
        self.update()

    def ring(self) -> None:
        self._pulse = 1.0
        self._ring = 0.0
        self._wake()

    def set_holding(self, holding: bool) -> None:
        """按住不放时锁定"被敲"那一帧。

        按下立刻锁、松手立刻回弹，中间不做延迟防抖。
        防抖会让快打时状态被不断续命，看起来永远粘在第二帧；
        而"按住"本身已经由键盘层的 _held 保证是真实的按住状态。
        """
        if holding:
            self._holding = True
            self._pulse = max(self._pulse, 0.72)
        else:
            if not self._holding:
                return
            self._holding = False
            # 压到帧切换阈值以下，下一帧就回第一帧，松手回弹要干脆
            self._pulse = min(self._pulse, 0.55)
        self._wake()
        self.update()

    def show_toast(self, text: str, ms: int = 1800) -> None:
        """窗口内的短提示，替代系统托盘通知——不打扰、不进通知中心。"""
        self._toast = text
        self._toast_until = time.time() + ms / 1000.0
        self._wake()

    def _wake(self) -> None:
        if not self._timer.isActive():
            self._timer.start()

    # ---------- 动画 ----------
    def _tick(self) -> None:
        if self._holding:
            # 保持被敲状态：pulse 不往下掉，画面定在第二帧
            self._pulse = max(self._pulse, 0.72)
        else:
            self._pulse *= 0.84
        if self._ring < 1.0:
            self._ring = min(1.0, self._ring + 0.055)
        if self._num_phase > 0.0:
            self._num_phase = max(0.0, self._num_phase - 0.058)

        toast_alive = time.time() < self._toast_until
        settled = self._ring >= 1.0 and self._num_phase <= 0.0
        if not toast_alive:
            if self._holding:
                # 按住时画面已静止，停掉定时器省 CPU；松开时会再唤醒
                if settled:
                    self._timer.stop()
            elif self._pulse < 0.004 and settled:
                self._toast = ""
                self._timer.stop()
        self.update()

    # ---------- 几何 ----------
    def _geom(self) -> tuple[float, float, float]:
        """(cx, cy, r)。cy 由 _metrics 算出的顶部留白决定。"""
        r = self._body / 2.0
        top_pad, _w = self._metrics()
        return self.width() / 2.0, top_pad + r, r

    def _ui_font(self, pixels: int, bold: bool = False) -> QFont:
        """带回退链取字体。某些机器没有雅黑，硬指定会渲染成方块。"""
        f = QFont()
        f.setFamilies(
            ["Microsoft YaHei UI", "Microsoft YaHei", "PingFang SC", "Segoe UI", "Arial"]
        )
        f.setPixelSize(max(6, int(pixels)))
        # 透明窗口上用 LCD 子像素渲染会在笔画边缘留彩色条纹，关掉
        f.setStyleStrategy(QFont.PreferAntialias | QFont.NoSubpixelAntialias)
        if bold:
            f.setWeight(QFont.DemiBold)
        return f

    # ---------- 绘制 ----------
    def paintEvent(self, _):
        p = QPainter(self)
        # 先整块抹成透明：透明窗口如果不清屏，任何一次绘制异常都会把上一帧
        # 留在屏幕上（表现为图像不切换、光晕不消失的"鬼影"）。
        p.setCompositionMode(QPainter.CompositionMode_Source)
        p.fillRect(self.rect(), Qt.transparent)
        p.setCompositionMode(QPainter.CompositionMode_SourceOver)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setRenderHint(QPainter.SmoothPixmapTransform, True)

        d = self._body
        cx, cy, r = self._geom()
        center = QPoint(int(cx), int(cy))

        # 按住不放时锁死在第二帧；否则在敲击瞬间短暂显示第二帧。
        # 阈值 0.50 而不是 0.30：快速打字时 pulse 来不及衰减，取低值会让
        # 第二帧一直粘着不回来。0.50 对应约 60ms，视觉上是清晰的"啪→回"。
        on_hit = self._holding or self._pulse > 0.50
        hit_amt = 1.0 if self._holding else min(1.0, self._pulse / 0.85)
        two_frames = self._skin is not None and self._skin_hit is not None
        skin = self._skin_for_paint(on_hit)

        # 敲击扩散：跟着物体轮廓走的剪影光晕，画在主体之前当背光
        self._draw_ripple(p, cx, cy, r, skin, on_hit)

        if not skin.isNull():
            if two_frames:
                # 有第二帧就硬切，不加形变——meme 图本身就是两个状态
                self._draw_skin(p, cx, cy, r, skin, glow=0.30 * hit_amt)
            else:
                scale = 1.0 + 0.13 * self._pulse
                p.save()
                p.translate(cx, cy)
                p.scale(scale, scale)
                p.translate(-cx, -cy)
                self._draw_skin(p, cx, cy, r, skin, glow=hit_amt)
                p.restore()
        else:
            # 内置木鱼：两帧 + 被敲时压扁变亮
            sx = 1.0 + 0.035 * hit_amt
            sy = 1.0 - 0.060 * hit_amt
            grow = 1.0 + 0.06 * self._pulse
            p.save()
            p.translate(cx, cy)
            p.scale(sx * grow, sy * grow)
            p.translate(-cx, -cy)
            self._draw_woodfish(p, cx, cy, r, d, hit=on_hit)
            p.restore()

        # 犍稚（木槌）画在最上层
        self._draw_mallet(p, cx, cy, r, hit_amt)

        # 功德数字（带跳动）
        if self.show_counter:
            self._draw_counter(p, cx, cy, r, d)

    def _silhouette(self, hit: bool) -> QPixmap:
        """把当前皮肤压成纯色剪影（保留 alpha 形状），用于画扩散光晕。

        用 SourceIn 合成就行：先画图，再用纯色以 SourceIn 覆盖，
        只在原图不透明处留下颜色，透明处保持透明。
        """
        key = (self._body, hit, id(self._skin), id(self._skin_hit))
        if self._sil_key == key:
            return self._sil

        pm = self._skin_for_paint(hit)
        if pm.isNull():
            return QPixmap()

        sil = QPixmap(pm.size())
        sil.fill(Qt.transparent)
        q = QPainter(sil)
        q.setRenderHint(QPainter.SmoothPixmapTransform, True)
        q.drawPixmap(0, 0, pm)
        q.setCompositionMode(QPainter.CompositionMode_SourceIn)
        q.fillRect(sil.rect(), QColor(255, 178, 96))
        q.end()

        self._sil = sil
        self._sil_key = key
        return sil

    def _draw_ripple(self, p: QPainter, cx: float, cy: float, r: float, skin: QPixmap, hit: bool):
        """敲击扩散：三层放大剪影，跟随物体的真实轮廓而不是套一个椭圆。

        对贴图皮肤用 alpha 剪影；对内置木鱼直接用轮廓路径填充，
        两者走同一套扩散逻辑。
        """
        if not (0.0 < self._ring < 1.0):
            return

        fade = 1.0 - self._ring
        sil = self._silhouette(hit) if not skin.isNull() else QPixmap()
        use_path = skin.isNull() or sil.isNull()

        if use_path:
            body_path = self._body_path(cx, cy, r)
            base_w = 2.9 * r          # 木鱼轮廓宽 ≈2.9r
            base_h = 2.0 * r
        else:
            base_w = float(sil.width())
            base_h = float(sil.height())

        # 扩散别忘了天花板：放大过头会被窗口边界硬切。
        # 最外两层本来就接近全透明，允许轻微超出不碍事，所以留 5% / 20% 余量。
        lim_x = ((self.width() - 6.0) / max(base_w, 1.0)) * 1.05
        lim_y = (
            (min(cy - 3.0, self.height() - cy - 3.0) * 2.0) / max(base_h, 1.0)
        ) * 1.20
        limit = max(1.10, min(lim_x, lim_y))

        for grow, alpha in ((0.04, 0.46), (0.14, 0.30), (0.25, 0.17), (0.38, 0.08)):
            s = min(1.0 + grow + 0.22 * self._ring, limit)
            p.save()
            p.setOpacity(max(0.0, fade * alpha))
            p.translate(cx, cy)
            p.scale(s, s)
            p.translate(-cx, -cy)

            if use_path:
                p.setPen(Qt.NoPen)
                p.setBrush(QColor(255, 178, 96))
                p.drawPath(body_path)
            else:
                w, h = sil.width(), sil.height()
                p.drawPixmap(
                    QRectF(cx - w / 2.0, cy - h / 2.0, w, h),
                    sil,
                    QRectF(sil.rect()),
                )
            p.restore()

    def _draw_mallet(self, p: QPainter, cx: float, cy: float, r: float, hit_amt: float):
        """犍稚：支点在木鱼右上方，槌身向左横伸，槌头朝左。

        支点固定不动，只把槌子本身按 mallet_pct 缩放——如果支点也跟着外移，
        放大后槌头会抬起出窗口。
        """
        # 横握：静止 205°（槌头抬到左上）-> 敲下 172°（槌头刚压到顶面，不穿模）
        ms = self._mallet_pct / 100.0
        ang = math.radians(205.0 - 33.0 * hit_amt)
        px = cx + (1.10 + self._mallet_dx / 100.0) * r
        py = cy + (-0.98 + self._mallet_dy / 100.0) * r
        ln = 1.00 * r
        tip = QPointF(px + ln * math.cos(ang), py + ln * math.sin(ang))
        pivot = QPointF(px, py)

        p.save()
        p.translate(pivot)
        p.scale(ms, ms)
        p.translate(-pivot)

        # 投影
        p.setPen(QPen(QColor(0, 0, 0, 85), 0.115 * r, Qt.SolidLine, Qt.RoundCap))
        off = QPointF(0.028 * r, 0.048 * r)
        p.drawLine(pivot + off, tip + off)

        # 槌身
        p.setPen(QPen(QColor(124, 80, 42), 0.105 * r, Qt.SolidLine, Qt.RoundCap))
        p.drawLine(pivot, tip)

        # 槌身高光（偏左上）
        hi = QPointF(-0.022 * r, -0.022 * r)
        p.setPen(
            QPen(QColor(222, 178, 128, 125), 0.028 * r, Qt.SolidLine, Qt.RoundCap)
        )
        p.drawLine(pivot + hi, tip + hi)

        # 槌头
        p.setPen(QPen(QColor(70, 41, 18, 200), max(1.0, 0.012 * r)))
        p.setBrush(QColor(160, 103, 55))
        p.drawEllipse(tip, 0.190 * r, 0.190 * r)

        # 槌头顶面（椭圆压扁，做出圆柱侧面感）
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(196, 140, 88))
        p.drawEllipse(
            tip + QPointF(-0.024 * r, -0.045 * r), 0.140 * r, 0.105 * r
        )

        # 高光点
        p.setBrush(QColor(255, 232, 195, 140))
        p.drawEllipse(
            tip + QPointF(-0.070 * r, -0.098 * r), 0.040 * r, 0.030 * r
        )
        p.restore()

    def _draw_skin(
        self, p: QPainter, cx: float, cy: float, r: float, pm: QPixmap, glow: float = 0.0
    ):
        w = pm.width()
        h = pm.height()
        target = QRectF(cx - w / 2.0, cy - h / 2.0, w, h)
        p.drawPixmap(target, pm, QRectF(pm.rect()))

        # 敲击时罩一层暖光，保证低饱和度的图也有反馈
        if glow > 0.02:
            g = QRadialGradient(QPoint(int(cx), int(cy)), r * 1.05)
            g.setColorAt(0.0, QColor(255, 205, 140, int(110 * glow)))
            g.setColorAt(1.0, QColor(255, 205, 140, 0))
            p.setPen(Qt.NoPen)
            p.setBrush(g)
            p.drawEllipse(QPoint(int(cx), int(cy)), int(r * 1.02), int(r * 1.02))

    @staticmethod
    def _body_path(cx: float, cy: float, r: float) -> QPainterPath:
        """蜷曲鱼形木鱼的轮廓（参考实物：左侧鱼嘴外突、右侧饱满、顶部圆拱）。

        以 (cx, cy) 为几何中心，r 为半高。整体宽约 2.9r、高 2r。
        """
        k = r
        path = QPainterPath()
        path.moveTo(cx - 0.30 * k, cy - 1.00 * k)
        # 顶 -> 右上 -> 最右（顶部拱得高一点，才像实物的圆背）
        path.cubicTo(
            cx + 0.10 * k, cy - 1.05 * k, cx + 0.74 * k, cy - 0.92 * k,
            cx + 1.12 * k, cy - 0.56 * k,
        )
        path.cubicTo(
            cx + 1.46 * k, cy - 0.24 * k, cx + 1.46 * k, cy + 0.22 * k,
            cx + 1.05 * k, cy + 0.62 * k,
        )
        # 右下 -> 底
        path.cubicTo(
            cx + 0.70 * k, cy + 0.90 * k, cx + 0.25 * k, cy + 0.99 * k,
            cx - 0.10 * k, cy + 0.94 * k,
        )
        # 底 -> 鱼嘴根部
        path.cubicTo(
            cx - 0.44 * k, cy + 0.89 * k, cx - 0.78 * k, cy + 0.74 * k,
            cx - 1.04 * k, cy + 0.60 * k,
        )
        # 鱼嘴：向左下扎出一个尖角，再回收到左侧
        path.cubicTo(
            cx - 1.28 * k, cy + 0.52 * k, cx - 1.48 * k, cy + 0.45 * k,
            cx - 1.47 * k, cy + 0.37 * k,
        )
        path.cubicTo(
            cx - 1.45 * k, cy + 0.26 * k, cx - 1.28 * k, cy + 0.15 * k,
            cx - 1.13 * k, cy + 0.06 * k,
        )
        # 左侧向上收
        path.cubicTo(
            cx - 1.16 * k, cy - 0.26 * k, cx - 0.96 * k, cy - 0.66 * k,
            cx - 0.56 * k, cy - 0.90 * k,
        )
        path.cubicTo(
            cx - 0.46 * k, cy - 0.96 * k, cx - 0.38 * k, cy - 1.00 * k,
            cx - 0.30 * k, cy - 1.00 * k,
        )
        path.closeSubpath()
        return path

    @staticmethod
    def _mouth_path(cx: float, cy: float, r: float) -> QPainterPath:
        """中间那道梭形横缝：左端圆、右端尖，向上翘，中间最宽。"""
        k = r
        m = QPainterPath()
        m.moveTo(cx - 0.98 * k, cy + 0.28 * k)
        m.cubicTo(
            cx - 0.30 * k, cy - 0.08 * k, cx + 0.50 * k, cy - 0.26 * k,
            cx + 1.02 * k, cy - 0.18 * k,
        )
        m.cubicTo(
            cx + 0.50 * k, cy - 0.02 * k, cx - 0.30 * k, cy + 0.14 * k,
            cx - 0.98 * k, cy + 0.28 * k,
        )
        m.closeSubpath()
        return m

    def _draw_woodfish(
        self, p: QPainter, cx: float, cy: float, r: float, d: int, hit: bool = False
    ):
        k = r
        body = self._body_path(cx, cy, r)
        lift = (0.10 if hit else 0.0) + 0.07 * self._pulse

        # 托底阴影：沿轮廓偏移一点，浅色壁纸上才有"放得住"的感觉
        p.save()
        p.translate(0.035 * d, 0.05 * d)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(0, 0, 0, 58))
        p.drawPath(body)
        p.restore()

        # 本体：左上亮 -> 右下暗，保持原来的暖棕色系
        g = QLinearGradient(cx - 1.40 * k, cy - 1.0 * k, cx + 1.20 * k, cy + 1.0 * k)
        g.setColorAt(0.00, QColor.fromHslF(0.082, 0.42, min(0.66 + lift, 0.96)))
        g.setColorAt(0.42, QColor.fromHslF(0.074, 0.55, min(0.36 + lift, 0.96)))
        g.setColorAt(0.80, QColor.fromHslF(0.066, 0.60, min(0.20 + lift, 0.96)))
        g.setColorAt(1.00, QColor.fromHslF(0.060, 0.62, min(0.12 + lift, 0.96)))
        p.setBrush(g)
        p.setPen(QPen(QColor(92, 51, 22, 235), max(1.2, d * 0.014)))
        p.drawPath(body)

        # 木纹：年轮 + 放射细纹，全部裁在轮廓内
        p.save()
        p.setClipPath(body)
        yx, yy = cx + 0.42 * k, cy + 0.30 * k      # 年轮中心，偏右下
        p.setBrush(Qt.NoBrush)
        for kk in (0.16, 0.30, 0.46, 0.64, 0.84):
            p.setPen(
                QPen(
                    QColor(72, 39, 16, int(max(12, 62 - kk * 46))),
                    max(0.8, k * 0.018),
                )
            )
            p.drawEllipse(QPointF(yx, yy), k * kk * 1.28, k * kk * 0.98)
        p.setPen(QPen(QColor(72, 39, 16, 24), max(0.8, k * 0.013)))
        for deg in range(-180, 180, 20):
            a = math.radians(deg)
            p.drawLine(
                QPointF(
                    yx + k * 0.20 * math.cos(a), yy + k * 0.16 * math.sin(a)
                ),
                QPointF(
                    yx + k * 2.0 * math.cos(a), yy + k * 1.6 * math.sin(a)
                ),
            )
        p.restore()

        # 开口：深色梭形缝 + 下沿一道浅色反光边
        mouth = self._mouth_path(cx, cy, r)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(54, 27, 10, 246))
        p.drawPath(mouth)

        edge = QPainterPath()
        edge.moveTo(cx - 0.97 * k, cy + 0.30 * k)
        edge.cubicTo(
            cx - 0.30 * k, cy + 0.16 * k, cx + 0.50 * k, cy + 0.00 * k,
            cx + 1.00 * k, cy - 0.17 * k,
        )
        p.setBrush(Qt.NoBrush)
        p.setPen(
            QPen(QColor(255, 214, 168, 105), max(0.8, k * 0.016),
                 Qt.SolidLine, Qt.RoundCap)
        )
        p.drawPath(edge)

        # 左上高光：柔和椭圆亮斑，裁在轮廓内
        p.save()
        p.setClipPath(body)
        hl = QRadialGradient(
            QPointF(cx - 0.58 * k, cy - 0.60 * k), k * 1.00
        )
        hl.setColorAt(0.0, QColor(255, 247, 228, 118))
        hl.setColorAt(1.0, QColor(255, 247, 228, 0))
        p.setPen(Qt.NoPen)
        p.setBrush(hl)
        p.drawEllipse(
            QPointF(cx - 0.58 * k, cy - 0.60 * k), k * 1.15, k * 0.88
        )

        # 敲击时的暖光（第二帧）
        if self._pulse > 0.02:
            gl = QRadialGradient(
                QPointF(cx + 0.15 * k, cy - 0.05 * k), k * 1.55
            )
            gl.setColorAt(
                0.0, QColor(255, 212, 152, int(150 * self._pulse))
            )
            gl.setColorAt(1.0, QColor(255, 212, 152, 0))
            p.setBrush(gl)
            p.drawPath(body)
        p.restore()

    def _draw_counter(self, p: QPainter, cx: float, cy: float, r: float, d: int):
        # sin 曲线：0 -> 1 -> 0，一次完整起跳和落回
        b = math.sin(math.pi * self._num_phase) if self._num_phase > 0 else 0.0
        base = float(self._counter)
        dy = -base * 0.9 * b
        fs = base * (1.0 + 0.22 * b)

        # 用 QPainterPath 把文字转成轮廓再描边+填充。
        # 之前是 4 次位移 drawText 拼描边，半透明叠影会让字看起来糊一圈；
        # 路径是矢量的，任何字号和缩放下边缘都锐利。
        f = self._ui_font(fs, bold=True)
        fm = QFontMetricsF(f)
        text = f"{self.today:,}"
        tw = fm.horizontalAdvance(text)

        top = cy + r + 6.0 + dy
        tx = round(self.width() / 2.0 - tw / 2.0)
        ty = round(top + fm.ascent())

        path = QPainterPath()
        path.addText(float(tx), float(ty), f, text)

        p.setBrush(Qt.NoBrush)
        p.setPen(
            QPen(
                QColor(26, 15, 7, 170),
                max(1.4, fs * 0.13),
                Qt.SolidLine,
                Qt.RoundCap,
                Qt.RoundJoin,
            )
        )
        p.drawPath(path)

        p.setPen(Qt.NoPen)
        p.setBrush(QColor(255, 234, 204, 246))
        p.drawPath(path)

        # 临时操作提示（换帧、恢复内置等），几秒后自动消失
        if self._toast:
            p.setFont(self._ui_font(base * 0.80))
            p.setPen(QColor(255, 226, 190, 230))
            th = max(base * 0.9, 10.0)
            p.drawText(
                QRectF(0, cy + r + 6.0 + base * 1.15, self.width(), th),
                Qt.AlignHCenter | Qt.AlignVCenter,
                self._toast,
            )

    # ---------- 拖动 ----------
    def mousePressEvent(self, e):
        if self._locked:
            return
        if e.button() == Qt.LeftButton:
            self._press_pos = e.globalPosition().toPoint()
            self._drag_pos = e.globalPosition().toPoint() - self.frameGeometry().topLeft()
            e.accept()

    def mouseMoveEvent(self, e):
        if self._locked or self._drag_pos is None:
            return
        if e.buttons() & Qt.LeftButton:
            self.move(e.globalPosition().toPoint() - self._drag_pos)
            e.accept()

    def mouseReleaseEvent(self, e):
        if self._locked:
            return
        if self._drag_pos is not None:
            moved = (
                self._press_pos is not None
                and (e.globalPosition().toPoint() - self._press_pos).manhattanLength() > 4
            )
            self._drag_pos = None
            if not moved and e.button() == Qt.LeftButton:
                self.clicked.emit()
            else:
                self.moved.emit(self.x(), self.y())
            e.accept()
