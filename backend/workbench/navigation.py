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
    ('/assistant/', 'reference'), ('/analysis/', 'reference'), ('/historical-cases/', 'reference'),
    ('/analytics/', 'reference'),
    ('/price-candidates/native-excel/quality/', 'data'),
    ('/prices/unified/upload/', 'data'),
    ('/prices/', 'reference'), ('/price-candidates/', 'reference'), ('/catalog/', 'reference'), ('/documents/', 'reference'),
    ('/evidence/', 'reference'), ('/machine-catalog/', 'reference'),
    ('/quotations/', 'quotes'),
    ('/business/price-batches/', 'framework'), ('/review-center/', 'framework'), ('/price-review/', 'framework'),
    ('/framework/', 'framework'), ('/business/contracts/', 'framework'), ('/business/rules/', 'framework'),
    ('/business/work-orders/', 'framework'), ('/business/settlements/', 'framework'), ('/demo/framework', 'framework'),
    ('/suppliers/', 'suppliers'), ('/projects/', 'suppliers'),
    ('/data/', 'data'), ('/contract-search/', 'data'), ('/file-library/', 'data'),
    ('/business/master-data/', 'data'), ('/business/quality/', 'data'), ('/contracts/', 'data'),
    ('/human-review', 'data'),
    ('/system/', 'system'), ('/ops/', 'system'), ('/help/', 'system'), ('/history/', 'system'),
]
# (label, url name, required permission, staff only, extra active prefixes)
PENDING_PREFIXES = ['/business/master-data/', '/business/quality/', '/contracts/', '/human-review',
                    '/price-candidates/native-excel/quality/']
TABS = {
    'reference': [('AI 助手', 'workbench:assistant', None, False, []),
                  ('分析报告', 'workbench:analysis_reference', None, False, ['/analysis/', '/historical-cases/']),
                  ('价格搜索', 'workbench:unified_prices', None, False, ['/prices/', '/price-candidates/', '/catalog/', '/documents/', '/evidence/', '/machine-catalog/']),
                  ('造价指标', 'workbench:cost_analytics', None, False, [])],
    'framework': [('协议与结算', 'workbench:framework_hub', None, False, ['/business/']),
                  ('按协议汇总', 'workbench:framework_summary', 'core.view_business_settlement', False, []),
                  ('协议资料台账', 'workbench:framework_agreements', None, False, []),
                  ('价格确认', 'workbench:integration_reviews', None, False, ['/business/price-batches/', '/price-review/'])],
    'suppliers': [('供应商总览', 'workbench:supplier_dashboard', None, False, []),
                  ('供应商档案', 'workbench:supplier_records', None, False, []),
                  ('准入管理', 'workbench:supplier_admissions', None, False, []),
                  ('合同与履约', 'workbench:supplier_performance', None, False, ['/suppliers/contracts/', '/projects/', '/suppliers/history/']),
                  ('评价与评级', 'workbench:supplier_evaluations', None, False, ['/suppliers/ratings/']),
                  ('风险与审批', 'workbench:supplier_approvals', None, False, ['/suppliers/risk/', '/suppliers/ledger/'])],
    'data': [('资料检索', 'workbench:contract_search', None, False, []),
             ('上传资料', 'workbench:intake_upload', None, False, ['/prices/unified/upload/']),
             ('待处理', 'workbench:intake_pending', None, False, PENDING_PREFIXES)],
    'system': [('系统设置', 'workbench:integration_settings', None, True, []),
               ('用户与权限', 'workbench:integration_users', None, True, []),
               ('操作审计', 'workbench:integration_audit', None, True, []),
               ('运行状态', 'operations_status', None, True, ['/ops/']),
               ('使用指南', 'workbench:help', None, False, [])],
}
# Card menu: icon and one-line description for each tab, by module and tab label.
TAB_INFO = {
    'reference': {'AI 助手': ('spark', '自然语言查价、读原件、出报价草稿'), '分析报告': ('file', '可保存、可导出的造价分析报告'),
                  '价格搜索': ('search', '历史价格检索，追溯到原表行'), '造价指标': ('chart', '指标统计与价格分布')},
    'framework': {'协议与结算': ('stamp', '维修提报、核量、计价、结算'), '按协议汇总': ('sum', '按协议统计结算金额'),
                  '协议资料台账': ('folder', '框架协议原件与价格清单'), '价格确认': ('check', '按合同批次一人确认发布')},
    'suppliers': {'供应商总览': ('grid', '智能驾驶舱：地图、画像、图谱、AI 问答'), '供应商档案': ('idcard', '主体信息、品类及证照'),
                  '准入管理': ('clipboard', '资格预审、核验、试用转正'), '合同与履约': ('file', '合同、项目、履约及历史合同归集'),
                  '评价与评级': ('chart', '履约评分、年度等级'), '风险与审批': ('shield', '整改、暂停、申诉、审批')},
    'data': {'资料检索': ('search', '找原件和文件夹，看登记与解析状态'), '上传资料': ('upload', '价格表、台账、合同自动识别入库'),
             '待处理': ('inbox', '所有需要人处理的事项')},
    'system': {'系统设置': ('gear', '上传参数、模型连接、AI 助手'), '用户与权限': ('users', '账号与授权范围'),
               '操作审计': ('list', '全部业务操作记录'), '运行状态': ('activity', '服务与数据运行状况'),
               '使用指南': ('book', '各功能操作说明')},
}
# The card menu's heading where it differs from the sidebar label.
MODULE_TITLES = {'suppliers': '供应商管理'}
LABELS = {key: label for key, label, *_ in MODULES}


def _allowed(user, perm, staff):
    if staff and not user.is_superuser:
        from . import document_access
        if not (document_access.enabled() and document_access.is_admin(user)):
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
    from . import document_access
    if document_access.enabled() and not document_access.is_admin(user):
        items=[{'key':'home','label':'工作台','icon':'home','url':reverse('workbench:home'),'active':request.path=='/'},
               {'key':'data','label':'资料检索','icon':'folder','url':reverse('workbench:document_library'),'active':request.path.startswith(('/file-library/','/contract-search/'))},
               {'key':'upload','label':'上传与审核','icon':'upload','url':reverse('workbench:document_uploads'),'active':request.path.startswith('/data/')}]
        if user.has_perm('core.view_nativeexcelpricecandidate'):
            items += [{'key':'reference','label':'价格搜索','icon':'search','url':reverse('workbench:unified_prices'),'active':request.path.startswith('/prices/')},
                      {'key':'assistant','label':'AI助手','icon':'spark','url':reverse('workbench:assistant'),'active':request.path.startswith('/assistant/')}]
        if user.has_perm('suppliers.view_supplier'):
            items.append({'key':'suppliers','label':'供应商与合同','icon':'building','url':reverse('workbench:supplier_dashboard'),'active':request.path.startswith('/suppliers/')})
        if user.has_perm('core.view_business_settlement'):
            items.append({'key':'business','label':'协议与审批','icon':'stamp','url':reverse('workbench:framework_hub'),'active':request.path.startswith(('/framework/','/business/'))})
        items += [{'key':'quotes','label':'工程报价','icon':'calc','url':reverse('workbench:quotations'),'active':request.path.startswith('/quotations/')}]
        items.append({'key':'help','label':'使用指南','icon':'book','url':reverse('workbench:help'),'active':request.path.startswith('/help/')})
        items.append({'key':'pending','label':'待处理','icon':'stamp','url':reverse('workbench:intake_pending'),'active':request.path.startswith('/data/pending/')})
        tabs=[]
        if request.path.startswith('/suppliers/') and user.has_perm('suppliers.view_supplier'):
            tabs=[{'label':label,'url':reverse(name),'active':request.path.startswith(reverse(name)),'icon':icon}
                for label,name,icon in [('供应商总览','workbench:supplier_dashboard','grid'),('供应商档案','workbench:supplier_records','idcard'),('准入管理','workbench:supplier_admissions','file'),
                ('合同与履约','workbench:supplier_performance','file'),('评价与评级','workbench:supplier_evaluations','chart')]]
            # The dashboard root is a prefix of all supplier pages.
            for tab in tabs:
                if tab['url']==reverse('workbench:supplier_dashboard'):tab['active']=request.path==tab['url']
        return {'nav_groups':[{'title':'工作台','items':items}], 'nav_module':{'label':'资料与业务'},'nav_tabs':tabs,'nav_title':'供应商管理'}
    path = request.path
    current = active_module(path)
    modules = {}
    for key, label, icon, name, perm, staff in MODULES:
        if key == 'system' and not (user.is_superuser or (document_access.enabled() and document_access.is_admin(user))):
            # Non-administrators still reach the help page.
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
    info = TAB_INFO.get(current, {})
    for index, tab in enumerate(tabs):
        tab['icon'], tab['desc'] = info.get(tab['label'], ('grid', ''))
        tab['tone'] = index % 6 + 1
    # The module's own front page shows the full card grid; deeper pages a compact strip.
    full = bool(tabs) and path == tabs[0]['url']
    return {'nav_groups': [g for g in groups if g['items']], 'nav_module': modules.get(current) or {'label': LABELS.get(current, '')},
            'nav_tabs': tabs if len(tabs) > 1 else [], 'nav_page': page, 'nav_cards_full': full,
            'nav_title': MODULE_TITLES.get(current) or (modules.get(current) or {}).get('label', LABELS.get(current, ''))}
