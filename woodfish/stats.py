"""功德统计：每日计数 + 持久化。

写盘用 tmp + replace，避免进程被强杀时留下半个 JSON。
"""
from __future__ import annotations

import json
from datetime import date, timedelta
from pathlib import Path

from .config import STATS_PATH


class Stats:
    def __init__(self, path: Path = STATS_PATH):
        self.path = path
        self.total = 0
        self.session = 0
        self.days: dict[str, int] = {}
        self._dirty = False
        self._load()

    # ---------- 持久化 ----------
    def _load(self) -> None:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            self.total = int(data.get("total", 0))
            self.days = {str(k): int(v) for k, v in (data.get("days") or {}).items()}
        except Exception:
            pass

    def save(self) -> None:
        if not self._dirty:
            return
        tmp = self.path.with_suffix(".tmp")
        try:
            tmp.write_text(
                json.dumps(
                    {"total": self.total, "days": self.days},
                    ensure_ascii=False,
                    indent=1,
                ),
                encoding="utf-8",
            )
            tmp.replace(self.path)
            self._dirty = False
        except Exception:
            pass

    # ---------- 计数 ----------
    @staticmethod
    def today_key() -> str:
        return date.today().isoformat()

    def add(self, n: int = 1) -> None:
        key = self.today_key()
        self.total += n
        self.session += n
        self.days[key] = self.days.get(key, 0) + n
        self._dirty = True

    @property
    def today(self) -> int:
        return self.days.get(self.today_key(), 0)

    def streak(self) -> int:
        """连续有记录的天数。今天还没敲就从昨天开始算，不让连续性看起来断了。"""
        d = date.today()
        if self.days.get(d.isoformat(), 0) == 0:
            d -= timedelta(days=1)
        n = 0
        while self.days.get(d.isoformat(), 0) > 0:
            n += 1
            d -= timedelta(days=1)
        return n

    def best_day(self) -> tuple[str, int]:
        if not self.days:
            return ("", 0)
        k = max(self.days, key=lambda x: self.days[x])
        return (k, self.days[k])

    def recent(self, n: int = 14) -> list[tuple[str, int]]:
        """最近 n 天，缺失的日期补 0。"""
        out: list[tuple[str, int]] = []
        today = date.today()
        for i in range(n - 1, -1, -1):
            d = today - timedelta(days=i)
            k = d.isoformat()
            out.append((k, self.days.get(k, 0)))
        return out

    def flush(self) -> None:
        self.save()
