from __future__ import annotations

from pathlib import Path
from django.core.management.base import BaseCommand, CommandError

from etl.cleaner import parse_file
from sales.services import import_cleaned_report


class Command(BaseCommand):
    help = "Импорт выгрузки продаж (CSV/XLSX из 1С или Google Таблиц) в нормализованную БД"

    def add_arguments(self, parser) -> None:
        parser.add_argument("file_path", type=str, help="Путь к CSV или XLSX файлу")

    def handle(self, *args, **options) -> None:
        path = Path(options["file_path"])
        if not path.exists():
            raise CommandError(f"Файл не найден: {path}")

        report = parse_file(path)
        summary = import_cleaned_report(report, source_name=path.name, source_type=path.suffix.lstrip(".") or "csv")

        self.stdout.write(
            self.style.SUCCESS(
                f"Импорт завершён ({path.name}): строк={summary.rows_total}, "
                f"создано документов={summary.documents_created}, "
                f"дублей пропущено={summary.documents_skipped}, "
                f"позиций={summary.items_created}, "
                f"предупреждений={len(summary.warnings)}, ошибок={len(summary.errors)}"
            )
        )
        for warn in summary.warnings[:10]:
            self.stdout.write(self.style.WARNING(f"  [!] {warn}"))
        for err in summary.errors[:10]:
            self.stdout.write(self.style.ERROR(f"  [X] {err}"))
