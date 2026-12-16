"""
Утилита обезличивания (PII Masking) для сырых выгрузок из 1С / Google Таблиц.

Заменяет реальные ФИО контрагентов, телефоны, БИН, названия организаций и ФИО менеджеров
на анонимные числовые идентификаторы (Client_ID, Org_ID, Manager_ID), сохраняя
ключи соответствия локально (файлы *_mapping.csv добавлены в .gitignore).

Пример запуска:
    python etl/anonymizer.py raw_export.csv --output masked_orders_data.csv
"""

from __future__ import annotations

import argparse
import csv
from pathlib import Path


PII_COLUMNS = {"Контрагент", "БИН", "Телефон", "Организация", "Менеджер по продажам"}


def anonymize_csv(input_path: Path, output_path: Path, mappings_dir: Path | None = None) -> dict[str, int]:
    with input_path.open("r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        if not reader.fieldnames:
            raise ValueError("Входной CSV не содержит заголовков")
        rows = list(reader)
        fieldnames = list(reader.fieldnames)

    clients_map: dict[tuple[str, str, str], int] = {}
    orgs_map: dict[str, int] = {}
    managers_map: dict[str, int] = {}

    safe_cols = [c for c in fieldnames if c not in PII_COLUMNS]
    out_fieldnames = ["Client_ID", "Org_ID", "Manager_ID"] + safe_cols

    masked_rows: list[dict[str, object]] = []
    for row in rows:
        client_key = (
            (row.get("Контрагент") or "").strip(),
            (row.get("БИН") or "").strip(),
            (row.get("Телефон") or "").strip(),
        )
        org_key = (row.get("Организация") or "").strip()
        mgr_key = (row.get("Менеджер по продажам") or "").strip()

        if client_key not in clients_map:
            clients_map[client_key] = len(clients_map) + 1
        if org_key not in orgs_map:
            orgs_map[org_key] = len(orgs_map) + 1
        if mgr_key not in managers_map:
            managers_map[mgr_key] = len(managers_map) + 1

        out_row: dict[str, object] = {
            "Client_ID": clients_map[client_key],
            "Org_ID": orgs_map[org_key],
            "Manager_ID": managers_map[mgr_key],
        }
        for col in safe_cols:
            out_row[col] = row.get(col, "")
        masked_rows.append(out_row)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=out_fieldnames)
        writer.writeheader()
        writer.writerows(masked_rows)

    if mappings_dir is not None:
        mappings_dir.mkdir(parents=True, exist_ok=True)
        with (mappings_dir / "clients_mapping.csv").open("w", encoding="utf-8", newline="") as f:
            w = csv.writer(f)
            w.writerow(["Client_ID", "Контрагент", "БИН", "Телефон"])
            for (name, bin_val, phone), cid in clients_map.items():
                w.writerow([cid, name, bin_val, phone])
        with (mappings_dir / "orgs_mapping.csv").open("w", encoding="utf-8", newline="") as f:
            w = csv.writer(f)
            w.writerow(["Org_ID", "Организация"])
            for org, oid in orgs_map.items():
                w.writerow([oid, org])
        with (mappings_dir / "managers_mapping.csv").open("w", encoding="utf-8", newline="") as f:
            w = csv.writer(f)
            w.writerow(["Manager_ID", "Менеджер по продажам"])
            for mgr, mid in managers_map.items():
                w.writerow([mid, mgr])

    return {
        "rows": len(masked_rows),
        "clients": len(clients_map),
        "orgs": len(orgs_map),
        "managers": len(managers_map),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Обезличивание сырой выгрузки продаж из 1С / Google Таблиц")
    parser.add_argument("input_csv", type=Path, help="Путь к исходному CSV")
    parser.add_argument("--output", "-o", type=Path, default=Path("masked_orders_data.csv"))
    parser.add_argument("--mappings-dir", type=Path, default=None, help="Папка для локальных таблиц соответствия")
    args = parser.parse_args()
    stats = anonymize_csv(args.input_csv, args.output, args.mappings_dir)
    print(f"Готово: {stats['rows']} строк, {stats['clients']} клиентов, {stats['orgs']} орг., {stats['managers']} менеджеров.")


if __name__ == "__main__":
    main()
