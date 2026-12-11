"""主程序：托盘、单实例、组装各模块。"""
from __future__ import annotations

import shutil
import sys
from pathlib import Path

from PySide6.QtCore import QPoint, QRectF, Qt, QTimer
from PySide6.QtGui import (
    QAction,
    QActionGroup,
    QColor,
    QFont,
    QIcon,
    QLinearGradient,
    QPainter,
    QPen,
    QPixmap,
    QRadialGradient,
)
from PySide6.QtWidgets import (
    QApplication,
    QFileDialog,
    QMenu,
    QSystemTrayIcon,
)

from .config import SKIN_DIR, Config, app_dir
from .keyboard import KeyMonitor
from .overlay import WoodfishOverlay
from .sound import SoundEngine
from .stats import Stats
from .ui_settings import SizeDialog
from .ui_stats import StatsDialog

VOLUME_STEPS = (("小", 0.45), ("中", 0.70), ("大", 0.90))
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_NAME = "Woodfish"

MENU_QSS = """
QMenu{
    background:#1e1e22; color:#e8dcc8; border:1px solid #3a3a44;
    padding:6px; font-size:12px;
}
QMenu::item{padding:6px 26px 6px 22px; border-radius:4px;}
QMenu::item:selected{background:#3a2b1e;}
QMenu::item:disabled{color:#8a8378;}
QMenu::separator{height:1px; background:#3a3a44; margin:5px 8px;}
QMenu::indicator{width:12px; height:12px; margin-left:6px;}
"""


def make_icon(size: int = 64) -> QIcon:
    """程序化托盘图标：一个木鱼剪影，不依赖外部资源。"""
    pm = QPixmap(size, size)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing, True)

    c = size / 2.0
    r = size * 0.42
    g = QLinearGradient(c - r, c - r, c + r * 0.6, c + r)
    g.setColorAt(0.0, QColor(206, 152, 96))
    g.setColorAt(1.0, QColor(110, 66, 34))
    p.setBrush(g)
    p.setPen(QPen(QColor(40, 24, 12), max(1.0, size / 40)))
    p.drawEllipse(QPoint(int(c), int(c)), int(r), int(r))

    # 高光弧
    p.setBrush(Qt.NoBrush)
    p.setPen(QPen(QColor(255, 238, 210, 90), max(1.2, size / 18),
                  Qt.SolidLine, Qt.RoundCap))
    p.drawArc(
        QRectF(c - r * 0.68, c - r * 0.92, r * 1.36, r * 1.12),
        20 * 16,
        140 * 16,
    )

    # 开口
    p.setPen(QPen(QColor(40, 24, 12, 210), max(1.2, size / 16),
                  Qt.SolidLine, Qt.RoundCap))
    p.drawArc(
        QRectF(c + r * 0.05, c - r * 0.30, r * 0.85, r * 0.85),
        -80 * 16,
        110 * 16,
    )
    p.end()
    return QIcon(pm)


def _launch_cmd() -> str:
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}"'
    exe = Path(sys.executable)
    pyw = exe.with_name("pythonw.exe")
    runner = pyw if pyw.exists() else exe
    entry = Path(__file__).resolve().parent.parent / "run.pyw"
    return f'"{runner}" "{entry}"'


def set_autostart(enable: bool) -> bool:
    import winreg

    try:
        key = winreg.CreateKeyEx(
            winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE
        )
        try:
            if enable:
                winreg.SetValueEx(key, RUN_NAME, 0, winreg.REG_SZ, _launch_cmd())
            else:
                winreg.DeleteValue(key, RUN_NAME)
        finally:
            winreg.CloseKey(key)
        return True
    except Exception:
        return False


def read_autostart() -> bool:
    import winreg

    try:
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_READ)
        try:
            winreg.QueryValueEx(key, RUN_NAME)
            return True
        finally:
            winreg.CloseKey(key)
    except Exception:
        return False


class WoodfishApp:
    def __init__(self, qapp: QApplication):
        self.qapp = qapp
        self.cfg = Config.load()
        self.stats = Stats()

        self.sound = SoundEngine()
        self.sound.set_volume(self.cfg.volume)

        self.overlay = WoodfishOverlay(
            locked=self.cfg.locked,
            body=self.cfg.body_size,
            counter=self.cfg.counter_size,
            mallet_pct=self.cfg.mallet_pct,
            mallet_dx=self.cfg.mallet_dx,
            mallet_dy=self.cfg.mallet_dy,
        )
        self._size_dlg: SizeDialog | None = None
        self.overlay.show_counter = self.cfg.show_counter
        if self.cfg.skin and Path(self.cfg.skin).exists():
            self.overlay.set_skin(self.cfg.skin)
        if self.cfg.skin_hit and Path(self.cfg.skin_hit).exists():
            self.overlay.set_skin(self.cfg.skin_hit, hit=True)

        # 音频不可用只在托盘 tooltip 里提一句，不在木鱼上挂常驻红字
        self._audio_warn = ""
        if not self.sound.ok:
            self._audio_warn = (
                "无声：未检测到音频设备"
                if self.sound.no_device
                else "无声：音频初始化失败"
            )
            # 打包成 exe 后没有控制台，把原因写到文件里方便排查
            try:
                (app_dir() / "error.log").write_text(
                    f"{self._audio_warn}\n\n{self.sound.error}", encoding="utf-8"
                )
            except Exception:
                pass
        self.overlay.set_today(self.stats.today)
        self.overlay.moved.connect(self._remember_pos)

        self._place_window()
        if self.cfg.visible:
            self.overlay.show()

        self.monitor = KeyMonitor(exclude_modifiers=self.cfg.exclude_modifiers)
        self.monitor.hit.connect(self.on_hit)
        self.monitor.muteRequested.connect(self.toggle_mute)
        self.monitor.hold.connect(self.on_hold)
        self.monitor.start()

        self._build_tray()

        # 定期落盘，防掉电丢数据
        self._flush_timer = QTimer(self.qapp)
        self._flush_timer.setInterval(10000)
        self._flush_timer.timeout.connect(self.stats.flush)
        self._flush_timer.start()

        # 托盘文案节流刷新
        self._ui_timer = QTimer(self.qapp)
        self._ui_timer.setInterval(2000)
        self._ui_timer.timeout.connect(self._refresh_tray_text)
        self._ui_timer.start()

        self._refresh_tray_text()

    # ---------- 窗口位置 ----------
    def _place_window(self) -> None:
        if self.cfg.pos_x >= 0 and self.cfg.pos_y >= 0:
            self.overlay.move(self.cfg.pos_x, self.cfg.pos_y)
            return
        geo = QApplication.primaryScreen().availableGeometry()
        self.overlay.move(
            geo.right() - self.overlay.width() - 40,
            geo.bottom() - self.overlay.height() - 80,
        )
        self.cfg.pos_x, self.cfg.pos_y = self.overlay.x(), self.overlay.y()

    def _remember_pos(self, x: int, y: int) -> None:
        self.cfg.pos_x, self.cfg.pos_y = x, y
        self.cfg.save()

    # ---------- 敲击 ----------
    def on_hit(self, gain: float) -> None:
        self.stats.add(1)
        self.overlay.set_today(self.stats.today)
        self.overlay.ring()
        if not self.cfg.muted:
            self.sound.hit(gain)

    def on_hold(self, holding: bool) -> None:
        """按住不放时锁定"被敲"帧。数字已经由 on_hit 跳过一次，这里不再动。"""
        self.overlay.set_holding(holding)

    # ---------- 托盘 ----------
    def _build_tray(self) -> None:
        self.tray = QSystemTrayIcon(make_icon(), self.qapp)
        self.tray.setToolTip("电子木鱼 · 按任意键敲一下")

        m = QMenu()
        m.setStyleSheet(MENU_QSS)

        self.a_today = m.addAction("今日 0")
        self.a_today.setEnabled(False)
        self.a_total = m.addAction("总计 0")
        self.a_total.setEnabled(False)
        self.a_session = m.addAction("本次 0")
        self.a_session.setEnabled(False)
        m.addSeparator()

        self.a_vis = m.addAction("显示木鱼")
        self.a_vis.setCheckable(True)
        self.a_vis.setChecked(self.cfg.visible)
        self.a_vis.triggered.connect(self.toggle_visible)

        self.a_mute = m.addAction("静音　Ctrl+Alt+M")
        self.a_mute.setCheckable(True)
        self.a_mute.setChecked(self.cfg.muted)
        self.a_mute.triggered.connect(self.toggle_mute)

        vol = m.addMenu("音量")
        vol.setStyleSheet(MENU_QSS)
        grp = QActionGroup(vol)
        grp.setExclusive(True)
        self._vol_actions = []
        for label, v in VOLUME_STEPS:
            a = vol.addAction(label)
            a.setCheckable(True)
            a.triggered.connect(lambda _c=False, v=v: self.set_volume(v))
            grp.addAction(a)
            self._vol_actions.append((a, v))
        self._vol_group = grp

        size = m.addMenu("大小")
        size.setStyleSheet(MENU_QSS)
        size.addAction("大小设置…").triggered.connect(self.show_sizes)

        look = m.addMenu("外观")
        look.setStyleSheet(MENU_QSS)
        look.addAction("第一帧（静止）…").triggered.connect(
            lambda: self.choose_skin(False)
        )
        look.addAction("第二帧（被敲）…").triggered.connect(
            lambda: self.choose_skin(True)
        )
        look.addSeparator()
        look.addAction("恢复内置木鱼").triggered.connect(self.reset_skin)

        m.addSeparator()
        self.a_lock = m.addAction("锁定位置（点击穿透）")
        self.a_lock.setCheckable(True)
        self.a_lock.setChecked(self.cfg.locked)
        self.a_lock.triggered.connect(self.toggle_lock)

        self.a_counter = m.addAction("显示功德数字")
        self.a_counter.setCheckable(True)
        self.a_counter.setChecked(self.cfg.show_counter)
        self.a_counter.triggered.connect(self.toggle_counter)

        self.a_mods = m.addAction("修饰键(Shift/Ctrl…)也算一次")
        self.a_mods.setCheckable(True)
        self.a_mods.setChecked(not self.cfg.exclude_modifiers)
        self.a_mods.triggered.connect(self.toggle_modifiers)

        m.addSeparator()
        self.a_start = m.addAction("开机自启")
        self.a_start.setCheckable(True)
        self.a_start.setChecked(read_autostart())
        self.a_start.triggered.connect(self.toggle_autostart)

        m.addSeparator()
        m.addAction("功德账簿…").triggered.connect(self.show_stats)
        m.addAction("退出").triggered.connect(self.quit)

        self.menu = m
        m.aboutToShow.connect(self._sync_menu_state)
        self.tray.setContextMenu(m)
        self.tray.show()

        self._sync_menu_state()

        # 只在窗口内飘一行字，不用系统通知——不打扰、不进通知中心
        self.overlay.show_toast("敲任意键试试 · Ctrl+Alt+M 静音", 4000)

    def _sync_menu_state(self) -> None:
        self.a_mute.setChecked(self.cfg.muted)
        self.a_vis.setChecked(self.overlay.isVisible())
        self.a_lock.setChecked(self.cfg.locked)
        self.a_counter.setChecked(self.cfg.show_counter)
        self.a_mods.setChecked(not self.cfg.exclude_modifiers)
        self.a_start.setChecked(read_autostart())
        for a, v in self._vol_actions:
            a.setChecked(abs(self.cfg.volume - v) < 0.01)
        self._refresh_tray_text()

    def _refresh_tray_text(self) -> None:
        self.a_today.setText(f"今日 {self.stats.today:,}")
        self.a_total.setText(f"总计 {self.stats.total:,}")
        self.a_session.setText(f"本次 {self.stats.session:,}")
        tip = (
            f"电子木鱼 · 今日 {self.stats.today:,} · 总计 {self.stats.total:,}"
        )
        if getattr(self, "_audio_warn", ""):
            tip += f"\n{self._audio_warn}"
        self.tray.setToolTip(tip)

    # ---------- 菜单动作 ----------
    def toggle_mute(self) -> None:
        self.cfg.muted = not self.cfg.muted
        self.cfg.save()
        self.a_mute.setChecked(self.cfg.muted)
        # 不弹提示：静音是自己按的，托盘勾选状态已经能看出来

    def show_sizes(self) -> None:
        """三部分分开调的滑块面板。非模态，可以边拖边看效果。"""
        if self._size_dlg is not None and self._size_dlg.isVisible():
            self._size_dlg.raise_()
            self._size_dlg.activateWindow()
            return
        self._size_dlg = SizeDialog(
            body=self.cfg.body_size,
            counter=self.cfg.counter_size,
            mallet_pct=self.cfg.mallet_pct,
            mallet_dx=self.cfg.mallet_dx,
            mallet_dy=self.cfg.mallet_dy,
            on_change=self._on_size_changed,
            on_reset=self._on_size_reset,
        )
        self._size_dlg.show()

    def _on_size_changed(self, key: str, value: int) -> None:
        if key == "body":
            self.cfg.body_size = value
            self.overlay.set_sizes(body=value)
        elif key == "counter":
            self.cfg.counter_size = value
            self.overlay.set_sizes(counter=value)
        elif key == "mallet":
            self.cfg.mallet_pct = value
            self.overlay.set_sizes(mallet_pct=value)
        elif key == "mallet_dx":
            self.cfg.mallet_dx = value
            self.overlay.set_sizes(mallet_dx=value)
        else:
            self.cfg.mallet_dy = value
            self.overlay.set_sizes(mallet_dy=value)
        # 尺寸变化会改窗口大小，把新位置记下来
        self.cfg.pos_x, self.cfg.pos_y = self.overlay.x(), self.overlay.y()
        self.cfg.save()

    def _on_size_reset(self) -> None:
        from .config import POS_RANGES, SIZE_RANGES

        self.cfg.body_size = SIZE_RANGES["body"][2]
        self.cfg.counter_size = SIZE_RANGES["counter"][2]
        self.cfg.mallet_pct = SIZE_RANGES["mallet"][2]
        self.cfg.mallet_dx = POS_RANGES["mallet_dx"][2]
        self.cfg.mallet_dy = POS_RANGES["mallet_dy"][2]
        self.overlay.set_sizes(
            body=self.cfg.body_size,
            counter=self.cfg.counter_size,
            mallet_pct=self.cfg.mallet_pct,
            mallet_dx=self.cfg.mallet_dx,
            mallet_dy=self.cfg.mallet_dy,
        )
        self.cfg.pos_x, self.cfg.pos_y = self.overlay.x(), self.overlay.y()
        self.cfg.save()

    def choose_skin(self, hit: bool = False) -> None:
        title = "选第二帧（被敲的样子）" if hit else "选第一帧（静止的样子）"
        path, _ = QFileDialog.getOpenFileName(
            None,
            title,
            "",
            "图片 (*.png *.jpg *.jpeg *.webp *.bmp)",
        )
        if not path:
            return

        SKIN_DIR.mkdir(parents=True, exist_ok=True)
        ext = Path(path).suffix.lower() or ".png"
        dest = SKIN_DIR / (f"skin_hit{ext}" if hit else f"skin{ext}")
        try:
            shutil.copy2(path, dest)
        except Exception:
            self.overlay.show_toast("复制图片失败", 2500)
            return

        if not self.overlay.set_skin(str(dest), hit=hit):
            self.overlay.show_toast("这张图读不出来", 2500)
            return

        # JPG 根本没有 alpha 通道，白底一定会被画出来，辉光也会变成方块。
        # 与其让用户对着一个白方块猜，不如当场说清楚。
        if not self.overlay._skin_has_alpha:
            self.overlay.show_toast("这张图没有透明通道 · 会显示成白底方块", 4200)
            if hit:
                self.cfg.skin_hit = str(dest)
            else:
                self.cfg.skin = str(dest)
            self.cfg.save()
            return

        if hit:
            self.cfg.skin_hit = str(dest)
            if not self.overlay._skin:
                self.overlay.show_toast("第二帧已设，但还缺第一帧", 2600)
            else:
                self.overlay.show_toast("两帧都齐了", 1800)
        else:
            self.cfg.skin = str(dest)
            self.overlay.show_toast("第一帧已设", 1800)
        self.cfg.save()

    def reset_skin(self) -> None:
        self.overlay.set_skin("")
        self.overlay.set_skin("", hit=True)
        self.cfg.skin = ""
        self.cfg.skin_hit = ""
        self.cfg.save()
        self.overlay.show_toast("已恢复内置木鱼", 1800)

    def set_volume(self, v: float) -> None:
        self.cfg.volume = v
        self.cfg.save()
        self.sound.set_volume(v)
        self.sound.hit(1.0)  # 立刻试听
        for a, val in self._vol_actions:
            a.setChecked(abs(v - val) < 0.01)

    def toggle_visible(self, checked: bool) -> None:
        self.cfg.visible = checked
        self.cfg.save()
        self.overlay.setVisible(checked)

    def toggle_lock(self, checked: bool) -> None:
        self.cfg.locked = checked
        self.cfg.save()
        self.overlay.apply_lock(checked)

    def toggle_counter(self, checked: bool) -> None:
        self.cfg.show_counter = checked
        self.cfg.save()
        self.overlay.show_counter = checked
        self.overlay.update()

    def toggle_modifiers(self, checked: bool) -> None:
        self.cfg.exclude_modifiers = not checked
        self.cfg.save()
        self.monitor.exclude_modifiers = not checked

    def toggle_autostart(self, checked: bool) -> None:
        ok = set_autostart(checked)
        if not ok:
            self.overlay.show_toast("写注册表被拒绝", 2500)
        self.a_start.setChecked(read_autostart())

    def show_stats(self) -> None:
        dlg = StatsDialog(self.stats)
        dlg.setAttribute(Qt.WA_DeleteOnClose, True)
        dlg.exec()

    # ---------- 退出 ----------
    def quit(self) -> None:
        self.cfg.pos_x, self.cfg.pos_y = self.overlay.x(), self.overlay.y()
        self.cfg.save()
        self.stats.flush()
        try:
            self.monitor.stop()
        except Exception:
            pass
        self.sound.shutdown()
        self.tray.hide()
        self.overlay.hide()
        self.qapp.quit()


def _acquire_single_instance():
    """用 Windows 命名互斥体做单实例，不依赖 QtNetwork。

    原来用 QLocalServer/Socket，会连带把 Qt6Network + libssl + libcrypto
    （约 3.2MB）拖进包里。互斥体是 kernel32 的原生能力，零依赖。
    互斥体句柄必须一直持有到进程退出，所以返回给调用方保存。
    """
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateMutexW.restype = wintypes.HANDLE
    kernel32.CreateMutexW.argtypes = [
        wintypes.LPVOID,
        wintypes.BOOL,
        wintypes.LPCWSTR,
    ]
    handle = kernel32.CreateMutexW(None, False, "Local\\Woodfish-single-9f31")
    if not handle:
        return 0  # 创建失败就当没有并发，继续跑
    if ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
        kernel32.CloseHandle(handle)
        return None
    return handle


def main() -> int:
    qapp = QApplication(sys.argv)
    qapp.setApplicationName("Woodfish")
    qapp.setQuitOnLastWindowClosed(False)

    holder = _acquire_single_instance()
    if holder is None:
        from PySide6.QtWidgets import QMessageBox

        QMessageBox.information(None, "电子木鱼", "已经在运行了，看右下角托盘。")
        return 0

    if not QSystemTrayIcon.isSystemTrayAvailable():
        from PySide6.QtWidgets import QMessageBox

        QMessageBox.critical(None, "电子木鱼", "系统托盘不可用，无法启动。")
        return 1

    app = WoodfishApp(qapp)
    app._holder = holder  # 保持引用，否则 local server 被回收
    return qapp.exec()
