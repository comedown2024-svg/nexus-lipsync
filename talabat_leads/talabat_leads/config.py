"""تحميل الإعدادات من ملف YAML مع قيم افتراضية آمنة."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

try:
    import yaml
except ImportError:  # pragma: no cover - يظهر فقط بدون PyYAML
    yaml = None


@dataclass
class EnrichConfig:
    enabled: bool = False
    provider: str = "google_places"
    api_key_env: str = "GOOGLE_MAPS_API_KEY"
    region: str = "EG"
    language: str = "ar"
    requests_per_second: float = 5.0
    use_cache: bool = True
    cache_path: str = "output/places.cache.sqlite3"
    cost_per_call_usd: float = 0.032

    @property
    def api_key(self) -> str:
        return os.environ.get(self.api_key_env, "").strip()


@dataclass
class Config:
    country: str = "egypt"
    base_url: str = "https://www.talabat.com"
    areas: list[str] = field(default_factory=list)
    max_pages_per_area: int = 10
    max_restaurants: int = 0

    respect_robots: bool = True
    requests_per_second: float = 0.5
    jitter_seconds: float = 1.0
    max_retries: int = 4
    timeout_seconds: int = 30
    user_agent: str = "TalabatLeadsBot/1.0 (B2B partnership research)"

    resume: bool = True

    use_browser: bool = False
    browser_headless: bool = True
    browser_wait_ms: int = 4000

    enrich: EnrichConfig = field(default_factory=EnrichConfig)

    output_dir: str = "output"
    formats: list[str] = field(default_factory=lambda: ["csv", "xlsx"])
    group_chains: bool = True

    @staticmethod
    def load(path: str | Path | None) -> "Config":
        if not path:
            return Config()
        p = Path(path)
        if not p.exists():
            raise FileNotFoundError(f"ملف الإعدادات غير موجود: {p}")
        if yaml is None:
            raise RuntimeError("PyYAML غير مثبت. شغّل: pip install -r requirements.txt")
        data: dict[str, Any] = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
        return Config.from_dict(data)

    @staticmethod
    def from_dict(data: dict[str, Any]) -> "Config":
        data = dict(data or {})
        enrich_raw = data.pop("enrich", None) or {}
        known = {f for f in Config.__dataclass_fields__ if f != "enrich"}
        unknown = set(data) - known
        if unknown:
            raise ValueError(f"مفاتيح غير معروفة في الإعدادات: {sorted(unknown)}")
        cfg = Config(**{k: v for k, v in data.items() if k in known})

        enrich_known = set(EnrichConfig.__dataclass_fields__)
        unknown_enrich = set(enrich_raw) - enrich_known
        if unknown_enrich:
            raise ValueError(f"مفاتيح غير معروفة تحت enrich: {sorted(unknown_enrich)}")
        cfg.enrich = EnrichConfig(**{k: v for k, v in enrich_raw.items() if k in enrich_known})

        cfg.base_url = cfg.base_url.rstrip("/")
        return cfg
