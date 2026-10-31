"""Local-only assistance boundary. Never publishes, approves or sends documents."""
from dataclasses import dataclass
import re

@dataclass(frozen=True)
class AssistanceRequest:
    text:str
    purpose:str='historical_search'

def local_suggestions(request):
    if request.purpose not in ('historical_search','specification_unit','quotation_explanation'):raise ValueError('Unsupported assistance purpose')
    if not isinstance(request.text,str) or not 1<=len(request.text)<=500:raise ValueError('Expected 1 to 500 characters')
    query=re.sub(r'^(?:请|帮我|查询|查找|搜索|一下|历史|的|价格|造价|材料|工程|[，,。\s])+','',request.text).strip()[:150]
    units=list(dict.fromkeys(re.findall(r'\b(?:m2|m3|m²|m³|mm|cm|m|kg)\b|平方米|立方米|台|套|樘',request.text)))
    return {'provider':'LOCAL_RULES_ONLY','suggested_query':query or request.text[:150],'unit_spelling_suggestions':units,'requires_user_confirmation':True,
        'remote_called':False,'price_approved':False,'settlement_approved':False,'explanation':'仅提取本地检索词和单位文字建议，沿用统一搜索及原授权；不生成目标价格或审批结论。'}

class RemoteModelBoundary:
    """Reserved interface; an explicit authorization would still need a real adapter."""
    def infer(self,request,*,explicit_data_authorization=False):
        if not explicit_data_authorization:raise PermissionError('No authorization to send confidential business data')
        raise NotImplementedError('Remote inference adapter intentionally not connected in this phase')
