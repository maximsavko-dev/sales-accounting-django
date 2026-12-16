from __future__ import annotations

from pathlib import Path
from tempfile import TemporaryDirectory

from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import Client, TestCase
from django.urls import reverse

from etl.anonymizer import anonymize_csv
from etl.cleaner import parse_file
from sales.models import (
    Brand,
    Client as CustomerClient,
    Department,
    Manager,
    Organization,
    PartnerSegment,
    Product,
    ProductCategory,
    SalesDocument,
    SalesItem,
    SourceBase,
)
from sales.services import import_cleaned_report


SAMPLE_CSV = Path(settings.PROJECT_ROOT) / "sample_data" / "masked_orders_data.csv"


class SalesSystemTests(TestCase):
    def setUp(self) -> None:
        User = get_user_model()
        self.user = User.objects.create_user(username="test", password="test", is_staff=True)

    def test_auth_required_for_all_pages(self) -> None:
        anon = Client()
        for url_name in (
            "dashboard",
            "orders_list",
            "order_create",
            "products_list",
            "product_create",
            "import_data",
            "export_excel",
            "export_csv",
        ):
            resp = anon.get(reverse(url_name))
            self.assertEqual(resp.status_code, 302)
            self.assertIn("/login/", resp["Location"])

        resp = anon.post(reverse("login"), {"username": "test", "password": "test"})
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(anon.get(reverse("dashboard")).status_code, 200)

    def test_etl_cleaner_and_3nf_normalization(self) -> None:
        report = parse_file(SAMPLE_CSV)
        self.assertEqual(report.raw_rows_count, 100)
        self.assertEqual(len(report.rows), 100)
        self.assertEqual(len(report.errors), 0)
        self.assertTrue(any("MD PL-15" in w for w in report.warnings))

        first = import_cleaned_report(report, source_name=SAMPLE_CSV.name, source_type="csv", uploaded_by=self.user)
        self.assertEqual(first.documents_created, 51)
        self.assertEqual(first.documents_skipped, 0)
        self.assertEqual(SalesItem.objects.count(), 100)
        self.assertEqual(Product.objects.count(), 61)

        self.assertEqual(SourceBase.objects.count(), 1)
        self.assertEqual(Brand.objects.count(), 8)
        self.assertGreaterEqual(ProductCategory.objects.count(), 4)
        self.assertEqual(PartnerSegment.objects.count(), 4)

        second = import_cleaned_report(report, source_name=SAMPLE_CSV.name, source_type="csv", uploaded_by=self.user)
        self.assertEqual(second.documents_created, 0)
        self.assertEqual(second.documents_skipped, 51)
        self.assertEqual(SalesItem.objects.count(), 100)

    def test_authenticated_pages_product_stats_and_exports(self) -> None:
        report = parse_file(SAMPLE_CSV)
        import_cleaned_report(report, source_name=SAMPLE_CSV.name, source_type="csv", uploaded_by=self.user)

        client = Client()
        self.assertTrue(client.login(username="test", password="test"))

        for url_name in ("dashboard", "orders_list", "products_list", "import_data"):
            resp = client.get(reverse(url_name))
            self.assertEqual(resp.status_code, 200, f"Endpoint {url_name} failed")
            html = resp.content.decode("utf-8")
            self.assertNotIn("PaintERP", html)
            self.assertNotIn("+25 шт", html)

        # Проверка аналитики товаров и фильтров на /products/
        prod_resp = client.get(reverse("products_list"), {"brand": "Dulux", "sort": "qty"})
        self.assertEqual(prod_resp.status_code, 200)
        self.assertIn("5302491", prod_resp.content.decode("utf-8"))

        first_doc = SalesDocument.objects.first()
        self.assertIsNotNone(first_doc)
        self.assertEqual(client.get(reverse("order_detail", args=[first_doc.pk])).status_code, 200)

        xlsx_resp = client.get(reverse("export_excel"))
        self.assertEqual(xlsx_resp.status_code, 200)
        self.assertTrue(xlsx_resp.content.startswith(b"PK"))

        csv_resp = client.get(reverse("export_csv"))
        self.assertEqual(csv_resp.status_code, 200)
        csv_text = csv_resp.content.decode("utf-8-sig")
        self.assertIn("Номер документа;Дата и время;", csv_text)
        self.assertIn("Dulux", csv_text)

        summary_resp = client.get(reverse("api_summary"))
        self.assertEqual(summary_resp.status_code, 200)
        payload = summary_resp.json()
        self.assertEqual(payload["docs_count"], 51)
        self.assertAlmostEqual(payload["total_revenue"], 2533761.0, places=1)

    def test_pii_anonymizer_masks_sensitive_columns(self) -> None:
        raw_csv = (
            "База,Организация,Менеджер по продажам,Контрагент,БИН,Телефон,Артикул,Суммаа\n"
            "ipkraski,Тест ИП,Иванов И.,Петров П.,123456789012,7771112233,SKU-1,5000\n"
        )
        with TemporaryDirectory() as tmp:
            src = Path(tmp) / "raw.csv"
            dst = Path(tmp) / "masked.csv"
            maps = Path(tmp) / "maps"
            src.write_text(raw_csv, encoding="utf-8")

            stats = anonymize_csv(src, dst, mappings_dir=maps)
            self.assertEqual(stats["rows"], 1)
            masked_text = dst.read_text(encoding="utf-8")
            self.assertNotIn("Иванов", masked_text)
            self.assertNotIn("Петров", masked_text)
            self.assertNotIn("123456789012", masked_text)
            self.assertIn("Client_ID,Org_ID,Manager_ID", masked_text)

    def test_manual_receipt_and_product_creation_and_delete(self) -> None:
        report = parse_file(SAMPLE_CSV)
        import_cleaned_report(report, source_name=SAMPLE_CSV.name, source_type="csv", uploaded_by=self.user)

        client = Client()
        self.assertTrue(client.login(username="test", password="test"))

        # 1. Создание нового товара через интерфейс
        self.assertEqual(client.get(reverse("product_create")).status_code, 200)
        prod_resp = client.post(
            reverse("product_create"),
            {
                "sku": "TEST-999",
                "name": "Краска тестовая белая 5л",
                "brand_id": "",
                "new_brand_name": "Tikkurila",
                "category_id": "",
                "new_category_name": "Фасадные краски",
                "volume_liters": "5",
                "shelf_price": "18500",
            },
        )
        self.assertEqual(prod_resp.status_code, 302)
        new_prod = Product.objects.get(sku="TEST-999")
        self.assertEqual(new_prod.brand.name, "Tikkurila")
        self.assertEqual(new_prod.category.name, "Фасадные краски")

        # 2. Создание чека вручную (с новым клиентом и схлопыванием 2 одинаковых позиций в 1)
        self.assertEqual(client.get(reverse("order_create")).status_code, 200)
        org = Organization.objects.first()
        dept = Department.objects.first()
        mgr = Manager.objects.first()
        seg = PartnerSegment.objects.first()
        other_prod = Product.objects.exclude(pk=new_prod.pk).first()
        clients_before = CustomerClient.objects.count()

        create_resp = client.post(
            reverse("order_create"),
            {
                "doc_number": "Р-000999",
                "doc_datetime": "2026-12-16T19:45",
                "organization_id": str(org.id),
                "department_id": str(dept.id),
                "manager_id": str(mgr.id),
                "client_id": "__new__",
                "new_client_segment_id": str(seg.id),
                "product_id": [str(new_prod.id), str(new_prod.id), str(other_prod.id)],
                "qty": ["2", "1", "3"],
                "unit_price": ["18500", "18500", "5000"],
            },
        )
        self.assertEqual(create_resp.status_code, 302)
        doc = SalesDocument.objects.get(doc_number="Р-000999")
        self.assertEqual(CustomerClient.objects.count(), clients_before + 1)
        # 2 одинаковых строки new_prod объединились в 1 строку qty=3
        self.assertEqual(doc.items.count(), 2)
        merged_item = doc.items.get(product=new_prod)
        self.assertEqual(merged_item.qty, 3)

        # 3. Удаление чека
        del_resp = client.post(reverse("order_delete", args=[doc.pk]))
        self.assertEqual(del_resp.status_code, 302)
        self.assertFalse(SalesDocument.objects.filter(doc_number="Р-000999").exists())
