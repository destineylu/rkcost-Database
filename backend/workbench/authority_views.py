"""HTML authority review. Signed form baselines never replace live service checks."""
import uuid
from pathlib import PurePosixPath

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core import signing
from django.contrib.auth import get_user_model
from django.core.paginator import Paginator
from django.shortcuts import render, redirect
from django.views.decorators.http import require_GET, require_http_methods

from backend.core.models import ContractVersion, SourceOccurrence, Evidence
from backend.core.validation import canonical_digest
from backend.catalog.authority import checked_version, readable, history, version_sources, proof_manifest, save_authority
from backend.catalog.authority_schema import SCHEMA, FIELDS, IDENTITY_FIELDS, confirmation_blockers
from backend.catalog.policy import fresh_actor, has_review_grants, required_occurrences
from backend.catalog.linking import current_link
from backend.ingestion.access import open_evidence
from backend.ingestion.parsers import REJECTED_VERSIONS
from backend.ingestion.storage import IngestionError
from .views import storage, unavailable
from .services import evidence_projection, evidence_order, visible_rows
from .labels import ROLES, issue_label

LABELS = dict(zip(FIELDS, ['合同身份','业务编号','签署 / 执行依据','适用范围','计价模式','有效期起','有效期止','税口径','供料口径']))
HINTS = {'pricing_mode':'适用性确认使用 unit_rate（单价）、lump_sum（总价）或 framework_unit_rate（框架单价）。',
    'tax_basis':'适用性确认使用 included（含税）或 excluded（不含税）。',
    'supply_mode':'适用性确认使用 contractor_supplied（施工方供料）、owner_supplied（甲供）或 mixed（混合）。',
    'validity_from':'确认时使用 YYYY-MM-DD；没有依据请留空。','validity_to':'确认时使用 YYYY-MM-DD；没有依据请留空。'}
SALT = 'workbench-authority-baseline-v2'
OPTIONS={'pricing_mode':[('unit_rate','单价'),('lump_sum','总价'),('framework_unit_rate','框架单价')],
    'tax_basis':[('included','含税'),('excluded','不含税')],
    'supply_mode':[('contractor_supplied','施工方供料'),('owner_supplied','甲供'),('mixed','混合供料')]}
for field in OPTIONS:HINTS[field]='按原文核对口径。未知或未归类观察可以保存候选，不能确认适用性。'

def permissions(actor):
    actor=fresh_actor(actor)
    return {'can_propose':bool(actor and actor.has_perm('core.propose_contract_authority')),
        'can_confirm':bool(actor and all(actor.has_perm(p) for p in ['core.confirm_contract_authority','core.add_catalogchange','core.confirm_catalog_link']))}

def load(actor,version_id):
    version=ContractVersion.objects.select_related('cluster','primary_evidence__occurrence__asset').filter(pk=version_id).first()
    if not version or not readable(actor,version):raise IngestionError('authority_unavailable')
    return checked_version(version)

def state(version):
    return '适用性已确认' if version.applicability_confirmed else '仅身份已确认' if version.authority_state=='confirmed' else '待核候选'

def receipt(version):
    content=version.snapshot.get('content',{})
    actor=get_user_model().objects.filter(pk=content.get('actor_id')).first() if content.get('actor_id') else None
    return {'actor':actor.username if actor else '旧候选导入','reason':content.get('request',{}).get('reason','旧候选，尚未人工确认'),
        'operation':{'candidate':'保存待核候选','identity':'确认身份','applicability':'确认适用性'}.get(content.get('request',{}).get('operation'),'候选导入')}

def observations(version):
    return version.snapshot['content']['request']['observations'] if version.snapshot.get('schema')==SCHEMA else {f:{'value':None,'evidence_id':None,'reason':None} for f in FIELDS}

def issues(version):
    return version.snapshot['content']['remaining_issues'] if version.snapshot.get('schema')==SCHEMA else version.snapshot.get('blockers',[])

def error_message(code):
    field=code.rsplit(':',1)[-1]
    if code.startswith('authority_observation_required:'):return LABELS.get(field,field)+'缺少原文观察；不能确认，请补证或保存待核候选。'
    if code.startswith('authority_unsupported_basis:'):return LABELS.get(field,field)+'尚未归入支持的口径；请按提示核实，不能自动换算。'
    if code.startswith('authority_unresolved:'):return '未决项尚未处理：'+issue_label(field)+'。请填写处理理由并引用具体依据。'
    return {'authority_stale_version':'页面已陈旧：已有后续合同版本。本次没有保存，输入已保留；请打开最新版本重新核对。',
        'authority_stale_association':'资料归属已变化。本次没有保存，输入已保留；请刷新后重新核对归属。',
        'authority_proof_changed':'原文或解析依据已变化，本次没有保存。请重新打开资料核对。',
        'authority_idempotency_conflict':'同一次提交的内容发生变化，本次没有保存；请从最新版本重新进入。',
        'authority_invalid_request':'没有保存：请核对所选资料、字段依据、逐项理由和本次操作说明。',
        'authority_validity_pair_required':'有效期需有明确依据、采用 YYYY-MM-DD，且结束日期不早于开始日期。',
        'authority_snapshot_corrupt':'版本校验失败，请保留现状并联系维护者。',
        'authority_busy':'资料正在被其他操作更新，请稍后重试本次提交。',
        'authority_unreviewed_ocr':'未复核的 OCR 不能作为确认依据；请补充已核实的具体原文。',
        'authority_incomplete_extraction':'解析尚未完整，只能保存候选，不能确认。',
        'authority_review_capacity':'当前表单最多支持20份来源。这个合同包超出范围，不能截断来源继续确认；请先核对合同包边界。只读详情仍可查看。',
        'authority_form_changed':'表单基线无效或已过期，请从最新版本重新进入。'}.get(code,'没有保存：依据、权限或资料完整性检查未通过。请重新核对。')

def failure(request,error):
    if error.code in ['authority_unavailable','evidence_unavailable']:return unavailable(request)
    status=503 if error.code in ['authority_snapshot_corrupt','authority_busy'] else 400
    return render(request,'workbench/error.html',{'message':error_message(error.code)},status=status)

@require_GET
@login_required
def index(request):
    rows=[];seen=set()
    try:
        for version in ContractVersion.objects.select_related('primary_evidence__occurrence__asset','cluster').order_by('cluster__key','-version'):
            if version.cluster_id in seen or not readable(request.user,version):continue
            checked_version(version);seen.add(version.cluster_id)
            rows.append({'version':version,'state':state(version),'issues':len(issues(version)),
                'unknown':sum(v['value'] is None for v in observations(version).values())})
    except IngestionError as error:return failure(request,error)
    return render(request,'workbench/authorities.html',{'rows':rows,'nav':'authority'})

def detail_context(actor,version):
    versions=history(actor,version.cluster_id)
    latest=versions[0]
    op=version.snapshot['content']['request']['operation'] if version.snapshot.get('schema')==SCHEMA else 'candidate'
    fields=[];verified=set();source_proofs={}
    for source in version.snapshot.get('content',{}).get('sources',[]):
        source_proofs[source['occurrence_id']]=[]
        for manifest in source['proofs']:
            proof=Evidence.objects.select_related('occurrence__asset').filter(pk=manifest['evidence_id']).first()
            if not proof or canonical_digest(manifest)!=canonical_digest(proof_manifest(proof)):
                raise IngestionError('authority_proof_changed')
            if proof.occurrence_id not in verified:
                with open_evidence(proof.id,user=fresh_actor(actor),storage=storage()):pass
                verified.add(proof.occurrence_id)
            source_proofs[source['occurrence_id']].append(evidence_projection(proof))
    for field,value in observations(version).items():
        proof=None
        if value['evidence_id']:
            proof=Evidence.objects.select_related('occurrence__asset').filter(pk=value['evidence_id']).first()
            if not proof:raise IngestionError('authority_snapshot_corrupt')
            manifests=[p for s in version.snapshot.get('content',{}).get('sources',[]) for p in s['proofs'] if p['evidence_id']==str(proof.id)]
            if manifests and canonical_digest(manifests[0])!=canonical_digest(proof_manifest(proof)):
                raise IngestionError('authority_proof_changed')
            if proof.occurrence_id not in verified:
                with open_evidence(proof.id,user=fresh_actor(actor),storage=storage()):pass
                verified.add(proof.occurrence_id)
        confirmed=op=='applicability' or op=='identity' and field in IDENTITY_FIELDS
        fields.append({'label':LABELS[field],**value,'display_value':dict(OPTIONS.get(field,[])).get(value['value'],value['value']),
            'state':'未知' if value['value'] is None else '已核观察' if confirmed else '待核观察',
            'proof':evidence_projection(proof) if proof else None})
    sources=[]
    for source in SourceOccurrence.objects.filter(pk__in=version_sources(version)).select_related('asset').order_by('registry_id'):
        head=current_link(source.id)
        sources.append({'source':source,'filename':PurePosixPath(source.original_path.replace('\\','/')).name,
            'proofs':source_proofs.get(str(source.id),[evidence_projection(version.primary_evidence)] if version.primary_evidence and version.primary_evidence.occurrence_id==source.id else []),
            'binding':'精确绑定本版本' if head and head.contract_id==version.id and head.state=='confirmed' else '未精确确认到本版本'})
    access=permissions(actor)
    review_sources=set(version_sources(version))
    for source in sources:
        head=current_link(source['source'].id)
        if head:review_sources|=required_occurrences(head.occurrence,head.contract,head.cluster,head.evidence_ids)
    return {'version':version,'state':state(version),'fields':fields,'sources':sources,
        'versions':[{'version':v,'state':state(v),**receipt(v)} for v in versions],'latest':latest,'current':latest.id==version.id,
        'remaining':[issue_label(i) for i in issues(version)],'can_edit':any(access.values()) and has_review_grants(fresh_actor(actor),review_sources),
        'snapshot_sha':version.snapshot.get('sha256','旧候选格式，尚未建立权威快照'),'nav':'authority'}

@require_GET
@login_required
def detail(request,version_id):
    try:context=detail_context(request.user,load(request.user,version_id))
    except IngestionError as error:return failure(request,error)
    return render(request,'workbench/authority_detail.html',context)

def form_baseline(actor,version):
    ids=version_sources(version)|{r.occurrence_id for r in visible_rows(actor) if r.cluster_id==version.cluster_id}
    if len(ids)>20:raise IngestionError('authority_review_capacity')
    sources=[];proofs=[]
    for source in SourceOccurrence.objects.filter(pk__in=ids).select_related('asset').order_by('registry_id'):
        head=current_link(source.id)
        if head and not has_review_grants(fresh_actor(actor),required_occurrences(head.occurrence,head.contract,head.cluster,head.evidence_ids)):
            raise IngestionError('authority_unavailable')
        anchor=Evidence.objects.filter(occurrence=source).first()
        if not anchor:raise IngestionError('authority_unavailable')
        with open_evidence(anchor.id,user=fresh_actor(actor),storage=storage()):pass
        own=sorted(Evidence.objects.filter(occurrence=source).exclude(extraction_version__in=REJECTED_VERSIONS).select_related('occurrence__asset'),key=evidence_order)
        own=[p for p in own if p.locator['kind']!='file']
        sources.append({'occurrence_id':str(source.id),'expected_revision_id':str(head.id) if head else None,
            'revision_label':'R'+str(head.revision) if head else '无',
            'relation_kind':head.relation_kind if head else 'contract_text','issues':head.reasoning.get('blockers',[]) if head else [],
            'label':source.registry_id+' · '+PurePosixPath(source.original_path.replace('\\','/')).name,
            'binding':'本合同包' if head and head.cluster_id==version.cluster_id else '归属尚未确认'})
        # Sign the complete choice set without embedding all source text in the form.
        proofs.extend({'id':str(p.id),'occurrence_id':str(source.id),'sha256':canonical_digest(proof_manifest(p)),
            'label':source.registry_id+' · '+evidence_projection(p)['position'],
            'position':evidence_projection(p)['position']} for p in own)
    return {'version_id':str(version.id),'actor_id':str(fresh_actor(actor).pk),'key':str(uuid.uuid4()),'sources':sources,'proofs':proofs,'issues':issues(version)}

def initial_form(version,baseline):
    old=version.snapshot['content']['request'] if version.snapshot.get('schema')==SCHEMA else {}
    data={'baseline':signing.dumps(baseline,salt=SALT,compress=True),'primary_evidence_id':str(version.primary_evidence_id),
        'reason':'','unresolved':'\n'.join(baseline['issues'])}
    for field,value in observations(version).items():
        for part in ['value','evidence_id','reason']:data[field+'_'+part]=value[part] or ''
    selected={s['occurrence_id']:s for s in old.get('sources',[])}
    for source in baseline['sources']:
        sid=source['occurrence_id'];data['source_'+sid]='on' if sid in selected or not old else ''
        data['role_'+sid]=selected.get(sid,source)['relation_kind']
    prior_proofs={p for s in old.get('sources',[]) for p in s['evidence_ids']} or {str(version.primary_evidence_id)}
    for proof in baseline['proofs']:data['proof_'+proof['id']]='on' if proof['id'] in prior_proofs else ''
    return data

def resolutions(data,prefix,issue_ids):
    return {i:{'reason':data.get(prefix+i+'_reason',''),'evidence_id':data.get(prefix+i+'_proof','')}
        for i in issue_ids if data.get(prefix+i+'_reason','') or data.get(prefix+i+'_proof','')}

def payload_from_form(data,baseline):
    obs={}
    for field in FIELDS:
        value=data.get(field+'_value','')
        if value=='__raw__':value=data.get(field+'_raw_value','')
        obs[field]={'value':value or None,'evidence_id':data.get(field+'_evidence_id','') or None if value else None,
            'reason':data.get(field+'_reason','') or None if value else None}
    unresolved=data.get('unresolved','').splitlines()
    resolved=resolutions(data,'issue_',sorted(set(baseline['issues'])|set(unresolved)))
    proof_map={p['id']:p for p in baseline['proofs']}
    selected_proofs={o['evidence_id'] for o in obs.values() if o['evidence_id']}|{r['evidence_id'] for r in resolved.values()}|{data.get('primary_evidence_id','')}|{p for p in proof_map if data.get('proof_'+p)}
    sources=[]
    for source in baseline['sources']:
        sid=source['occurrence_id']
        if not data.get('source_'+sid):continue
        local=resolutions(data,'source_issue_'+sid+'_',source['issues'])
        selected_proofs|={r['evidence_id'] for r in local.values()}
        sources.append({'occurrence_id':sid,'expected_revision_id':source['expected_revision_id'],
            'relation_kind':data.get('role_'+sid,''),'resolutions':local})
    if selected_proofs-set(proof_map):raise IngestionError('authority_invalid_request')
    for source in sources:
        own=sorted(p for p in selected_proofs if proof_map[p]['occurrence_id']==source['occurrence_id'])
        source.update(evidence_ids=own,evidence_sha256={p:proof_map[p]['sha256'] for p in own})
    return {'expected_version_id':baseline['version_id'],'operation':data.get('operation','candidate'),
        'primary_evidence_id':data.get('primary_evidence_id',''),'observations':obs,'sources':sources,
        'unresolved':unresolved,'resolutions':resolved,'reason':data.get('reason',''),'idempotency_key':baseline['key']}

def retained_proofs(data,baseline):
    """Include checkbox selections and field/issue references, even off-page."""
    ids={p['id'] for p in baseline['proofs'] if data.get('proof_'+p['id'])}
    ids|={data.get('primary_evidence_id','')}
    ids|={value for key,value in data.items() if key.endswith('_evidence_id') or key.endswith('_proof')}
    return ids-{''}

def evidence_picker(baseline,data):
    """A bounded projection; the full signed membership remains server-validated."""
    selected=retained_proofs(data,baseline)
    loaded={str(p.id):p for p in Evidence.objects.filter(pk__in=[p['id'] for p in baseline['proofs']]).select_related('occurrence__asset')}
    projected=[]
    for manifest in baseline['proofs']:
        proof=loaded.get(manifest['id'])
        available=bool(proof and canonical_digest(proof_manifest(proof))==manifest['sha256'])
        projected.append({**manifest,'selected':manifest['id'] in selected,'available':available,
            'text':proof.raw_text if available else '',
            'method':proof.extraction_method if available else '',
            'version':proof.extraction_version if available else '',
            'state':proof.raw_observation.get('extraction_state','未知') if available else '依据已变化，请重新核对',
            'source_sha256':proof.occurrence.asset.sha256 if available else ''})
    source=data.get('proof_source','');position=data.get('proof_position','').strip().casefold();query=data.get('proof_q','').strip().casefold()
    matches=[p for p in projected if (not source or p['occurrence_id']==source)
        and (not position or position in p['position'].casefold()) and (not query or query in p['text'].casefold())]
    page=Paginator(matches,25).get_page(data.get('proof_page','1'))
    retained=[p for p in projected if p['selected']]
    visible_ids={p['id'] for p in page}|{p['id'] for p in retained}
    return {'page':page,'retained':retained,'choices':[p for p in projected if p['id'] in visible_ids],
        'total':len(projected),'hidden':len(projected)-len(visible_ids)}

def check_picker_baseline(actor,version,baseline):
    """Browsing never writes; stale state cannot silently refresh a pending judgment."""
    current=form_baseline(actor,version)
    if ContractVersion.objects.filter(cluster=version.cluster).order_by('-version').first().id!=version.id:
        raise IngestionError('authority_stale_version')
    if {s['occurrence_id']:s['expected_revision_id'] for s in baseline['sources']}!={s['occurrence_id']:s['expected_revision_id'] for s in current['sources']}:
        raise IngestionError('authority_stale_association')
    if baseline['proofs']!=current['proofs']:raise IngestionError('authority_proof_changed')

def form_context(version,baseline,data,access,error=None):
    picker=evidence_picker(baseline,data)
    fields=[]
    for f in FIELDS:
        value=data.get(f+'_value','');options=OPTIONS.get(f,[])
        raw=value=='__raw__' or bool(options and value and value not in dict(options))
        fields.append({'key':f,'label':LABELS[f],'value':'__raw__' if raw else value,
            'raw_value':data.get(f+'_raw_value',value if raw and value!='__raw__' else ''),'options':options,
            'proof':data.get(f+'_evidence_id',''),'reason':data.get(f+'_reason',''),
            'hint':HINTS.get(f,'留空表示未知；已填写的观察必须选具体原文并说明理由。')})
    rows=[]
    for source in baseline['sources']:
        sid=source['occurrence_id'];source=dict(source)
        source.update(selected=bool(data.get('source_'+sid)),role=data.get('role_'+sid,''))
        source['resolutions']=[{'key':'source_issue_'+sid+'_'+i,'label':issue_label(i),'reason':data.get('source_issue_'+sid+'_'+i+'_reason',''),
            'proof':data.get('source_issue_'+sid+'_'+i+'_proof','')} for i in source['issues']]
        source['proofs']=[p for p in picker['retained'] if p['occurrence_id']==sid]
        source['proof_count']=sum(p['occurrence_id']==sid for p in baseline['proofs'])
        rows.append(source)
    unresolved=data.get('unresolved','').splitlines()
    issue_rows=[{'key':'issue_'+i,'label':issue_label(i),'reason':data.get('issue_'+i+'_reason',''),'proof':data.get('issue_'+i+'_proof','')}
        for i in sorted(set(baseline['issues'])|set(unresolved))]
    latest=ContractVersion.objects.filter(cluster=version.cluster).order_by('-version').first()
    try:
        preview=payload_from_form(data,baseline);preview['operation']='applicability'
        blockers=[error_message(c) for c in confirmation_blockers(preview,baseline['issues'])]
        blockers += ['所选资料仍有未决项：'+issue_label(i) for s in preview['sources'] for i in next(r['issues'] for r in baseline['sources'] if r['occurrence_id']==s['occurrence_id']) if i not in s['resolutions']]
    except IngestionError:blockers=['当前字段依据尚未完整选择，请先核对来源与证据。']
    return {'version':version,'latest':latest,'fields':fields,'sources':rows,'proofs':picker['choices'],'issues':issue_rows,
        'picker':picker,
        'form':data,'roles':[(k,v) for k,v in ROLES.items() if k in ['contract_text','quote_attachment','pricing_explanation','technical_requirement','boq_detail','summary_attachment']],
        'applicability_blockers':blockers,'error':error_message(error.code) if error else '',**access,'nav':'authority'}

@require_http_methods(['GET','POST'])
@login_required
def review(request,version_id):
    baseline=None;data=None;access=permissions(request.user)
    try:
        version=load(request.user,version_id)
        if not any(access.values()) or not has_review_grants(fresh_actor(request.user),version_sources(version)):
            raise IngestionError('authority_unavailable')
        if request.method=='POST':
            try:baseline=signing.loads(request.POST.get('baseline',''),salt=SALT,max_age=86400)
            except signing.BadSignature:raise IngestionError('authority_form_changed') from None
            if baseline.get('version_id')!=str(version.id) or baseline.get('actor_id')!=str(fresh_actor(request.user).pk):raise IngestionError('authority_form_changed')
            data=request.POST.dict()
            if data.get('operation')=='candidate' and not access['can_propose'] or data.get('operation') in ['identity','applicability'] and not access['can_confirm']:
                raise IngestionError('authority_unavailable')
            # Re-check all displayed evidence/context before rendering an error, too.
            for source in baseline['sources']:
                sid=source['occurrence_id'];head=current_link(sid)
                if not has_review_grants(fresh_actor(request.user),{uuid.UUID(sid)}):raise IngestionError('authority_unavailable')
                if head and not has_review_grants(fresh_actor(request.user),required_occurrences(head.occurrence,head.contract,head.cluster,head.evidence_ids)):
                    raise IngestionError('authority_unavailable')
            if 'picker_action' in data:
                check_picker_baseline(request.user,version,baseline)
                if retained_proofs(data,baseline)-{p['id'] for p in baseline['proofs']}:
                    raise IngestionError('authority_invalid_request')
                action=data['picker_action']
                try:page=max(1,int(data.get('proof_page','1')))
                except ValueError:page=1
                if action=='clear':
                    for key in ['proof_source','proof_position','proof_q']:data[key]=''
                data['proof_page']=str(page+1 if action=='next' else max(1,page-1) if action=='previous' else page if action=='apply' else 1)
                context=form_context(version,baseline,data,access)
                data['proof_page']=str(context['picker']['page'].number)
                return render(request,'workbench/authority_review.html',context)
            payload=payload_from_form(data,baseline)
            version=save_authority(actor=request.user,cluster_id=version.cluster_id,payload=payload,storage=storage())
            messages.success(request,'新版本已保存：'+state(version)+'。未批准任何价格。')
            return redirect('workbench:authority_detail',version_id=version.id)
        baseline=form_baseline(request.user,version);data=initial_form(version,baseline)
    except IngestionError as error:
        if baseline is None or data is None or error.code in ['authority_unavailable','evidence_unavailable']:
            return failure(request,error)
        status=409 if error.code in ['authority_stale_version','authority_stale_association','authority_idempotency_conflict','authority_proof_changed'] else 503 if error.code in ['authority_busy','authority_snapshot_corrupt'] else 400
        return render(request,'workbench/authority_review.html',form_context(version,baseline,data,access,error),status=status)
    return render(request,'workbench/authority_review.html',form_context(version,baseline,data,access))
