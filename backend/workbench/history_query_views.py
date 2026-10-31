"""The first real historical lookup is a read-only GET, not price approval."""
from django.contrib.auth.decorators import login_required
from django.conf import settings
from django.shortcuts import render
from django.views.decorators.http import require_GET
from backend.ingestion.storage import IngestionError
from backend.pricing.history_query import search_history
from .pdf_confirmed_history import confirmed_pdf_prices


@require_GET
@login_required
def index(request):
    if settings.WORKBENCH_MODE == 'demo':
        return render(request, 'workbench/history_demo_gateway.html', {'nav':'history_query'})
    query = request.GET.get('q', '')
    try:
        result = search_history(request.user, query)
    except IngestionError as exc:
        invalid = exc.code == 'history_query_invalid'
        return render(request, 'workbench/error.html', {'message':
            '请输入不超过200字、最多8个空格分隔的关键词。' if invalid else
            '本入口仅查询本机真实资料中当前可读的人工确认结果，不使用演示或待核候选。'},
            status=400 if invalid else 404)
    try:
        pdf_result=confirmed_pdf_prices(request.user, query)
    except ValueError:
        return render(request,'workbench/error.html',{'message':'PDF价格查询最多200字和8个词。'},status=400)
    return render(request, 'workbench/history_query.html',
                  {'nav': 'history_query', 'result': result,'pdf_result':pdf_result})
