"""Contract-level native Excel adapter to the EXISTING Registry approval objects.

No machine candidate is edited. Submission, two human reviews and independent
publication are separate explicit actions and use the original publication guards.
"""
from backend.ingestion.source_paths import local_original
import uuid,copy,hashlib
from pathlib import Path
from datetime import date
from decimal import Decimal,localcontext,ROUND_HALF_UP
from django.conf import settings
from django.db import transaction
from django.core.exceptions import ValidationError,PermissionDenied,ObjectDoesNotExist
from backend.core.models import (CaseCluster,ContractVersion,SourceAsset,SourceOccurrence,Evidence,SourceGrant,
    PriceLine,PriceRevision,PricePublication,ReviewDecision,ScopeZone,ContractPriceSubmission,
    NativeExcelSource,NativeExcelPriceCandidate,AuditEvent,publication_blockers)
from backend.core.validation import canonical_digest
from backend.core.publication_policy import fresh_actor,evidence_use_blockers
from backend.catalog.linking import current_link,change_links
from backend.catalog.policy import has_review_grants
from backend.ingestion.storage import LocalStorage,IngestionError
from backend.suppliers.models import SupplierContract,SupplierQuoteSource
from backend.suppliers.services import supplier_scope
from backend.workbench.pdf_formal_publication import UNIT_ALIASES,money

SCHEMA='RONGKE-NATIVE-CONTRACT-RELEASE-v1'
AUTH_SCHEMA='RONGKE-BUSINESS-AUTHORITY-v1'

def actor_for(actor,permission):
    actor=fresh_actor(actor)
    if settings.WORKBENCH_MODE!='registry' or actor is None or actor.username.startswith('system-') or not actor.has_perm(permission) or supplier_scope(actor) is not None:
        raise PermissionDenied('需要有效内部业务账号及权限：'+permission)
    return actor

def text(value,name,minimum=1,maximum=2000):
    if not isinstance(value,str) or not minimum<=len(value.strip())<=maximum:raise ValidationError(name+'需明确填写')
    return value.strip()

def audit(actor,operation,obj,payload,key=None):
    return AuditEvent.objects.create(actor=actor,operation=operation,entity_type=type(obj).__name__,entity_id=obj.pk,
        idempotency_key=key or uuid.uuid4(),payload=payload)

def verified_source(path,sha,actor,*,grant_user_ids=()):
    """Explicit authorized source registration, including explicit grant selection."""
    return register_source(path,sha,actor_for(actor,'core.manage_business_sources'),grant_user_ids=grant_user_ids)

def register_source(path,sha,actor,*,grant_user_ids=()):
    """Store and register one source; callers own the permission decision."""
    path=Path(path);local=local_original(path)
    permitted=[Path(settings.BASE_DIR)/'融科/融科',Path(settings.BASE_DIR)/'融科/融科2025-2026合同成本',Path(settings.WORKBENCH_ROOT)] if hasattr(settings,'BASE_DIR') else [Path(__file__).resolve().parents[2]/'融科/融科',Path(__file__).resolve().parents[2]/'融科/融科2025-2026合同成本',Path(settings.WORKBENCH_ROOT)]
    if not local.is_file() or not any(local.resolve().is_relative_to(p.resolve()) for p in permitted):raise ValidationError('来源必须位于原始资料目录或本工作台上传目录')
    # The stored path string stays the occurrence identity; the bytes come from the verified project copy.
    size=local.stat().st_size;storage=LocalStorage(Path(settings.WORKBENCH_ROOT)/'evidence')
    key,ext=storage.ingest(local.parent,{'path':local.name,'sha256':sha,'bytes':size,'extension':local.suffix.lower()})
    asset=SourceAsset.objects.filter(sha256=sha).first()
    if asset is None:asset=SourceAsset.objects.create(sha256=sha,size_bytes=size,extension=ext,storage_key=key,verified_sha256=sha)
    elif not asset.storage_key:
        asset.storage_key=key;asset.verified_sha256=sha;asset.save()
    elif asset.storage_key!=key or asset.verified_sha256!=sha:raise ValidationError('既有受控来源未通过校验')
    occurrence,_=SourceOccurrence.objects.get_or_create(registry_namespace='business-phase-native-source-v1',registry_id=canonical_digest({'path':str(path),'sha':sha}),defaults={'asset':asset,'original_path':str(path)})
    from django.contrib.auth import get_user_model
    for uid in set(grant_user_ids):
        user=get_user_model().objects.get(pk=uid,is_active=True)
        grant,created=SourceGrant.objects.get_or_create(occurrence=occurrence,user=user,defaults={'can_review':True})
        if not created and (not grant.can_review or grant.revoked_at):raise ValidationError('已有授权失效或仅只读，请通过独立授权管理更正')
        if created:audit(actor,'business.source.explicit_grant',occurrence,{'user_id':user.pk,'can_review':True})
    return occurrence

def confirm_links(actor,contract,proofs,reason):
    entries=[]
    for proof in proofs:
        old=current_link(proof.occurrence_id)
        if old and old.state=='confirmed' and old.contract_id==contract.pk:continue
        if old and not (old.state=='confirmed' and old.contract_id==contract.supersedes_id and old.cluster_id==contract.cluster_id and not old.reasoning.get('blockers')):raise ValidationError('来源已有其他归属或未解问题，须在原关联更正流程处理')
        entries.append({'occurrence_id':str(proof.occurrence_id),'expected_revision_id':str(old.pk) if old else None,'cluster_id':str(contract.cluster_id),
            'contract_id':str(contract.pk),'relation_kind':'boq_detail' if proof.locator['kind']=='excel' else 'contract_text','state':'confirmed',
            'reasoning':{'blockers':[],'resolutions':{},'business_reason':reason},'evidence_ids':[str(proof.pk)]})
    if entries:change_links(entries=entries,actor=actor,operation='confirm',reason=reason,idempotency_key=uuid.uuid4())

@transaction.atomic
def create_contract_authority(actor,ledger,source,*,name,scope,validity_from,validity_to,tax_basis,supply_mode,measurement_basis,
        framework=False,reason,primary_path,primary_sha,primary_locator,grant_user_ids,expected_version=None):
    actor=actor_for(actor,'core.confirm_contract_authority');ledger=SupplierContract.objects.get(pk=ledger.pk)
    if ledger.record_state!='verified' or not ledger.signed_date or not ledger.evidence_reference:raise ValidationError('须先人工确认主合同台账')
    if tax_basis not in ('included','excluded') or supply_mode not in ('contractor_supplied','owner_supplied','mixed'):raise ValidationError('需明确税费与供料口径')
    scope=text(scope,'适用范围',8);measurement_basis=text(measurement_basis,'计量规则',6,100);reason=text(reason,'业务确认依据',8)
    start=date.fromisoformat(validity_from);end=date.fromisoformat(validity_to)
    if end<start:raise ValidationError('协议结束日期早于开始日期')
    if not SupplierQuoteSource.objects.filter(contract=ledger,excel_source_id='NATIVE:'+str(source.pk),confirmation_state='confirmed').exists():raise ValidationError('须先人工确认原生Excel属于该主合同')
    source_occ=verified_source(Path(source.original_root)/source.relative_path,source.source_sha256,actor,grant_user_ids=grant_user_ids)
    primary_occ=source_occ if primary_sha==source.source_sha256 and str(primary_path)==source_occ.original_path else verified_source(primary_path,primary_sha,actor,grant_user_ids=grant_user_ids)
    if not has_review_grants(actor,{source_occ.pk,primary_occ.pk}):raise PermissionDenied('确认人员需要明确的两个来源审核授权')
    from backend.core.validation import locator_contract
    locator_contract(primary_locator)
    if primary_locator['kind']=='file':raise ValidationError('签署依据必须标明段落、页或单元格')
    proof=Evidence.objects.create(occurrence=primary_occ,key='human-authority:'+uuid.uuid4().hex,locator=primary_locator,locator_raw=json_text(primary_locator),
        extraction_method='human_business_confirmation',extraction_version=AUTH_SCHEMA,raw_text=reason,
        raw_observation={'extraction_state':'parsed','actor_id':actor.pk,'signed_contract_ledger':str(ledger.pk),'reason':reason})
    cluster_key='BUSINESS-CONTRACT:'+str(ledger.pk);cluster,_=CaseCluster.objects.get_or_create(key=cluster_key,defaults={'name':name,'kind':'framework' if framework else 'project','identity_status':'confirmed'})
    if cluster.kind!=('framework' if framework else 'project'):raise ValidationError('合同种类与原协议不符，不自动改写')
    old=ContractVersion.objects.filter(cluster=cluster).order_by('-version').first()
    if old and str(old.pk)!=(str(expected_version) if expected_version else ''):raise ValidationError('已有协议版本，需明确选择被补充版本')
    data={'schema':AUTH_SCHEMA,'supplier_contract':str(ledger.pk),'actor_id':actor.pk,'scope':scope,'tax_basis':tax_basis,
        'supply_mode':supply_mode,'measurement_basis':measurement_basis,'reason':reason,'source_id':str(source.pk),
        'authority_evidence_id':str(proof.pk),'validity_from':start.isoformat(),'validity_to':end.isoformat()}
    from backend.suppliers.models import BusinessMasterDecision
    data['simulation_only']=bool(getattr(settings,'BUSINESS_SIMULATION_ONLY',False) or any(d.candidate.payload.get('simulation') is True for d in BusinessMasterDecision.objects.filter(contract=ledger,outcome='confirmed').select_related('candidate')))
    contract=ContractVersion.objects.create(cluster=cluster,supplier_contract=ledger,version=(old.version+1 if old else 1),supersedes=old,
        business_number=ledger.contract_number,name=text(name,'合同名称',1,500),primary_evidence=proof,authority_state='confirmed',
        pricing_mode='framework_unit_rate' if framework else 'unit_rate',validity_from=start,validity_to=end,applicability_confirmed=True,snapshot=data)
    if source_occ.pk!=primary_occ.pk:
        first_row=source.price_rows.first()
        if first_row:source_sheet=first_row.worksheet
        else:
            from scripts.ingest_native_reorganized_excel import iter_workbook
            workbook=iter_workbook(local_original(Path(source.original_root)/source.relative_path))
            try:
                source_sheet,stream,error=next(workbook)
                if error or stream is None:raise ValidationError('来源工作表无法核对，不填写虚构工作表位置')
            finally:workbook.close()
    source_proof=proof if source_occ.pk==primary_occ.pk else Evidence.objects.create(occurrence=source_occ,key='human-association:'+uuid.uuid4().hex,
        locator={'kind':'excel','worksheet':source_sheet,'cell_range':'A1:A1'},locator_raw='人工核查来源归属',
        extraction_method='human_business_confirmation',extraction_version=AUTH_SCHEMA,raw_text=reason,raw_observation={'extraction_state':'parsed','actor_id':actor.pk})
    confirm_links(actor,contract,list({p.occurrence_id:p for p in [proof,source_proof]}.values()),reason)
    from backend.settlement.services import append
    append(actor,'agreement',contract,'active',reason,{'contract_sha256':canonical_digest(contract.snapshot)})
    audit(actor,'business.contract.authority',contract,data)
    return contract

def json_text(value):
    import json
    return json.dumps(value,ensure_ascii=False)

def source_occurrence(actor,contract,source):
    """Unit-rate preview and submission require the same explicit source grant."""
    check_contract(actor,contract,source)
    occurrence=SourceOccurrence.objects.filter(registry_namespace='business-phase-native-source-v1',asset__sha256=source.source_sha256,original_path=str(Path(source.original_root)/source.relative_path)).first()
    if not occurrence or not SourceGrant.objects.filter(occurrence=occurrence,user=actor,can_review=True,revoked_at__isnull=True).exists():raise PermissionDenied('所选原生来源没有审核授权')
    current=current_link(occurrence.pk)
    if not current or current.state!='confirmed' or current.contract_id!=contract.pk:raise ValidationError('来源与当前合同版本的确认关联缺失')
    return occurrence

def source_values(row):
    rate=row.unit_price_raw
    resolution=getattr(row,'technical_resolution',None)
    if resolution:
        if resolution.disposition=='COST_ANALYSIS_NOT_BOQ':raise ValidationError('组成分析行不是主清单')
        if resolution.disposition=='COLUMN_ALIGNED_ARITHMETIC':rate=resolution.verified_rate_raw
    from .native_technical import adapted
    technical,changes=adapted(row)
    qty=technical['quantity'];price=technical['rate'];amount=technical['amount']
    with localcontext() as context:
        context.prec=70;calculated=(qty*price).quantize(Decimal('.01'),rounding=ROUND_HALF_UP)
    if price<=0 or qty<0 or calculated!=amount.quantize(Decimal('.01'),rounding=ROUND_HALF_UP):raise ValidationError('清单金额不一致或数量/价格异常，先核对原件')
    normalized=technical['unit_id']
    if normalized is None:raise ValidationError('计量单位无法进行一对一文字规范化')
    result={'candidate_id':str(row.pk),'name':row.item_name,'specification':row.specification,'unit_raw':row.unit,'unit_id':normalized,
        'quantity':format(qty,'f'),'rate':format(price,'f'),'amount':format(amount,'f'),'row':row.source_row,'sheet':row.worksheet,
        'source_columns':row.source_columns,'row_fingerprint':row.row_fingerprint}
    if changes:result['technical_normalization']={'rule_version':'NATIVE-TECHNICAL-v1','changes':changes,'business_approved':False}
    return result

def check_contract(actor,contract,source=None,review=True,work_date=None):
    from backend.settlement.services import agreement_status
    if agreement_status(contract)!='active':raise ValidationError('协议已暂停或终止，不能新引用、提交、计算或审批；原归档保留')
    if contract.authority_state!='confirmed' or not contract.applicability_confirmed or not contract.supplier_contract_id or contract.supplier_contract.record_state!='verified':raise ValidationError('合同权威、适用性或主台账未确认')
    if ContractVersion.objects.filter(cluster=contract.cluster,version__gt=contract.version).exists():
        from backend.settlement.controls import valid_window
        if review or not valid_window(actor,contract,work_date):raise ValidationError('合同已有新版本；旧版仅可在独立确认的适用窗口按实际工单日期引用')
    if evidence_use_blockers(contract.primary_evidence_id,contract.pk,actor,prefix='authority'):raise PermissionDenied('合同依据失效或未授权')
    if source and not SupplierQuoteSource.objects.filter(contract=contract.supplier_contract,excel_source_id='NATIVE:'+str(source.pk),confirmation_state='confirmed').exists():raise ValidationError('来源归属尚未确认')
    if review and not SourceGrant.objects.filter(user=actor,occurrence=contract.primary_evidence.occurrence,can_review=True,revoked_at__isnull=True).exists():raise PermissionDenied('合同原件审核授权缺失')

@transaction.atomic
def submit_native(actor,contract_id,source_id,*,member_ids,stage,business_date,reason,idempotency_key,checked,source_kind='NATIVE'):
    actor=actor_for(actor,'core.add_pricedraftrevision');reason=text(reason,'提交依据',8)
    if checked is not True:raise ValidationError('须明确核对合同归属、税费口径和所选清单')
    token=uuid.UUID(str(idempotency_key));contract=ContractVersion.objects.select_for_update().get(pk=contract_id);source=NativeExcelSource.objects.get(pk=source_id)
    request={'contract':str(contract.pk),'source':str(source.pk),'ids':sorted(str(uuid.UUID(str(x))) for x in member_ids),'stage':stage,'business_date':business_date,'reason':reason}
    unit_rate=source_kind=='FRAMEWORK_UNIT_RATE'
    if source_kind not in ('NATIVE','FRAMEWORK_UNIT_RATE'):raise ValidationError('不支持的价格来源模式')
    if unit_rate:
        request['source_kind']=source_kind
        if contract.cluster.kind!='framework' or contract.pricing_mode!='framework_unit_rate' or stage!='framework_quote_attachment':raise ValidationError('组成单位价只适用于明确框架协议及框架报价附件阶段')
        if contract.snapshot.get('tax_basis')!='excluded':raise ValidationError('组成原表明确不含增值税，与所选协议税费口径冲突')
    if not 1<=len(set(request['ids']))<=500 or len(set(request['ids']))!=len(request['ids']):raise ValidationError('每批请选择1至500条不重复原生清单')
    previous=ContractPriceSubmission.objects.filter(idempotency_key=token).first()
    if previous:
        if previous.actor_id!=actor.pk or previous.payload.get('request')!=request:raise ValidationError('操作标识重复但材料不同')
        return previous
    check_contract(actor,contract,source)
    from backend.core.models import STAGES
    if stage not in dict(STAGES):raise ValidationError('需明确业务价格阶段')
    observed=date.fromisoformat(business_date)
    if not contract.validity_from<=observed<=contract.validity_to:raise ValidationError('价格日期不在合同有效期间')
    occurrence=source_occurrence(actor,contract,source)
    if unit_rate:
        from . import framework_unit_rates as units
        rows=units.materialize(source,request['ids'])
    else:rows=list(NativeExcelPriceCandidate.objects.filter(source=source,pk__in=request['ids']).select_related('technical_resolution').order_by('worksheet','source_row'))
    if len(rows)!=len(request['ids']):raise ValidationError('有清单不属于本来源')
    material=[];prices=[];zone,_=ScopeZone.objects.get_or_create(contract=contract,key='business-contract-scope',defaults={'scope':{'description':contract.snapshot['scope']},'evidence':contract.primary_evidence})
    for row in rows:
        values=units.values(row) if unit_rate else source_values(row)
        logical=('FRAMEWORK_UNIT_RATE:' if unit_rate else 'NATIVE:')+str(row.pk);prior=PriceRevision.objects.filter(input_key=logical).order_by('-created_at','-revision').first()
        if prior and PricePublication.objects.filter(price=prior).exists() and not (prior.line.contract.cluster_id==contract.cluster_id and prior.line.contract.version<contract.version):raise ValidationError('已有正式发布价格；需独立价格更正/补充协议版本，禁止重复发布')
        proof,_=Evidence.objects.get_or_create(occurrence=occurrence,key=logical,extraction_version=SCHEMA,defaults={
            'locator':{'kind':'excel','worksheet':row.worksheet,'cell_range':f'A{row.source_row}:CV{row.source_row}'},'locator_raw':row.worksheet+':'+str(row.source_row),
            'extraction_method':'native_saved_cells_business_submission','raw_observation':{'extraction_state':'parsed','source_sha256':source.source_sha256,'fields':values},'raw_text':row.item_name})
        if proof.raw_observation['fields']!=values:raise ValidationError('原生单元格材料已有变化，请补证后以新版本提交')
        line,_=PriceLine.objects.get_or_create(contract=contract,source_line_key=logical,defaults={'zone':zone})
        previous_line=PriceRevision.objects.filter(line=line).order_by('-revision').first()
        label={'fields':values,'contract_id':str(contract.pk),'contract_sha256':canonical_digest(contract.snapshot),'stage':stage,'date':business_date,
            'scope':contract.snapshot['scope'],'tax_basis':contract.snapshot['tax_basis'],'supply_mode':contract.snapshot['supply_mode'],'measurement_basis':contract.snapshot['measurement_basis'],'currency':'CNY'}
        snapshot={'schema':SCHEMA,'native_id':str(row.pk),'source_id':str(source.pk),'source_sha256':source.source_sha256,'label':label,'submission_request_key':str(token)}
        if unit_rate:snapshot['source_kind']='FRAMEWORK_UNIT_RATE'
        field_evidence={key:str(proof.pk) for key in (['price','unit','name','specification','components'] if unit_rate else ['price','unit','quantity','amount','name','specification'])}
        field_evidence.update({key:str(contract.primary_evidence_id) for key in ['scope','stage','authority','tax_basis','supply_mode','measurement_basis']})
        price=PriceRevision.objects.create(line=line,revision=(previous_line.revision+1 if previous_line else 1),supersedes=previous_line,input_key=logical,
            snapshot_sha256=canonical_digest(snapshot),source_snapshot=snapshot,primary_evidence=proof,field_evidence=field_evidence,
            field_states={**{key:'confirmed' for key in field_evidence},**({'quantity':'not_applicable_unit_rate','amount':'not_applicable_unit_rate'} if unit_rate else {})},name_raw=values['name'],specification_raw=values['specification'],text_kind='original_saved_excel_cells',
            stage=stage,unit_raw=values['unit_raw'],unit_id=values['unit_id'],quantity_basis_kind='unit_rate_without_work_quantity' if unit_rate else 'contract_attachment_not_completed_work',quantity_raw=values['quantity'],quantity_value=None if unit_rate else Decimal(values['quantity']),
            unit_price_raw=values['rate'],unit_price_value=Decimal(values['rate']),amount_raw=values['amount'],amount_value=None if unit_rate else Decimal(values['amount']),currency='CNY',components_raw=values['components'] if unit_rate else {},
            tax_basis=label['tax_basis'],pricing_mode=contract.pricing_mode,business_date=observed,business_date_kind='contract',supply_mode=label['supply_mode'],measurement_basis=label['measurement_basis'],scope={'description':label['scope']})
        prices.append(str(price.pk));material.append(values)
    payload={'schema':SCHEMA,'request':request,'price_revision_ids':prices,'rows':material,'contract_sha256':canonical_digest(contract.snapshot),'source_sha256':source.source_sha256,'automatic_price_approval':False}
    if not unit_rate:
        from .native_technical import inspect
        excluded=[]
        for candidate in source.price_rows.exclude(pk__in=request['ids']).select_related('technical_resolution').order_by('worksheet','source_row'):
            report=inspect(candidate)
            if report['excluded']:continue
            excluded.append({'id':str(candidate.pk),'row_fingerprint':candidate.row_fingerprint,'sheet':candidate.worksheet,'row':candidate.source_row,
                             'reason':'本批未选择，保留待处理' if report['ok'] else '；'.join(i['message'] for i in report['issues']),
                             'technical_blocked':not report['ok']})
        with localcontext() as ctx:
            ctx.prec=80
            total=sum((Decimal(v['amount']).quantize(Decimal('.01'),rounding=ROUND_HALF_UP) for v in material),Decimal('0'))
        payload['technical_summary']={'selected_count':len(material),'selected_amount_total':format(total,'.2f'),
            'normalized_count':sum(bool(v.get('technical_normalization')) for v in material),
            'excluded_count':len(excluded),'excluded':excluded,'business_approved':False,'amount_scope':'仅选中清单合价和，不是签署合同金额'}
    submission=ContractPriceSubmission.objects.create(contract=contract,source=source,actor=actor,payload=payload,snapshot_sha256=canonical_digest(payload),idempotency_key=token)
    audit(actor,'business.prices.submit',submission,{'snapshot_sha256':submission.snapshot_sha256,'rows':len(prices)})
    return submission

def checked_prices(submission,actor):
    if canonical_digest(submission.payload)!=submission.snapshot_sha256:raise ValidationError('提交包损坏')
    check_contract(actor,submission.contract,submission.source)
    if submission.payload['contract_sha256']!=canonical_digest(submission.contract.snapshot):raise ValidationError('合同材料变化')
    storage=LocalStorage(Path(settings.WORKBENCH_ROOT)/'evidence')
    result=[];verified_assets=set();unit_source_cache={}
    for pid in submission.payload['price_revision_ids']:
        price=PriceRevision.objects.select_related('primary_evidence__occurrence__asset','line__contract').get(pk=pid)
        if price.line.contract_id!=submission.contract_id or price.source_snapshot.get('schema')!=SCHEMA or canonical_digest(price.source_snapshot)!=price.snapshot_sha256 or PriceRevision.objects.filter(supersedes=price).exists():raise ValidationError('价格被替代或快照损坏')
        if not SourceGrant.objects.filter(user=actor,occurrence=price.primary_evidence.occurrence,can_review=True,revoked_at__isnull=True).exists():raise PermissionDenied('价格来源审核授权缺失')
        validate_native_price(price,unit_source_cache)
        asset=price.primary_evidence.occurrence.asset
        if asset.pk not in verified_assets:
            with storage.open_verified(asset.storage_key,asset.sha256,asset.size_bytes):pass
            verified_assets.add(asset.pk)
        result.append(price)
    return result

def validate_native_price(price,unit_source_cache=None):
    snapshot=price.source_snapshot;label=snapshot['label'];values=label['fields']
    unit_rate=snapshot.get('source_kind')=='FRAMEWORK_UNIT_RATE'
    if unit_rate:
        from backend.core.models import NativeExcelPartialPriceEvidence
        from . import framework_unit_rates as units
        row=NativeExcelPartialPriceEvidence.objects.select_related('source').get(pk=snapshot['native_id'])
        original=units.verified_values(row,unit_source_cache if unit_source_cache is not None else {})
        if price.line.contract.cluster.kind!='framework' or price.quantity_basis_kind!='unit_rate_without_work_quantity' or price.stage!='framework_quote_attachment' or price.components_raw!=values['components'] or any(k in price.field_evidence for k in ['quantity','amount']):raise ValidationError('单位价的适用合同、组成或数量/合价状态被改写')
        if price.tax_basis!='excluded' or label['tax_basis']!='excluded' or any(price.field_states.get(k)!='not_applicable_unit_rate' for k in ['quantity','amount']):raise ValidationError('原单位价未税口径或数量合价不适用状态被改写')
    else:
        if snapshot.get('source_kind','NATIVE')!='NATIVE':raise ValidationError('不支持的价格来源模式')
        row=NativeExcelPriceCandidate.objects.select_related('source','technical_resolution').get(pk=snapshot['native_id']);original=source_values(row)
    if snapshot.get('schema')!=SCHEMA or values!=original or snapshot['source_sha256']!=row.source.source_sha256 or snapshot['source_id']!=str(row.source_id):raise ValidationError('价格与不可覆盖的原生来源不一致')
    for key,raw in [('quantity_value','quantity'),('amount_value','amount'),('unit_price_value','rate')]:
        if getattr(price,key)!=(Decimal(values[raw]) if values[raw] is not None else None):raise ValidationError('规范数值与冻结的单位价材料不符')
    if price.snapshot_sha256!=canonical_digest(snapshot) or label['contract_id']!=str(price.line.contract_id) or label['contract_sha256']!=canonical_digest(price.line.contract.snapshot):raise ValidationError('合同或价格指纹不一致')
    expected={'name_raw':values['name'],'specification_raw':values['specification'],'unit_raw':values['unit_raw'],'unit_id':values['unit_id'],
        'quantity_raw':values['quantity'],'unit_price_raw':values['rate'],'amount_raw':values['amount'],'stage':label['stage'],'tax_basis':label['tax_basis'],
        'supply_mode':label['supply_mode'],'measurement_basis':label['measurement_basis'],'currency':label['currency']}
    if any(getattr(price,key)!=value for key,value in expected.items()) or price.business_date.isoformat()!=label['date'] or price.scope!={'description':label['scope']}:raise ValidationError('已签价格业务字段与冻结审核材料不一致')
    if price.primary_evidence.raw_observation.get('fields')!=values or price.primary_evidence.occurrence.asset.sha256!=snapshot['source_sha256']:raise ValidationError('价格单元格证据不一致')

@transaction.atomic
def review_native(actor,submission_id,*,slot,outcome,reason,snapshot_hash,idempotency_key):
    actor=actor_for(actor,'core.add_reviewdecision');reason=text(reason,'独立审核说明',8)
    submission=ContractPriceSubmission.objects.select_for_update().get(pk=submission_id)
    if snapshot_hash!=submission.snapshot_sha256:raise ValidationError('审核材料版本变化')
    if slot not in ('review_1','review_2') or outcome not in ('accept','reject','needs_evidence'):raise ValidationError('审核结论无效')
    request={'submission':str(submission.pk),'slot':slot,'outcome':outcome,'reason':reason,'snapshot':snapshot_hash}
    token=uuid.UUID(str(idempotency_key));old=AuditEvent.objects.filter(idempotency_key=token).first()
    if old:
        if old.actor_id!=actor.pk or old.payload.get('request_sha256')!=canonical_digest(request):raise ValidationError('审核操作标识冲突')
        return submission
    for price in checked_prices(submission,actor):
        if PricePublication.objects.filter(price=price).exists() or price.reviews.filter(slot=slot).exists():raise ValidationError('价格已发布或本次审核槽已使用；退回后应提交新价格版本')
        first=price.reviews.filter(slot='review_1').first()
        if slot=='review_2' and (not first or first.outcome!='accept' or first.reviewer_id==actor.pk):raise ValidationError('需要第一审核通过，且第二审核必须为另一人员')
        label=price.source_snapshot['label'] if outcome=='accept' else {'outcome':outcome,'snapshot':price.snapshot_sha256}
        ReviewDecision.objects.create(price=price,reviewer=actor,slot=slot,outcome=outcome,label=label,label_sha256=canonical_digest(label),reason=reason,evidence=price.primary_evidence)
    audit(actor,'business.prices.'+slot,submission,{'request_sha256':canonical_digest(request),'slot':slot,'snapshot_sha256':snapshot_hash},token);return submission

@transaction.atomic
def publish_native(actor,submission_id,*,use_scope,allow_settlement,reason,snapshot_hash,idempotency_key):
    actor=actor_for(actor,'core.publish_price');reason=text(reason,'独立发布依据',8);use_scope=text(use_scope,'明确使用范围',12)
    submission=ContractPriceSubmission.objects.select_for_update().get(pk=submission_id)
    if snapshot_hash!=submission.snapshot_sha256:raise ValidationError('材料版本变化')
    if allow_settlement and submission.contract.cluster.kind!='framework':raise ValidationError('只有明确框架协议单价可批准结算用途')
    request={'submission':str(submission.pk),'scope':use_scope,'settlement':bool(allow_settlement),'reason':reason,'snapshot':snapshot_hash}
    token=uuid.UUID(str(idempotency_key));old=AuditEvent.objects.filter(idempotency_key=token).first()
    if old:
        if old.actor_id!=actor.pk or old.payload.get('request')!=request:raise ValidationError('发布操作标识冲突')
        return submission
    verified_reviewers=set()
    for price in checked_prices(submission,actor):
        first=price.reviews.filter(slot='review_1',outcome='accept').first();second=price.reviews.filter(slot='review_2',outcome='accept').first()
        if not first or not second or first.reviewer_id==second.reviewer_id or actor.pk in [first.reviewer_id,second.reviewer_id] or first.label_sha256!=second.label_sha256:raise ValidationError('需要两名独立审核一致通过及第三名独立发布人')
        for review in [first,second]:
            reviewer=fresh_actor(review.reviewer)
            if not reviewer or not reviewer.has_perm('core.add_reviewdecision'):raise ValidationError('审核人员权限已失效')
            if reviewer.pk not in verified_reviewers:
                checked_prices(submission,reviewer);verified_reviewers.add(reviewer.pk)
        if publication_blockers(price,actor):raise ValidationError('原正式发布条件未满足：'+','.join(publication_blockers(price,actor)))
        if PricePublication.objects.filter(price=price).exists():raise ValidationError('不可重复发布价格')
        PricePublication.objects.create(price=price,review_1=first,review_2=second,approver=actor,authority_evidence=submission.contract.primary_evidence,
            approved_scope={'purpose':'historical_unit_reference','description':use_scope,'framework_settlement':bool(allow_settlement),'simulation_only':bool(submission.contract.snapshot.get('simulation_only')),'contract_id':str(submission.contract_id),'submission_id':str(submission.pk),'reason':reason},approved_snapshot_sha256=price.snapshot_sha256)
    audit(actor,'business.prices.publish',submission,{'request':request},token);return submission

@transaction.atomic
def confirm_native(actor,submission_id,*,use_scope,allow_settlement,reason,snapshot_hash,idempotency_key):
    """One person other than the submitter checks the batch and publishes it; the decision is audited."""
    actor=actor_for(actor,'core.publish_price');reason=text(reason,'确认依据',4);use_scope=text(use_scope,'使用范围',4)
    submission=ContractPriceSubmission.objects.select_for_update().get(pk=submission_id)
    if snapshot_hash!=submission.snapshot_sha256:raise ValidationError('材料版本变化，请刷新后再确认')
    if submission.actor_id==actor.pk:raise ValidationError('提交人不能确认自己提交的价格，请由另一人确认')
    if allow_settlement and submission.contract.cluster.kind!='framework':raise ValidationError('只有框架协议单价可以用于框架结算')
    request={'submission':str(submission.pk),'scope':use_scope,'settlement':bool(allow_settlement),'reason':reason,'snapshot':snapshot_hash}
    token=uuid.UUID(str(idempotency_key));old=AuditEvent.objects.filter(idempotency_key=token).first()
    if old:
        if old.actor_id!=actor.pk or old.payload.get('request')!=request:raise ValidationError('确认操作标识冲突')
        return submission
    for price in checked_prices(submission,actor):
        if PricePublication.objects.filter(price=price).exists():raise ValidationError('不可重复发布价格')
        if price.reviews.exists():raise ValidationError('本批已有审核记录，请按原审核记录继续处理')
        if publication_blockers(price,actor):raise ValidationError('发布条件未满足：'+','.join(publication_blockers(price,actor)))
        label=price.source_snapshot['label']
        decision=ReviewDecision.objects.create(price=price,reviewer=actor,slot='review_1',outcome='accept',label=label,label_sha256=canonical_digest(label),reason=reason,evidence=price.primary_evidence)
        PricePublication.objects.create(price=price,review_1=decision,review_2=None,approver=actor,authority_evidence=submission.contract.primary_evidence,
            approved_scope={'purpose':'historical_unit_reference','description':use_scope,'framework_settlement':bool(allow_settlement),'simulation_only':bool(submission.contract.snapshot.get('simulation_only')),
                            'contract_id':str(submission.contract_id),'submission_id':str(submission.pk),'confirmation':'single','submitted_by':str(submission.actor_id)},
            approved_snapshot_sha256=price.snapshot_sha256)
    audit(actor,'business.prices.confirm',submission,{'request':request,'submitted_by':str(submission.actor_id)},token);return submission

def usable_publication(actor,publication,*,settlement=False,work_date=None,verified_assets=None,unit_source_cache=None):
    actor=fresh_actor(actor)
    if not actor:return False
    try:
        price=publication.price
        if price.source_snapshot.get('schema')!=SCHEMA:return False
        validate_native_price(price,unit_source_cache)
        from backend.suppliers.services import scoped_suppliers
        if not scoped_suppliers(actor).filter(pk=price.line.contract.supplier_contract.supplier_id).exists():return False
        check_contract(actor,price.line.contract,review=False,work_date=work_date)
        if ContractVersion.objects.filter(cluster=price.line.contract.cluster,version__gt=price.line.contract.version).exists():
            from backend.settlement.controls import valid_window
            if not valid_window(actor,price.line.contract,work_date,publication_id=publication.pk):return False
        if PriceRevision.objects.filter(supersedes=price).exists():return False
        from backend.workbench import document_access
        if document_access.enabled():
            if not document_access.allowed(actor,'copy',price.primary_evidence.occurrence):return False
        elif not SourceGrant.objects.filter(user=actor,occurrence=price.primary_evidence.occurrence,revoked_at__isnull=True).exists():return False
        publication.full_clean(validate_unique=False);price.full_clean(validate_unique=False)
        single=publication.review_2_id is None
        for review in [r for r in (publication.review_1,publication.review_2) if r]:
            reviewer=fresh_actor(review.reviewer)
            permitted=reviewer and (reviewer.has_perm('core.publish_price') if single else reviewer.has_perm('core.add_reviewdecision'))
            if not permitted or review.label!=price.source_snapshot['label'] or review.label_sha256!=canonical_digest(review.label):return False
            if not has_review_grants(reviewer,{price.primary_evidence.occurrence_id,price.line.contract.primary_evidence.occurrence_id}):return False
        if publication.approved_scope.get('contract_id')!=str(price.line.contract_id):return False
        if settlement and publication.approved_scope.get('framework_settlement') is not True:return False
        if work_date and not price.line.contract.validity_from<=work_date<=price.line.contract.validity_to:return False
        asset=price.primary_evidence.occurrence.asset
        cache=verified_assets if verified_assets is not None else set()
        if asset.pk not in cache:
            with LocalStorage(Path(settings.WORKBENCH_ROOT)/'evidence').open_verified(asset.storage_key,asset.sha256,asset.size_bytes):pass
            cache.add(asset.pk)
        return True
    except (ValidationError,PermissionDenied,ValueError,TypeError,KeyError,IngestionError,ObjectDoesNotExist):return False

def confirmed_native_prices(actor,query='',limit=100,revision_ids=None,offset=0,include_simulation=True):
    from django.db.models import Q
    actor=fresh_actor(actor)
    if not actor:return {'records':[],'matched_count':0}
    allowed=SourceGrant.objects.filter(user=actor,revoked_at__isnull=True).values('occurrence_id')
    qs=PricePublication.objects.filter(price__source_snapshot__schema=SCHEMA).select_related('price__line__contract__supplier_contract','price__primary_evidence__occurrence__asset','review_1__reviewer','review_2__reviewer','approver')
    if not include_simulation:qs=qs.filter(approved_scope__simulation_only=False)
    qs=qs.filter(price__primary_evidence__occurrence_id__in=allowed,price__line__contract__primary_evidence__occurrence_id__in=allowed)
    for term in query.split():qs=qs.filter(Q(price__name_raw__icontains=term)|Q(price__specification_raw__icontains=term)|Q(price__line__contract__name__icontains=term))
    if revision_ids is not None:qs=qs.filter(price_id__in=revision_ids)
    records=[];matched=0;verified_assets=set();unit_source_cache={}
    for pub in qs:
        p=pub.price
        if not usable_publication(actor,pub,verified_assets=verified_assets,unit_source_cache=unit_source_cache):continue
        if query and not all(t.casefold() in (str(p.name_raw)+' '+str(p.specification_raw)+' '+p.line.contract.name).casefold() for t in query.split()):continue
        matched+=1
        if matched<=offset or len(records)>=limit:continue
        records.append({'publication_id':str(pub.pk),'price_revision_id':str(p.pk),'name':p.name_raw,'specification':p.specification_raw,'source_unit':p.unit_raw,'normalized_unit':p.unit_id,
            'unit_price':p.unit_price_raw,'quantity':p.quantity_raw,'amount':p.amount_raw,'stage':p.stage,'currency':p.currency,'tax_basis':p.tax_basis,'supply_mode':p.supply_mode,
            'measurement_basis':p.measurement_basis,'business_date':p.business_date,'contract_name':p.line.contract.name,'contract_version_id':str(p.line.contract_id),'scope_text':p.scope['description'],
            'approved_use_scope':pub.approved_scope['description'],'source_sha256':p.primary_evidence.occurrence.asset.sha256,'source_page':p.primary_evidence.locator['worksheet']+' '+p.primary_evidence.locator['cell_range'],
            'original_registry_evidence_id':str(p.primary_evidence_id),'first_reviewer':pub.review_1.reviewer.username,'second_reviewer':pub.review_2.reviewer.username,'publisher':pub.approver.username,'source_kind':'NATIVE'})
    return {'records':records,'matched_count':matched}
