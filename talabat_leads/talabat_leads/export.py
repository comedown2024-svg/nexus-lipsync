"""تصدير النتائج إلى CSV و XLSX و JSON."""

from __future__ import annotations

import csv
import json
import logging
from pathlib import Path

from chains import chain_columns, chain_rows
from models import Lead

log = logging.getLogger(__name__)

# أعمدة تحتاج عرضًا أوسع في Excel
WIDE_COLUMNS = {
    "name",
    "address",
    "formatted_address",
    "url",
    "google_maps_url",
    "website",
    "areas",
    "sample_url",
    "display_name",
}


def _ensure_dir(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)


def to_csv(leads: list[Lead], path: str | Path) -> Path:
    path = Path(path)
    _ensure_dir(path)
    with path.open("w", newline="", encoding="utf-8-sig") as fh:  # BOM لإكسل العربي
        writer = csv.DictWriter(fh, fieldnames=Lead.columns())
        writer.writeheader()
        for lead in leads:
            writer.writerow(lead.to_row())
    log.info("تم حفظ %d صف في %s", len(leads), path)
    return path


def to_json(leads: list[Lead], path: str | Path) -> Path:
    path = Path(path)
    _ensure_dir(path)
    path.write_text(
        json.dumps([l.to_dict() for l in leads], ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    log.info("تم حفظ %d سجل في %s", len(leads), path)
    return path


def load_json(path: str | Path) -> list[Lead]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, list):
        raise ValueError(f"الملف ليس قائمة سجلات: {path}")
    return [Lead.from_dict(item) for item in data]


def _style_sheet(ws, columns: list[str], header_color: str) -> None:
    """تنسيق موحّد: ترويسة ملوّنة، تثبيت الصف الأول، وفلتر تلقائي."""
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    fill = PatternFill("solid", fgColor=header_color)
    for cell in ws[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = fill
        cell.alignment = Alignment(horizontal="center", vertical="center")

    for idx, col in enumerate(columns, 1):
        width = 38 if col in WIDE_COLUMNS else max(len(col) + 2, 14)
        ws.column_dimensions[get_column_letter(idx)].width = width

    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions
    ws.sheet_view.rightToLeft = True


def to_xlsx(leads: list[Lead], path: str | Path, group_chains: bool = True) -> Path | None:
    try:
        from openpyxl import Workbook
    except ImportError:
        log.warning("openpyxl غير مثبت — تم تخطي إخراج XLSX")
        return None

    path = Path(path)
    _ensure_dir(path)
    wb = Workbook()

    # ---- ورقة الفروع ----
    ws = wb.active
    ws.title = "الفروع"
    columns = Lead.columns()
    ws.append(columns)
    for lead in leads:
        row = lead.to_row()
        ws.append([row.get(col, "") for col in columns])
    _style_sheet(ws, columns, "FF5A00")  # برتقالي طلبات

    # ---- ورقة السلاسل ----
    if group_chains:
        rows = chain_rows(leads)
        if rows:
            ws2 = wb.create_sheet("السلاسل")
            cols = chain_columns()
            ws2.append(cols)
            for row in rows:
                ws2.append([row.get(col, "") for col in cols])
            _style_sheet(ws2, cols, "1F6FEB")
            log.info("ورقة السلاسل: %d علامة", len(rows))

    wb.save(path)
    log.info("تم حفظ %d صف في %s", len(leads), path)
    return path


def export(
    leads: list[Lead],
    output_dir: str | Path,
    basename: str,
    formats: list[str],
    group_chains: bool = True,
) -> list[Path]:
    out = Path(output_dir)
    written: list[Path] = []
    for fmt in dict.fromkeys(f.lower().strip() for f in formats):
        if fmt == "csv":
            written.append(to_csv(leads, out / f"{basename}.csv"))
        elif fmt == "xlsx":
            p = to_xlsx(leads, out / f"{basename}.xlsx", group_chains=group_chains)
            if p:
                written.append(p)
        elif fmt == "json":
            written.append(to_json(leads, out / f"{basename}.json"))
        else:
            log.warning("صيغة غير معروفة: %s", fmt)
    return written
