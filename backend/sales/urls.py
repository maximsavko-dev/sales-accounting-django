from django.urls import path
from sales import views

urlpatterns = [
    path("login/", views.login_view, name="login"),
    path("logout/", views.logout_view, name="logout"),
    path("", views.dashboard_view, name="dashboard"),
    path("orders/", views.orders_list_view, name="orders_list"),
    path("orders/new/", views.order_create_view, name="order_create"),
    path("orders/<int:pk>/", views.order_detail_view, name="order_detail"),
    path("orders/<int:pk>/delete/", views.order_delete_view, name="order_delete"),
    path("products/", views.products_list_view, name="products_list"),
    path("products/new/", views.product_create_view, name="product_create"),
    path("import/", views.import_view, name="import_data"),
    path("export/excel/", views.export_excel_view, name="export_excel"),
    path("export/csv/", views.export_csv_view, name="export_csv"),
    path("api/summary/", views.api_summary, name="api_summary"),
]
