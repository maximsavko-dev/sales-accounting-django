from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from django.db import transaction
from django.db.models import Count, DecimalField, ExpressionWrapper, F, Max, Prefetch, Q, Sum
from django.db.models.functions import Coalesce

from etl.cleaner import CleanReport, CleanedRow
from sales.models import (
    Brand,
    Client,
    Department,
    ImportLog,
    Manager,
    Organization,
    PartnerSegment,
    Product,
    ProductCategory,
    SalesDocument,
    SalesItem,
    SourceBase,
)


LINE_TOTAL_EXPR = ExpressionWrapper(
    F("qty") * F("unit_price"),
    output_field=DecimalField(max_digits=14, decimal_places=2),
)
VOLUME_SOLD_EXPR = ExpressionWrapper(
    F("qty") * F("product__volume_liters"),
    output_field=DecimalField(max_digits=12, decimal_places=3),
)
DOC_TOTAL_EXPR = ExpressionWrapper(
    F("items__qty") * F("items__unit_price"),
    output_field=DecimalField(max_digits=14, decimal_places=2),
)
PROD_REVENUE_EXPR = ExpressionWrapper(
    F("sales_items__qty") * F("sales_items__unit_price"),
    output_field=DecimalField(max_digits=14, decimal_places=2),
)
PROD_LITERS_EXPR = ExpressionWrapper(
    F("sales_items__qty") * F("volume_liters"),
    output_field=DecimalField(max_digits=12, decimal_places=3),
)


@dataclass
class ImportSummary:
    rows_total: int
    documents_created: int
    documents_skipped: int
    items_created: int
    warnings: list[str]
    errors: list[str]


def import_cleaned_report(
    report: CleanReport,
    source_name: str,
    source_type: str = "csv",
    uploaded_by=None,
) -> ImportSummary:
    """
    Транзакционный идемпотентный импорт в нормализованную схему 3НФ / BCNF:
    - справочники и товары кэшируются в памяти в рамках транзакции (минимум SQL-запросов);
    - дубли одинакового SKU внутри одного чека объединяются (соблюдение UNIQUE);
    - повторная загрузка уже существующих чеков пропускается без создания дублей.
    """
    grouped: dict[str, list[CleanedRow]] = defaultdict(list)
    for row in report.rows:
        grouped[row.doc_number].append(row)

    docs_created = 0
    docs_skipped = 0
    items_created = 0

    with transaction.atomic():
        existing_numbers = set(
            SalesDocument.objects.filter(doc_number__in=grouped.keys()).values_list("doc_number", flat=True)
        )

        bases_cache = {b.code: b for b in SourceBase.objects.all()}
        orgs_cache = {o.external_id: o for o in Organization.objects.select_related("source_base")}
        depts_cache = {d.name: d for d in Department.objects.all()}
        mgrs_cache = {m.external_id: m for m in Manager.objects.all()}
        segments_cache = {s.name: s for s in PartnerSegment.objects.all()}
        clients_cache = {c.external_id: c for c in Client.objects.select_related("segment")}
        brands_cache = {b.name: b for b in Brand.objects.all()}
        cats_cache = {c.name: c for c in ProductCategory.objects.all()}
        products_cache = {p.sku: p for p in Product.objects.all()}

        for doc_number, doc_rows in grouped.items():
            if doc_number in existing_numbers:
                docs_skipped += 1
                continue

            head = doc_rows[0]

            source_base = bases_cache.get(head.source_base)
            if source_base is None:
                source_base = SourceBase.objects.create(code=head.source_base)
                bases_cache[head.source_base] = source_base

            org = orgs_cache.get(head.org_id)
            if org is None:
                org = Organization.objects.create(
                    external_id=head.org_id,
                    code=f"Организация №{head.org_id}",
                    source_base=source_base,
                )
                orgs_cache[head.org_id] = org

            dept = depts_cache.get(head.department)
            if dept is None:
                dept = Department.objects.create(name=head.department)
                depts_cache[head.department] = dept

            mgr = mgrs_cache.get(head.manager_id)
            if mgr is None:
                mgr = Manager.objects.create(
                    external_id=head.manager_id,
                    code=f"Менеджер #{head.manager_id}",
                )
                mgrs_cache[head.manager_id] = mgr

            segment = segments_cache.get(head.client_segment)
            if segment is None:
                segment = PartnerSegment.objects.create(name=head.client_segment)
                segments_cache[head.client_segment] = segment

            client = clients_cache.get(head.client_id)
            if client is None:
                client = Client.objects.create(
                    external_id=head.client_id,
                    code=f"Клиент #{head.client_id}",
                    segment=segment,
                )
                clients_cache[head.client_id] = client
            elif client.segment_id != segment.id:
                client.segment = segment
                client.save(update_fields=["segment"])

            doc = SalesDocument.objects.create(
                doc_number=doc_number,
                registrator=head.registrator,
                doc_datetime=head.doc_datetime,
                organization=org,
                department=dept,
                manager=mgr,
                client=client,
                status="posted",
            )
            docs_created += 1

            merged_by_sku: dict[str, dict[str, Any]] = {}
            for r in doc_rows:
                if r.sku in merged_by_sku:
                    merged_by_sku[r.sku]["qty"] += r.qty
                else:
                    merged_by_sku[r.sku] = {"row": r, "qty": r.qty}

            bulk_items: list[SalesItem] = []
            for sku, entry in merged_by_sku.items():
                r: CleanedRow = entry["row"]
                total_qty: Decimal = entry["qty"]

                brand = brands_cache.get(r.brand)
                if brand is None:
                    brand = Brand.objects.create(name=r.brand)
                    brands_cache[r.brand] = brand

                category = cats_cache.get(r.category)
                if category is None:
                    category = ProductCategory.objects.create(name=r.category)
                    cats_cache[r.category] = category

                product = products_cache.get(sku)
                if product is None:
                    product = Product.objects.create(
                        sku=sku,
                        brand=brand,
                        category=category,
                        name=r.product_name,
                        volume_liters=r.volume_liters,
                        shelf_price=r.unit_price,
                        is_service=r.is_service,
                    )
                    products_cache[sku] = product
                elif product.shelf_price != r.unit_price:
                    product.shelf_price = r.unit_price
                    product.save(update_fields=["shelf_price", "updated_at"])

                bulk_items.append(
                    SalesItem(
                        document=doc,
                        product=product,
                        qty=total_qty,
                        unit_price=r.unit_price,
                    )
                )

            SalesItem.objects.bulk_create(bulk_items)
            items_created += len(bulk_items)

        all_notes = report.warnings + [f"ОШИБКА: {e}" for e in report.errors]
        ImportLog.objects.create(
            source_name=source_name,
            source_type=source_type,
            rows_total=report.raw_rows_count,
            documents_created=docs_created,
            documents_skipped=docs_skipped,
            items_created=items_created,
            warnings_count=len(all_notes),
            warnings_json=all_notes[:50],
            uploaded_by=uploaded_by if getattr(uploaded_by, "is_authenticated", False) else None,
        )

    return ImportSummary(
        rows_total=report.raw_rows_count,
        documents_created=docs_created,
        documents_skipped=docs_skipped,
        items_created=items_created,
        warnings=report.warnings,
        errors=report.errors,
    )


def get_filtered_documents(params: dict[str, str]):
    """Возвращает документы с SQL-аннотацией суммы и числа позиций без N+1 запросов."""
    qs = (
        SalesDocument.objects.select_related(
            "organization__source_base", "department", "manager", "client__segment"
        )
        .prefetch_related(
            Prefetch("items", queryset=SalesItem.objects.select_related("product__brand", "product__category"))
        )
        .annotate(
            total_amount=Coalesce(Sum(DOC_TOTAL_EXPR), Decimal("0.00")),
            items_count=Count("items", distinct=True),
        )
    )

    q = (params.get("q") or "").strip()
    dept = (params.get("department") or "").strip()
    brand = (params.get("brand") or "").strip()
    segment = (params.get("segment") or "").strip()
    manager = (params.get("manager") or "").strip()

    if q:
        qs = qs.filter(
            Q(doc_number__icontains=q)
            | Q(items__product__sku__icontains=q)
            | Q(items__product__name__icontains=q)
            | Q(client__code__icontains=q)
        ).distinct()
    if dept:
        qs = qs.filter(department__name=dept)
    if brand:
        qs = qs.filter(items__product__brand__name=brand).distinct()
    if segment:
        qs = qs.filter(client__segment__name=segment)
    if manager:
        qs = qs.filter(manager__code=manager)

    return qs


def get_filtered_products(params: dict[str, str]):
    """
    Возвращает каталог номенклатуры с реальной SQL-статистикой продаж по каждому товару:
    количество чеков, продано штук, продано литров и общая выручка.
    """
    qs = Product.objects.select_related("brand", "category").annotate(
        docs_count=Count("sales_items__document", distinct=True),
        sold_qty=Coalesce(Sum("sales_items__qty"), Decimal("0")),
        sold_liters=Coalesce(Sum(PROD_LITERS_EXPR), Decimal("0")),
        total_revenue=Coalesce(Sum(PROD_REVENUE_EXPR), Decimal("0.00")),
    )

    q = (params.get("q") or "").strip()
    brand = (params.get("brand") or "").strip()
    category = (params.get("category") or "").strip()
    sort = (params.get("sort") or "revenue").strip()

    if q:
        qs = qs.filter(Q(sku__icontains=q) | Q(name__icontains=q))
    if brand:
        qs = qs.filter(brand__name=brand)
    if category:
        qs = qs.filter(category__name=category)

    sort_map = {
        "revenue": ("-total_revenue", "name"),
        "qty": ("-sold_qty", "-total_revenue"),
        "price": ("-shelf_price", "name"),
        "name": ("name",),
    }
    return qs.order_by(*sort_map.get(sort, ("-total_revenue", "name")))


def _with_bar_pct(rows: list[dict[str, Any]], key: str = "revenue") -> list[dict[str, Any]]:
    max_val = max((float(r[key] or 0) for r in rows), default=0.0)
    total_val = sum((float(r[key] or 0) for r in rows), 0.0)
    for r in rows:
        val = float(r[key] or 0)
        pct = round((val / max_val * 100.0), 1) if max_val > 0 else 0.0
        r["bar_pct"] = f"{max(2.0, pct):.1f}" if val > 0 else "0"
        r["share_pct"] = round((val / total_val * 100.0), 1) if total_val > 0 else 0.0
    return rows


def get_dashboard_analytics() -> dict[str, Any]:
    docs_count = SalesDocument.objects.count()
    item_agg = SalesItem.objects.aggregate(
        total_revenue=Coalesce(Sum(LINE_TOTAL_EXPR), Decimal("0.00")),
        total_units=Coalesce(Sum("qty"), Decimal("0")),
        total_liters=Coalesce(Sum(VOLUME_SOLD_EXPR), Decimal("0")),
        items_count=Count("id"),
    )
    total_revenue = item_agg["total_revenue"]
    avg_check = (total_revenue / docs_count).quantize(Decimal("0.01")) if docs_count > 0 else Decimal("0.00")

    by_brand = _with_bar_pct(
        list(
            SalesItem.objects.values(label=F("product__brand__name"))
            .annotate(
                revenue=Coalesce(Sum(LINE_TOTAL_EXPR), Decimal("0.00")),
                units=Coalesce(Sum("qty"), Decimal("0")),
                liters=Coalesce(Sum(VOLUME_SOLD_EXPR), Decimal("0")),
                docs=Count("document", distinct=True),
            )
            .order_by("-revenue")
        )
    )

    by_category = _with_bar_pct(
        list(
            SalesItem.objects.values(label=F("product__category__name"))
            .annotate(
                revenue=Coalesce(Sum(LINE_TOTAL_EXPR), Decimal("0.00")),
                units=Coalesce(Sum("qty"), Decimal("0")),
                docs=Count("document", distinct=True),
            )
            .order_by("-revenue")
        )
    )

    by_manager = _with_bar_pct(
        list(
            SalesItem.objects.values(label=F("document__manager__code"))
            .annotate(
                revenue=Coalesce(Sum(LINE_TOTAL_EXPR), Decimal("0.00")),
                docs=Count("document", distinct=True),
            )
            .order_by("-revenue")
        )
    )
    for row in by_manager:
        row["avg_check"] = (row["revenue"] / row["docs"]) if row["docs"] else Decimal("0")

    by_department = _with_bar_pct(
        list(
            SalesItem.objects.values(label=F("document__department__name"))
            .annotate(
                revenue=Coalesce(Sum(LINE_TOTAL_EXPR), Decimal("0.00")),
                docs=Count("document", distinct=True),
            )
            .order_by("-revenue")
        )
    )

    by_segment = _with_bar_pct(
        list(
            SalesItem.objects.values(label=F("document__client__segment__name"))
            .annotate(
                revenue=Coalesce(Sum(LINE_TOTAL_EXPR), Decimal("0.00")),
                docs=Count("document", distinct=True),
                clients=Count("document__client", distinct=True),
            )
            .order_by("-revenue")
        )
    )

    top_products = list(
        SalesItem.objects.values(
            sku=F("product__sku"),
            brand=F("product__brand__name"),
            name=F("product__name"),
        )
        .annotate(
            revenue=Coalesce(Sum(LINE_TOTAL_EXPR), Decimal("0.00")),
            units=Coalesce(Sum("qty"), Decimal("0")),
        )
        .order_by("-revenue")[:5]
    )

    return {
        "total_revenue": total_revenue,
        "docs_count": docs_count,
        "avg_check": avg_check,
        "total_units": item_agg["total_units"],
        "total_liters": item_agg["total_liters"],
        "items_count": item_agg["items_count"],
        "products_count": Product.objects.count(),
        "brands_count": Brand.objects.count(),
        "clients_count": Client.objects.count(),
        "by_brand": by_brand,
        "by_category": by_category,
        "by_manager": by_manager,
        "by_department": by_department,
        "by_segment": by_segment,
        "top_products": top_products,
    }


def generate_next_doc_number() -> str:
    """Генерирует следующий свободный номер чека вида Р-000001."""
    existing = set(SalesDocument.objects.values_list("doc_number", flat=True))
    seq = SalesDocument.objects.count() + 1
    while True:
        candidate = f"Р-{seq:06d}"
        if candidate not in existing:
            return candidate
        seq += 1


def create_manual_sale(
    *,
    doc_number: str,
    doc_datetime,
    organization_id: int,
    department_id: int,
    manager_id: int,
    client_id: int | None,
    new_client_segment_id: int | None,
    items_payload: list[dict[str, Any]],
) -> SalesDocument:
    """
    Транзакционное ручное создание чека (реализации) из веб-интерфейса.
    - Проверяет уникальность номера чека и валидность всех строк.
    - При необходимости создаёт нового клиента в выбранном сегменте.
    - Объединяет одинаковые товары внутри одного чека (соблюдение UNIQUE 3НФ).
    """
    doc_number = doc_number.strip()
    if not doc_number:
        raise ValueError("Укажите номер чека.")
    if SalesDocument.objects.filter(doc_number=doc_number).exists():
        raise ValueError(f"Чек с номером «{doc_number}» уже существует в базе.")
    if not items_payload:
        raise ValueError("Добавьте хотя бы один товар в чек.")

    merged: dict[int, dict[str, Decimal]] = {}
    for idx, row in enumerate(items_payload, start=1):
        product_id = int(row["product_id"])
        qty = Decimal(str(row["qty"]).replace(",", "."))
        unit_price = Decimal(str(row["unit_price"]).replace(",", "."))
        if qty <= 0:
            raise ValueError(f"Строка {idx}: количество должно быть больше 0.")
        if unit_price < 0:
            raise ValueError(f"Строка {idx}: цена не может быть отрицательной.")

        if product_id in merged:
            merged[product_id]["qty"] += qty
            merged[product_id]["unit_price"] = unit_price
        else:
            merged[product_id] = {"qty": qty, "unit_price": unit_price}

    with transaction.atomic():
        org = Organization.objects.get(pk=organization_id)
        dept = Department.objects.get(pk=department_id)
        mgr = Manager.objects.get(pk=manager_id)

        if client_id:
            client = Client.objects.get(pk=client_id)
        else:
            if not new_client_segment_id:
                raise ValueError("Выберите существующего клиента или укажите сегмент для нового клиента.")
            segment = PartnerSegment.objects.get(pk=new_client_segment_id)
            next_ext_id = (Client.objects.aggregate(m=Max("external_id"))["m"] or 0) + 1
            client = Client.objects.create(
                external_id=next_ext_id,
                code=f"Клиент #{next_ext_id}",
                segment=segment,
            )

        products_map = Product.objects.in_bulk(merged.keys())
        if len(products_map) != len(merged):
            raise ValueError("Один из выбранных товаров не найден в базе.")

        doc = SalesDocument.objects.create(
            doc_number=doc_number,
            registrator=f"Ручной ввод {doc_number} от {doc_datetime:%d.%m.%Y %H:%M:%S}",
            doc_datetime=doc_datetime,
            organization=org,
            department=dept,
            manager=mgr,
            client=client,
            status="posted",
        )

        bulk_items = [
            SalesItem(
                document=doc,
                product=products_map[pid],
                qty=vals["qty"],
                unit_price=vals["unit_price"].quantize(Decimal("0.01")),
            )
            for pid, vals in merged.items()
        ]
        SalesItem.objects.bulk_create(bulk_items)

    return doc


def create_manual_product(
    *,
    sku: str,
    name: str,
    brand_id: int | None,
    new_brand_name: str,
    category_id: int | None,
    new_category_name: str,
    volume_liters: str,
    shelf_price: str,
) -> Product:
    """Создаёт новую карточку товара в 3НФ-справочнике (при необходимости создавая бренд/категорию)."""
    sku = sku.strip()
    name = name.strip()
    if not sku or not name:
        raise ValueError("Заполните артикул и наименование товара.")
    if Product.objects.filter(sku=sku).exists():
        raise ValueError(f"Товар с артикулом «{sku}» уже существует.")

    vol = Decimal((volume_liters or "0").strip().replace(",", "."))
    price = Decimal((shelf_price or "0").strip().replace(",", "."))
    if vol < 0:
        raise ValueError("Объём не может быть отрицательным.")
    if price < 0:
        raise ValueError("Цена не может быть отрицательной.")

    with transaction.atomic():
        if new_brand_name.strip():
            brand, _ = Brand.objects.get_or_create(name=new_brand_name.strip())
        elif brand_id:
            brand = Brand.objects.get(pk=brand_id)
        else:
            raise ValueError("Выберите бренд или введите новый.")

        if new_category_name.strip():
            category, _ = ProductCategory.objects.get_or_create(name=new_category_name.strip())
        elif category_id:
            category = ProductCategory.objects.get(pk=category_id)
        else:
            raise ValueError("Выберите категорию или введите новую.")

        return Product.objects.create(
            sku=sku,
            brand=brand,
            category=category,
            name=name,
            volume_liters=vol.quantize(Decimal("0.001")),
            shelf_price=price.quantize(Decimal("0.01")),
            is_service=False,
        )
