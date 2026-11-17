from django.conf import settings
from django.urls import reverse
from . import navigation

def workbench_context(request):
    return {**navigation.build(request),'nas_deployment':getattr(settings,'NAS_DEPLOYMENT',False),'deployment_rehearsal':getattr(settings,'DEPLOYMENT_REHEARSAL',False),'pdf_quotation_paused':getattr(settings,'PDF_QUOTATION_WORK_PAUSED',False),
            'demo_mode':settings.WORKBENCH_MODE=='demo','workbench_title':'写字楼造价智能参考与结算系统',
        'quotation_demo_only':getattr(settings,'QUOTATION_DEMO_ONLY',False),
        'quotation_demo_url':(
            getattr(settings,'QUOTATION_DEMO_URL','http://127.0.0.1:8895/quotations/')
            if settings.WORKBENCH_MODE=='demo' else reverse('workbench:quotations'))}

