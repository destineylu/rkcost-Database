from django.conf import settings
from django.urls import reverse
import sqlite3
from . import navigation

def workbench_context(request):
    has_v9_access=False
    if (settings.WORKBENCH_MODE=='registry' and request.user.is_authenticated
            and request.user.is_active and request.user.has_perm('core.review_v9_stage')):
        try:
            from backend.workbench.v9_queue_store import permitted_sources
            has_v9_access=bool(permitted_sources(request.user.pk))
        except (sqlite3.Error,OSError):
            has_v9_access=False
    return {**navigation.build(request),'deployment_rehearsal':getattr(settings,'DEPLOYMENT_REHEARSAL',False),'pdf_quotation_paused':getattr(settings,'PDF_QUOTATION_WORK_PAUSED',False),
            'v9_has_access':has_v9_access,
            'demo_mode':settings.WORKBENCH_MODE=='demo','workbench_title':'写字楼造价智能参考与结算系统',
        'quotation_demo_only':getattr(settings,'QUOTATION_DEMO_ONLY',False),
        'quotation_demo_url':(
            getattr(settings,'QUOTATION_DEMO_URL','http://127.0.0.1:8895/quotations/')
            if settings.WORKBENCH_MODE=='demo' else reverse('workbench:quotations'))}

