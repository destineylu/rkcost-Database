"""Small quotation workbench over immutable historical reference snapshots."""
from django.db.models import Count
from django.contrib import messages
from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.db import OperationalError
from django.http import JsonResponse,FileResponse
from django.template.loader import render_to_string
from django.shortcuts import render, redirect
from django.views.decorators.http import require_http_methods
from pathlib import Path
from urllib.parse import urlencode
from backend.ingestion.storage import IngestionError
from backend.quotation import services as quotes
from backend.quotation.models import QuoteDraft, DISCIPLINES


def message(exc):
    if isinstance(exc, IngestionError):
        return str(exc).removeprefix('quotation:') if str(exc).startswith('quotation:') else '历史价格或证据暂不可访问，请重新核对来源。'
    return '本次未保存：输入格式无效或数据库忙，请重新打开后再试。'


def allowed(post, keys):
    if set(post)-set(keys)-{'csrfmiddlewaretoken'}:
        quotes.fail('只允许修改本次工程量和专业；引用单价不可编辑，请搜索更换历史价格。')


@require_http_methods(['GET','POST'])
@login_required
def index(request):
    if settings.WORKBENCH_MODE == 'demo':
        return render(request, 'workbench/quotation_gateway.html', {
            'nav':'quotations',
            'issue':'本环境不能写入报价，请进入独立可操作报价演示。' if request.method == 'POST' else None,
        }, status=400 if request.method == 'POST' else 200)
    try:
        actor=quotes.actor_for(request.user)
        issue=None
        if request.method=='POST':
            allowed(request.POST,['name','building','floor','notes'])
            quote=quotes.create(actor,**{k:request.POST.get(k,'') for k in ['name','building','floor','notes']})
            messages.success(request,'报价草稿已建立。添加历史子目后填写本次工程量。')
            return redirect('workbench:quote_detail',quote_id=quote.id)
    except (IngestionError,ValidationError,OperationalError) as exc:
        issue=message(exc)
        if request.method=='GET':return render(request,'workbench/error.html',{'message':issue},status=404)
    return render(request,'workbench/quote_list.html',{'nav':'quotations','issue':issue,
        'values':request.POST,'quotes':QuoteDraft.objects.filter(owner=request.user).annotate(line_count=Count('lines')).order_by('-updated_at')},status=400 if issue else 200)


@require_http_methods(['GET','POST'])
@login_required
def detail(request,quote_id):
    try: quote=quotes.owned(request.user,quote_id)
    except (IngestionError,ValidationError) as exc:return render(request,'workbench/error.html',{'message':message(exc)},status=404)
    issue=None;focus_id=None;notice='';reference_action=False
    ajax=request.headers.get('X-Requested-With')=='XMLHttpRequest'
    if request.method=='GET' and request.GET.get('fragment')=='search':
        return render(request,'workbench/quote_inline_results.html',search_context(request,quote))
    if request.method=='POST':
        try:
            action=request.POST.get('action')
            lines=list(quote.lines.all())
            allowed(request.POST,['action','version','revision_id','confirm_remove',*[name+str(l.id) for l in lines for name in ['qty_','discipline_']]])
            if action=='save':
                allowed(request.POST,['action','version',*[name+str(l.id) for l in lines for name in ['qty_','discipline_']]])
                edits={str(l.id):{'quantity':request.POST.get('qty_'+str(l.id),''),
                    'discipline':request.POST.get('discipline_'+str(l.id),'')} for l in lines}
                quotes.edit(request.user,quote_id,request.POST.get('version'),edits)
                notice='已保存：工程量、行金额、专业小计与合计已更新。'
            elif action=='reference':
                allowed(request.POST,['action','version','revision_id'])
                line=quotes.reference(request.user,quote_id,request.POST.get('revision_id'),request.POST.get('version'))
                focus_id=str(line.id);reference_action=True
                notice='该历史子目已经加入当前报价单，已定位已有行。' if getattr(line,'quote_duplicate',False) else f'已追加第{quote.lines.count()}行，原有报价行保留。请输入本次工程量。'
            elif action and action.startswith('remove:'):
                # An old open page may still submit this action from the Enter key.
                if request.POST.get('confirm_remove')!='yes':quotes.fail('删除子目需要点击“删除”并确认，本次未删除。')
                quotes.remove(request.user,quote_id,request.POST.get('version'),action.split(':',1)[1])
                notice='子目已移除，汇总已更新；可在“版本记录”中恢复，历史价格和证据未修改。'
            else:quotes.fail('请选择保存或移除子目。')
            if not ajax:
                messages.success(request,notice)
                response=redirect('workbench:quote_detail',quote_id=quote_id)
                if focus_id:response['Location']+='?focus='+focus_id+'#quote-line-'+focus_id
                return response
        except (IngestionError,ValidationError,OperationalError,ValueError) as exc:issue=message(exc)
    quote.refresh_from_db()
    result=quotes.summary(quote)
    if ajax and request.method=='POST':
        if issue:return JsonResponse({'ok':False,'message':'本次未保存：'+issue},status=400)
        context={'quote':quote,'result':result,'disciplines':DISCIPLINES,'pricing':quotes.pricing_summary(quote,result)}
        return JsonResponse({'ok':True,'message':notice,'version':quote.version,'focus_id':focus_id,
            'lines_html':render_to_string('workbench/quote_lines.html',context,request=request) if reference_action or action.startswith('remove:') else None,
            'totals_html':render_to_string('workbench/quote_totals.html',context,request=request),
            'amounts':{str(r['line'].id):r['amount'] for r in result['rows']}})
    if issue:
        for row in result['rows']:
            row['attempted_quantity']=request.POST.get('qty_'+str(row['line'].id),row['quantity_input'])
    context={'nav':'quotations','quote':quote,'result':result,'disciplines':DISCIPLINES,'issue':issue,'pricing':quotes.pricing_summary(quote,result)}
    if request.GET.get('q','').strip() or request.GET.get('profession'):context.update(search_context(request,quote))
    if request.method=='GET' and request.GET.get('excel_search')=='1':
        context.update(excel_search_context(request,quote))
    return render(request,'workbench/quote_detail.html',context,status=400 if issue else 200)


def excel_search_context(request, quote):
    """Render the existing Excel price index inside this quote, not a separate library.

    Each visible price can be intentionally referenced using the existing
    reference_candidates POST endpoint. No OCR, publication or source writes.
    """
    import uuid
    from django.core.paginator import Paginator
    from backend.ingestion.unified_prices import unified_queryset
    from .unified_price_views import READ_PERMS, pricing_block

    params = {
        'q': request.GET.get('excel_q', '').strip()[:200],
        'spec': request.GET.get('excel_spec', '').strip()[:200],
        'project': request.GET.get('excel_project', '').strip()[:200],
        'unit': request.GET.get('excel_unit', '').strip()[:80],
    }
    if not request.user.has_perms(READ_PERMS):
        return {'excel_search_executed': True, 'excel_issue': '当前账号没有历史价格来源查询权限。',
                'excel_filters': params}
    # Default query excludes legacy PDF candidates; no user-controlled kind or
    # include_pdf input is read from this route.
    qs = unified_queryset(params, allowed_pdf=[])
    page = Paginator(qs, 20).get_page(request.GET.get('excel_page'))
    rows = []
    for row in page.object_list:
        row = {**row, 'item_id': str(uuid.UUID(row['item_id']))}
        row['blocked'] = pricing_block(row)
        rows.append(row)
    page.object_list = rows
    query = request.GET.copy()
    def page_url(number):
        query['excel_page'] = str(number)
        return request.path + '?' + query.urlencode() + '#quote-excel-results'
    return {'excel_search_executed': True, 'excel_filters': params, 'excel_page': page,
            'excel_request_key': str(uuid.uuid4()),
            'excel_previous_url': page_url(page.previous_page_number()) if page.has_previous() else None,
            'excel_next_url': page_url(page.next_page_number()) if page.has_next() else None}


def search_context(request,quote):
    query=request.GET.get('q','');profession=request.GET.get('profession','')
    issue=None;page={'rows':[],'offset':0,'has_next':False}
    try:
        offset=int(request.GET.get('offset','0'))
        if not 0<=offset<=1000000:quotes.fail('搜索页码无效，请重新搜索。')
        page=quotes.search_page(request.user,query,profession,offset=offset)
    except ValueError:issue='搜索页码无效，请重新搜索。'
    except IngestionError as exc:issue=message(exc)
    pdf_rows=[]
    pdf_notice=''
    formal={'has_next':False}
    formal_offset=0
    try:
        # Separate formal PDF publications from the legacy Excel index.
        # No Machine Catalog candidates are imported into this search.
        formal_offset=max(int(request.GET.get('formal_offset','0')),0)
        if query.strip():formal=quotes.published_pdf_search(request.user,query,profession,limit=50,offset=formal_offset)
        pdf_rows=formal.get('rows',[])
    except (IngestionError,ValueError):
        pdf_notice='正式PDF发布价格暂不可查询；未使用机器候选替代。'
    urls={}
    def page_url(offset,formal_position):
        params={'q':query,'profession':profession,'offset':offset,'formal_offset':formal_position}
        if request.GET.get('replace'):params['replace']=request.GET['replace']
        return request.path+'?'+urlencode(params)+'#quote-search'
    for key,enabled in [('next',page['has_next']),('previous',page['offset']>0)]:
        if enabled:urls[key+'_url']=page_url(page[key+'_offset'],formal_offset)
    if formal['has_next']:urls['formal_next_url']=page_url(page['offset'],formal_offset+50)
    if formal_offset:urls['formal_previous_url']=page_url(page['offset'],max(formal_offset-50,0))
    return {'quote':quote,**page,**urls,'search_issue':issue,'q':query,
            'pdf_rows':pdf_rows,'pdf_notice':pdf_notice,
            'profession':profession,'search_executed':True}


@require_http_methods(['GET'])
def javascript(request):
    return FileResponse((Path(__file__).parent/'static/workbench/quotation.js').open('rb'),content_type='text/javascript')


@require_http_methods(['GET','POST'])
@login_required
def add(request,quote_id):
    try:quote=quotes.owned(request.user,quote_id)
    except (IngestionError,ValidationError) as exc:return render(request,'workbench/error.html',{'message':message(exc)},status=404)
    issue=None;query=request.GET.get('q','');profession=request.GET.get('profession','')
    replace=request.GET.get('replace','');replacement=None
    if replace:
        try:
            replacement=next((r for r in quotes.summary(quote)['rows'] if str(r['line'].id)==replace),None)
            if not replacement:quotes.fail('更换的子目不属于本报价。')
            replacement['number']=list(quote.lines.order_by('created_at','id').values_list('id',flat=True)).index(replacement['line'].id)+1
        except (IngestionError,ValidationError) as exc:return render(request,'workbench/error.html',{'message':message(exc)},status=400)
    if request.method=='POST':
        try:
            allowed(request.POST,['revision_id','version','replace','action'])
            action=request.POST.get('action','append')
            if action not in ['append','replace']:quotes.fail('请选择引用并追加或替换指定行。')
            target=None
            if action=='replace':
                if not replacement or request.POST.get('replace')!=replace:quotes.fail('替换目标不一致，请重新打开指定报价行。')
                target=replace
            line=quotes.reference(request.user,quote_id,request.POST.get('revision_id'),
                request.POST.get('version'),target)
            messages.success(request,'该历史子目已经加入当前报价单，已定位已有行。' if getattr(line,'quote_duplicate',False) else
                f'已追加第{quote.lines.count()}行，原有报价行保留。请填写本次工程量。' if not target else
                f'已替换第{replacement["number"]}行的历史价格引用；其他行保留。单位变化时工程量已清空，请重新填写。')
            response=redirect('workbench:quote_detail',quote_id=quote_id)
            response['Location']+='?focus='+str(line.id)+'#quote-line-'+str(line.id)
            return response
        except (IngestionError,ValidationError,OperationalError,ValueError) as exc:issue=message(exc)
    search=search_context(request,quote)
    if search['search_issue']:issue=search['search_issue']
    quote.refresh_from_db()
    return render(request,'workbench/quote_search.html',{'nav':'quotations',**search,'quote':quote,
        'q':query,'profession':profession,'disciplines':DISCIPLINES,'replace':replace,'replacement':replacement,
        'issue':issue,'empty_message':quotes.EMPTY},status=400 if issue else 200)

@require_http_methods(['GET','POST'])
@login_required
def manual_line(request,quote_id):
    """User-entered quote line, strictly not a certified historical price."""
    if settings.WORKBENCH_MODE!='registry':
        return render(request,'workbench/error.html',{'message':'仅正式工作台可以编制报价；本入口不修改历史价格。'},status=403)
    try:quote=quotes.owned(request.user,quote_id)
    except (IngestionError,ValidationError) as exc:
        return render(request,'workbench/error.html',{'message':message(exc)},status=404)
    line_id=request.GET.get('line','')
    line=None
    if line_id:
        line=quote.lines.filter(pk=line_id,origin='manual').first()
        if line is None:
            return render(request,'workbench/error.html',{'message':'该手工子目不存在或不属于当前报价。'},status=404)
    issue=None
    if request.method=='POST':
        try:
            allowed(request.POST,['version','line_id','name','specification','unit','quantity','unit_price','discipline','notes'])
            posted_line=request.POST.get('line_id','')
            if posted_line!=line_id:quotes.fail('修改目标已改变，请从报价详情重新打开。')
            fields={k:request.POST.get(k,'') for k in ['name','specification','unit','quantity','unit_price','discipline','notes']}
            if line:
                row=quotes.manual_update(request.user,quote_id,line.id,request.POST.get('version'),**fields)
                notice='本次手工录入的清单名称、单位、数量和单价已保存并重新汇总。'
            else:
                row=quotes.manual_add(request.user,quote_id,request.POST.get('version'),**fields)
                notice='已追加手工报价子目并计算汇总；该单价不进入正式历史价格库。'
            messages.success(request,notice)
            response=redirect('workbench:quote_detail',quote_id=quote.id)
            response['Location']+='?focus='+str(row.id)+'#quote-line-'+str(row.id)
            return response
        except (IngestionError,ValidationError,OperationalError,ValueError) as exc:
            issue=message(exc)
    values=request.POST if request.method=='POST' else ({
       'name':line.reference_snapshot['name'],
       'specification':line.reference_snapshot['specification'],
       'unit':line.reference_snapshot['unit'],
       'unit_price':line.reference_snapshot['unit_price'],
       'quantity':line.quantity or '', 'notes':line.reference_snapshot.get('quote_notes',''),
       'discipline':line.discipline} if line else {'discipline':'other'})
    return render(request,'workbench/quote_manual_line.html',{
       'nav':'quotations','quote':quote,'line':line,'values':values,
       'disciplines':DISCIPLINES,'issue':issue},status=400 if issue else 200)
