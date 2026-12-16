from __future__ import annotations

from decimal import Decimal
from django.conf import settings
from django.db import models
from django.db.models import CheckConstraint, Q, UniqueConstraint


class SourceBase(models.Model):
    """Справочник баз-источников (3НФ)."""

    code = models.CharField("Код базы", max_length=64, unique=True)
    created_at = models.DateTimeField("Создано", auto_now_add=True)

    class Meta:
        db_table = "source_bases"
        verbose_name = "База-источник"
        verbose_name_plural = "Базы-источники"
        ordering = ["code"]

    def __str__(self) -> str:
        return self.code


class Organization(models.Model):
    external_id = models.IntegerField("Внешний ID (Org_ID)", unique=True)
    code = models.CharField("Организация", max_length=64)
    source_base = models.ForeignKey(
        SourceBase, on_delete=models.PROTECT, related_name="organizations", verbose_name="База-источник"
    )
    created_at = models.DateTimeField("Создано", auto_now_add=True)

    class Meta:
        db_table = "organizations"
        verbose_name = "Организация"
        verbose_name_plural = "Организации"
        ordering = ["external_id"]

    def __str__(self) -> str:
        return self.code


class Department(models.Model):
    name = models.CharField("Филиал / подразделение", max_length=160, unique=True)
    created_at = models.DateTimeField("Создано", auto_now_add=True)

    class Meta:
        db_table = "departments"
        verbose_name = "Филиал"
        verbose_name_plural = "Филиалы"
        ordering = ["name"]

    def __str__(self) -> str:
        return self.name


class Manager(models.Model):
    external_id = models.IntegerField("Внешний ID (Manager_ID)", unique=True)
    code = models.CharField("Менеджер", max_length=64)
    created_at = models.DateTimeField("Создано", auto_now_add=True)

    class Meta:
        db_table = "managers"
        verbose_name = "Менеджер"
        verbose_name_plural = "Менеджеры"
        ordering = ["external_id"]

    def __str__(self) -> str:
        return self.code


class PartnerSegment(models.Model):
    """Справочник сегментов клиентов (3НФ)."""

    name = models.CharField("Сегмент", max_length=120, unique=True)
    created_at = models.DateTimeField("Создано", auto_now_add=True)

    class Meta:
        db_table = "partner_segments"
        verbose_name = "Сегмент партнёров"
        verbose_name_plural = "Сегменты партнёров"
        ordering = ["name"]

    def __str__(self) -> str:
        return self.name


class Client(models.Model):
    external_id = models.IntegerField("Внешний ID (Client_ID)", unique=True)
    code = models.CharField("Клиент", max_length=64)
    segment = models.ForeignKey(
        PartnerSegment, on_delete=models.PROTECT, related_name="clients", verbose_name="Сегмент"
    )
    created_at = models.DateTimeField("Создано", auto_now_add=True)

    class Meta:
        db_table = "clients"
        verbose_name = "Клиент"
        verbose_name_plural = "Клиенты"
        indexes = [models.Index(fields=["segment"], name="idx_clients_segment")]
        ordering = ["external_id"]

    def __str__(self) -> str:
        return f"{self.code} ({self.segment.name})"


class Brand(models.Model):
    """Справочник брендов (3НФ)."""

    name = models.CharField("Бренд", max_length=120, unique=True)
    created_at = models.DateTimeField("Создано", auto_now_add=True)

    class Meta:
        db_table = "brands"
        verbose_name = "Бренд"
        verbose_name_plural = "Бренды"
        ordering = ["name"]

    def __str__(self) -> str:
        return self.name


class ProductCategory(models.Model):
    """Справочник номенклатурных групп (3НФ)."""

    name = models.CharField("Категория", max_length=160, unique=True)
    created_at = models.DateTimeField("Создано", auto_now_add=True)

    class Meta:
        db_table = "product_categories"
        verbose_name = "Категория товаров"
        verbose_name_plural = "Категории товаров"
        ordering = ["name"]

    def __str__(self) -> str:
        return self.name


class Product(models.Model):
    """
    Справочник номенклатуры (чистая мастер-сущность 3НФ / BCNF без искусственных остатков):
    все показатели продаж по товару считаются SQL-агрегацией по sales_items.
    """

    sku = models.CharField("Артикул", max_length=80, unique=True)
    brand = models.ForeignKey(Brand, on_delete=models.PROTECT, related_name="products", verbose_name="Бренд")
    category = models.ForeignKey(
        ProductCategory, on_delete=models.PROTECT, related_name="products", verbose_name="Категория"
    )
    name = models.CharField("Наименование", max_length=320)
    volume_liters = models.DecimalField("Объём единицы, л", max_digits=10, decimal_places=3, default=Decimal("0"))
    shelf_price = models.DecimalField("Цена на полке", max_digits=12, decimal_places=2, default=Decimal("0"))
    is_service = models.BooleanField("Услуга", default=False)
    updated_at = models.DateTimeField("Обновлено", auto_now=True)

    class Meta:
        db_table = "products"
        verbose_name = "Товар"
        verbose_name_plural = "Товары"
        indexes = [
            models.Index(fields=["brand", "category"], name="idx_prod_brand_cat"),
        ]
        constraints = [
            CheckConstraint(condition=Q(volume_liters__gte=0), name="chk_prod_vol_nonneg"),
            CheckConstraint(condition=Q(shelf_price__gte=0), name="chk_prod_price_nonneg"),
        ]
        ordering = ["brand__name", "sku"]

    def __str__(self) -> str:
        return f"[{self.sku}] {self.name}"


class SalesDocument(models.Model):
    STATUS_CHOICES = [
        ("posted", "Проведён"),
        ("draft", "Черновик"),
        ("cancelled", "Отменён"),
    ]

    doc_number = models.CharField("Номер документа", max_length=64, unique=True)
    registrator = models.CharField("Регистратор", max_length=255, blank=True, default="")
    doc_datetime = models.DateTimeField("Дата и время", db_index=True)
    organization = models.ForeignKey(
        Organization, on_delete=models.PROTECT, related_name="documents", verbose_name="Организация"
    )
    department = models.ForeignKey(
        Department, on_delete=models.PROTECT, related_name="documents", verbose_name="Филиал"
    )
    manager = models.ForeignKey(Manager, on_delete=models.PROTECT, related_name="documents", verbose_name="Менеджер")
    client = models.ForeignKey(Client, on_delete=models.PROTECT, related_name="documents", verbose_name="Клиент")
    status = models.CharField("Статус", max_length=32, choices=STATUS_CHOICES, default="posted")
    created_at = models.DateTimeField("Загружено в БД", auto_now_add=True)

    class Meta:
        db_table = "sales_documents"
        verbose_name = "Продажа (документ)"
        verbose_name_plural = "Продажи (документы)"
        indexes = [
            models.Index(fields=["-doc_datetime", "department"], name="idx_doc_dt_dept"),
            models.Index(fields=["manager", "-doc_datetime"], name="idx_doc_mgr_dt"),
            models.Index(fields=["client"], name="idx_doc_client"),
        ]
        ordering = ["-doc_datetime", "-id"]

    def __str__(self) -> str:
        return f"{self.doc_number} от {self.doc_datetime:%d.%m.%Y %H:%M}"


class SalesItem(models.Model):
    document = models.ForeignKey(SalesDocument, on_delete=models.CASCADE, related_name="items", verbose_name="Документ")
    product = models.ForeignKey(Product, on_delete=models.PROTECT, related_name="sales_items", verbose_name="Товар")
    qty = models.DecimalField("Количество", max_digits=12, decimal_places=3)
    unit_price = models.DecimalField("Цена", max_digits=12, decimal_places=2)

    class Meta:
        db_table = "sales_items"
        verbose_name = "Позиция продажи"
        verbose_name_plural = "Позиции продаж"
        indexes = [
            models.Index(fields=["product", "document"], name="idx_item_prod_doc"),
        ]
        constraints = [
            UniqueConstraint(fields=["document", "product"], name="uq_sales_item_doc_prod"),
            CheckConstraint(condition=Q(qty__gt=0), name="chk_item_qty_pos"),
            CheckConstraint(condition=Q(unit_price__gte=0), name="chk_item_price_nonneg"),
        ]

    @property
    def line_total(self) -> Decimal:
        return (self.qty * self.unit_price).quantize(Decimal("0.01"))

    @property
    def volume_sold(self) -> Decimal:
        return (self.qty * self.product.volume_liters).quantize(Decimal("0.001"))

    def __str__(self) -> str:
        return f"{self.document.doc_number}: {self.product.sku} x {self.qty}"


class ImportLog(models.Model):
    source_name = models.CharField("Файл / источник", max_length=255)
    source_type = models.CharField("Тип", max_length=32, default="csv")
    rows_total = models.IntegerField("Строк", default=0)
    documents_created = models.IntegerField("Новых чеков", default=0)
    documents_skipped = models.IntegerField("Дублей", default=0)
    items_created = models.IntegerField("Позиций", default=0)
    warnings_count = models.IntegerField("Замечаний", default=0)
    warnings_json = models.JSONField("Детали замечаний", default=list, blank=True)
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="import_logs",
        verbose_name="Сотрудник",
    )
    created_at = models.DateTimeField("Дата загрузки", auto_now_add=True)

    class Meta:
        db_table = "import_logs"
        verbose_name = "Журнал загрузок"
        verbose_name_plural = "Журнал загрузок"
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return f"{self.source_name} (+{self.documents_created})"
