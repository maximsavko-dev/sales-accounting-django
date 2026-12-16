from django.contrib import admin
from django.db.models import Sum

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
from sales.services import DOC_TOTAL_EXPR


class SalesItemInline(admin.TabularInline):
    model = SalesItem
    extra = 0
    autocomplete_fields = ("product",)


@admin.register(SalesDocument)
class SalesDocumentAdmin(admin.ModelAdmin):
    list_display = ("doc_number", "doc_datetime", "department", "manager", "client", "calc_total", "status")
    list_filter = ("status", "department", "organization", "manager", "client__segment")
    search_fields = ("doc_number", "registrator", "items__product__sku", "items__product__name")
    date_hierarchy = "doc_datetime"
    inlines = [SalesItemInline]

    def get_queryset(self, request):
        return (
            super()
            .get_queryset(request)
            .select_related("organization", "department", "manager", "client__segment")
            .annotate(_total=Sum(DOC_TOTAL_EXPR))
        )

    @admin.display(description="Сумма", ordering="_total")
    def calc_total(self, obj):
        return obj._total or 0


@admin.register(Product)
class ProductAdmin(admin.ModelAdmin):
    list_display = ("sku", "brand", "name", "category", "volume_liters", "shelf_price", "is_service")
    list_filter = ("brand", "category", "is_service")
    search_fields = ("sku", "name", "brand__name")
    list_select_related = ("brand", "category")


@admin.register(Client)
class ClientAdmin(admin.ModelAdmin):
    list_display = ("external_id", "code", "segment", "created_at")
    list_filter = ("segment",)
    search_fields = ("code",)
    list_select_related = ("segment",)


@admin.register(ImportLog)
class ImportLogAdmin(admin.ModelAdmin):
    list_display = ("source_name", "source_type", "uploaded_by", "rows_total", "documents_created", "documents_skipped", "created_at")
    list_filter = ("source_type",)
    readonly_fields = ("created_at",)


admin.site.register(SourceBase)
admin.site.register(Organization)
admin.site.register(Department)
admin.site.register(Manager)
admin.site.register(PartnerSegment)
admin.site.register(Brand)
admin.site.register(ProductCategory)
