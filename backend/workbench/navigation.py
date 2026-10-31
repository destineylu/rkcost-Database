"""Single source of the workbench information architecture.

The sidebar groups business modules first and support functions after them;
each module owns a small set of tabs. The active module is resolved from the
request path, so legacy views need no per-view navigation flags.
"""
from django.urls import reverse

# (key, label, icon, url name, required permission or None, staff only)
MODULES = [
    ('home', '工作台', 'home', 'workbench:home', None, False),
    ('reference', '智能造价参考', 'spark', 'workbench:analysis_reference', 'core.view_nativeexcelpricecandidate', False),
    ('indicators', '造价指标库', 'chart', 'workbench:cost_analytics', 'core.view_nativeexcelpricecandidate', False),
    ('quotes', '工程报价', 'calc', 'workbench:quotations', None, False),
    ('framework', '框架协议结算', 'stamp', 'workbench:framework_hub', 'core.view_business_settlement', False),
    ('suppliers', '供应商看板', 'building', 'workbench:supplier_dashboard', 'suppliers.view_supplier', False),
    ('prices', '历史价格库', 'database', 'workbench:unified_prices', 'core.view_nativeexcelpricecandidate', False),
    ('review', '审核中心', 'check', 'workbench:integration_reviews', 'core.view_nativeexcelpricecandidate', False),
    ('data', '资料入库', 'upload', 'workbench:data_completion', 'core.view_nativeexcelpricecandidate', False),
    ('system', '系统管理', 'gear', 'workbench:integration_settings', None, True),
]
GROUPS = [
    (None, ['home']),
    ('核心业务', ['reference', 'indicators', 'quotes', 'framework', 'suppliers']),
    ('数据与审核', ['prices', 'review', 'data']),
    ('系统', ['system']),
]
# Ordered: the first matching prefix wins, so specific prefixes come first.
PREFIXES = [
    ('/analysis/quotations/', 'quotes'),
    ('/analysis/', 'reference'), ('/requests/', 'reference'), ('/historical-cases/', 'reference'),
    ('/analytics/', 'indicators'), ('/business/dashboard/', 'indicators'),
    ('/quotations/', 'quotes'),
    ('/framework/', 'framework'), ('/business/contracts/', 'framework'), ('/business/rules/', 'framework'),
    ('/business/work-orders/', 'framework'), ('/business/settlements/', 'framework'), ('/demo/framework', 'framework'),
    ('/suppliers/', 'suppliers'), ('/projects/', 'suppliers'),
    ('/prices/', 'prices'), ('/price-candidates/', 'prices'), ('/catalog/', 'prices'), ('/documents/', 'prices'),
    ('/evidence/', 'prices'), ('/machine-catalog/', 'prices'),
    ('/review-center/', 'review'), ('/business/price-batches/', 'review'), ('/price-review/', 'review'),
    ('/business/master-data/', 'review'), ('/business/quality/', 'review'), ('/contracts/', 'review'),
    ('/human-review', 'review'), ('/v9-review/', 'review'), ('/v14-quality/', 'review'), ('/v16-quality/', 'review'),
    ('/business/data-completion/', 'data'),
    ('/system/', 'system'), ('/ops/', 'system'), ('/help/', 'system'), ('/history/', 'system'),
]
# (label, url name, required permission, staff only, extra active prefixes)
TABS = {
    'reference': [('智能分析', 'workbench:analysis_reference', None, False, ['/analysis/reports/']),
                  ('已核对历史案例', 'workbench:historical_cases', None, False, []),
                  ('需求结构化', 'workbench:t12_new', None, False, ['/requests/'])],
    'indicators': [('指标与价格分析', 'workbench:cost_analytics', None, False, []),
                   ('数据覆盖与进展', 'workbench:business_dashboard', None, False, [])],
    'framework': [('协议与结算', 'workbench:framework_hub', None, False, ['/business/']),
                  ('按协议汇总', 'workbench:framework_summary', 'core.view_business_settlement', False, []),
                  ('协议资料台账', 'workbench:framework_agreements', None, False, [])],
    'suppliers': [('供应商看板', 'workbench:supplier_dashboard', None, False, []),
                  ('合同台账', 'workbench:supplier_contracts', None, False, []),
                  ('项目台账', 'workbench:projects', None, False, []),
                  ('台账导入', 'workbench:supplier_import', 'suppliers.add_suppliercontract', False, [])],
    'prices': [('价格搜索', 'workbench:unified_prices', 'core.view_nativeexcelpricecandidate', False, ['/prices/unified/NATIVE', '/prices/unified/PARTIAL', '/prices/unified/EXCEL', '/prices/unified/PDF']),
               ('上传Excel', 'workbench:native_excel_upload', 'core.add_nativeexcelsource', False, [])],
    'review': [('合同批次审核', 'workbench:integration_reviews', None, False, []),
               ('主数据确权', 'workbench:business_master_index', 'suppliers.review_business_master', False, []),
               ('价格复核发布', 'workbench:price_reviews', None, False, []),
               ('异常与差异回查', 'workbench:business_quality', 'core.view_nativeexcelpricecandidate', False, [])],
    'data': [('资料入库状态', 'workbench:data_completion', None, False, [])],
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
