from django.db import connection
from django.http import JsonResponse
from django.views.decorators.http import require_GET
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.conf import settings
from django.shortcuts import render
from pathlib import Path
from django.utils import timezone
from datetime import datetime
import json

from backend.workbench.data_progress import source_statistics


@require_GET
def health(request):
    try:
        with connection.cursor() as cursor:
            cursor.execute('SELECT 1 FROM django_migrations LIMIT 1');cursor.fetchone()
            cursor.execute('SELECT 1 FROM core_contractversion LIMIT 1');cursor.fetchone()
        response=JsonResponse({'service':'rongke-workbench','status':'ok'})
    except Exception:
        response=JsonResponse({'service':'rongke-workbench','status':'unavailable'},status=503)
    response['Cache-Control']='no-store'
    return response


@login_required
@require_GET
def status(request):
    if not request.user.is_superuser:raise PermissionDenied('仅系统管理员可查看运行状态')
    root=Path(settings.WORKBENCH_ROOT)/'operations'
    def read(name):
        p=root/name
        try:return json.loads(p.read_text(encoding='utf-8-sig'))
        except (OSError,ValueError):return {}
    probe=read('status.json');backup=read('last-backup.json')
    try:fresh=(timezone.now()-datetime.fromisoformat(probe['checked_at'])).total_seconds()<900
    except (KeyError,ValueError,TypeError):fresh=False
    return render(request,'workbench/operations_status.html',{'nav':'system_settings','probe':probe,
        'fresh':fresh,'backup':backup,'paused':(root/'paused.flag').exists(),
        'backup_alert':read('backup-alert.json'),'maintenance_alert':read('maintenance-alert.json'),
        # Former 资料中心 · 数据进度 figures, for the administrator only.
        'source_stats':source_statistics(request)})
