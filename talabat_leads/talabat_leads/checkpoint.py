"""استئناف الزحف بعد الانقطاع.

الزحف الكامل ممكن يستغرق ساعات. لو الاتصال قطع أو الجهاز عمل ريستارت،
الأداة بتكمل من آخر منطقة خلّصتها بدل ما تبدأ من الأول.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path

from models import Restaurant

log = logging.getLogger(__name__)


class Checkpoint:
    """يحفظ المناطق المنتهية والمطاعم المجمّعة بعد كل منطقة."""

    def __init__(self, output_dir: str | Path, basename: str):
        self.dir = Path(output_dir)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.state_path = self.dir / f".{basename}.state.json"
        self.data_path = self.dir / f".{basename}.partial.jsonl"
        self.completed_areas: list[str] = []
        self.areas: list[str] = []
        self._keys: set[str] = set()

    # ---------- التحميل ----------

    def load(self) -> list[Restaurant]:
        """يقرأ التقدم المحفوظ ويعيد المطاعم المجمّعة سابقًا."""
        if self.state_path.exists():
            try:
                state = json.loads(self.state_path.read_text(encoding="utf-8"))
                self.completed_areas = list(state.get("completed_areas", []))
                self.areas = list(state.get("areas", []))
            except (json.JSONDecodeError, OSError) as exc:
                log.warning("ملف التقدم تالف (%s) — سنبدأ من جديد", exc)
                self.completed_areas = []
                self.areas = []

        restaurants: list[Restaurant] = []
        if self.data_path.exists():
            valid_fields = set(Restaurant.__dataclass_fields__)
            for line_no, line in enumerate(
                self.data_path.read_text(encoding="utf-8").splitlines(), 1
            ):
                line = line.strip()
                if not line:
                    continue
                try:
                    raw = json.loads(line)
                except json.JSONDecodeError:
                    log.warning("سطر تالف رقم %d في ملف التقدم — تم تخطيه", line_no)
                    continue
                rest = Restaurant(**{k: v for k, v in raw.items() if k in valid_fields})
                if rest.key() not in self._keys:
                    self._keys.add(rest.key())
                    restaurants.append(rest)

        if restaurants or self.completed_areas:
            log.info(
                "استئناف: %d منطقة منتهية و%d مطعم محفوظ",
                len(self.completed_areas),
                len(restaurants),
            )
        return restaurants

    # ---------- الحفظ ----------

    def record_area(self, area: str, restaurants: list[Restaurant]) -> int:
        """يسجّل منطقة منتهية ويضيف مطاعمها الجديدة. يعيد عدد الجديد."""
        from dataclasses import asdict

        added = 0
        with self.data_path.open("a", encoding="utf-8") as fh:
            for rest in restaurants:
                if rest.key() in self._keys:
                    continue
                self._keys.add(rest.key())
                fh.write(json.dumps(asdict(rest), ensure_ascii=False) + "\n")
                added += 1

        if area not in self.completed_areas:
            self.completed_areas.append(area)
        self._write_state()
        return added

    def record_areas(self, areas: list[str]) -> None:
        """يحفظ قائمة المناطق المكتشفة حتى لا نعيد اكتشافها عند الاستئناف."""
        self.areas = list(areas)
        self._write_state()

    def _write_state(self) -> None:
        self.state_path.write_text(
            json.dumps(
                {"areas": self.areas, "completed_areas": self.completed_areas},
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )

    def is_done(self, area: str) -> bool:
        return area in self.completed_areas

    def clear(self) -> None:
        """يحذف ملفات التقدم بعد نجاح التصدير."""
        for path in (self.state_path, self.data_path):
            path.unlink(missing_ok=True)
