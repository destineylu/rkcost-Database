"""Direct historical unit-price references. All monetary arithmetic stays here."""
import copy
import uuid
from datetime import timedelta
from decimal import Decimal, localcontext, ROUND_HALF_UP
from django.conf import settings
from django.db import transaction
from django.db.models import F
from django.utils import timezone
from backend.catalog.policy import fresh_actor
from backend.ingestion.storage import IngestionError
from backend.ingestion.unified_prices import canonical_unit
from backend.pricing.history_query import confirmed_records, query_terms
from backend.pricing.mapping import decimal_capacity
from backend.core.models import AuditEvent
from .models import QuoteDraft, QuoteLine, DISCIPLINES

LABELS = dict(DISCIPLINES)
STAGES = {'contract_attachment_candidate': '合同清单附件原始价格（候选归属）',
    'contract': '合同价', 'settlement': '结算价', 'submitted': '送审价', 'approved': '认定价'}
EMPTY = '暂无可直接引用的已确认历史价格'
REFERENCE_LABEL = '人工参考，未批准'


def fail(message):
    raise IngestionError('quotation:' + message)


def actor_for(actor):
    if settings.WORKBENCH_MODE != 'registry': fail('报价只使用本机真实资料，不使用演示数据。')
    actor = fresh_actor(actor)
    if not actor: fail('请使用有效账号登录。')
    return actor


def text(value, label, limit, required=False):
    if not isinstance(value, str) or len(value) > limit or '\x00' in value:
        fail(label + '格式不正确或内容过长。')
    value = value.strip()
    if required and not value: fail('请填写' + label + '。')
    return value


def quantity_value(raw):
    raw = text(raw, '工程量', 120)
    if not raw: return None
    if decimal_capacity(raw)['state'] != 'fits_28_10':
        fail('工程量请输入普通十进制数字，整数最多18位、小数最多10位。')
    value = Decimal(raw)
    if value < 0: fail('工程量不能为负数。')
    return value


def discipline_for(record):
    fields = {p['key']: p['value'] for p in record['prices']}
    source = record['profession']
    if '拆除' in source or any(w in fields['name'] for w in ['拆除', '拆卸']): return 'demolition'
    if any(w in source for w in ['空调', '通风', '暖通']): return 'hvac'
    if any(w in source for w in ['电气', '强电', '弱电']): return 'electrical'
    if any(w in source for w in ['装饰', '装修']): return 'decoration'
    return 'other'


def reference_data(record):
    fields = {p['key']: p['value'] for p in record['prices']}
    price = quantity_value(fields['unit_price_raw'])
    if price is None: fail('历史单价仍未知，不能引用。')
    data = {k: copy.deepcopy(record[k]) for k in ['candidate_id', 'revision_id', 'revision',
        'snapshot_sha256', 'project_name', 'contract_id', 'profession', 'stage', 'source_file',
        'source_sha256', 'row_evidence_id', 'row_position', 'contract_evidence_id',
        'contract_position', 'confirmed_by', 'confirmed_at', 'context', 'unresolved']}
    data.update(fields=fields, unit_price=fields['unit_price_raw'], unit=fields['unit_raw'],
        name=fields['name'], specification=fields['specification'],
        historical_quantity=fields['quantity_raw'], historical_amount=fields['amount_raw'],
        stage_label=STAGES.get(record['stage'], record['stage']), status='HUMAN_CONFIRMED')
    # Price fields and CORE_FIELDS are stored in separate collections by
    # confirmed_records.  Preserve the real confirmation state for both;
    # notably, stage is a CORE_FIELD and is not present in prices.
    field_states = {p['key']: p.get('state') for p in record.get('prices', [])}
    confirmed_search_fields = record.get('confirmed_search_fields', {})
    field_states.update({key: value.get('state') for key, value in confirmed_search_fields.items()
                         if isinstance(value, dict) and 'state' in value})
    data['field_states'] = field_states
    data['business_date'] = next((v['value'] for v in record['context'] if v['key']=='business_date'), None)
    data['unknowns'] = [v['label'] for v in record['context'] if v['state']!='confirmed']
    return data


def pdf_reference_data(record):
    """Frozen snapshot only of independently published Registry PDF prices."""
    return dict(candidate_id=('NATIVE:' if record.get('source_kind')=='NATIVE' else 'PDF:')+record['publication_id'],
        revision_id=str(record['price_revision_id']),revision=1,
        snapshot_sha256='',project_name=record['contract_name'],
        contract_id=record['contract_version_id'],profession='PDF historical price',
        stage=record['stage'],stage_label=record['stage'],
        source_file='受控原始PDF / Registry',source_sha256=record['source_sha256'],
        row_evidence_id=record['original_registry_evidence_id'],
        row_position='PDF 第'+str(record['source_page'])+'页',
        contract_evidence_id=None,contract_position='',
        confirmed_by='两名审核人：'+record['first_reviewer']+' / '+record['second_reviewer']+
            '；发布人：'+record['publisher'],
        confirmed_at='',context=[],unresolved=[],
        unit_price=record['unit_price'],unit=record['source_unit'] if record.get('source_kind')=='NATIVE' else record['normalized_unit'],
        name=record['name'],specification=record.get('specification') or record['scope_text'],
        original_pdf_unit=record['source_unit'],
        historical_quantity=record['quantity'],historical_amount=record['amount'],
        status='FORMAL_PUBLISHED' if record.get('source_kind')=='NATIVE' else 'PDF_FORMAL_PUBLISHED',source_type='NATIVE_FORMAL' if record.get('source_kind')=='NATIVE' else 'PDF_FORMAL',
        currency=record['currency'],tax_basis=record['tax_basis'],
        supply_mode=record['supply_mode'],measurement_basis=record['measurement_basis'],
        business_date=str(record['business_date']),
        approved_use_scope=record['approved_use_scope'],unknowns=[])


def published_pdf_search(actor,query='',profession='',limit=50,offset=0):
    from backend.workbench.pdf_confirmed_history import confirmed_pdf_prices
    from backend.pricing.contract_release import confirmed_native_prices
    # Two stores and a profession derived per record: page only after all are merged and filtered.
    rows=confirmed_pdf_prices(actor,query,limit=1000)
    out=[]
    native=confirmed_native_prices(actor,query,limit=1000)
    for record in rows['records']+native['records']:
        data=pdf_reference_data(record)
        classification=discipline_pdf(data)
        if profession and classification!=profession:continue
        out.append({**data,'discipline':classification,
                    'discipline_label':LABELS[classification],
                    'revision_id':('FORMAL:' if record.get('source_kind')=='NATIVE' else 'PDF:')+record['price_revision_id']})
    return {'rows':out[offset:offset+limit],'matched_count':len(out),'has_next':len(out)>offset+limit}


def discipline_pdf(record):
    name=(record['name'] or '')+' '+(record['specification'] or '')
    if any(x in name for x in ('拆除','拆卸')):return 'demolition'
    if any(x in name for x in ('通风','空调','风管')):return 'hvac'
    if any(x in name for x in ('电气','强电','弱电','电缆')):return 'electrical'
    if any(x in name for x in ('装饰','装修','吊顶')):return 'decoration'
    return 'other'

def search(actor, query='', profession='', stage='', *, limit=None, offset=0):
    return _search(actor,query,profession,stage,limit,offset)[0]


def search_page(actor,query='',profession='',stage='',offset=0):
    from .search_index import PAGE_SIZE
    rows,more=_search(actor,query,profession,stage,PAGE_SIZE,offset,page=True)
    return {'rows':rows,'has_next':more,'offset':offset,'next_offset':offset+PAGE_SIZE,
            'previous_offset':max(0,offset-PAGE_SIZE),'page_size':PAGE_SIZE}


def _search(actor,query,profession,stage,limit,offset,page=False):
    actor = actor_for(actor)
    try: terms = query_terms(query)
    except IngestionError: fail('搜索最多200字、8个空格分隔关键词。')
    if profession and profession not in LABELS: fail('请选择有效专业。')
    if not isinstance(stage,str) or len(stage)>80:fail('价格阶段格式不正确。')
    if not isinstance(offset,int) or offset<0 or (limit is not None and (not isinstance(limit,int) or not 1<=limit<=1000)):fail('搜索页码无效。')
    from .search_index import lookup
    found=lookup(actor,terms,profession,stage,limit+1 if page else limit,offset,actor_is_fresh=True)
    more=page and len(found)>limit
    if page:found=found[:limit]
    from backend.pricing.batch_authority import BatchAuthority
    authority=BatchAuthority(actor,actor_is_fresh=True)
    valid={r['revision_id']:r for r in confirmed_records(actor,revision_ids=[v[0] for v in found],authority=authority)}
    rows=[]
    for revision_id,snapshot_sha256 in found:
        record=valid.get(revision_id)
        if not record or record['snapshot_sha256']!=snapshot_sha256:continue
        discipline=discipline_for(record)
        if profession and discipline!=profession: continue
        if stage and record['stage']!=stage:continue
        from .search_index import document
        haystack=document(record,discipline,LABELS[discipline],STAGES.get(record['stage'],record['stage']))[-1]
        if all(term.casefold() in haystack for term in terms):
            rows.append({**reference_data(record), 'discipline':discipline, 'discipline_label':LABELS[discipline]})
    return rows,more


def manual_rate(raw):
    raw=text(raw,'本次录入单价',120,True)
    if decimal_capacity(raw)['state'] != 'fits_28_10':
        fail('单价请输入普通十进制数字，整数最多18位、小数最多10位。')
    rate=Decimal(raw)
    if rate < 0:fail('单价不能为负数。')
    return format(rate,'f')


def manual_fields(*,name,specification,unit,unit_price,quantity,discipline,notes=''):
    if discipline not in LABELS:fail('请选择有效的工程专业。')
    item_name=text(name,'项目名称',200,True)
    spec=text(specification,'规格和工艺',1200)
    unit=text(unit,'计量单位',50,True)
    price=manual_rate(unit_price)
    qty=quantity_value(quantity)
    return dict(name=item_name,specification=spec,unit=unit,unit_price=price,
                quantity=None if qty is None else format(qty,'f'),discipline=discipline,notes=text(notes,'清单备注',1000))


@transaction.atomic
def manual_add(actor,quote_id,version,**fields):
    prepared=manual_fields(**fields)
    quote=lock_quote(actor,quote_id,version)
    before=quote_state(quote,version=quote.version-1)
    if quote.lines.count()>=150:fail('一份报价最多150条明细，请拆分工程。')
    snapshot={'candidate_id':'MANUAL:'+str(uuid.uuid4()),
              'source_type':'MANUAL_DRAFT','status':'USER_ENTERED_UNVERIFIED',
              'name':prepared['name'],'specification':prepared['specification'],
              'unit':prepared['unit'],'unit_price':prepared['unit_price'],
              'project_name':quote.name,
              'stage_label':'本次报价手工录入；不是历史单价',
              'source_file':'本次报价人工填写','quote_notes':prepared['notes']}
    row=QuoteLine.objects.create(quote=quote,origin='manual',reference=None,
        pdf_reference=None,reference_snapshot=snapshot,
        quantity=prepared['quantity'],discipline=prepared['discipline'])
    audit_quote(quote,'manual_add',before)
    return row


@transaction.atomic
def manual_update(actor,quote_id,line_id,version,**fields):
    prepared=manual_fields(**fields)
    quote=lock_quote(actor,quote_id,version)
    before=quote_state(quote,version=quote.version-1)
    row=quote.lines.filter(pk=line_id,origin='manual').first()
    if row is None:fail('只能修改本次手工录入的报价行；历史单价不可编辑。')
    snap=copy.deepcopy(row.reference_snapshot)
    snap.update({k:prepared[k] for k in ('name','specification','unit','unit_price')})
    snap['quote_notes']=prepared['notes']
    row.reference_snapshot=snap
    row.quantity=prepared['quantity']
    row.discipline=prepared['discipline']
    row.save(update_fields=['reference_snapshot','quantity','discipline'])
    audit_quote(quote,'manual_update',before)
    return row


def quote_state(quote, *, version=None):
    """Business-only receipt; never includes sessions, grants or account secrets."""
    return {'id':str(quote.id),'owner_id':quote.owner_id,
        'version':quote.version if version is None else version,
        'name':quote.name,'building':quote.building,'floor':quote.floor,'notes':quote.notes,
        'pricing_options':copy.deepcopy(quote.pricing_options),
        'lines':[{'id':str(line.id),'reference_id':str(line.reference_id) if line.reference_id else None,
                   'pdf_reference_id':str(line.pdf_reference_id) if line.pdf_reference_id else None,
                  'reference_snapshot':copy.deepcopy(line.reference_snapshot),
                  'quantity':line.quantity,'discipline':line.discipline}
                 for line in quote.lines.order_by('created_at','id')]}


def audit_quote(quote, operation, before, **metadata):
    # These commands are owner-only. An immutable receipt and the business write
    # share their enclosing transaction; failures must not become best-effort logs.
    AuditEvent.objects.create(actor_id=quote.owner_id,operation='quotation.'+operation,
        entity_type='QuoteDraft',entity_id=quote.id,
        expected_version=before['version'] if before else 0,
        idempotency_key=uuid.uuid5(quote.id,'quotation-version:'+str(quote.version)),
        payload={'schema':'T11-quote-audit-v1','before':before,'after':quote_state(quote),**metadata})


@transaction.atomic
def create(actor, name, building='', floor='', notes=''):
    actor=actor_for(actor)
    quote=QuoteDraft.objects.create(owner=actor, name=text(name,'工程名称',200,True),
        building=text(building,'楼栋',80),floor=text(floor,'楼层',80),notes=text(notes,'备注',5000))
    audit_quote(quote,'create',None)
    return quote


def owned(actor, quote_id):
    actor=actor_for(actor)
    quote=QuoteDraft.objects.filter(pk=quote_id,owner=actor).first()
    if not quote: fail('报价草稿不存在或不属于当前账号。')
    return quote


def lock_quote(actor, quote_id, version):
    actor=actor_for(actor)
    try: version=int(version)
    except (TypeError, ValueError): fail('页面版本无效，请重新打开报价。')
    if not QuoteDraft.objects.filter(pk=quote_id,owner=actor,version=version).update(
        version=F('version')+1,updated_at=timezone.now()):
        fail('报价已有新修改或不可访问，请重新打开后再操作。')
    return QuoteDraft.objects.get(pk=quote_id)


@transaction.atomic
def reference(actor, quote_id, revision_id, version, replace_line=None, preserve_bill=False):
    quote=lock_quote(actor,quote_id,version)
    before=quote_state(quote,version=quote.version-1)
    if replace_line:
        line=quote.lines.filter(pk=replace_line).first()
        if not line: fail('待更换的子目不属于本报价。')
    # Revalidate the actual formal publication under the quote owner's live permissions.
    is_pdf=isinstance(revision_id,str) and revision_id.startswith(('PDF:','FORMAL:'))
    if is_pdf:
        try: rid=str(uuid.UUID(revision_id.split(':',1)[1]))
        except (ValueError,TypeError):fail('PDF价格引用标识无效。')
        from backend.workbench.pdf_confirmed_history import confirmed_pdf_prices
        from backend.pricing.contract_release import confirmed_native_prices
        lookup=confirmed_native_prices if revision_id.startswith('FORMAL:') else confirmed_pdf_prices
        records=lookup(actor,limit=1,revision_ids=[rid])['records']
        if not records or records[0]['price_revision_id']!=rid:
            fail('该PDF价格未正式发布、审批失效或已失去来源访问权限。')
        data=pdf_reference_data(records[0]);record={'candidate_id':data['candidate_id'],'revision_id':rid}
    else:
        record=next((r for r in confirmed_records(actor,revision_ids=[revision_id]) if r['revision_id']==str(revision_id)),None)
        if not record: fail('所选历史价格已变化或未确认，请重新搜索选择；不会使用旧版或待核价格。')
        data=reference_data(record)

    duplicate=next((item for item in quote.lines.all()
        if item.reference_snapshot['candidate_id']==record['candidate_id']
        and (not replace_line or str(item.id)!=str(replace_line))),None)
    if duplicate:
        if replace_line: fail('该历史子目已经加入当前报价单，请使用已有报价行。')
        duplicate.quote_duplicate=True
        audit_quote(quote,'reference_existing',before)
        return duplicate
    if not replace_line and quote.lines.count() >= 150:
        fail('本版单张草稿最多150条，请拆分报价。')
    if replace_line:
        # A changed measurement unit invalidates the old quantity.
        same_unit=canonical_unit(line.reference_snapshot['unit'])==canonical_unit(data['unit'])
        if preserve_bill:
            if not same_unit:fail('正式价格单位与本次清单不符，不自动换算。')
            data['adopted_historical_description']={'name':data['name'],'specification':data['specification']}
            for key in ('name','specification','boq_evidence'):
                if key in line.reference_snapshot:data[key]=copy.deepcopy(line.reference_snapshot[key])
        if not same_unit: line.quantity=None
        line.reference_id=None if is_pdf else record['revision_id']
        line.pdf_reference_id=record['revision_id'] if is_pdf else None
        line.reference_snapshot=data
        line.origin='history'
        line.discipline=discipline_pdf(data) if is_pdf else discipline_for(record);line.save()
        audit_quote(quote,'replace',before)
        return line
    line=QuoteLine.objects.create(quote=quote,origin='history',
        reference_id=None if is_pdf else record['revision_id'],
        pdf_reference_id=record['revision_id'] if is_pdf else None,
        reference_snapshot=data,discipline=discipline_pdf(data) if is_pdf else discipline_for(record))
    audit_quote(quote,'reference',before)
    return line


@transaction.atomic
def edit(actor, quote_id, version, edits):
    quote=lock_quote(actor,quote_id,version)
    before=quote_state(quote,version=quote.version-1)
    lines=list(quote.lines.order_by('created_at','id'))
    if set(edits)!=set(str(l.id) for l in lines): fail('报价明细已变化，请重新打开。')
    for line in lines:
        item=edits[str(line.id)]
        if set(item)!={'quantity','discipline'} or item['discipline'] not in LABELS:
            fail('专业选择无效；引用单价不能修改，请搜索更换历史价格。')
        quantity=quantity_value(item['quantity'])
        line.quantity=None if quantity is None else format(quantity,'f')
        line.discipline=item['discipline']
        line.save(update_fields=['quantity','discipline'])
    audit_quote(quote,'edit',before)
    return quote


@transaction.atomic
def remove(actor, quote_id, version, line_id):
    quote=lock_quote(actor,quote_id,version)
    before=quote_state(quote,version=quote.version-1)
    count,_=quote.lines.filter(pk=line_id).delete()
    if not count: fail('子目不属于本报价或已经移除。')
    audit_quote(quote,'remove',before)
    return quote


@transaction.atomic
def restore_line(actor, quote_id, version, event_id, line_id):
    """Put a removed line back, unchanged and in place, from the receipt of its removal."""
    quote=lock_quote(actor,quote_id,version)
    before=quote_state(quote,version=quote.version-1)
    line_id=str(uuid.UUID(str(line_id)))
    event=AuditEvent.objects.filter(pk=event_id,entity_type='QuoteDraft',entity_id=quote.id,
        operation='quotation.remove').first()
    saved=(event.payload.get('before') or {}).get('lines',[]) if event else []
    position=next((i for i,item in enumerate(saved) if item['id']==line_id),None)
    if position is None:fail('版本记录中没有这条已删除子目。')
    if quote.lines.filter(pk=line_id).exists():fail('该子目已在报价中，无需恢复。')
    if quote.lines.count()>=150:fail('一份报价最多150条，请拆分工程。')
    item=saved[position]
    candidate=item['reference_snapshot'].get('candidate_id')
    if candidate and any(row.reference_snapshot.get('candidate_id')==candidate for row in quote.lines.all()):
        fail('相同的历史子目已在报价中，请使用已有报价行。')
    line=QuoteLine.objects.create(id=line_id,quote=quote,
        origin='history' if item['reference_id'] or item['pdf_reference_id'] else 'manual',
        reference_id=item['reference_id'],pdf_reference_id=item['pdf_reference_id'],
        reference_snapshot=item['reference_snapshot'],quantity=item['quantity'],discipline=item['discipline'])
    # Lines are shown in creation order, so the restored one takes a time next to its old neighbour.
    others=quote.lines.exclude(pk=line.pk)
    earlier=others.filter(pk__in=[row['id'] for row in saved[:position]]).order_by('-created_at','-id').first()
    tick=timedelta(microseconds=1)
    if earlier:QuoteLine.objects.filter(pk=line.pk).update(created_at=earlier.created_at+tick)
    elif others.exists():QuoteLine.objects.filter(pk=line.pk).update(created_at=others.order_by('created_at','id').first().created_at-tick)
    audit_quote(quote,'restore',before,restored_from_event=str(event.pk),restored_line=line_id)
    return line


def decimal_text(value):
    if value is None: return ''
    return format(value,'f').rstrip('0').rstrip('.') if '.' in format(value,'f') else format(value,'f')


def summary(quote):
    rows=[];totals={k:Decimal('0') for k in LABELS};pending={k:0 for k in LABELS}
    lines=list(quote.lines.select_related('reference__next_revision','pdf_reference').order_by('created_at','id'))
    pdf_ids=[str(l.pdf_reference_id) for l in lines if l.pdf_reference_id]
    current_pdf={}
    if pdf_ids:
        from backend.workbench.pdf_confirmed_history import confirmed_pdf_prices
        from backend.pricing.contract_release import confirmed_native_prices
        current_pdf={r['price_revision_id']:r for r in confirmed_pdf_prices(quote.owner,
                     limit=max(len(pdf_ids),1),revision_ids=pdf_ids)['records']}
        current_pdf.update({r['price_revision_id']:r for r in confirmed_native_prices(quote.owner,
                     limit=max(len(pdf_ids),1),revision_ids=pdf_ids)['records']})
    with localcontext() as context:
        context.prec=70
        for line in lines:
            data=copy.deepcopy(line.reference_snapshot)
            quantity=None if line.quantity is None else Decimal(line.quantity)
            amount=None if quantity is None or data.get('unit_price') in (None,'') else (quantity*Decimal(data['unit_price'])).quantize(Decimal('.01'),rounding=ROUND_HALF_UP)
            if amount is None: pending[line.discipline]+=1
            else: totals[line.discipline]+=amount
            current_warning=bool(line.reference_id and hasattr(line.reference,'next_revision'))
            if line.pdf_reference_id:
                live=current_pdf.get(str(line.pdf_reference_id))
                if (live is None or live['unit_price']!=data['unit_price'] or
                    (live['source_unit'] if data.get('source_type')=='NATIVE_FORMAL' else live['normalized_unit'])!=data['unit'] or
                    live['contract_version_id']!=data['contract_id']):
                    current_warning=True
            rows.append({'line':line,'data':data,'quantity_input':decimal_text(quantity),
                'amount':format(amount,'.2f') if amount is not None else None,
                'discipline_label':LABELS[line.discipline], 'historical_changed':current_warning})
        total=sum(totals.values(),Decimal('0'))
    incomplete=sum(pending.values())
    return {'rows':rows,'subtotals':[{'key':k,'label':label,'amount':format(totals[k],'.2f'),
        'pending':pending[k]} for k,label in DISCIPLINES],
        'total':format(total,'.2f'),'pending':incomplete,'complete':bool(rows) and not incomplete}


@transaction.atomic
def reference_candidates(actor,quote_id,version,records,request_key,acknowledged=False,replace_line=None):
    """Deliberate manual quotation choices; cannot mint a historical approval."""
    actor=actor_for(actor)
    owned(actor,quote_id)
    if not acknowledged:fail('请确认这些价格用于人工参考组价，未获得历史价格批准。')
    try:request_key=str(uuid.UUID(request_key))
    except (ValueError,TypeError,AttributeError):fail('操作标识无效，请重新选择。')
    if not 1<=len(records)<=100:fail('每次请选择1至100条参考价格。')
    # Unapproved PDF machine candidates stay available for tracing only, never for pricing.
    if any(r.get('kind')=='PDF' for r in records):fail('历史PDF识别候选仅供原件追溯与专项查询，不能用于组价；请改用原生Excel价格或正式发布价格。')
    records=[{**r,'item_id':str(uuid.UUID(r['item_id']))} for r in records]
    keys=[r['kind']+':'+r['item_id'] for r in records]
    from backend.core.validation import canonical_digest
    request_hash=canonical_digest({'quote':str(quote_id),'records':keys,'replace':replace_line or ''})
    prior=AuditEvent.objects.filter(actor=actor,entity_id=quote_id,payload__client_request_key=request_key).first()
    if prior:
        if prior.payload.get('client_request_sha256')!=request_hash:fail('操作标识已经用于不同的选择。')
        return owned(actor,quote_id)
    quote=lock_quote(actor,quote_id,version);before=quote_state(quote,version=quote.version-1)
    target=None
    if replace_line:
        if len(records)!=1:fail('替换人工清单价格时请选择一条参考价格。')
        target=quote.lines.filter(pk=replace_line,origin='manual').first()
        if target is None:fail('只能为本报价的人工清单选择参考价格。')
    existing={r.reference_snapshot.get('candidate_id') for r in quote.lines.all()}
    prepared=[]
    for record in records:
        identity='REFERENCE:'+record['kind']+':'+record['item_id']
        if identity in existing and target is None:continue
        row=manual_fields(name=record['item'] or '',specification=record['spec'] or '',
            unit=record['unit_value'] or '',unit_price=record['rate'] or '',quantity='',discipline='other')
        prepared.append((identity,row,record));existing.add(identity)
    if quote.lines.count()+len(prepared)>150:fail('一份报价最多150条，请拆分工程。')
    for identity,row,record in prepared:
        snapshot={'candidate_id':identity,'source_type':'MANUAL_REFERENCE','status':'USER_SELECTED_REFERENCE_UNAPPROVED',
            'name':row['name'],'specification':row['specification'],'unit':row['unit'],'unit_price':row['unit_price'],
            'project_name':record['project'],'stage_label':REFERENCE_LABEL,
            'source_file':record['path'],'reference_evidence':copy.deepcopy(record),'quote_notes':''}
        if target:
            # m2, ㎡ and 平方米 are one unit; anything else is a conversion the system never makes.
            if canonical_unit(target.reference_snapshot['unit'])!=canonical_unit(row['unit']):fail('单位与当前清单不同，请先人工核对并编辑清单，系统不自动换算。')
            prior_snapshot=copy.deepcopy(target.reference_snapshot)
            prior_snapshot.update(unit_price=row['unit_price'],reference_evidence=copy.deepcopy(record),
                status='USER_SELECTED_REFERENCE_UNAPPROVED',source_type='MANUAL_REFERENCE',
                stage_label=REFERENCE_LABEL)
            target.reference_snapshot=prior_snapshot;target.save(update_fields=['reference_snapshot'])
        else:
            QuoteLine.objects.create(quote=quote,origin='manual',reference_snapshot=snapshot,quantity=None,discipline='other')
    audit_quote(quote,'candidate_reference',before,client_request_key=request_key,client_request_sha256=request_hash)
    return quote


FEE_DEFAULTS={'quote_measures_rate':'5','quote_fees_rate':'0','quote_vat_rate':'9'}


def fee_defaults():
    """Administrator-set default rates (percent) used only to estimate fees a quote has not set."""
    from backend.workbench.runtime_config import current
    stored=current();out={}
    for key,fallback in FEE_DEFAULTS.items():
        try:
            value=Decimal(str(stored.get(key,fallback)))
            out[key]=value if 0<=value<=100 else Decimal(fallback)
        except Exception:
            out[key]=Decimal(fallback)
    return out


def percent(value,label):
    rate=manual_rate(value) if value.strip() else ''
    if rate and Decimal(rate)>100:fail(label+'应在0至100之间。')
    return rate


TAX_METHODS={'general':('add','9','一般计税 增值税 9%'),'simplified':('add','3','简易计税 征收率 3%'),
             'included':('included','','清单单价已含税，不再另计'),'custom':('add',None,'自定义税率')}


@transaction.atomic
def configure(actor,quote_id,version,*,tax_basis,tax_rate,measures_amount,notes,measures_rate='',fees_rate='',
              safety_rate='',other_measures_rate='',other_items_amount='',tax_method='',fee_category='',
              safety_amount='',regulation=None):
    """Fee parameters of one quote. A taxation method fixes the statutory rate; only 'custom' takes a typed rate."""
    from . import fee_samples
    if tax_method:
        if tax_method not in TAX_METHODS:fail('请选择计税方法。')
        tax_basis,fixed,_=TAX_METHODS[tax_method]
        if fixed is not None:tax_rate=fixed
    if tax_basis not in ('unset','included','add'):fail('请选择税费口径。')
    rate=percent(tax_rate,'税率百分数')
    if tax_basis=='add' and not rate:fail('另计税费需要明确税率。')
    measures=manual_rate(measures_amount) if measures_amount.strip() else ''
    other_items=manual_rate(other_items_amount) if other_items_amount.strip() else ''
    safety=percent(safety_rate,'安全文明施工费费率');other_measures=percent(other_measures_rate,'其他措施费费率')
    if fee_category and fee_category not in fee_samples.CATEGORY_LABELS:fail('工程类别无效。')
    safety_fixed=manual_rate(safety_amount) if safety_amount.strip() else ''
    quote=lock_quote(actor,quote_id,version);before=quote_state(quote,version=quote.version-1)
    previous=(quote.pricing_options or {}).get('regulation') or {}
    quote.pricing_options={'tax_basis':tax_basis,'tax_rate':rate if tax_basis=='add' else '','tax_method':tax_method,
                           'measures_amount':measures,'measures_rate':percent(measures_rate,'措施费费率'),
                           'safety_rate':safety,'other_measures_rate':other_measures,
                           'fees_rate':percent(fees_rate,'规费费率'),'other_items_amount':other_items,
                           'fee_category':fee_category,'safety_amount':safety_fixed,'notes':text(notes,'报价说明',3000)}
    # 按计价规定核对: recorded only from the person's own statement of the rule applied, never from a recommendation.
    # Each record fixes the amount it was checked against; any later change of that amount makes it stale.
    current=regulated_values(quote,pricing_summary(quote)['estimate'])
    records={}
    for item,statement in (regulation or {}).items():
        if item not in REGULATED or not str(statement).strip():
            continue
        statement=text(statement,REGULATED[item]+'核对依据',500)
        old=previous.get(item)
        if old and old.get('basis')==statement and old.get('value')==current[item]:
            records[item]=old
        else:
            records[item]={'basis':statement,'value':current[item],'by':actor_for(actor).get_username(),
                           'at':timezone.now().isoformat(timespec='seconds')}
    quote.pricing_options['regulation']=records
    quote.save(update_fields=['pricing_options']);audit_quote(quote,'configure',before)
    return quote


REGULATED={'safety':'安全文明施工费','fees':'规费及农民工工伤保险费','tax':'税金'}


def regulated_values(quote,estimate):
    """The figures a regulation check vouches for; a check is stale once any of them changes."""
    options=quote.pricing_options
    return {'safety':f"{estimate['safety'] or ''}|{estimate['fee_base']}",
            'fees':f"{estimate['fees']}|{options.get('fees_rate','')}|{estimate['fee_base']}",
            'tax':f"{options.get('tax_method','')}|{estimate['tax_rate']}|{estimate['tax']}"}


def money(value):
    return value.quantize(Decimal('.01'),rounding=ROUND_HALF_UP)


def rate_text(value):
    return format(value.normalize(),'f')


def pricing_summary(quote,result=None,calibration=None):
    """Complete fee composition on top of the bill (分部分项工程费).

    Measures, in order of precedence: a fixed amount; the quote's own 安全文明施工费 + 其他措施费 rates; a single
    measures rate; the recommendation from comparable real fee samples; the administrator default (labelled as such
    because no reliable samples exist). Tax follows the taxation method, never history. Unit prices are treated as
    tax-exclusive comprehensive unit prices; lines whose source states tax-inclusive prices are kept out of the tax base.
    "total"/"ready" (the formal price) still require a complete bill and explicitly chosen measures and tax.
    """
    from . import fee_calibration
    from .price_basis import line_basis,TAX_LABELS
    result=result or summary(quote);options=quote.pricing_options;defaults=fee_defaults()
    basis=options.get('tax_basis','unset')
    if calibration is None and result['rows']:
        calibration=fee_calibration.calibrate(quote,result,category=options.get('fee_category') or None)
    recommended=(calibration or {}).get('recommended')
    with localcontext() as context:
        context.prec=70
        base=Decimal(result['total'])
        # Each priced line's tax basis and fee scope come from its source table header (or formal record).
        check={'inclusive':[0,Decimal('0')],'exclusive':[0,Decimal('0')],'unknown':[0,Decimal('0')],'all_fees':[0,Decimal('0')]}
        for r in result['rows']:
            if r['amount'] is None:continue
            info=line_basis(r['data']);r['basis']=info;amount=Decimal(r['amount'])
            check[info['tax']][0]+=1;check[info['tax']][1]+=amount
            if info['scope']=='all_fees':check['all_fees'][0]+=1;check['all_fees'][1]+=amount
        included=check['inclusive'][1]
        all_fees=check['all_fees'][1]
        fee_base=base-all_fees          # lines already carrying every fee except tax get no measures or 规费 again
        safety=None;safety_rate=None;other_rate=None;measures_rate=None
        if options.get('measures_amount'):
            measures=money(Decimal(options['measures_amount']));source='amount';measures_note='已设置固定金额';measures_set=True
        elif options.get('safety_rate') or options.get('other_measures_rate') or options.get('safety_amount'):
            safety_rate=Decimal(options.get('safety_rate') or '0');other_rate=Decimal(options.get('other_measures_rate') or '0')
            source='rates';measures_set=True
            measures_note=('按本报价参数：安全文明施工费 '+('核定金额' if options.get('safety_amount') else rate_text(safety_rate)+'%')
                           +' + 其他措施费 '+rate_text(other_rate)+'%')
        elif options.get('measures_rate'):
            measures_rate=Decimal(options['measures_rate']);source='rate';measures_set=True
            measures_note='按清单合计 '+rate_text(measures_rate)+'%'
        elif recommended:
            safety_rate=recommended['safety_rate'];other_rate=recommended['other_measures_rate'];source='recommended';measures_set=False
            measures_note=(f"按 {calibration['used_count']} 个{calibration['category_label']}历史样本中位数推荐"
                           f"（可信度{calibration['credibility_label']}）")
        else:
            measures_rate=defaults['quote_measures_rate'];source='default';measures_set=False
            measures_note='缺少可靠历史样本，暂按系统默认费率 '+rate_text(measures_rate)+'% 估算，请人工核定'
        if source in ('rates','recommended'):
            safety=money(fee_base*safety_rate/100) if safety_rate is not None else None
            if options.get('safety_amount'):      # amount fixed by the user under the applicable rules
                safety=money(Decimal(options['safety_amount']));safety_rate=None
            other_measures=money(fee_base*other_rate/100)
            measures=(safety or Decimal('0'))+other_measures
            measures_rate=None if options.get('safety_amount') else (safety_rate or Decimal('0'))+other_rate
        elif source!='amount':
            measures=money(fee_base*measures_rate/100)
        other_items=money(Decimal(options['other_items_amount'])) if options.get('other_items_amount') else Decimal('0.00')
        fees_rate=Decimal(options['fees_rate']) if options.get('fees_rate') else defaults['quote_fees_rate']
        fees=money(fee_base*fees_rate/100)
        fees_note=('按清单合计 ' if options.get('fees_rate') else '按默认费率 ')+rate_text(fees_rate)+'%'
        if not options.get('fees_rate') and fees_rate==0:
            fees_note='现行北京清单格式规费含于综合单价，不另计'
        method=options.get('tax_method') or ''
        if basis=='included':
            tax_rate=Decimal('0');tax=Decimal('0.00');tax_note='清单单价已含税，不再另计'
        else:
            tax_rate=Decimal(options['tax_rate']) if basis=='add' else defaults['quote_vat_rate']
            tax=money((base-included+measures+other_items+fees)*tax_rate/100)
            label=TAX_METHODS[method][2] if method in TAX_METHODS and method!='custom' else '增值税 '+rate_text(tax_rate)+'%'
            tax_note=label if basis=='add' else '未选计税方法，暂按一般计税 '+rate_text(tax_rate)+'% 估算'
            tax_note+='；计税基数＝分部分项＋措施＋其他项目＋规费'
            if included:
                tax_note+='；含税单价子目 '+format(included,'.2f')+' 元不重复计税'
        all_in=base+measures+other_items+fees+tax
    ready=result['complete'] and measures_set and basis in ('included','add')
    estimate={'base':format(base,'.2f'),'measures':format(measures,'.2f'),'measures_note':measures_note,'measures_source':source,
        'measures_rate':rate_text(measures_rate) if measures_rate is not None else '',
        'safety_fixed':bool(options.get('safety_amount')) and source in ('rates','recommended'),
        'safety':format(safety,'.2f') if safety is not None else None,'safety_rate':rate_text(safety_rate) if safety_rate is not None else '',
        'other_measures':format(measures-(safety or Decimal('0')),'.2f'),'other_measures_rate':rate_text(other_rate) if other_rate is not None else '',
        'other_items':format(other_items,'.2f'),
        'fees':format(fees,'.2f'),'fees_note':fees_note,'fees_rate':rate_text(fees_rate),'tax':format(tax,'.2f'),'tax_note':tax_note,
        'tax_rate':rate_text(tax_rate),'tax_exempt':format(included,'.2f'),'total':format(all_in,'.2f'),
        'fee_base':format(fee_base,'.2f'),'all_fees':format(all_fees,'.2f'),
        'source_checks':source_checks(result,check),
        'basis_check':{'inclusive':(check['inclusive'][0],format(check['inclusive'][1],'.2f')),
            'exclusive':(check['exclusive'][0],format(check['exclusive'][1],'.2f')),
            'unknown':(check['unknown'][0],format(check['unknown'][1],'.2f')),
            'all_fees':(check['all_fees'][0],format(check['all_fees'][1],'.2f')),
            # If the unstated prices were in fact tax-inclusive, this much tax would be charged twice.
            'unknown_tax_risk':format(money(check['unknown'][1]*tax_rate/100),'.2f')},
        'estimated':not ready,'partial':not result['complete'],'has_rows':bool(result['rows'])}
    states=fee_states(quote,estimate,source,ready)
    estimate.update(states)
    if calibration:
        estimate['calibration']={'category_label':calibration['category_label'],'scale_label':calibration['scale_label'],
            'used_count':calibration['used_count'],'credibility':calibration['credibility'],'credibility_label':calibration['credibility_label'],
            'recommended':{k:(rate_text(v) if v is not None else '') for k,v in recommended.items()} if recommended else None}
    return {'measures':format(measures,'.2f') if measures_set else None,
            'tax':format(tax,'.2f') if ready else None,'total':format(all_in,'.2f') if ready else None,
            'ready':ready,'tax_basis':basis,'tax_basis_label':{'unset':'未设置','included':'已含税，不再另计','add':'另计税费'}[basis],'tax_rate':options.get('tax_rate',''),
            'estimate':estimate}



STATE_LABELS={'recommended':'历史样本推荐值','default':'系统默认估算','confirmed':'用户已确认参数',
              'regulation_checked':'已按计价规定核对','stale':'核对后已变更，需重新核对','estimated':'估算'}


def fee_states(quote,estimate,source,ready):
    """Three separate states: recommendation from history, parameters the user confirmed, and fees the user checked
    against the applicable pricing rules. Adopting a recommendation only ever makes a parameter "confirmed"."""
    options=quote.pricing_options;records=options.get('regulation') or {};current=regulated_values(quote,estimate)
    def regulated(item,confirmed):
        record=records.get(item)
        if record:
            return 'regulation_checked' if record.get('value')==current[item] else 'stale'
        if confirmed:
            return 'confirmed'
        if item=='safety':
            return 'recommended' if source=='recommended' else 'default' if source=='default' else 'estimated'
        return 'default' if item=='fees' else 'estimated'
    measures_state='confirmed' if source in ('amount','rates','rate') else source
    states={'safety':regulated('safety',source in ('rates','amount') or bool(options.get('safety_amount'))),
            'other_measures':measures_state,
            'fees':regulated('fees',bool(options.get('fees_rate'))),
            'tax':regulated('tax',options.get('tax_basis') in ('included','add'))}
    checked=all(states[k]=='regulation_checked' for k in REGULATED)
    overall='regulation_checked' if ready and checked else 'confirmed' if ready else 'estimated'
    labels={k:STATE_LABELS[v] for k,v in states.items()}
    pending=[REGULATED[k] for k in REGULATED if states[k]!='regulation_checked']
    return {'states':states,'state_labels':labels,'overall_state':overall,
            'overall_label':{'regulation_checked':'已按计价规定核对','confirmed':'参数已确认，尚未按计价规定核对',
                             'estimated':'估算（含历史推荐或默认值）'}[overall],
            'regulation':{k:{**v,'fresh':v.get('value')==current[k],'label':REGULATED[k]} for k,v in records.items()},
            'regulation_pending':pending}


def source_checks(result,check):
    """Fee structure of the quotations the unit prices were taken from (same file, by SHA-256)."""
    from .models import FeeSample
    shas={}
    for r in result['rows']:
        evidence=r['data'].get('reference_evidence') or {}
        sha=evidence.get('sha') or r['data'].get('source_sha256')
        if sha and r['amount'] is not None:
            shas.setdefault(sha,[]).append(Decimal(r['amount']))
    out=[]
    if check['inclusive'][0]:
        out.append({'kind':'inclusive','level':'info','count':check['inclusive'][0],'amount':format(check['inclusive'][1],'.2f'),
                    'text':'单价为含税价（原件表头注明），已从计税基数扣除，不重复计税'})
    if check['all_fees'][0]:
        out.append({'kind':'all_fees','level':'info','count':check['all_fees'][0],'amount':format(check['all_fees'][1],'.2f'),
                    'text':'单价已含除税金外全部取费（原件表头注明），不再计取措施费和规费'})
    if check['unknown'][0]:
        out.append({'kind':'unknown','level':'warn','count':check['unknown'][0],'amount':format(check['unknown'][1],'.2f'),
                    'text':'单价来源未注明含税口径，按不含税综合单价计税；如实为含税价，将重复计税'})
    if not shas:
        return out
    samples={}
    for sample in FeeSample.objects.filter(source_sha256__in=list(shas)).only('source_sha256','amounts','table_format'):
        samples.setdefault(sample.source_sha256,sample)
    groups={'legacy_fees':[0,Decimal('0')],'zero_measures':[0,Decimal('0')],'mgmt_extra':[0,Decimal('0')]}
    for sha,amounts in shas.items():
        sample=samples.get(sha)
        if not sample:
            continue
        a=sample.amounts
        key=('legacy_fees' if 'fees' in a else 'zero_measures' if Decimal(a.get('measures','0'))==0 else
             'mgmt_extra' if 'management_profit' in a else None)
        if key:
            groups[key][0]+=len(amounts);groups[key][1]+=sum(amounts,Decimal('0'))
    texts={'legacy_fees':'来源报价按旧格式单列规费，单价不含规费；如需与原口径一致，应在规费中计取',
           'zero_measures':'来源报价措施费为0，单价可能已含措施费；按费率另计措施费前请核对，避免重复',
           'mgmt_extra':'来源报价在汇总中另计企业管理费、利润，单价未含该部分'}
    for key,(count,amount) in groups.items():
        if count:
            out.append({'kind':key,'level':'warn','count':count,'amount':format(amount,'.2f'),'text':texts[key]})
    return out
