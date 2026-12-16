from django.contrib import admin
from django.urls import include, path

admin.site.site_header = "Учёт продаж — Администрирование"
admin.site.site_title = "Учёт продаж"
admin.site.index_title = "Управление справочниками и базой"

urlpatterns = [
    path("admin/", admin.site.urls),
    path("", include("sales.urls")),
]
