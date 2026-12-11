"""环境诊断：确认音频设备与全局键盘钩子是否真的可用。

在真实桌面双击运行（工具进程所在的隔离会话测不准）。
"""
import ctypes
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

print("=" * 58)
print(" 电子木鱼 · 环境诊断")
print("=" * 58)
print(f"Python  {sys.version.split()[0]}  ({'64' if sys.maxsize > 2**32 else '32'} 位)")
print(f"平台    {sys.platform}")

# ---------- 音频 ----------
print("\n[1] 音频输出设备")
try:
    n = ctypes.windll.winmm.waveOutGetNumDevs()
    print(f"    winmm 报告的设备数: {n}")
except Exception as e:
    print(f"    查询失败: {e!r}")

os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")
for drv in (None, "wasapi", "directsound", "winmm"):
    try:
        if drv:
            os.environ["SDL_AUDIODRIVER"] = drv
        import pygame

        pygame.mixer.quit()
        pygame.mixer.init(44100, -16, 1, 512)
        print(f"    SDL 后端 {drv or 'default':12} 初始化成功  {pygame.mixer.get_init()}")
        break
    except Exception as e:
        print(f"    SDL 后端 {drv or 'default':12} 失败: {str(e)[:70]}")

# ---------- 键盘钩子 ----------
print("\n[2] 全局键盘钩子")
from pynput import keyboard  # noqa: E402

hits = []
t_first = [None]


def on_press(k):
    if t_first[0] is None:
        t_first[0] = time.perf_counter()
    hits.append(k)


lst = keyboard.Listener(on_press=on_press)
lst.start()
time.sleep(0.8)

# pynput 1.8 不再暴露 _hooks，改看线程存活状态：
# 若 SetWindowsHookEx 失败，pynput 会把异常抛进 excepthook 并结束监听线程。
alive = lst.is_alive()
print(f"    监听线程存活: {alive}   运行标志: {getattr(lst, '_running', '?')}")
if not alive:
    print("    !! 监听线程已退出 —— 键盘钩子安装失败，可能被杀软拦截")

print("    请随便敲键盘 6 秒 …… 现在开始")
for i in range(6, 0, -1):
    sys.stdout.write(f"\r    倒计时 {i} 秒 ")
    sys.stdout.flush()
    time.sleep(1)
sys.stdout.write("\r" + " " * 24 + "\r")

lst.stop()
print(f"    收到按键事件: {len(hits)} 个")

if len(hits) == 0:
    print("    !! 一个都没收到。可能原因：")
    print("       - 钩子被安全软件拦截")
    print("       - 本程序跑在无桌面的会话里（必须以真实桌面用户身份运行）")
elif len(hits) < 3:
    print("    !! 只收到很少事件，建议直接用主程序复测")
else:
    print("    钩子工作正常")

# ---------- 音效 ----------
print("\n[3] 音效文件")
try:
    from woodfish.sound import ensure_wav

    p = ensure_wav()
    print(f"    {p}  ({p.stat().st_size / 1024:.0f} KB)")
    ok = True
except Exception as e:
    print(f"    生成失败: {e!r}")
    ok = False

if ok:
    try:
        import pygame

        os.environ.pop("SDL_AUDIODRIVER", None)
        pygame.mixer.quit()
        pygame.mixer.init(44100, -16, 1, 512)
        snd = pygame.mixer.Sound(str(p))
        ch = pygame.mixer.Channel(0)
        ch.set_volume(0.8)
        for _ in range(3):
            ch.stop()
            ch.play(snd)
            time.sleep(0.45)
        print("    试播 3 声 —— 你听到了吗？")
    except Exception as e:
        print(f"    试播失败: {e!r}")

print("\n诊断结束。按回车关闭。")
input()
