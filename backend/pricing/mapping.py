"""Deterministic, read-only mapping from frozen candidates to registered evidence."""
import copy
import re
from decimal import Decimal, InvalidOperation
from pathlib import PurePosixPath
from backend.core.models import SourceOccurrence, Evidence, ExtractionSnapshot, DocumentLinkRevision
from backend.core.validation import canonical_digest
from backend.ingestion.storage import IngestionError
from backend.ingestion.parsers import REJECTED_VERSIONS

SCHEMA='T10-B1-price-mapping-v1'
FIELDS={'name':'名称','specification':'规格与工艺','unit_raw':'单位','quantity_raw':'数量','unit_price_raw':'单价','amount_raw':'金额'}
NUMERIC={'quantity_raw','unit_price_raw','amount_raw'}
PLAIN=re.compile(r'^[+-]?(?:\d+(?:\.\d*)?|\.\d+)$',re.ASCII)

def decimal_capacity(raw):
    """Report Decimal(28,10) capacity, never quantize, normalize, or convert float."""
    if raw is None:return {'state':'unknown'}
    if not isinstance(raw,str) or len(raw)>120 or not PLAIN.fullmatch(raw):return {'state':'invalid_syntax'}
    try:value=Decimal(raw)
    except InvalidOperation:return {'state':'invalid_syntax'}
    if not value.is_finite():return {'state':'invalid_syntax'}
    places=max(-value.as_tuple().exponent,0)
    integer_digits=max(value.adjusted()+1,0) if value else 0
    state='scale_exceeds_10' if places>10 else 'integer_digits_exceed_18' if integer_digits>18 else 'fits_28_10'
    return {'state':state,'decimal_places':places,'integer_digits':integer_digits,'sign':-1 if value<0 else 0 if value==0 else 1}

def pointer_value(payload,pointer):
    if not isinstance(pointer,str) or not pointer.startswith('/'):raise IngestionError('price_invalid_pointer')
    current=payload
    try:
        for part in pointer[1:].split('/'):
            part=part.replace('~1','/').replace('~0','~')
            if isinstance(current,list):
                if not re.fullmatch(r'0|[1-9]\d*',part):raise ValueError
                current=current[int(part)]
            else:current=current[part]
    except (KeyError,IndexError,TypeError,ValueError):raise IngestionError('price_invalid_pointer') from None
    return current

def require(condition,code):
    if not condition:raise IngestionError(code)

def build_mapping(records,native_index,differences,annotations,input_hashes,namespace='inventory-v1'):
    require(isinstance(records,list) and all(isinstance(r,dict) for r in records),'price_invalid_input')
    ids=[r.get('id') for r in records]
    require(all(isinstance(i,str) and re.fullmatch(r'[A-Za-z0-9_.-]{1,200}',i) for i in ids) and len(set(ids))==len(ids),'price_duplicate_candidate')
    native={r['candidate_id']:r for r in native_index};require(len(native)==len(native_index),'price_duplicate_native_reference')
    diff={(r['candidate_id'],r['field']):r for r in differences};require(len(diff)==len(differences),'price_duplicate_difference')
    annotated={r['code']:r for r in annotations};require(len(annotated)==len(annotations),'price_duplicate_annotation')
    sources={s.registry_id:s for s in SourceOccurrence.objects.filter(registry_namespace=namespace).select_related('asset')}
    proofs={str(p.id):p for p in Evidence.objects.filter(occurrence__registry_namespace=namespace).select_related('occurrence__asset')}
    snapshots={str(s.id):s for s in ExtractionSnapshot.objects.filter(occurrence__registry_namespace=namespace)}
    heads={str(r.occurrence_id):r for r in DocumentLinkRevision.objects.filter(next_revision__isnull=True,occurrence__registry_namespace=namespace).select_related('contract','cluster')}
    registrations={str(p.occurrence_id):p for p in proofs.values() if p.locator=={'kind':'file'} and p.extraction_version=='T06-registration-v1'}
    ocr={p.key:p for p in proofs.values() if p.extraction_method=='local_ocr_candidate'}
    verified_snapshots=set();seen_differences=set();output=[]
    for record in records:
        cid=record['id'];source_id=record['evidence']['source_id'];source=sources.get(source_id)
        require(all(record.get(k) is None or isinstance(record.get(k),str) for k in FIELDS),'price_non_string_candidate')
        require(source is not None and record['evidence']['sha256']==source.asset.sha256,'price_source_identity_mismatch')
        require(record.get('business_approved') is False and record.get('publishable') is False,'price_candidate_approval_forbidden')
        head=heads.get(str(source.id));require(head is not None,'price_missing_association')
        gaps=list(record.get('blocking_issue_ids',[]));fields=[];native_row=record['text_kind']=='original_saved_excel_cells';snapshot=None;proof=None;page=None
        if native_row:
            ref=native.get(cid);require(ref is not None and ref['source_id']==source_id,'price_native_reference_missing')
            proof=proofs.get(ref['row_evidence_id']);snapshot=snapshots.get(ref['snapshot_id'])
            require(proof is not None and proof.occurrence_id==source.id and snapshot is not None and snapshot.occurrence_id==source.id,'price_cross_source_evidence')
            require(snapshot.state=='parsed' and snapshot.parser_version not in REJECTED_VERSIONS and snapshot.input_sha256==source.asset.sha256,'price_snapshot_not_usable')
            if str(snapshot.id) not in verified_snapshots:
                require(snapshot.payload_sha256==canonical_digest(snapshot.payload),'price_snapshot_hash_mismatch');verified_snapshots.add(str(snapshot.id))
            observation=proof.raw_observation
            require(proof.extraction_version==snapshot.parser_version and observation.get('extraction_id')==str(snapshot.id) and observation.get('payload_sha256')==snapshot.payload_sha256,'price_evidence_snapshot_mismatch')
            row_data=pointer_value(snapshot.payload,observation.get('payload_pointer'))
            require(proof.locator['kind']=='excel' and isinstance(row_data,dict) and isinstance(row_data.get('cells'),dict),'price_native_row_missing')
            for key,label in FIELDS.items():
                locator=ref['field_locators'].get(key);require(isinstance(locator,dict) and locator.get('kind')=='excel' and locator.get('worksheet')==proof.locator['worksheet'],'price_field_locator_mismatch')
                cell=row_data['cells'].get(locator.get('cell_range'))
                require(cell is not None and cell.get('locator')==locator,'price_field_cell_missing')
                raw=cell.get('value');candidate=record.get(key)
                require(raw is None or isinstance(raw,str),'price_non_string_token')
                status='specific_saved_cell';issues=[]
                if raw!=candidate:
                    d=diff.get((cid,key))
                    if d:
                        require(d['original_xml_token']==raw and d['previous_candidate_reader_text']==candidate and d['coordinate']==locator['cell_range'] and d['source_id']==source_id,'price_difference_mismatch')
                        seen_differences.add((cid,key));issues.append('numeric_token_difference');status='token_difference_pending'
                    elif raw in [None,''] and candidate in [None,'']:
                        status='empty_saved_cell'
                    else:issues.append('unrecorded_value_difference');status='unresolved_value_difference'
                if cell.get('formula') is not None:issues.append('formula_cache_not_business_verified')
                field={'key':key,'label':label,'candidate_text':candidate,'source_text':raw,'locator':copy.deepcopy(locator),
                    'evidence_id':str(proof.id),'status':status,'issues':issues,'formula':copy.deepcopy(cell.get('formula')),'number_format':cell.get('number_format')}
                if key in NUMERIC:
                    field['decimal_capacity']=decimal_capacity(raw)
                    if field['decimal_capacity']['state'] not in ['unknown','fits_28_10']:field['issues'].append(field['decimal_capacity']['state'])
                fields.append(field)
        else:
            fact=record.get('source_fact',{});page=fact.get('page');code=fact.get('code');annotation=annotated.get(code)
            require(type(page) is int and 1<=page<=200 and annotation is not None,'price_scan_annotation_missing')
            version=annotation['versions'].get(source_id)
            require(version is not None and version['page']==page and version['source_sha256']==source.asset.sha256 and cid==source_id+'-'+code,'price_scan_annotation_mismatch')
            proof=registrations.get(str(source.id));require(proof is not None,'price_registration_anchor_missing')
            gaps+=['scan_fields_not_independently_verified','description_is_summary_not_verbatim','quote_quantity_not_actual_work']
            for key,label in FIELDS.items():
                field={'key':key,'label':label,'candidate_text':record.get(key),'source_text':None,'locator':{'kind':'pdf','page':page,'source_code_candidate':code},
                    'evidence_id':None,'status':'scan_field_evidence_missing','issues':['scan_field_evidence_missing']}
                if key in NUMERIC:field['decimal_capacity']=decimal_capacity(record.get(key))
                fields.append(field)
        if record.get('unit_price_raw') is None:gaps.append('unit_price_unknown')
        if head.cluster is None or head.cluster.key!=record.get('cluster_id'):gaps.append('case_assignment_differs')
        if head.state!='confirmed':gaps.append('document_association_unconfirmed')
        gaps+=['contract_authority_pending','price_fields_not_reviewed','independent_review_missing','price_not_approved']
        aux=ocr.get('T08:'+cid)
        if aux:
            require(aux.occurrence_id==source.id and aux.locator.get('page')==page,'price_ocr_wrong_source_or_page')
        output.append({'id':cid,'source_id':source_id,'occurrence_id':str(source.id),'source_sha256':source.asset.sha256,'source_bytes':source.asset.size_bytes,
            'filename':PurePosixPath(source.original_path.replace('\\','/')).name,
            'candidate_sha256':canonical_digest(record),'source_row_key':cid,'old_case_key':record.get('cluster_id'),
            'association':{'revision_id':str(head.id),'contract_id':str(head.contract_id) if head.contract_id else None,'cluster_key':head.cluster.key if head.cluster else None},
            'zone_candidate':record.get('zone'),'category_candidate':record.get('business_category_candidate'),'stage':record.get('stage'),
            'text_kind':record.get('text_kind'),'name_candidate':record.get('name'),'specification_candidate':record.get('specification'),
            'unit_candidate':record.get('unit_raw'),'unit_price_candidate':record.get('unit_price_raw'),'quantity_basis':'contract_attachment_not_completed_work' if native_row else 'quote_basis_not_actual_work',
            'source_evidence_id':str(proof.id),'row_locator':copy.deepcopy(proof.locator) if native_row else {'kind':'pdf','page':page,'source_code_candidate':record['source_fact']['code']},
            'extraction_snapshot_id':str(snapshot.id) if snapshot else None,'extraction_payload_sha256':snapshot.payload_sha256 if snapshot else None,
            'ocr_evidence_id':str(aux.id) if aux else None,'fields':fields,'gaps':sorted(set(gaps)),
            'numeric_difference_count':sum('numeric_token_difference' in f['issues'] for f in fields),
            'precision_issue_count':sum(f.get('decimal_capacity',{}).get('state') not in [None,'unknown','fits_28_10'] for f in fields),
            'business_approved':False,'publishable':False})
    require(seen_differences==set(diff),'price_difference_coverage_incomplete')
    return {'schema':SCHEMA,'inputs':copy.deepcopy(input_hashes),'records':output,'business_approved':False,'publishable':False}
