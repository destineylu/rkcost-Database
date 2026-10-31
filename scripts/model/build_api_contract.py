"""T05 OpenAPI contract generator; it does not implement or expose routes."""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

def ref(name): return {'$ref': '#/components/schemas/' + name}
def obj(properties, required=()):
    value = {'type': 'object', 'additionalProperties': False, 'properties': properties}
    if required: value['required'] = list(required)
    return value
def array(item): return {'type': 'array', 'items': item}
UUID = {'type': 'string', 'format': 'uuid'}
TEXT = {'type': 'string'}
NULL_TEXT = {'type': 'string', 'nullable': True}
DECIMAL = {'type': 'string', 'nullable': True, 'pattern': r'^-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?$',
           'description': 'Exact decimal string or null; 28 total / 10 fractional digits validated by server; no rounding on input.'}
STATE = {'type': 'string', 'enum': ['unknown', 'provided_unconfirmed', 'confirmed', 'confirmed_zero', 'conflicted']}

schemas = {
 'Error': obj({'code': TEXT, 'message': TEXT, 'request_id': UUID, 'issues': array(obj({'field': TEXT, 'reason_code': TEXT}, ['field', 'reason_code']))}, ['code', 'message', 'request_id', 'issues']),
 'Attribute': obj({'value': {'nullable': True}, 'raw': NULL_TEXT, 'unit': NULL_TEXT,
                   'state': {'type': 'string', 'enum': ['unknown', 'suggested', 'confirmed', 'conflicted']},
                   'provenance': {'type': 'object'}, 'evidence_ids': array(UUID)}, ['value', 'state']),
 'Attributes': {'type': 'object', 'additionalProperties': ref('Attribute')},
 'AttributeInput': obj({'value': {'nullable': True}, 'raw': NULL_TEXT, 'unit': NULL_TEXT}, ['value']),
 'AttributesInput': {'type': 'object', 'additionalProperties': ref('AttributeInput')},
 'SourceOccurrence': obj({'id': UUID, 'asset_id': UUID, 'sha256': TEXT, 'controlled_copy_verified': {'type': 'boolean'}, 'context_id': UUID}, ['id', 'asset_id', 'sha256', 'controlled_copy_verified']),
 'EvidenceReference': obj({'id': UUID, 'source_occurrence_id': UUID, 'locator': {'type': 'object'}, 'text_kind': TEXT}, ['id', 'source_occurrence_id', 'locator', 'text_kind']),
 'Revision': obj({'id': UUID, 'line_id': UUID, 'revision': {'type': 'integer', 'minimum': 1}, 'snapshot_sha256': TEXT,
                 'name_raw': NULL_TEXT, 'name_candidate': NULL_TEXT, 'specification_raw': NULL_TEXT, 'specification_candidate': NULL_TEXT,
                 'unit_raw': NULL_TEXT, 'unit_id': NULL_TEXT, 'unit_price': DECIMAL,
                 'stage': TEXT, 'evidence': array(ref('EvidenceReference')), 'blocking_issues': array(TEXT),
                 'usable_for_pricing': {'type': 'boolean', 'readOnly': True}}, ['id', 'line_id', 'revision', 'unit_price', 'evidence', 'usable_for_pricing']),
 'RevisionList': obj({'items': array(ref('Revision')), 'next_cursor': NULL_TEXT}, ['items', 'next_cursor']),
 'CorrectionInput': obj({'reason': {'type': 'string', 'minLength': 1}, 'primary_evidence_id': UUID,
                       'candidate_name': NULL_TEXT, 'candidate_specification': NULL_TEXT,
                       'unit_raw': NULL_TEXT, 'unit_price_raw': DECIMAL, 'attributes': ref('AttributesInput')}, ['reason', 'primary_evidence_id']),
 'ReviewInput': obj({'round': {'type': 'integer', 'minimum': 1}, 'slot': {'type': 'string', 'enum': ['review_1', 'review_2', 'arbitration']},
                   'outcome': {'type': 'string', 'enum': ['accept', 'reject', 'needs_evidence']}, 'label': {'type': 'object'},
                   'reason': {'type': 'string', 'minLength': 1}, 'evidence_ids': array(UUID)}, ['round', 'slot', 'outcome', 'label', 'reason', 'evidence_ids']),
 'ReviewResult': obj({'id': UUID, 'price_revision_id': UUID, 'slot': TEXT, 'outcome': TEXT, 'created_at': {'type': 'string', 'format': 'date-time'}}, ['id', 'price_revision_id', 'slot', 'outcome']),
 'PublicationInput': obj({'review_1_id': UUID, 'review_2_id': UUID, 'arbitration_id': {**UUID, 'nullable': True},
                        'authority_evidence_id': UUID, 'approved_scope': {'type': 'object'}, 'snapshot_sha256': TEXT},
                       ['review_1_id', 'review_2_id', 'authority_evidence_id', 'approved_scope', 'snapshot_sha256']),
 'PublicationResult': obj({'id': UUID, 'price_revision_id': UUID, 'status': {'type': 'string', 'enum': ['published']}}, ['id', 'price_revision_id', 'status']),
 'RequestInput': obj({'intent': {'type': 'string', 'enum': ['project_reference', 'line_reference', 'framework_draft']},
                     'raw_description': {'type': 'string', 'minLength': 1}, 'business_category': {'type': 'string', 'enum': ['restoration', 'repair', 'alteration', 'procurement', 'maintenance', 'unknown']},
                     'location': {'type': 'object'}, 'work_family': NULL_TEXT, 'attributes': ref('AttributesInput'),
                     'quantity': DECIMAL, 'unit_raw': NULL_TEXT, 'agreement_version_id': {**UUID, 'nullable': True},
                     'work_date': {'type': 'string', 'format': 'date', 'nullable': True}}, ['intent', 'raw_description', 'quantity']),
 'RequestResult': obj({'id': UUID, 'request_id': UUID, 'revision': {'type': 'integer', 'minimum': 1}, 'quantity': DECIMAL,
                      'quantity_state': STATE, 'missing_conditions': array(TEXT)}, ['id', 'request_id', 'revision', 'quantity', 'quantity_state', 'missing_conditions']),
 'ReferenceInput': obj({'request_snapshot_id': UUID, 'allowed_price_stages': array(TEXT)}, ['request_snapshot_id', 'allowed_price_stages']),
 'ReferenceResult': obj({'status': {'type': 'string', 'enum': ['reference', 'needs_information', 'insufficient_history', 'rejected']},
                       'adopted': array(obj({'price_revision_id': UUID, 'price_publication_id': UUID, 'unit_price': DECIMAL,
                                            'reason_codes': array(TEXT), 'evidence': array(ref('EvidenceReference'))}, ['price_revision_id', 'price_publication_id', 'unit_price', 'reason_codes', 'evidence'])),
                       'excluded': array(obj({'candidate_id': UUID, 'reason_codes': array(TEXT)}, ['candidate_id', 'reason_codes'])),
                       'missing_conditions': array(TEXT), 'independent_case_count': {'type': 'integer', 'minimum': 0},
                       'total': DECIMAL}, ['status', 'adopted', 'excluded', 'missing_conditions', 'independent_case_count', 'total']),
 'WorkOrderInput': obj({'key': TEXT, 'agreement_version_id': UUID, 'request_snapshot_id': UUID, 'work_date': {'type': 'string', 'format': 'date', 'nullable': True}}, ['key', 'agreement_version_id', 'request_snapshot_id']),
 'WorkOrderResult': obj({'id': UUID, 'key': TEXT, 'revision': {'type': 'integer', 'minimum': 1}, 'agreement_version_id': UUID}, ['id', 'key', 'revision', 'agreement_version_id']),
 'DraftInput': obj({'rule_version_id': {**UUID, 'nullable': True}}, []),
 'DraftResult': obj({'id': UUID, 'revision': {'type': 'integer', 'minimum': 1}, 'total': DECIMAL, 'readiness': TEXT, 'blocking_issues': array(TEXT)}, ['id', 'revision', 'total', 'readiness', 'blocking_issues']),
 'MeasurementInput': obj({'quantity': DECIMAL, 'unit_raw': TEXT, 'evidence_ids': array(UUID),
                         'zero_reason': NULL_TEXT, 'derivation': {'type': 'object'}}, ['quantity', 'unit_raw', 'evidence_ids']),
 'SelectionInput': obj({'price_revision_id': UUID, 'request_snapshot_id': UUID}, ['price_revision_id', 'request_snapshot_id']),
 'PriceRequestInput': obj({'request_snapshot_id': UUID, 'reason': TEXT, 'evidence_ids': array(UUID)}, ['request_snapshot_id', 'reason', 'evidence_ids']),
 'RuleInput': obj({'reason': TEXT, 'definition': {'type': 'object'}, 'evidence_ids': array(UUID)}, ['reason', 'definition', 'evidence_ids']),
 'RuleResult': obj({'id': UUID, 'version': {'type': 'integer', 'minimum': 1}, 'state': {'type': 'string', 'enum': ['draft', 'approved']}, 'sha256': TEXT}, ['id', 'version', 'state', 'sha256'])}

responses = {str(c): {'description': text, 'content': {'application/json': {'schema': ref('Error')}}}
             for c, text in [(400, 'Malformed input'), (401, 'Authentication required'), (403, 'Operation permission denied'),
                             (404, 'Not found or source inaccessible; no existence/path leak'),
                             (409, 'Version/idempotency/readiness conflict'), (422, 'Field/scope validation failed'), (428, 'Required precondition missing')]}
paths = {}

def operation(path, method, summary, output, task, input_=None, permission='source_access', concurrency=False):
    parameters = [{'name': part[1:-1], 'in': 'path', 'required': True, 'schema': UUID}
                  for part in path.split('/') if part.startswith('{')]
    if method != 'get':
        parameters.extend([{'name': 'Idempotency-Key', 'in': 'header', 'required': True, 'schema': UUID},
                           {'name': 'X-CSRFToken', 'in': 'header', 'required': True, 'schema': TEXT}])
    if concurrency:
        parameters.append({'name': 'If-Match', 'in': 'header', 'required': True, 'schema': {'type': 'string', 'pattern': '^"[1-9][0-9]*"$'}})
    success = '200' if method == 'get' or path.endswith(('/calculate', '/references')) else '201'
    op = {'operationId': method + '_' + path.strip('/').replace('/', '_').replace('{', '').replace('}', '').replace('-', '_'),
          'summary': summary, 'parameters': parameters, 'x-implementation-status': 'contract-only',
          'x-implementation-task': task, 'x-required-permission': permission,
          'responses': {success: {'description': 'Success', 'content': {'application/json': {'schema': ref(output)}}}, **responses}}
    if input_:
        op['requestBody'] = {'required': True, 'content': {'application/json': {'schema': ref(input_)}}}
    paths.setdefault(path, {})[method] = op

operation('/source-occurrences', 'post', '上传文件并登记业务出现位置；服务端重算指纹，不接受服务器路径', 'SourceOccurrence', 'T06', permission='ingest')
paths['/source-occurrences']['post']['requestBody'] = {'required': True, 'content': {'multipart/form-data': {'schema': obj({'file': {'type': 'string', 'format': 'binary'}, 'cluster_id': {**UUID, 'nullable': True}, 'source_reference': TEXT}, ['file', 'source_reference'])}}}
operation('/price-revisions', 'get', '复核候选列表；先按来源权限过滤', 'RevisionList', 'T09/T10', permission='source_review')
paths['/price-revisions']['get']['parameters'] += [{'name': 'cursor', 'in': 'query', 'schema': TEXT}, {'name': 'limit', 'in': 'query', 'schema': {'type': 'integer', 'minimum': 1, 'maximum': 100, 'default': 30}}]
operation('/price-revisions/{id}', 'get', '有权限的复核详情，原文与摘要分开', 'Revision', 'T10', permission='source_review')
operation('/price-lines/{id}/revisions', 'post', '更正生成新快照；旧版本不覆盖', 'Revision', 'T10', 'CorrectionInput', 'source_review', True)
operation('/price-revisions/{id}/reviews', 'post', '独立标注；身份由会话确定，不能代填第二人', 'ReviewResult', 'T10', 'ReviewInput', 'source_review')
operation('/price-revisions/{id}/publication', 'post', '在事务中重新校验双审、权威版本、证据、口径及未决问题', 'PublicationResult', 'T10', 'PublicationInput', 'publish_price', True)
operation('/evidence/{id}/content', 'get', '再次鉴权后流式返回受控副本；客户端不能指定路径', 'EvidenceReference', 'T11')
paths['/evidence/{id}/content']['get']['responses']['200'] = {'description': 'Verified evidence attachment', 'headers': {'Content-Disposition': {'schema': TEXT}, 'X-Content-Type-Options': {'schema': {'type': 'string', 'enum': ['nosniff']}}}, 'content': {'application/octet-stream': {'schema': {'type': 'string', 'format': 'binary'}}}}
operation('/request-snapshots', 'post', '保存提报；未确认数量与属性不自动升级', 'RequestResult', 'T12', 'RequestInput', 'request_submit')
operation('/request-snapshots/{id}/revisions', 'post', '需求修改生成新版本，候选选择随之失效', 'RequestResult', 'T12/T24', 'RequestInput', 'request_submit', True)
operation('/references', 'post', '只返回有权限且已发布适用范围内的参考；不足时总额为null', 'ReferenceResult', 'T13/T15', 'ReferenceInput', 'reference_query')
operation('/contracts/{id}/rule-versions', 'post', '保存规则草案；定义不等于批准', 'RuleResult', 'T17', 'RuleInput', 'rule_review', True)
operation('/work-orders', 'post', '工单绑定明确的框架版本，不按目录别名猜测', 'WorkOrderResult', 'T18', 'WorkOrderInput', 'work_order_submit')
operation('/work-orders/{id}/drafts', 'post', '保存不完整草稿也不补零价', 'DraftResult', 'T18', 'DraftInput', 'settlement_review', True)
operation('/settlement-lines/{id}/measurement', 'post', '现场量确认与价格批准分开；明确0需原因及证据', 'DraftResult', 'T18/T24', 'MeasurementInput', 'quantity_confirm', True)
operation('/settlement-lines/{id}/selection', 'post', '一行只能引用单一价版本；需求更正后重验', 'DraftResult', 'T18/T24', 'SelectionInput', 'settlement_review', True)
operation('/settlement-lines/{id}/price-requests', 'post', '清单外核价请求；未核价不得按0计入', 'DraftResult', 'T24', 'PriceRequestInput', 'price_request', True)
operation('/settlement-drafts/{id}/calculate', 'post', '确定性复算并记录输入快照；缺项返回阻断/部分就绪', 'DraftResult', 'T17/T18', permission='settlement_review', concurrency=True)
operation('/settlement-drafts/{id}/approval', 'post', '全部就绪才批准并冻结；服务端重新检查', 'DraftResult', 'T19', permission='settlement_approve', concurrency=True)

document = {'openapi': '3.0.3', 'info': {'title': '造价参考与结算系统接口契约', 'version': 'T05-contract-v1',
            'description': 'T05仅接口契约，全部路由尚未实现。数量与金额均为十进制字符串或null。身份/批准状态由服务端控制。'},
            'servers': [{'url': '/api/v1'}], 'security': [{'sessionCookie': []}], 'paths': paths,
            'components': {'securitySchemes': {'sessionCookie': {'type': 'apiKey', 'in': 'cookie', 'name': 'sessionid'}}, 'schemas': schemas}}
(ROOT / 'docs/api').mkdir(parents=True, exist_ok=True)
(ROOT / 'docs/api/openapi.yaml').write_text('# YAML 1.2 JSON subset; generated by scripts/model/build_api_contract.py\n' + json.dumps(document, ensure_ascii=False, indent=2) + '\n', encoding='utf8')
print(json.dumps({'paths': len(paths), 'operations': sum(len(v) for v in paths.values()), 'schemas': len(schemas)}))
