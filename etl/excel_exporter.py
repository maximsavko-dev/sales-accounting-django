"""
Экспорт отфильтрованных продаж для Excel и программ отчётности (Power BI, DataLens и др.):
1. Excel (.xlsx, через xlsxwriter) — три листа:
   - «Реализации» (детальные строки чеков с итогами);
   - «Сводка по брендам»;
   - «Сводка по товарам» (рейтинг номенклатуры по выручке и объёму продаж).
2. CSV (UTF-8 с BOM, разделитель «;») — открывается в Excel без проблем с кириллицей.
"""

from __future__ import annotations

import csv
import io
from collections import defaultdict
from typing import Iterable, Mapping

import xlsxwriter


HEADERS = [
    "Номер документа",
    "Дата и время",
    "Подразделение",
    "Организация",
    "Менеджер",
    "Клиент",
    "Сегмент",
    "Бренд",
    "Артикул",
    "Номенклатура",
    "Категория",
    "Объём, л",
    "Кол-во",
    "Цена",
    "Сумма",
]


def export_sales_to_xlsx(records: Iterable[Mapping[str, object]]) -> bytes:
    buf = io.BytesIO()
    wb = xlsxwriter.Workbook(buf, {"in_memory": True})

    header_fmt = wb.add_format(
        {"bold": True, "font_color": "#FFFFFF", "bg_color": "#1F2937", "align": "center", "valign": "vcenter"}
    )
    bold_fmt = wb.add_format({"bold": True})
    money_fmt = wb.add_format({"num_format": "#,##0.00"})
    bold_money_fmt = wb.add_format({"bold": True, "num_format": "#,##0.00"})

    ws = wb.add_worksheet("Реализации")
    col_widths = [len(h) for h in HEADERS]
    for col_idx, h in enumerate(HEADERS):
        ws.write(0, col_idx, h, header_fmt)

    total_qty = 0.0
    total_sum = 0.0
    total_liters = 0.0
    brand_stats: dict[str, dict[str, float]] = defaultdict(lambda: {"units": 0.0, "liters": 0.0, "revenue": 0.0})
    prod_stats: dict[str, dict[str, object]] = {}

    row_idx = 1
    for rec in records:
        qty = float(rec["qty"])
        line_total = float(rec["line_total"])
        vol = float(rec["volume_liters"])
        liters_sold = vol * qty

        total_qty += qty
        total_sum += line_total
        total_liters += liters_sold

        brand = str(rec["brand"])
        sku = str(rec["sku"])
        brand_stats[brand]["units"] += qty
        brand_stats[brand]["liters"] += liters_sold
        brand_stats[brand]["revenue"] += line_total

        if sku not in prod_stats:
            prod_stats[sku] = {
                "name": str(rec["product_name"]),
                "brand": brand,
                "category": str(rec["category"]),
                "units": 0.0,
                "liters": 0.0,
                "revenue": 0.0,
            }
        prod_stats[sku]["units"] = float(prod_stats[sku]["units"]) + qty
        prod_stats[sku]["liters"] = float(prod_stats[sku]["liters"]) + liters_sold
        prod_stats[sku]["revenue"] = float(prod_stats[sku]["revenue"]) + line_total

        vals = [
            rec["doc_number"],
            rec["doc_datetime"],
            rec["department"],
            rec["org_code"],
            rec["manager_code"],
            rec["client_code"],
            rec["client_segment"],
            brand,
            sku,
            rec["product_name"],
            rec["category"],
            vol,
            qty,
            float(rec["unit_price"]),
            line_total,
        ]
        for c, val in enumerate(vals):
            if c in (13, 14):
                ws.write_number(row_idx, c, float(val), money_fmt)
            elif c in (11, 12):
                ws.write_number(row_idx, c, float(val))
            else:
                s = str(val)
                ws.write_string(row_idx, c, s)
                if len(s) > col_widths[c]:
                    col_widths[c] = len(s)
        row_idx += 1

    summary_row = row_idx + 1
    ws.write(summary_row, 0, "ИТОГО:", bold_fmt)
    ws.write_number(summary_row, 11, round(total_liters, 2), bold_fmt)
    ws.write_number(summary_row, 12, round(total_qty, 2), bold_fmt)
    ws.write_number(summary_row, 14, round(total_sum, 2), bold_money_fmt)
    for c, width in enumerate(col_widths):
        ws.set_column(c, c, min(width + 4, 46))
    ws.freeze_panes(1, 0)

    # Лист 2: сводка по брендам
    ws_sum = wb.add_worksheet("Сводка по брендам")
    sum_headers = ["Бренд", "Продано шт.", "Объём, л", "Выручка"]
    for c, h in enumerate(sum_headers):
        ws_sum.write(0, c, h, header_fmt)
    sorted_brands = sorted(brand_stats.items(), key=lambda kv: kv[1]["revenue"], reverse=True)
    for r, (brand, st) in enumerate(sorted_brands, start=1):
        ws_sum.write_string(r, 0, brand)
        ws_sum.write_number(r, 1, round(st["units"], 2))
        ws_sum.write_number(r, 2, round(st["liters"], 2))
        ws_sum.write_number(r, 3, round(st["revenue"], 2), money_fmt)
    tot_r = len(sorted_brands) + 1
    ws_sum.write(tot_r, 0, "ИТОГО:", bold_fmt)
    ws_sum.write_number(tot_r, 1, round(total_qty, 2), bold_fmt)
    ws_sum.write_number(tot_r, 2, round(total_liters, 2), bold_fmt)
    ws_sum.write_number(tot_r, 3, round(total_sum, 2), bold_money_fmt)
    ws_sum.set_column(0, 0, 26)
    ws_sum.set_column(1, 3, 16)
    ws_sum.freeze_panes(1, 0)

    # Лист 3: сводка по товарам
    ws_prod = wb.add_worksheet("Сводка по товарам")
    prod_headers = ["Артикул", "Наименование", "Бренд", "Категория", "Продано шт.", "Объём, л", "Выручка"]
    for c, h in enumerate(prod_headers):
        ws_prod.write(0, c, h, header_fmt)
    sorted_prods = sorted(prod_stats.items(), key=lambda kv: float(kv[1]["revenue"]), reverse=True)
    for r, (sku, st) in enumerate(sorted_prods, start=1):
        ws_prod.write_string(r, 0, sku)
        ws_prod.write_string(r, 1, str(st["name"]))
        ws_prod.write_string(r, 2, str(st["brand"]))
        ws_prod.write_string(r, 3, str(st["category"]))
        ws_prod.write_number(r, 4, round(float(st["units"]), 2))
        ws_prod.write_number(r, 5, round(float(st["liters"]), 2))
        ws_prod.write_number(r, 6, round(float(st["revenue"]), 2), money_fmt)
    ws_prod.set_column(0, 0, 16)
    ws_prod.set_column(1, 1, 46)
    ws_prod.set_column(2, 3, 22)
    ws_prod.set_column(4, 6, 15)
    ws_prod.freeze_panes(1, 0)

    wb.close()
    return buf.getvalue()


def export_sales_to_csv(records: Iterable[Mapping[str, object]]) -> bytes:
    """Экспорт в CSV (UTF-8 BOM, разделитель «;») для Excel / Power BI / DataLens."""
    out = io.StringIO()
    writer = csv.writer(out, delimiter=";")
    writer.writerow(HEADERS)
    for rec in records:
        writer.writerow([
            rec["doc_number"],
            rec["doc_datetime"],
            rec["department"],
            rec["org_code"],
            rec["manager_code"],
            rec["client_code"],
            rec["client_segment"],
            rec["brand"],
            rec["sku"],
            rec["product_name"],
            rec["category"],
            rec["volume_liters"],
            rec["qty"],
            rec["unit_price"],
            rec["line_total"],
        ])
    return out.getvalue().encode("utf-8-sig")
