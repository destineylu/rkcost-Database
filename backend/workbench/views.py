import json
import uuid
from pathlib import Path
from django.conf import settings
from django.contrib import messages
from django.contrib.auth import login,logout
from django.contrib.auth.decorators import login_required
from django.contrib.auth.forms import AuthenticationForm
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.http import FileResponse,Http404,HttpResponse,JsonResponse
from django.shortcuts import redirect,render
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from urllib.parse import unquote
from django.views.decorators.http import require_GET,require_POST,require_http_methods
from backend.core.models import Evidence,DocumentLinkRevision,can_view_evidence
from backend.catalog.policy import fresh_actor,required_occurrences,has_review_grants
from backend.catalog.linking import current_link
from backend.ingestion.storage import IngestionError,LocalStorage
from backend.ingestion.access import open_evidence
from backend.ingestion.ocr_adapter import DerivedStore,render_page,open_preview
from .services import authorized_revision,visible_rows,projection,evidence_projection,evidence_order,review_targets,execute_change,execute_undo
from .services import contract_navigation
from .labels import STATES,ROLES,FIELDS,OPERATIONS,ERRORS


def storage():return LocalStorage(settings.WORKBENCH_ROOT/'evidence')
def image_store():return DerivedStore(settings.WORKBENCH_ROOT/'ocr-images')
def unavailable(request):return render(request,'workbench/error.html',{'message':'资料不存在或当前账号没有访问权限。'},status=404)

def _local_login_destination(request):
    """Allow only a same-site absolute path, never an external next redirect."""
    destination=(request.POST.get('next') if request.method=='POST' else request.GET.get('next')) or ''
    if not isinstance(destination,str) or len(destination)>2048:
        return None
    decoded=destination
    for _ in range(4):
        decoded=unquote(decoded)
        if not decoded.startswith('/') or decoded.startswith('//'):
            return None
        if chr(92) in decoded or any(ord(ch)<32 for ch in decoded):
            return None
    if (not destination.startswith('/') or destination.startswith('//')
            or not url_has_allowed_host_and_scheme(destination,
                 allowed_hosts={request.get_host()},require_https=request.is_secure())):
        return None
    if destination.split('?',1)[0].split('#',1)[0] in ('/login/','/logout/'):
        return None
    return destination

@require_http_methods(['GET','POST'])
def sign_in(request):
    destination=_local_login_destination(request)
    if request.user.is_authenticated:return redirect(destination or 'workbench:home')
    form=AuthenticationForm(request,data=request.POST if request.method=='POST' else None)
    limited=False
    if request.method=='POST':
        key='login-attempts:'+request.META.get('REMOTE_ADDR','unknown')
        count=cache.get(key,0)
        if count>=10:limited=True
        elif form.is_valid():
            cache.delete(key);login(request,form.get_user())
            identity = getattr(request, 'cloudflare_access_identity', None)
            if identity:
                from .nas_middleware import PublicAccessSessionBinding
                request.session[PublicAccessSessionBinding.session_key] = identity
            return redirect(destination or 'workbench:home')
        else:cache.set(key,count+1,300)
    return render(request,'workbench/login.html',{'form':form,'limited':limited,
                                                  'next_path':destination or ''},status=429 if limited else 200)

@require_POST
@login_required
def sign_out(request):
    logout(request);return redirect('workbench:login')

@require_GET
@login_required
def home(request):
    if any(request.GET.get(key) for key in ('q','case','state','page')):
        return catalog(request)
    from . import home_data as data
    user=request.user
    show_sim=request.GET.get('sim')=='1'
    actor=fresh_actor(user)
    authorized_total=len(visible_rows(actor))
    todos=data.my_todos(user,include_simulated=show_sim)
    sim=data.simulated_counts(user)
    return render(request,'workbench/home.html',{'nav':'home','quotes':data.recent_quotes(user),'reports':data.recent_reports(user),
        'authorized_total':authorized_total,'todos':todos,'reviewer_first':data.is_reviewer(user),'status':data.data_status(),'sim':sim,'show_sim':show_sim,
        'can_price':user.has_perm('core.view_nativeexcelpricecandidate'),'can_framework':user.has_perm('core.view_business_settlement'),
        'can_status':user.has_perm('core.view_nativeexcelpricecandidate') or user.has_perm('core.view_business_settlement')})

@require_GET
@login_required
def catalog(request):
    actor=fresh_actor(request.user);rows=visible_rows(actor)
    cases=sorted({(r.cluster.key,r.cluster.name) for r in rows if r.cluster_id})
    filters={'q':request.GET.get('q','')[:100],'case':request.GET.get('case',''),'state':request.GET.get('state','')}
    projections=[projection(r) for r in rows]
    stats={'total':len(rows),'pending':sum(r.state in ['candidate','unknown'] for r in rows),
        'blocked':sum(r.state=='conflicted' for r in rows),'confirmed':sum(r.state=='confirmed' for r in rows)}
    if filters['q']:
        q=filters['q'].casefold();projections=[p for p in projections if q in (p['source_id']+' '+p['filename']+' '+p['case']).casefold()]
    if filters['case']:projections=[p for p in projections if p['case_key']==filters['case']]
    if filters['state']:projections=[p for p in projections if p['state']==filters['state']]
    page=Paginator(projections,10).get_page(request.GET.get('page'))
    parameters=request.GET.copy();parameters.pop('page',None)
    return render(request,'workbench/catalog.html',{'page':page,'stats':stats,'cases':cases,'states':STATES.items(),
        'filters':filters,'page_query':parameters.urlencode(),'can_edit':bool(actor and actor.has_perm('core.add_catalogchange')),
        'targets':review_targets(actor),'idempotency_key':str(uuid.uuid4()),'nav':'catalog'})

@require_GET
@login_required
def detail(request,revision_id):
    try:row=authorized_revision(request.user,revision_id)
    except IngestionError:return unavailable(request)
    actor=fresh_actor(request.user)
    from backend.ingestion.parsers import REJECTED_VERSIONS
    own=sorted(Evidence.objects.filter(occurrence_id=row.occurrence_id).exclude(extraction_version__in=REJECTED_VERSIONS).select_related('occurrence__asset'),key=evidence_order)
    if not own:return unavailable(request)
    related=list(Evidence.objects.filter(pk__in=row.evidence_ids).exclude(occurrence_id=row.occurrence_id).select_related('occurrence__asset'))
    selected=request.GET.get('evidence','');selected_proof=next((p for p in own+related if str(p.id)==selected),None) or (next((p for p in own if p.locator['kind']!='file'),None) or own[0])
    observations=[{'field':o.get('basis','日期观察') if o['field']=='date_mention' else FIELDS.get(o['field'],o['field']),'value':o.get('value_raw'),'evidence_id':o['evidence_id'],
        'role':o.get('basis','')} for o in row.reasoning.get('observations',[]) if str(o.get('evidence_id')) in row.evidence_ids]
    can_edit=bool(actor and actor.has_perm('core.add_catalogchange') and has_review_grants(actor,required_occurrences(row.occurrence,row.contract,row.cluster,row.evidence_ids)))
    return render(request,'workbench/detail.html',{'row':projection(row),'observations':observations,
        'contract_navigation':contract_navigation(actor,row.contract_id),
        'own_proofs':[evidence_projection(p) for p in own],'related_proofs':[evidence_projection(p) for p in related],
        'selected_proof':evidence_projection(selected_proof),'can_edit':can_edit,
        'can_confirm':bool(can_edit and actor.has_perm('core.confirm_catalog_link')),
        'current':current_link(row.occurrence_id).id==row.id,'roles':ROLES.items(),'targets':review_targets(actor),
        'idempotency_key':str(uuid.uuid4()),'nav':'catalog'})

@require_GET
@login_required
def evidence(request,evidence_id):
    try:
        proof=Evidence.objects.select_related('occurrence__asset').get(pk=evidence_id)
        if not can_view_evidence(fresh_actor(request.user),proof):raise IngestionError('evidence_unavailable')
        with open_evidence(proof.id,user=fresh_actor(request.user),storage=storage()):pass
    except (Evidence.DoesNotExist,IngestionError):return unavailable(request)
    from .evidence_context import measurement_context
    return render(request,'workbench/evidence.html',{'proof':evidence_projection(proof),'measurement':measurement_context(proof),'nav':'catalog'})

@require_GET
@login_required
def download(request,evidence_id):
    try:
        proof=Evidence.objects.select_related('occurrence__asset').get(pk=evidence_id)
        stream=open_evidence(evidence_id,user=fresh_actor(request.user),storage=storage())
    except (Evidence.DoesNotExist,IngestionError):return unavailable(request)
    # User filenames/absolute paths never become download routing instructions.
    return FileResponse(stream,as_attachment=True,filename='source-'+proof.occurrence.registry_id+proof.occurrence.asset.extension,
        content_type='application/octet-stream')

@require_GET
@login_required
def page_image(request,evidence_id):
    try:
        proof=Evidence.objects.select_related('occurrence__asset').get(pk=evidence_id)
        if proof.occurrence.asset.extension!='.pdf':raise IngestionError('evidence_unavailable')
        page=int(request.GET.get('page',proof.locator.get('page',1)))
        if not 1<=page<=200:raise IngestionError('invalid_pdf_page')
        with open_evidence(proof.id,user=fresh_actor(request.user),storage=storage()) as stream:
            image=render_page(stream,page,image_store())
        return FileResponse(image_store().open(image).open('rb'),content_type='image/png')
    except (Evidence.DoesNotExist,IngestionError,ValueError):return unavailable(request)

@require_GET
@login_required
def row_image(request,evidence_id):
    try:stream=open_preview(evidence_id,user=fresh_actor(request.user),store=image_store())
    except IngestionError:return unavailable(request)
    return FileResponse(stream,content_type='image/png')

def action_error(request,error):
    code=error.code if isinstance(error,IngestionError) else 'catalog_invalid_request'
    if code=='catalog_unavailable':return unavailable(request)
    message=ERRORS.get(code,'没有保存：请核对输入、资料权限及每个待处理项的理由和具体证据。')
    return render(request,'workbench/error.html',{'message':message},status=409 if code in ERRORS else 422)

@require_POST
@login_required
def change(request):
    try:
        if request.content_type=='application/json':payload=json.loads(request.body)
        else:
            ids=request.POST.getlist('revision_ids');op=request.POST.get('operation','relink')
            target=request.POST.get('target_id','')
            payload={'revision_ids':ids,'operation':op,'reason':request.POST.get('reason',''),
                'idempotency_key':request.POST.get('idempotency_key'),
                'target_ids':[request.POST.get('target_for_'+rid,'') for rid in ids] if op=='split' else [target]*len(ids)}
            if request.POST.get('relation_kind'):payload['relation_kinds']=[request.POST['relation_kind']]*len(ids)
            if op=='confirm':
                resolutions={}
                for rid in ids:
                    row=authorized_revision(request.user,rid)
                    resolutions[rid]={issue:{'reason':request.POST.get('resolve_reason_'+issue,''),
                        'evidence_id':request.POST.get('resolve_proof_'+issue,'')} for issue in row.reasoning.get('blockers',[])}
                payload['resolutions']=resolutions
        result=execute_change(request.user,payload)
    except (IngestionError,ValidationError) as error:return action_error(request,error)
    except (json.JSONDecodeError,UnicodeDecodeError,TypeError):return action_error(request,IngestionError('catalog_invalid_request'))
    if request.content_type=='application/json':return JsonResponse({'change_id':str(result.id),'revisions':list(result.revisions.values_list('id',flat=True))})
    messages.success(request,'关联操作已保存。合同权威和价格批准状态未改变。')
    if result.revisions.count()==1:return redirect('workbench:detail',revision_id=result.revisions.get().id)
    return redirect('workbench:catalog')

@require_GET
@login_required
def history(request):
    rows=[];undoable={};actor=fresh_actor(request.user)
    for revision in DocumentLinkRevision.objects.select_related('occurrence__asset','contract__primary_evidence','cluster','change__actor').order_by('-created_at'):
        try:authorized_revision(request.user,revision.id)
        except IngestionError:continue
        if revision.change_id not in undoable:
            allowed=bool(actor and actor.has_perm('core.add_catalogchange') and revision.change.operation not in ['propose','undo'])
            for member in revision.change.revisions.select_related('contract__primary_evidence','occurrence','cluster'):
                try:authorized_revision(actor,member.id)
                except IngestionError:allowed=False;break
                if current_link(member.occurrence_id).id!=member.id or not has_review_grants(actor,required_occurrences(member.occurrence,member.contract,member.cluster,member.evidence_ids)):
                    allowed=False;break
            undoable[revision.change_id]=allowed
        p=projection(revision)
        p.update(operation=OPERATIONS[revision.change.operation],actor=revision.change.actor.username,
            reason=revision.change.reason,change_id=str(revision.change_id),can_undo=undoable[revision.change_id])
        rows.append(p)
    page=Paginator(rows,20).get_page(request.GET.get('page'))
    return render(request,'workbench/history.html',{'page':page,'nav':'history','idempotency_key':str(uuid.uuid4()),
        'can_edit':bool(fresh_actor(request.user) and fresh_actor(request.user).has_perm('core.add_catalogchange'))})

@require_POST
@login_required
def undo(request,change_id):
    try:execute_undo(request.user,change_id,reason=request.POST.get('reason',''),idempotency_key=request.POST.get('idempotency_key'))
    except (IngestionError,ValidationError) as error:return action_error(request,error)
    messages.success(request,'操作已撤回，旧记录仍保留在历史中。');return redirect('workbench:history')

@require_GET
@login_required
def help_page(request):return render(request,'workbench/help.html',{'nav':'help'})

@require_GET
def stylesheet(request):
    return FileResponse((Path(__file__).parent/'static/workbench/workbench.css').open('rb'),content_type='text/css')


@require_GET
def app_javascript(request):
    return FileResponse((Path(__file__).parent/'static/workbench/app.js').open('rb'),content_type='text/javascript')
