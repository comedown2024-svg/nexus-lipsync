"""كاش محلي لنتائج Places.

Places API مدفوع، والزحف بيتكرر كتير وأنتِ بتجرّبي. الكاش بيخلّي نفس
الاستعلام يتكلّف مرة واحدة بس — ولو شغّلتي الإثراء تاني على نفس القائمة
مش بيتكلّف ولا مليم.
"""

from __future__ import annotations

import json
import logging
import sqlite3
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS places (
    cache_key  TEXT PRIMARY KEY,
    payload    TEXT NOT NULL,
    cached_at  TEXT NOT NULL DEFAULT (datetime('now'))
)
"""


class PlacesCache:
    """كاش بسيط على SQLite. يخزّن حتى النتائج الفارغة لتفادي إعادة السؤال."""

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(self.path))
        self._conn.execute(_SCHEMA)
        self._conn.commit()
        self.hits = 0
        self.misses = 0

    def get(self, key: str) -> dict[str, Any] | None:
        """يرجّع الحمولة المخزّنة، أو None لو المفتاح غير موجود.

        ملاحظة: النتيجة الفارغة تُخزَّن كـ {} وتُرجَّع كـ {}، وده مختلف عن
        None — فنفرّق بين "سألنا ومفيش نتيجة" و"لسه ما سألناش".
        """
        row = self._conn.execute(
            "SELECT payload FROM places WHERE cache_key = ?", (key,)
        ).fetchone()
        if row is None:
            self.misses += 1
            return None
        self.hits += 1
        try:
            return json.loads(row[0])
        except json.JSONDecodeError:
            log.warning("سجل كاش تالف للمفتاح %r — سيُعاد السؤال", key)
            self.misses += 1
            self.hits -= 1
            return None

    def set(self, key: str, payload: dict[str, Any] | None) -> None:
        self._conn.execute(
            "INSERT OR REPLACE INTO places (cache_key, payload) VALUES (?, ?)",
            (key, json.dumps(payload or {}, ensure_ascii=False)),
        )
        self._conn.commit()

    def count(self) -> int:
        return int(self._conn.execute("SELECT COUNT(*) FROM places").fetchone()[0])

    def contains(self, key: str) -> bool:
        """فحص وجود المفتاح بدون التأثير على إحصاءات الإصابة."""
        row = self._conn.execute(
            "SELECT 1 FROM places WHERE cache_key = ?", (key,)
        ).fetchone()
        return row is not None

    def close(self) -> None:
        self._conn.close()

    def __enter__(self) -> "PlacesCache":
        return self

    def __exit__(self, *exc) -> None:
        self.close()
