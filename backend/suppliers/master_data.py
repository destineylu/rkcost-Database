"""Evidence-backed staging and authorized promotion into the existing supplier ledger."""
import json,uuid
from datetime import date
from decimal import Decimal
from django.db import transaction
from django.core.exceptions import PermissionDenied,ValidationError
from backend.core.models import AuditEvent
from backend.core.validation import canonical_digest
from backend.core.publication_policy import fresh_actor
from .models import (BusinessMasterCandidate,BusinessMasterDecision,Supplier,SupplierProject,SupplierContract,ContractAdjustment,SupplierQuoteSource,SupplierChangeLog)
from .services import supplier_scope

def require(actor,permission='suppliers.review_business_master'):
    actor=fresh_actor(actor)
    if not actor or not actor.has_perm(permission) or supplier_scope(actor) is not None:raise PermissionDenied('需要内部业务主数据审核权限')
    return actor

def latest(candidate):return candidate.decisions.order_by('-created_at','-id').first()

@transaction.atomic
def decide(actor,candidate_id,*,outcome,data,reason,expected_decision,idempotency_key):
    actor=require(actor);candidate=BusinessMasterCandidate.objects.select_for_update().get(pk=candidate_id)
    if candidate.snapshot_sha256!=canonical_digest(candidate.payload):raise ValidationError('原始候选快照损坏')
    token=uuid.UUID(str(idempotency_key));digest=canonical_digest({'candidate':str(candidate.pk),'outcome':outcome,'data':data,'reason':reason})
    prior=BusinessMasterDecision.objects.filter(idempotency_key=token).first()
    if prior:
        if prior.actor_id!=actor.pk or prior.data.get('_request_sha256')!=digest:raise ValidationError('重复操作标识冲突')
        return prior
    head=latest(candidate)
    if (str(head.pk) if head else '')!=(expected_decision or ''):raise ValidationError('审核材料已有新版本，请重新打开')
    if head and head.outcome=='confirmed':raise ValidationError('已确认候选不可重复入账，请在原台账维护或追加有依据更正')
    if outcome not in ('proposed','technical','confirmed','returned') or len(reason.strip())<8:raise ValidationError('需选择结论并填写至少8字依据')
    supplier=None;contract=None;data=dict(data)
    if outcome=='confirmed':
        evidence=data.get('evidence_reference','').strip()
        if len(evidence)<8 or not candidate.payload.get('sources'):raise ValidationError('业务确认必须引用本资料包的原始证据及具体位置')
        selected=data.get('evidence_path','')
        if selected not in {s['path'] for s in candidate.payload['sources']}:raise ValidationError('依据必须来自当前资料包')
        name=data.get('supplier_name','').strip()
        if not 2<=len(name)<=200 or any(x in name for x in ['未知供应商','待定供应商','测试供应商']):raise ValidationError('需要核实后的真实供应商名称')
        if data.get('supplier_id'):
            supplier=Supplier.objects.get(pk=data['supplier_id'])
            if supplier.name!=name and data.get('alias_confirmed')!='yes':raise ValidationError('不同名称归并必须人工明确确认同一身份')
        else:
            existing=Supplier.objects.filter(name=name)
            if existing.exists():raise ValidationError('同名供应商已存在，请明确选择已有档案，不自动合并')
            supplier=Supplier(supplier_code='BUS-'+uuid.uuid4().hex[:14],name=name,unified_credit_code=data.get('credit_code','').strip(),notes='业务审核依据：'+evidence)
            supplier.full_clean();supplier.save()
        if candidate.kind=='contract':
            number=data.get('contract_number','').strip();project_name=data.get('project_name','').strip();title=data.get('title','').strip()
            is_adjustment=data.get('record_kind')=='adjustment'
            is_existing=data.get('record_kind')=='existing'
            if not number or len(number)>120 or (not is_adjustment and not is_existing and (not project_name or len(project_name)>250 or not title or len(title)>250)):raise ValidationError('需核实合同编号、标题和项目名称')
            signed=date.fromisoformat(data.get('signed_date',''));amount=Decimal(data.get('amount',''))
            if not amount.is_finite() or (not is_adjustment and amount<0) or amount.as_tuple().exponent < -2:raise ValidationError('主合同金额应非负，补充协议可有据增减；金额最多两位小数')
            if is_existing:
                if data.get('same_contract_confirmed')!='yes':raise ValidationError('关联原台账必须人工明确确认是同一合同身份')
                contract=SupplierContract.objects.get(pk=data.get('existing_contract_id'),record_state='verified')
                if contract.supplier_id!=supplier.pk or contract.contract_number!=number or contract.signed_date!=signed or contract.base_amount!=amount:raise ValidationError('来源关联与原合同身份、供应商、日期或金额不一致，不能覆盖')
                project=contract.project
                if project_name and project_name!=project.name:raise ValidationError('所填项目与原主合同不一致')
            elif is_adjustment:
                contract=SupplierContract.objects.get(pk=data.get('parent_contract_id'),record_state='verified')
                if contract.supplier_id!=supplier.pk:raise ValidationError('补充协议供应商必须与原主合同一致')
                project=contract.project
                adjustment=ContractAdjustment(contract=contract,adjustment_number=number,effective_date=signed,amount_delta=amount,record_state='verified',evidence_reference=evidence,notes=reason)
                adjustment.full_clean();adjustment.save();data['adjustment_id']=str(adjustment.pk)
            elif data.get('project_id'):
                project=SupplierProject.objects.get(pk=data['project_id'])
                if project.name!=project_name:raise ValidationError('项目名称与所选现有项目不符')
            else:
                if SupplierProject.objects.filter(name=project_name).exists():raise ValidationError('同名项目已存在，请明确选择原项目')
                project=SupplierProject.objects.create(project_code='BUS-'+uuid.uuid4().hex[:14],name=project_name)
            if not is_adjustment and not is_existing:
                if SupplierContract.objects.filter(contract_number=number).exists():raise ValidationError('合同编号已登记；请核对原台账，禁止覆盖')
                contract=SupplierContract(contract_number=number,title=title,supplier=supplier,project=project,signed_date=signed,base_amount=amount,record_state='verified',evidence_reference=evidence,notes='原始候选：'+str(candidate.pk)+'；'+reason)
                contract.full_clean();contract.save()
            for source in candidate.payload['sources']:
                if source.get('native_id'):
                    link=SupplierQuoteSource(excel_source_id='NATIVE:'+source['native_id'],supplier=supplier,project=project,contract=contract,confirmation_state='confirmed',notes='业务确认来源归属；价格未批准')
                    existing_link=SupplierQuoteSource.objects.filter(excel_source_id=link.excel_source_id).first()
                    if existing_link:
                        if existing_link.contract_id==contract.pk and existing_link.supplier_id==supplier.pk and existing_link.confirmation_state=='confirmed':continue
                        raise ValidationError('来源已有台账归属，需要独立更正，禁止覆盖')
                    link.full_clean();link.save()
        SupplierChangeLog.objects.create(actor=actor,action='business_candidate_confirm',object_type='SupplierContract' if contract else 'Supplier',object_id=contract.pk if contract else supplier.pk,snapshot={'candidate_id':str(candidate.pk),'reason':reason,'data':data})
    data['_request_sha256']=digest
    result=BusinessMasterDecision.objects.create(candidate=candidate,actor=actor,outcome=outcome,data=data,reason=reason,supplier=supplier,contract=contract,idempotency_key=token)
    AuditEvent.objects.create(actor=actor,operation='business.master.'+outcome,entity_type='BusinessMasterCandidate',entity_id=candidate.pk,idempotency_key=token,payload={'decision':str(result.pk),'snapshot_sha256':candidate.snapshot_sha256,'request_sha256':digest,'price_approval':False})
    return result
