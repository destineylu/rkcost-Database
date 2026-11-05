"""Single source of the workbench information architecture.

The sidebar groups business modules first and support functions after them;
each module owns a small set of tabs. The active module is resolved from the
request path, so legacy views need no per-view navigation flags.
"""
from django.urls import reverse

# (key, label, icon, url name, required permission or None, staff only)
# Seven modules. Older pages keep their URLs and open under the module that now owns them.
MODULES = [
    ('home', '工作台', 'home', 'workbench:home', None, False),
    ('reference', '查价与分析', 'spark', 'workbench:assistant', 'core.view_nativeexcelpricecandidate', False),
    ('quotes', '工程报价', 'calc', 'workbench:quotations', None, False),
    ('framework', '框架协议结算', 'stamp', 'workbench:framework_hub', 'core.view_business_settlement', False),
    ('suppliers', '供应商看板', 'building', 'workbench:supplier_dashboard', 'suppliers.view_supplier', False),
    ('data', '资料中心', 'upload', 'workbench:contract_search', 'core.view_nativeexcelpricecandidate', False),
    ('system', '系统管理', 'gear', 'workbench:integration_settings', None, True),
]
GROUPS = [
    (None, ['home']),
    ('业务', ['reference', 'quotes', 'framework', 'suppliers']),
    ('资料', ['data']),
    ('系统', ['system']),
]
# Ordered: the first matching prefix wins, so specific prefixes come first.
PREFIXES = [
    ('/analysis/quotations/', 'quotes'),
    ('/assistant/', 'reference'), ('/analysis/', 'reference'), ('/requests/', 'reference'), ('/historical-cases/', 'reference'),
    ('/analytics/', 'reference'), ('/business/dashboard/', 'data'),
    ('/price-candidates/native-excel/quality/', 'data'),
    ('/prices/unified/upload/', 'data'),
    ('/prices/', 'reference'), ('/price-candidates/', 'reference'), ('/catalog/', 'reference'), ('/documents/', 'reference'),
    ('/evidence/', 'reference'), ('/machine-catalog/', 'reference'),
    ('/quotations/', 'quotes'),
    ('/business/price-batches/', 'framework'), ('/review-center/', 'framework'), ('/price-review/', 'framework'),
    ('/framework/', 'framework'), ('/business/contracts/', 'framework'), ('/business/rules/', 'framework'),
    ('/business/work-orders/', 'framework'), ('/business/settlements/', 'framework'), ('/demo/framework', 'framework'),
    ('/suppliers/import/', 'data'),
    ('/suppliers/', 'suppliers'), ('/projects/', 'suppliers'),
    ('/data/', 'data'), ('/contract-search/', 'data'), ('/business/data-completion/', 'data'),
    ('/business/master-data/', 'data'), ('/business/quality/', 'data'), ('/contracts/', 'data'),
    ('/human-review', 'data'), ('/v9-review/', 'data'), ('/v14-quality/', 'data'), ('/v16-quality/', 'data'),
    ('/system/', 'system'), ('/ops/', 'system'), ('/help/', 'system'), ('/history/', 'system'),
]
# (label, url name, required permission, staff only, extra active prefixes)
PENDING_PREFIXES = ['/business/master-data/', '/business/quality/', '/contracts/', '/human-review',
                    '/v9-review/', '/v14-quality/', '/v16-quality/', '/price-candidates/native-excel/quality/']
TABS = {
    'reference': [('AI 助手', 'workbench:assistant', None, False, []),
                  ('分析报告', 'workbench:analysis_reference', None, False, ['/analysis/', '/requests/', '/historical-cases/']),
                  ('价格搜索', 'workbench:unified_prices', None, False, ['/prices/', '/price-candidates/', '/catalog/', '/documents/', '/evidence/', '/machine-catalog/']),
                  ('造价指标', 'workbench:cost_analytics', None, False, [])],
    'framework': [('协议与结算', 'workbench:framework_hub', None, False, ['/business/']),
                  ('按协议汇总', 'workbench:framework_summary', 'core.view_business_settlement', False, []),
                  ('协议资料台账', 'workbench:framework_agreements', None, False, []),
                  ('价格确认', 'workbench:integration_reviews', None, False, ['/business/price-batches/', '/price-review/'])],
    'suppliers': [('供应商看板', 'workbench:supplier_dashboard', None, False, []),
                  ('合同台账', 'workbench:supplier_contracts', None, False, []),
                  ('项目台账', 'workbench:projects', None, False, [])],
    'data': [('资料检索', 'workbench:contract_search', None, False, []),
             ('上传资料', 'workbench:intake_upload', None, False, ['/prices/unified/upload/']),
             ('待处理', 'workbench:intake_pending', None, False, PENDING_PREFIXES),
             ('资料台账', 'workbench:data_completion', None, False, []),
             ('数据进度', 'workbench:data_progress', None, False, ['/business/dashboard/']),
             ('台账导入', 'workbench:supplier_import', 'suppliers.add_suppliercontract', False, [])],
    'system': [('系统设置', 'workbench:integration_settings', None, True, []),
               ('用户与权限', 'workbench:integration_users', None, True, []),
               ('操作审计', 'workbench:integration_audit', None, True, []),
               ('运行状态', 'operations_status', None, True, ['/ops/']),
               ('使用指南', 'workbench:help', None, False, []),
               ('历史专项工具', 'workbench:legacy_entry', None, False, [])],
}
LABELS = {key: label for key, label, *_ in MODULES}


def _allowed(user, perm, staff):
    if staff and not user.is_superuser:
        return False
    return not perm or user.has_perm(perm)


def active_module(path):
    if path == '/':
        return 'home'
    for prefix, key in PREFIXES:
        if path.startswith(prefix):
            return key
    return 'home'


def build(request):
    user = request.user
    if not user.is_authenticated:
        return {}
    path = request.path
    current = active_module(path)
    modules = {}
    for key, label, icon, name, perm, staff in MODULES:
        if key == 'system' and not user.is_superuser:
            # Non-administrators still reach help and the legacy tool index.
            name = 'workbench:help'
        elif not _allowed(user, perm, staff):
            continue
        modules[key] = {'key': key, 'label': label, 'icon': icon, 'url': reverse(name), 'active': key == current}
    groups = [{'title': title, 'items': [modules[k] for k in keys if k in modules]} for title, keys in GROUPS]
    tabs = []
    for label, name, perm, staff, extra in TABS.get(current, []):
        if not _allowed(user, perm, staff):
            continue
        url = reverse(name)
        tabs.append({'label': label, 'url': url, 'prefixes': [url] + extra})
    # The longest matching prefix marks the active tab.
    best = max((p for t in tabs for p in t['prefixes'] if path.startswith(p)), key=len, default=None)
    for tab in tabs:
        tab['active'] = best in tab['prefixes']
        del tab['prefixes']
    page = next((t['label'] for t in tabs if t['active']), '')
    return {'nav_groups': [g for g in groups if g['items']], 'nav_module': modules.get(current) or {'label': LABELS.get(current, '')},
            'nav_tabs': tabs if len(tabs) > 1 else [], 'nav_page': page}
