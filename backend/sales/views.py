from __future__ import annotations

from datetime import datetime
from decimal import Decimal, InvalidOperation
import json

from django.contrib import messages
from django.contrib.auth import authenticate, login, logout
from django.contrib.auth.decorators import login_required
from django.db.models import Prefetch, Sum
from django.db.models.functions import Coalesce
from django.http import HttpRequest, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_GET, require_POST

from etl.cleaner import parse_csv_bytes, parse_xlsx_bytes
from etl.excel_exporter import export_sales_to_csv, export_sales_to_xlsx
from etl.google_sheets_sync import fetch_google_sheet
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
)
from sales.services import (
    DOC_TOTAL_EXPR,
    create_manual_product,
    create_manual_sale,
    generate_next_doc_number,
    get_dashboard_analytics,
    get_filtered_documents,
    get_filtered_products,
    import_cleaned_report,
)


def login_view(request: HttpRequest) -> HttpResponse:
    if request.user.is_authenticated:
        return redirect("dashboard")

    error = None
    username_val = ""
    if request.method == "POST":
        username_val = (request.POST.get("username") or "").strip()
        password = request.POST.get("password") or ""
        user = authenticate(request, username=username_val, password=password)
        if user is not None:
            login(request, user)
            next_url = request.POST.get("next") or request.GET.get("next") or "/"
            return redirect(next_url)
        error = "Неверный логин или пароль сотрудника."

    return render(
        request,
        "sales/login.html",
        {"error": error, "username": username_val, "next": request.GET.get("next", "/")},
    )


@require_POST
def logout_view(request: HttpRequest) -> HttpResponse:
    logout(request)
    return redirect("login")


def _collect_export_records(request: HttpRequest) -> list[dict]:
    docs = get_filtered_documents(request.GET.dict())
    records = []
    for doc in docs:
        for item in doc.items.all():
            records.append(
                {
                    "doc_number": doc.doc_number,
                    "doc_datetime": doc.doc_datetime.strftime("%d.%m.%Y %H:%M:%S"),
                    "department": doc.department.name,
                    "org_code": doc.organization.code,
                    "manager_code": doc.manager.code,
                    "client_code": doc.client.code,
                    "client_segment": doc.client.segment.name,
                    "brand": item.product.brand.name,
                    "sku": item.product.sku,
                    "product_name": item.product.name,
                    "category": item.product.category.name,
                    "volume_liters": item.product.volume_liters,
                    "qty": item.qty,
                    "unit_price": item.unit_price,
                    "line_total": item.line_total,
                }
            )
    return records


@login_required
def dashboard_view(request: HttpRequest) -> HttpResponse:
    analytics = get_dashboard_analytics()
    return render(request, "sales/dashboard.html", {"a": analytics, "active_tab": "dashboard"})


@login_required
def orders_list_view(request: HttpRequest) -> HttpResponse:
    params = request.GET.dict()
    docs = get_filtered_documents(params)
    context = {
        "documents": docs[:200],
        "total_found": docs.count(),
        "filters": params,
        "departments": Department.objects.values_list("name", flat=True),
        "brands": Brand.objects.values_list("name", flat=True),
        "segments": PartnerSegment.objects.values_list("name", flat=True),
        "managers": Manager.objects.values_list("code", flat=True),
        "active_tab": "orders",
    }
    return render(request, "sales/orders.html", context)


@login_required
def order_create_view(request: HttpRequest) -> HttpResponse:
    products = list(Product.objects.select_related("brand").order_by("brand__name", "name"))
    products_json = json.dumps(
        [
            {
                "id": p.id,
                "sku": p.sku,
                "name": p.name,
                "brand": p.brand.name,
                "price": float(p.shelf_price),
                "volume": float(p.volume_liters),
            }
            for p in products
        ],
        ensure_ascii=False,
    )

    error = None
    default_dt = datetime.now().strftime("%Y-%m-%dT%H:%M")
    form_state = {
        "doc_number": generate_next_doc_number(),
        "doc_datetime": default_dt,
        "organization_id": "",
        "department_id": "",
        "manager_id": "",
        "client_id": "",
        "new_client_segment_id": "",
    }

    if request.method == "POST":
        form_state = {
            "doc_number": (request.POST.get("doc_number") or "").strip(),
            "doc_datetime": (request.POST.get("doc_datetime") or default_dt).strip(),
            "organization_id": request.POST.get("organization_id") or "",
            "department_id": request.POST.get("department_id") or "",
            "manager_id": request.POST.get("manager_id") or "",
            "client_id": request.POST.get("client_id") or "",
            "new_client_segment_id": request.POST.get("new_client_segment_id") or "",
        }
        try:
            dt_val = datetime.strptime(form_state["doc_datetime"], "%Y-%m-%dT%H:%M")
            product_ids = request.POST.getlist("product_id")
            qtys = request.POST.getlist("qty")
            prices = request.POST.getlist("unit_price")

            items_payload = []
            for pid, q_val, p_val in zip(product_ids, qtys, prices):
                if not pid:
                    continue
                items_payload.append({"product_id": int(pid), "qty": q_val, "unit_price": p_val})

            client_id_raw = form_state["client_id"]
            client_id = None if client_id_raw in ("", "__new__") else int(client_id_raw)
            new_seg_raw = form_state["new_client_segment_id"]
            new_seg_id = int(new_seg_raw) if new_seg_raw else None

            doc = create_manual_sale(
                doc_number=form_state["doc_number"],
                doc_datetime=dt_val,
                organization_id=int(form_state["organization_id"]),
                department_id=int(form_state["department_id"]),
                manager_id=int(form_state["manager_id"]),
                client_id=client_id,
                new_client_segment_id=new_seg_id,
                items_payload=items_payload,
            )
            messages.success(request, f"Чек {doc.doc_number} успешно добавлен в базу.")
            return redirect("order_detail", pk=doc.pk)
        except (ValueError, InvalidOperation, KeyError) as exc:
            error = str(exc)
        except Exception as exc:
            error = f"Не удалось сохранить чек: {exc}"

    context = {
        "error": error,
        "form": form_state,
        "organizations": Organization.objects.all(),
        "departments": Department.objects.all(),
        "managers": Manager.objects.all(),
        "clients": Client.objects.select_related("segment").all(),
        "segments": PartnerSegment.objects.all(),
        "products": products,
        "products_json": products_json,
        "active_tab": "orders",
    }
    return render(request, "sales/order_create.html", context)


@login_required
def order_detail_view(request: HttpRequest, pk: int) -> HttpResponse:
    doc = get_object_or_404(
        SalesDocument.objects.select_related(
            "organization__source_base", "department", "manager", "client__segment"
        )
        .prefetch_related(
            Prefetch("items", queryset=SalesItem.objects.select_related("product__brand", "product__category"))
        )
        .annotate(total_amount=Coalesce(Sum(DOC_TOTAL_EXPR), Decimal("0.00"))),
        pk=pk,
    )
    return render(request, "sales/order_detail.html", {"doc": doc, "active_tab": "orders"})


@login_required
@require_POST
def order_delete_view(request: HttpRequest, pk: int) -> HttpResponse:
    doc = get_object_or_404(SalesDocument, pk=pk)
    doc_number = doc.doc_number
    doc.delete()
    messages.success(request, f"Чек {doc_number} удалён.")
    return redirect("orders_list")


@login_required
def products_list_view(request: HttpRequest) -> HttpResponse:
    params = request.GET.dict()
    qs = get_filtered_products(params)
    return render(
        request,
        "sales/products.html",
        {
            "products": qs[:300],
            "total_found": qs.count(),
            "brands": Brand.objects.values_list("name", flat=True),
            "categories": ProductCategory.objects.values_list("name", flat=True),
            "filters": {
                "q": (params.get("q") or "").strip(),
                "brand": (params.get("brand") or "").strip(),
                "category": (params.get("category") or "").strip(),
                "sort": (params.get("sort") or "revenue").strip(),
            },
            "active_tab": "products",
        },
    )


@login_required
def product_create_view(request: HttpRequest) -> HttpResponse:
    error = None
    next_url = request.POST.get("next") or request.GET.get("next") or ""
    form_state = {
        "sku": "",
        "name": "",
        "brand_id": "",
        "new_brand_name": "",
        "category_id": "",
        "new_category_name": "",
        "volume_liters": "0",
        "shelf_price": "",
    }

    if request.method == "POST":
        form_state = {k: (request.POST.get(k) or "").strip() for k in form_state}
        try:
            product = create_manual_product(
                sku=form_state["sku"],
                name=form_state["name"],
                brand_id=int(form_state["brand_id"]) if form_state["brand_id"] else None,
                new_brand_name=form_state["new_brand_name"],
                category_id=int(form_state["category_id"]) if form_state["category_id"] else None,
                new_category_name=form_state["new_category_name"],
                volume_liters=form_state["volume_liters"],
                shelf_price=form_state["shelf_price"],
            )
            messages.success(request, f"Товар «{product.name}» ({product.sku}) добавлен в каталог.")
            return redirect(next_url or "products_list")
        except (ValueError, InvalidOperation) as exc:
            error = str(exc)
        except Exception as exc:
            error = f"Не удалось добавить товар: {exc}"

    return render(
        request,
        "sales/product_create.html",
        {
            "error": error,
            "form": form_state,
            "next": next_url,
            "brands": Brand.objects.all(),
            "categories": ProductCategory.objects.all(),
            "active_tab": "products",
        },
    )


@login_required
def import_view(request: HttpRequest) -> HttpResponse:
    summary = None
    error_message = None

    if request.method == "POST":
        uploaded = request.FILES.get("file")
        sheet_url = (request.POST.get("google_sheet_url") or "").strip()
        try:
            if uploaded:
                raw = uploaded.read()
                if uploaded.name.lower().endswith((".xlsx", ".xlsm")):
                    report = parse_xlsx_bytes(raw)
                    src_type = "xlsx"
                else:
                    report = parse_csv_bytes(raw)
                    src_type = "csv"
                summary = import_cleaned_report(
                    report, source_name=uploaded.name, source_type=src_type, uploaded_by=request.user
                )
            elif sheet_url:
                report = fetch_google_sheet(sheet_url)
                summary = import_cleaned_report(
                    report, source_name=sheet_url[:180], source_type="google_sheets", uploaded_by=request.user
                )
            else:
                error_message = "Выберите файл CSV/Excel или вставьте ссылку на Google Таблицу."
        except Exception as exc:
            error_message = f"Не удалось загрузить данные: {exc}"

    logs = ImportLog.objects.select_related("uploaded_by")[:15]
    return render(
        request,
        "sales/import.html",
        {"summary": summary, "error_message": error_message, "logs": logs, "active_tab": "import"},
    )


@login_required
def export_excel_view(request: HttpRequest) -> HttpResponse:
    content = export_sales_to_xlsx(_collect_export_records(request))
    resp = HttpResponse(
        content,
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
    resp["Content-Disposition"] = 'attachment; filename="sales_report.xlsx"'
    return resp


@login_required
def export_csv_view(request: HttpRequest) -> HttpResponse:
    content = export_sales_to_csv(_collect_export_records(request))
    resp = HttpResponse(content, content_type="text/csv; charset=utf-8")
    resp["Content-Disposition"] = 'attachment; filename="sales_report.csv"'
    return resp


@login_required
@require_GET
def api_summary(request: HttpRequest) -> JsonResponse:
    a = get_dashboard_analytics()
    return JsonResponse(
        {
            "total_revenue": float(a["total_revenue"]),
            "docs_count": a["docs_count"],
            "avg_check": round(float(a["avg_check"]), 2),
            "total_units": float(a["total_units"]),
            "total_liters": float(a["total_liters"]),
            "products_count": a["products_count"],
            "brands_count": a["brands_count"],
            "clients_count": a["clients_count"],
        }
    )
