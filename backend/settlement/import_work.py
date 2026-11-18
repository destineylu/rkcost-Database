"""Reuse the existing BOQ parser; only adds measurement provenance for work orders."""
import uuid
from django.db import transaction
from backend.quotation.boq import rows_from_boq
from backend.pricing.contract_release import verified_source,confirm_links
from backend.core.models import Evidence

REVIEW_ROLES=('core.review_work_quantity','core.confirm_framework_terms','core.review_settlement','core.approve_settlement')

def _measurement_rows(occurrence,rows,sha256,extras):
    proofs=[];result=[]
    for index,row in enumerate(rows,1):
        proof,_=Evidence.objects.get_or_create(occurrence=occurrence,key='work-measurement:'+row['sheet']+':'+str(row['row']),extraction_version='RONGKE-WORK-QUANTITY-1',defaults={
            'locator':{'kind':'excel','worksheet':row['sheet'],'cell_range':f'A{row["row"]}:CV{row["row"]}'},'locator_raw':row['sheet']+':'+str(row['row']),
            'extraction_method':'native_work_quantity_upload','raw_observation':{'extraction_state':'parsed','fields':row,'sha256':sha256,'approval_state':'UPLOADED_NOT_QUANTITY_APPROVED'}})
        extra=extras.get((row['sheet'],row['row']),{})
        proofs.append(proof);result.append({**row,**extra,'measurement_evidence_id':str(proof.pk),'upload_evidence':{'sha256':sha256,'sheet':row['sheet'],'row':row['row'],'columns':row['columns'],'original_name':row['name'],'original_specification':row['specification'],'original_unit':row['unit'],'original_quantity':row['quantity'],'original_work_order_fields':extra}})
    return proofs,result

@transaction.atomic
def preview_workbook(actor,agreement,path,sha256,grant_user_ids,*,occurrence=None):
    if occurrence is not None:
        from backend.workbench.reviewed_uploads import checked
        from backend.core.document_models import DocumentUpload
        from backend.settlement.services import require_access
        from django.core.exceptions import PermissionDenied
        from backend.catalog.linking import current_link
        require_access(actor,agreement,'core.submit_work_order')
        item=DocumentUpload.objects.filter(occurrence=occurrence).first()
        if not item:raise PermissionDenied('非已审核资料')
        current,expected_path=checked(actor,item.pk,agreement.cluster_id,excel=True)
        if expected_path.resolve()!=path.resolve() or sha256!=current.sha256:raise PermissionDenied('附件身份不匹配')
        head=current_link(occurrence.pk)
        if head and (head.contract_id!=agreement.pk or head.state!='confirmed'):raise PermissionDenied('附件已属其他合同')
    rows,issues=rows_from_boq(path)
    if issues or not rows:raise ValueError('清单表头或工程量需要核对：'+'；'.join(issues[:8]))
    scoped_occurrence=occurrence is not None
    if occurrence is None:occurrence=verified_source(path,sha256,actor,grant_user_ids=grant_user_ids)
    from scripts.ingest_native_reorganized_excel import iter_workbook,text
    extras={}
    aliases={'工单编号':'work_key','工程项目':'project_name','工作日期':'work_date','实际施工日期':'work_date','协议单价编号':'publication_id'}
    for sheet,stream,error in iter_workbook(path):
        if error or stream is None:continue
        columns={}
        for rid,values in stream:
            heading={aliases[text(value).strip()]:n for n,value in enumerate(values) if text(value).strip() in aliases}
            if 'work_key' in heading:columns=heading;continue
            if columns:
                record={}
                for field,col in columns.items():
                    value=values[col] if col<len(values) else None
                    record[field]=value.strftime('%Y-%m-%d') if field=='work_date' and hasattr(value,'strftime') else text(value)
                extras[(sheet,rid)]=record
    proofs,result=_measurement_rows(occurrence,rows,sha256,extras)
    # One source binding proves the document; the remaining row locators stay in Evidence.
    if scoped_occurrence:
        from backend.catalog.linking import current_link,link_work_attachment
        if not current_link(occurrence.pk):
            link_work_attachment(occurrence=occurrence,contract=agreement,evidence_ids=[proofs[0].pk],actor=actor,work_key='已审核Excel附件预览',idempotency_key=uuid.uuid4())
    else:
        confirm_links(actor,agreement,[proofs[0]],'本人确认上传文件是本协议工单工程量附件；具体工程量仍待独立审核')
    return result


def register_repair_attachment(actor,agreement,path,sha256,*,work_key,grant_user_ids):
    """Attachment used by one repair report, registered inside the save transaction.

    The reporter needs no general source, catalog or review rights: only submit rights on an agreement they can reach. The file
    must be the one just generated for this report, and only people who hold a review role on this agreement receive access.
    """
    from pathlib import Path
    from django.conf import settings
    from django.contrib.auth import get_user_model
    from django.core.exceptions import PermissionDenied,ValidationError
    from backend.catalog.linking import link_work_attachment
    from backend.pricing.contract_release import actor_for,register_source
    from .services import require_access
    if not transaction.get_connection().in_atomic_block:raise ValidationError('附件登记必须在工单保存事务内完成')
    actor=actor_for(actor,'core.submit_work_order');require_access(actor,agreement,'core.submit_work_order')
    path=Path(path)
    if path.parent.resolve()!=(Path(settings.WORKBENCH_ROOT)/'formal-work-uploads').resolve() or path.name!=sha256+'.xlsx':raise ValidationError('附件不是本次提报生成的文件')
    people=[]
    for uid in set(grant_user_ids):
        user=get_user_model().objects.filter(pk=uid,is_active=True).first()
        if not user:raise ValidationError('所选人员无效')
        if not any(user.has_perm(p) for p in REVIEW_ROLES):raise ValidationError('所选人员没有核查岗位权限')
        try:require_access(user,agreement,next(p for p in REVIEW_ROLES if user.has_perm(p)))
        except PermissionDenied:raise ValidationError('所选人员不能访问本协议')
        people.append(uid)
    rows,issues=rows_from_boq(path)
    if issues or not rows:raise ValueError('清单表头或工程量需要核对：'+'；'.join(issues[:8]))
    occurrence=register_source(path,sha256,actor,grant_user_ids=sorted(set(people)|{actor.pk}))
    proofs,result=_measurement_rows(occurrence,rows,sha256,{})
    link_work_attachment(occurrence=occurrence,contract=agreement,evidence_ids=[proofs[0].pk],actor=actor,work_key=work_key,idempotency_key=uuid.uuid4())
    return result
