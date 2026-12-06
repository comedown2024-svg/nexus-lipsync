"""واجهة سطر الأوامر."""

from __future__ import annotations

import argparse
import logging
import sys
from datetime import datetime
from pathlib import Path

from chains import assign_brands
from checkpoint import Checkpoint
from config import Config
from export import export, load_json
from models import Lead

BANNER = """
  أداة تجميع قوائم المطاعم العامة (طلبات) + أرقام الأعمال الرسمية
  ملاحظة: تجمع بيانات تجارية منشورة علنًا فقط — لا أرقام شخصية لأفراد.
"""


def _setup_logging(verbose: bool) -> None:
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.INFO,
        format="%(asctime)s  %(levelname)-7s  %(message)s",
        datefmt="%H:%M:%S",
        stream=sys.stdout,
    )
    logging.getLogger("urllib3").setLevel(logging.WARNING)


def _load_config(args) -> Config:
    cfg = Config.load(args.config) if args.config else Config()
    if getattr(args, "country", None):
        cfg.country = args.country
    if getattr(args, "areas", None):
        cfg.areas = args.areas
    if getattr(args, "max_pages", None):
        cfg.max_pages_per_area = args.max_pages
    if getattr(args, "limit", None):
        cfg.max_restaurants = args.limit
    if getattr(args, "browser", False):
        cfg.use_browser = True
    if getattr(args, "output_dir", None):
        cfg.output_dir = args.output_dir
    if getattr(args, "no_resume", False):
        cfg.resume = False
    if getattr(args, "no_cache", False):
        cfg.enrich.use_cache = False
    return cfg


def _basename(args, cfg: Config) -> str:
    return args.name or f"talabat_{cfg.country}_{datetime.now():%Y%m%d_%H%M}"


def _run_enrichment(cfg: Config, leads: list[Lead], estimate_only: bool) -> bool:
    """يرجّع False لو توقفنا عند التقدير فقط."""
    from enrich import build_enricher

    enricher = build_enricher(cfg)
    try:
        est = enricher.estimate(leads)
        print(
            f"\nتقدير التكلفة: {est['billable']} نداء مدفوع "
            f"من {est['unique_queries']} استعلام "
            f"({est['cached']} من الكاش) ≈ ${est['cost_usd']}"
        )
        if estimate_only:
            print("توقفنا عند التقدير (--estimate-only). شيلي الخيار للتشغيل الفعلي.\n")
            return False
        enricher.enrich_all(leads)
    finally:
        enricher.close()
    return True


def cmd_areas(args) -> int:
    from scraper import TalabatScraper

    cfg = _load_config(args)
    scraper = TalabatScraper(cfg)
    try:
        areas = scraper.discover_areas()
    finally:
        scraper.close()

    if not areas:
        print("لم يتم العثور على مناطق. جرّب --browser.")
        return 1
    print(f"\nعدد المناطق: {len(areas)}\n")
    for area in areas:
        print(f'  - "{area}"')
    print("\nانسخ ما تريده تحت مفتاح areas في ملف الإعدادات.")
    return 0


def cmd_scrape(args) -> int:
    from scraper import TalabatScraper

    cfg = _load_config(args)
    basename = _basename(args, cfg)
    checkpoint = Checkpoint(cfg.output_dir, basename) if cfg.resume else None

    scraper = TalabatScraper(cfg)
    try:
        restaurants = scraper.run(checkpoint=checkpoint)
    finally:
        scraper.close()

    if not restaurants:
        print("لم يتم تجميع أي مطاعم. راجع السجل أعلاه.")
        return 1

    leads = assign_brands([Lead(restaurant=r) for r in restaurants])

    if cfg.enrich.enabled or args.enrich:
        if not _run_enrichment(cfg, leads, args.estimate_only):
            return 0

    formats = list(dict.fromkeys(cfg.formats + ["json"]))  # JSON دائمًا للاستئناف
    paths = export(leads, cfg.output_dir, basename, formats, group_chains=cfg.group_chains)

    if checkpoint is not None:
        checkpoint.clear()  # نجح التصدير -> ملفات التقدم لم تعد لازمة

    brands = len({l.brand for l in leads if l.brand})
    print(f"\nتم تجميع {len(leads)} مطعم تحت {brands} علامة.")
    for p in paths:
        print(f"  ✔ {p}")
    return 0


def cmd_enrich(args) -> int:
    """إثراء ملف JSON نتج عن أمر scrape سابق (بدون إعادة الزحف)."""
    cfg = _load_config(args)
    cfg.enrich.enabled = True

    leads = load_json(args.input)
    print(f"تم تحميل {len(leads)} سجل من {args.input}")
    assign_brands(leads)

    if not _run_enrichment(cfg, leads, args.estimate_only):
        return 0

    basename = args.name or Path(args.input).stem + "_enriched"
    formats = list(dict.fromkeys(cfg.formats + ["json"]))
    paths = export(leads, cfg.output_dir, basename, formats, group_chains=cfg.group_chains)
    for p in paths:
        print(f"  ✔ {p}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="talabat-leads",
        description=BANNER,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("-c", "--config", help="مسار ملف الإعدادات YAML")
    parser.add_argument("-v", "--verbose", action="store_true", help="سجل مفصّل")
    sub = parser.add_subparsers(dest="command", required=True)

    def common(p):
        p.add_argument("--country", help="egypt / uae / kuwait ...")
        p.add_argument("--browser", action="store_true", help="استخدم Playwright")
        p.add_argument("-o", "--output-dir", help="مجلد المخرجات")
        p.add_argument("--name", help="اسم ملف المخرجات بدون الامتداد")

    def enrich_flags(p):
        p.add_argument(
            "--estimate-only",
            action="store_true",
            help="اطبع تكلفة الإثراء المتوقعة ثم توقف",
        )
        p.add_argument("--no-cache", action="store_true", help="تجاهل كاش Places")

    p_areas = sub.add_parser("areas", help="اكتشاف المناطق المتاحة في دولة")
    common(p_areas)
    p_areas.set_defaults(func=cmd_areas)

    p_scrape = sub.add_parser("scrape", help="زحف المطاعم وتصديرها")
    common(p_scrape)
    enrich_flags(p_scrape)
    p_scrape.add_argument("--areas", nargs="+", help="مسارات مناطق محددة")
    p_scrape.add_argument("--max-pages", type=int, help="أقصى صفحات لكل منطقة")
    p_scrape.add_argument("--limit", type=int, help="أقصى عدد مطاعم إجمالًا")
    p_scrape.add_argument("--enrich", action="store_true", help="أضف أرقام الأعمال")
    p_scrape.add_argument(
        "--no-resume", action="store_true", help="ابدأ من الصفر وتجاهل التقدم المحفوظ"
    )
    p_scrape.set_defaults(func=cmd_scrape)

    p_enrich = sub.add_parser("enrich", help="إثراء ملف JSON سابق بالأرقام")
    common(p_enrich)
    enrich_flags(p_enrich)
    p_enrich.add_argument("input", help="ملف JSON ناتج من scrape")
    p_enrich.set_defaults(func=cmd_enrich)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    _setup_logging(args.verbose)
    try:
        return args.func(args)
    except KeyboardInterrupt:
        print("\nتم الإيقاف بواسطة المستخدم. التقدم محفوظ — شغّل نفس الأمر للاستئناف.")
        return 130
    except (RuntimeError, ValueError, FileNotFoundError) as exc:
        print(f"خطأ: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
