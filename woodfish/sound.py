"""木鱼音效：程序化合成 + 低延迟播放。

不依赖任何音频素材文件——首次启动时用阻尼正弦叠加合成一个木鱼声，
写到 %APPDATA%\\Woodfish\\wood.wav 缓存。想换成真实录音，直接把
同路径的 wood.wav 替换掉再删掉同目录的 wood.version 即可。
"""
from __future__ import annotations

import math
import random
import struct
import wave
from pathlib import Path

from .config import WAV_PATH

SOUND_VERSION = "1.1"  # 合成参数一变就改这里，触发重新生成

SR = 44100
DUR = 0.22
"""时长特意压到 220ms。

节流下限是 65ms，意味着密集打字时上一声会被下一声打断。音效越长、
尾部振幅越大，截断时"咔"的爆音越明显。220ms + 快衰减把打断点的残留
压到可忽略的程度，比加长混响听起来更干净。"""


def _synth_samples() -> list[int]:
    """木鱼 = 敲击瞬态 + 若干阻尼谐振。

    分音参数是照着"笃"这个音手调的：主频 460Hz 是木鱼的音高基准，
    1050Hz 给木质的硬边，1900/3100Hz 给敲击的锐度，240Hz 补一点厚度。
    再叠一个 5ms 的噪声脉冲当前沿，那才是"敲"的那一下。
    """
    n = int(SR * DUR)
    rng = random.Random(20261211)  # 固定种子，每次生成的音色一致

    # (频率, 衰减时间常数秒, 振幅, 相位)
    partials = [
        (240.0, 0.045, 0.30, 0.0),
        (460.0, 0.052, 1.00, 0.0),
        (1050.0, 0.038, 0.46, 0.9),
        (1900.0, 0.020, 0.20, 2.1),
        (3100.0, 0.012, 0.13, 3.4),
    ]

    out: list[int] = []
    for i in range(n):
        t = i / SR
        # 敲击后音高轻微下滑 3%，让声音"沉"下去一点
        bend = 1.0 - 0.03 * (1.0 - math.exp(-t / 0.02))
        v = 0.0
        for f, tau, amp, ph in partials:
            v += amp * math.exp(-t / tau) * math.sin(2.0 * math.pi * f * bend * t + ph)
        # 前沿瞬态：4ms 衰减的白噪声
        if t < 0.02:
            v += 0.55 * math.exp(-t / 0.004) * (rng.random() * 2.0 - 1.0)

        # 尾部软门限，避免波形末尾突然归零产生咔哒声
        if t > DUR - 0.05:
            v *= (DUR - t) / 0.05
        out.append(v)

    peak = max(abs(v) for v in out) or 1.0
    scale = 0.86 * 32767.0 / peak
    return [int(max(-32768, min(32767, v * scale))) for v in out]


def ensure_wav(path: Path = WAV_PATH) -> Path:
    """生成/校验缓存 WAV，返回路径。"""
    ver_file = path.with_suffix(".version")
    try:
        if path.exists() and ver_file.read_text(encoding="utf-8").strip() == SOUND_VERSION:
            return path
    except Exception:
        pass

    samples = _synth_samples()
    raw = struct.pack("<%dh" % len(samples), *samples)

    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(raw)
    try:
        ver_file.write_text(SOUND_VERSION, encoding="utf-8")
    except Exception:
        pass
    return path


class SoundEngine:
    """双通道交替 + 短淡出。

    为什么不用单通道 stop()：直接停止会让波形瞬间归零，听感上是"咔"的
    爆音，密集打字时特别刺。改成两个通道轮转，新声进 A 的同时让 B 在
    28ms 内淡出——尾音自然收掉，不会硬切。
    """

    FADEOUT_MS = 28

    def __init__(self, wav_path: Path = WAV_PATH):
        self.ok = False
        self.error = ""
        self.no_device = False
        self.volume = 0.8
        self._snd = None
        self._chans: list = []
        self._idx = 0
        try:
            ensure_wav(wav_path)
        except Exception as e:
            self.error = f"音效生成失败: {e!r}"
            return

        # SDL 默认挑 WASAPI，某些机器上会挑错端点；依次降级到 directsound/winmm。
        import os

        import pygame

        errs = []
        for drv in (None, "wasapi", "directsound", "winmm"):
            try:
                if drv:
                    os.environ["SDL_AUDIODRIVER"] = drv
                pygame.mixer.quit()
                pygame.mixer.pre_init(SR, -16, 1, 512)
                pygame.mixer.init(SR, -16, 1, 512)
                self._pygame = pygame
                self._snd = pygame.mixer.Sound(str(wav_path))
                self._snd.set_volume(1.0)  # 音量统一由 channel 控制，便于淡出
                self._chans = [pygame.mixer.Channel(i) for i in range(2)]
                self.ok = True
                self.driver = drv or "default"
                return
            except Exception as e:
                errs.append(f"{drv or 'default'}: {e}")
                continue

        self.error = " | ".join(errs)
        try:
            import ctypes

            self.no_device = ctypes.windll.winmm.waveOutGetNumDevs() == 0
        except Exception:
            self.no_device = True

    def set_volume(self, v: float) -> None:
        self.volume = max(0.0, min(1.0, v))

    def hit(self, gain: float = 1.0) -> None:
        if not self.ok:
            return
        try:
            v = max(0.0, min(1.0, self.volume * gain))
            curr = self._chans[self._idx]
            prev = self._chans[1 - self._idx]
            try:
                if prev.get_busy():
                    prev.fadeout(self.FADEOUT_MS)
            except Exception:
                pass
            curr.stop()
            curr.set_volume(v)
            curr.play(self._snd)
            self._idx ^= 1
        except Exception:
            pass

    def shutdown(self) -> None:
        if not self.ok:
            return
        try:
            self._pygame.mixer.quit()
        except Exception:
            pass
