"""
Очистка и валидация плоских выгрузок 1С / Google Таблиц («Реализация ТМЗ и услуг»).

Решает реальные проблемы выгрузок:
- опечатки в заголовках («Суммаа» -> line_total, «2026» -> год из даты документа);
- дробные числа с запятой («4,5» -> Decimal('4.5'));
- склеенная дата и время в поле «Регистратор»;
- множественные пробелы в названиях номенклатуры;
- сверка расчёта Цена × Количество == Сумма и выявление аномалий объёма.
"""

from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Iterable, List, Optional, Sequence, Tuple


COLUMN_ALIASES = {
    "client_id": ("client_id", "клиент_id", "id клиента"),
    "org_id": ("org_id", "организация_id", "id организации"),
    "manager_id": ("manager_id", "менеджер_id", "id менеджера"),
    "source_base": ("база", "source_base", "base"),
    "brand": ("марка", "бренд", "brand"),
    "sku": ("артикул", "sku", "код"),
    "product_name": ("номенклатура", "товар", "product_name", "name"),
    "unit_price": ("цена на полке", "цена", "unit_price", "price"),
    "qty": ("количество продажи", "количество", "qty", "quantity"),
    "period_date": ("период", "дата", "period", "date"),
    "department": ("подразделение", "филиал", "department"),
    "doc_number": ("номер", "номер документа", "doc_number"),
    "registrator": ("регистратор", "документ", "registrator"),
    "client_segment": ("сегментпартнеров", "сегмент", "segment"),
    "is_service": ("услуга", "is_service"),
    "volume_liters": ("объем", "объём", "volume"),
    "category": ("номенклатурнаягруппа", "категория", "группа", "category"),
    "line_total": ("суммаа", "сумма", "итого", "amount", "line_total"),
}

REGISTRATOR_DT_RE = re.compile(r"(\d{2}\.\d{2}\.\d{4})\s+(\d{2}:\d{2}:\d{2})")
NAME_VOLUME_RE = re.compile(r"(\d+(?:[.,]\d+)?)\s*(?:л|l)\b", re.IGNORECASE)
MULTISPACE_RE = re.compile(r"\s+")


@dataclass
class CleanedRow:
    row_number: int
    client_id: int
    org_id: int
    manager_id: int
    source_base: str
    brand: str
    sku: str
    product_name: str
    unit_price: Decimal
    qty: Decimal
    doc_datetime: datetime
    doc_year: int
    department: str
    doc_number: str
    registrator: str
    client_segment: str
    is_service: bool
    volume_liters: Decimal
    category: str
    line_total: Decimal


@dataclass
class CleanReport:
    rows: List[CleanedRow] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    errors: List[str] = field(default_factory=list)
    raw_rows_count: int = 0


def _normalize_header(header: str) -> str:
    return MULTISPACE_RE.sub(" ", header.strip().lstrip("\ufeff").lower())


def _clean_text(value: object) -> str:
    if value is None:
        return ""
    return MULTISPACE_RE.sub(" ", str(value).strip())


def _parse_decimal(value: object, default: Optional[Decimal] = None) -> Decimal:
    raw = _clean_text(value).replace("\u00a0", "").replace(" ", "").replace(",", ".")
    if not raw:
        if default is not None:
            return default
        raise ValueError("пустое числовое значение")
    try:
        return Decimal(raw)
    except InvalidOperation as exc:
        raise ValueError(f"некорректное число '{value}'") from exc


def _parse_int(value: object, default: int = 0) -> int:
    raw = _clean_text(value)
    if not raw:
        return default
    return int(Decimal(raw.replace(",", ".")))


def _parse_bool(value: object) -> bool:
    return _clean_text(value).lower() in {"да", "yes", "true", "1", "y"}


def _parse_datetime(registrator: str, period_str: str) -> datetime:
    match = REGISTRATOR_DT_RE.search(registrator)
    if match:
        return datetime.strptime(f"{match.group(1)} {match.group(2)}", "%d.%m.%Y %H:%M:%S")
    cleaned = _clean_text(period_str)
    for fmt in ("%d.%m.%Y %H:%M:%S", "%d.%m.%Y", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
        try:
            return datetime.strptime(cleaned, fmt)
        except ValueError:
            continue
    raise ValueError(f"не удалось разобрать дату ('{period_str}' / '{registrator}')")


def _build_header_map(headers: Sequence[str]) -> dict[str, int]:
    normalized = [_normalize_header(h) for h in headers]
    mapping: dict[str, int] = {}
    for canonical, aliases in COLUMN_ALIASES.items():
        for idx, h in enumerate(normalized):
            if h in aliases:
                mapping[canonical] = idx
                break
    return mapping


def clean_tabular_rows(headers: Sequence[str], raw_rows: Iterable[Sequence[object]]) -> CleanReport:
    report = CleanReport()
    hmap = _build_header_map(headers)

    required = ("sku", "product_name", "unit_price", "qty", "doc_number")
    missing = [col for col in required if col not in hmap]
    if missing:
        report.errors.append(f"В таблице отсутствуют обязательные колонки: {', '.join(missing)}")
        return report

    def get(row: Sequence[object], key: str, default: object = "") -> object:
        idx = hmap.get(key)
        if idx is None or idx >= len(row):
            return default
        return row[idx]

    for row_num, raw_row in enumerate(raw_rows, start=2):
        if not any(_clean_text(cell) for cell in raw_row):
            continue
        report.raw_rows_count += 1
        try:
            sku = _clean_text(get(raw_row, "sku"))
            doc_number = _clean_text(get(raw_row, "doc_number"))
            product_name = _clean_text(get(raw_row, "product_name"))
            if not sku or not doc_number or not product_name:
                raise ValueError("пустой артикул, номер документа или номенклатура")

            unit_price = _parse_decimal(get(raw_row, "unit_price"))
            qty = _parse_decimal(get(raw_row, "qty"))
            if qty <= 0:
                raise ValueError(f"количество должно быть > 0 (получено {qty})")
            if unit_price < 0:
                raise ValueError(f"отрицательная цена ({unit_price})")

            registrator = _clean_text(get(raw_row, "registrator"))
            period_str = _clean_text(get(raw_row, "period_date"))
            doc_dt = _parse_datetime(registrator, period_str)

            volume_liters = _parse_decimal(get(raw_row, "volume_liters"), default=Decimal("0"))
            expected_total = (unit_price * qty).quantize(Decimal("0.01"))
            raw_total = get(raw_row, "line_total")
            line_total = _parse_decimal(raw_total, default=expected_total).quantize(Decimal("0.01"))

            if abs(line_total - expected_total) > Decimal("1.00"):
                report.warnings.append(
                    f"Строка {row_num} ({doc_number} / {sku}): расхождение суммы "
                    f"(в таблице {line_total}, расчёт {expected_total})."
                )

            # Проверка аномалии объёма: если в названии явно указан литраж и он расходится с колонкой «Объем»
            vol_match = NAME_VOLUME_RE.search(product_name)
            if vol_match and volume_liters > 0:
                vol_in_name = Decimal(vol_match.group(1).replace(",", "."))
                if abs(vol_in_name - volume_liters) > Decimal("0.5"):
                    report.warnings.append(
                        f"Строка {row_num} ({sku}): в названии указано {vol_in_name} л, "
                        f"а в колонке «Объем» — {volume_liters}."
                    )

            cleaned = CleanedRow(
                row_number=row_num,
                client_id=_parse_int(get(raw_row, "client_id"), default=0),
                org_id=_parse_int(get(raw_row, "org_id"), default=1),
                manager_id=_parse_int(get(raw_row, "manager_id"), default=1),
                source_base=_clean_text(get(raw_row, "source_base")) or "ipkraski",
                brand=_clean_text(get(raw_row, "brand")) or "Без бренда",
                sku=sku,
                product_name=product_name,
                unit_price=unit_price.quantize(Decimal("0.01")),
                qty=qty,
                doc_datetime=doc_dt,
                doc_year=doc_dt.year,
                department=_clean_text(get(raw_row, "department")) or "Основное подразделение",
                doc_number=doc_number,
                registrator=registrator,
                client_segment=_clean_text(get(raw_row, "client_segment")) or "Розничный покупатель",
                is_service=_parse_bool(get(raw_row, "is_service")),
                volume_liters=volume_liters,
                category=_clean_text(get(raw_row, "category")) or "Прочее",
                line_total=line_total,
            )
            report.rows.append(cleaned)
        except Exception as exc:
            report.errors.append(f"Строка {row_num}: {exc}")

    return report


def parse_csv_bytes(content: bytes) -> CleanReport:
    """Читает CSV в UTF-8 / UTF-8-BOM / Windows-1251 и прогоняет очистку."""
    text = None
    for encoding in ("utf-8-sig", "utf-8", "cp1251"):
        try:
            text = content.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    if text is None:
        report = CleanReport()
        report.errors.append("Не удалось определить кодировку CSV (поддерживаются UTF-8 и CP1251).")
        return report

    sample = text[:2048]
    delimiter = ";" if sample.count(";") > sample.count(",") else ","
    reader = csv.reader(io.StringIO(text), delimiter=delimiter)
    all_rows = list(reader)
    if not all_rows:
        report = CleanReport()
        report.errors.append("CSV-файл пуст.")
        return report
    return clean_tabular_rows(all_rows[0], all_rows[1:])


def parse_xlsx_bytes(content: bytes) -> CleanReport:
    """Читает первый лист Excel (.xlsx) средствами стандартной библиотеки (без доп. зависимостей)."""
    import zipfile
    from xml.etree import ElementTree as ET

    ns = {"x": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
    with zipfile.ZipFile(io.BytesIO(content)) as zf:
        shared_strings: list[str] = []
        if "xl/sharedStrings.xml" in zf.namelist():
            sst = ET.fromstring(zf.read("xl/sharedStrings.xml"))
            for si in sst.findall("x:si", ns):
                shared_strings.append("".join(t.text or "" for t in si.findall(".//x:t", ns)))

        sheet_name = next((n for n in sorted(zf.namelist()) if n.startswith("xl/worksheets/sheet")), None)
        if not sheet_name:
            report = CleanReport()
            report.errors.append("Excel-файл не содержит листов.")
            return report

        sheet = ET.fromstring(zf.read(sheet_name))
        rows: list[list[str]] = []
        for row_el in sheet.findall(".//x:sheetData/x:row", ns):
            row_vals: list[str] = []
            for cell in row_el.findall("x:c", ns):
                ref = cell.attrib.get("r", "")
                col_letters = "".join(ch for ch in ref if ch.isalpha())
                col_idx = 0
                for ch in col_letters:
                    col_idx = col_idx * 26 + (ord(ch.upper()) - ord("A") + 1)
                while len(row_vals) < max(0, col_idx - 1):
                    row_vals.append("")

                ctype = cell.attrib.get("t", "")
                val = ""
                if ctype == "s":
                    v = cell.find("x:v", ns)
                    if v is not None and v.text is not None:
                        val = shared_strings[int(v.text)]
                elif ctype == "inlineStr":
                    val = "".join(t.text or "" for t in cell.findall(".//x:t", ns))
                else:
                    v = cell.find("x:v", ns)
                    if v is not None and v.text is not None:
                        val = v.text
                row_vals.append(val)
            rows.append(row_vals)

    if not rows:
        report = CleanReport()
        report.errors.append("Excel-файл пуст.")
        return report
    return clean_tabular_rows(rows[0], rows[1:])


def parse_file(path: str | Path) -> CleanReport:
    file_path = Path(path)
    raw = file_path.read_bytes()
    if file_path.suffix.lower() in {".xlsx", ".xlsm"}:
        return parse_xlsx_bytes(raw)
    return parse_csv_bytes(raw)
