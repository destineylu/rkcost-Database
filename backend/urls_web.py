from django.urls import include,path
from backend.operations.views import health,status
urlpatterns=[path('ops/health/',health,name='operations_health'),path('ops/status/',status,name='operations_status'),path('',include('backend.workbench.urls'))]

handler403='backend.workbench.error_pages.forbidden'
handler404='backend.workbench.error_pages.not_found'
