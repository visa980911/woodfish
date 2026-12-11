"""全局键盘监听：节流、连击检测、静音热键。

关键约束：pynput 的回调跑在 Windows 的低层键盘钩子线程里。那个线程有
超时预算（默认 300ms），超时后系统会静默卸载钩子——表现就是"监听突然
失灵"。所以回调里只做算术和 emit 信号，绝不做 IO、音频、UI。
"""
from __future__ import annotations

import time

from PySide6.QtCore import QObject, Signal
from pynput import keyboard

from .config import BURST_WINDOW_MS, GAIN_STEP, MIN_GAIN, MIN_INTERVAL_MS

MODIFIER_NAMES = {"ctrl", "alt", "shift", "cmd"}


def _key_id(key) -> str:
    """把 pynput 的 Key 对象规约成可比较的短标识。

    字符键必须统一小写：Shift+A 的 on_press 给的是 'A'，on_release 有可能
    给 'a'，两者对不上就会导致 _held 里的记录永远 pop 不掉——那个键从此被
    当作"一直按着"，长按保持第二帧的功能随之失效。
    """
    if isinstance(key, keyboard.Key):
        return key.name  # 'ctrl_l' -> 'ctrl_l'
    ch = getattr(key, "char", "") or ""
    return ch.lower() if ch else ""


def _is_modifier(key) -> bool:
    name = _key_id(key)
    return any(name.startswith(m) for m in MODIFIER_NAMES)


class KeyMonitor(QObject):
    """在主线程创建，内部起一个 pynput 监听线程。

    Signals 跨线程 emit 会自动排队到主线程，所以 UI 和音频都在主线程执行。
    """

    hit = Signal(float)     # 参数是音量衰减系数 0.0~1.0
    muteRequested = Signal()
    error = Signal(str)
    hold = Signal(bool)     # True = 某个键持续按住够久，False = 松开了

    # 按住超过这个时间且没有新事件，就认为 release 丢了，强制当已松开。
    # 不设太长：残留期间整个"按住"功能是失效的。长按本身有 auto-repeat
    # 持续刷新时间戳，所以不会被误清。
    STALE_HELD_S = 3.0

    def __init__(self, exclude_modifiers: bool = True):
        super().__init__()
        self.exclude_modifiers = exclude_modifiers
        self._last_ts = 0.0
        self._burst = 0
        self._mods: set[str] = set()
        self._held: dict[str, float] = {}   # key -> 最近一次 press 时间戳
        self._holding = False               # 是否已经对外发过 hold(True)
        self._suppress_until = 0.0
        self._listener: keyboard.Listener | None = None

    # ---------- 生命周期 ----------
    def start(self) -> None:
        self._listener = keyboard.Listener(
            on_press=self._on_press,
            on_release=self._on_release,
            daemon=True,
        )
        self._listener.start()

    def stop(self) -> None:
        if self._listener is not None:
            try:
                self._listener.stop()
            except Exception:
                pass
            self._listener = None

    # ---------- 回调（钩子线程）----------
    def _leave_hold(self) -> None:
        """统一出口：只有当确实发过 True 才发 False，避免重复信号。"""
        if self._holding:
            self._holding = False
            self.hold.emit(False)

    def _on_release(self, key) -> None:
        kname = _key_id(key)
        self._held.pop(kname, None)
        if _is_modifier(key):
            self._mods.discard(kname)
            for m in MODIFIER_NAMES:
                if not any(k.startswith(m) for k in self._held):
                    self._mods.discard(m)
        # 不看 had：即使这次 release 的键名和 press 对不上，只要手头没键了
        # 就该退出按住态，否则会卡死在第二帧。
        if not self._held:
            self._leave_hold()

    def _on_press(self, key) -> None:
        try:
            now = time.perf_counter()
            kname = _key_id(key)

            # 先清理超时残留，再做任何判断——顺序错了残留会挡住 was_idle
            self._gc_held(now)

            # Windows 长按会持续发 press（auto-repeat）。按下去那一刻已经算
            # 一次了，后续全是重复事件，直接吃掉——"按住不放只敲一次"。
            prev = self._held.get(kname)
            if prev is not None and (now - prev) < self.STALE_HELD_S:
                self._held[kname] = now
                return

            was_idle = not self._held
            self._held[kname] = now

            if kname in ("ctrl_l", "ctrl_r"):
                self._mods.add("ctrl")
            elif kname in ("alt_l", "alt_r", "alt_gr"):
                self._mods.add("alt")
            elif kname in ("shift_l", "shift_r"):
                self._mods.add("shift")
            elif kname in ("cmd", "cmd_l", "cmd_r"):
                self._mods.add("cmd")

            # 静音热键
            if kname == "m" and "ctrl" in self._mods and "alt" in self._mods:
                self._suppress_until = now + 0.45
                self.muteRequested.emit()
                return

            if now < self._suppress_until:
                return

            if self.exclude_modifiers and _is_modifier(key):
                return

            # 节流：太密的直接丢
            if (now - self._last_ts) * 1000.0 < MIN_INTERVAL_MS:
                return

            gap_ms = (now - self._last_ts) * 1000.0
            if gap_ms > BURST_WINDOW_MS or self._last_ts == 0.0:
                self._burst = 0
            else:
                self._burst = min(self._burst + 1, 9)

            self._last_ts = now
            gain = max(MIN_GAIN, 1.0 - GAIN_STEP * self._burst)
            self.hit.emit(gain)
            # 按下就进入"按住"态：第二帧立刻接管，不做"先闪一下再回弹"。
            # 快打能正常回弹靠的是松手后立刻发 False（见 _on_release），
            # 而不是靠延迟判定。
            if was_idle and not self._holding:
                self._holding = True
                self.hold.emit(True)
        except Exception as e:  # 钩子里绝不能抛异常，否则钩子会被系统摘掉
            try:
                self.error.emit(repr(e))
            except Exception:
                pass

    def _gc_held(self, now: float) -> None:
        """清掉超时的按键记录，防止 release 丢失导致某个键永久失效。

        每次 press 都跑一遍。字典通常只有 1~2 项，开销可以忽略；
        之前只在 24 项以上才清理，残留根本等不到那一刻。
        """
        if not self._held:
            return
        dead = [k for k, t in self._held.items() if now - t > self.STALE_HELD_S]
        if not dead:
            return
        for k in dead:
            self._held.pop(k, None)
        if not self._held:
            self._leave_hold()
