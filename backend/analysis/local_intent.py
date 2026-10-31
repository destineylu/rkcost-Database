"""Explicit rule extraction for offline use; semantic understanding is BGE retrieval.

This is not an LLM. Unknown contractual conditions stay unknown. The entire
requirement is retained as the embedding query, not reduced to extracted tokens.
"""
import re
from django.core.exceptions import ValidationError
from django.utils import timezone

def understand(text):
    if not isinstance(text,str) or not 2<=len(text.strip())<=2000:
        raise ValidationError('请填写2至2000字工程需求')
    intent={k:'' for k in ['query','project','building','year_from','year_to','unit','stage','category','scope','tax_basis','supply_mode']}
    intent['query']=text.strip()[:150]
    building=re.search(r'(?<![A-Za-z])([ABCＡＢＣ]座)',text)
    if building:intent['building']=building[1]
    years=re.findall(r'(?<!\d)(20\d{2})(?!\d)',text)
    if years:intent['year_from']=min(years);intent['year_to']=max(years)
    relative=re.search(r'近([一二三四五两1-5])年',text)
    if relative:
        n={'一':1,'二':2,'两':2,'三':3,'四':4,'五':5}.get(relative[1])
        if n is None:n=int(relative[1])
        intent['year_from']=str(timezone.localdate().year-n+1);intent['year_to']=str(timezone.localdate().year)
    explicit=re.search(r'(?:单位|计量单位)\s*[:：为]\s*(平方米|立方米|工日|小时|m²|m2|m³|m3|米|台|套|项|片)',text)
    if explicit:intent['unit']=explicit[1]
    if '未含税' in text or '不含税' in text:intent['tax_basis']='excluded'
    elif '已含税' in text:intent['tax_basis']='included'
    intent['stage']=next((v for k,v in [('合同价','CONTRACT'),('结算价','SETTLEMENT'),('投标价','BID'),('预算价','BUDGET'),('报价阶段','QUOTATION')] if k in text),'')
    intent['scope']='办公区域' if '办公区域' in text else ''
    intent['missing']=[label for key,label in [('unit','计量单位'),('tax_basis','税费口径'),('supply_mode','供料范围')] if not intent[key]]
    intent['missing']+=['施工规格及工艺需对照原清单','计量规则与适用范围需确认']
    return intent,{'provider':'LOCAL_RULES_WITH_BGE','model':'显式条件规则解析＋本地BGE语义检索',
                   'remote_called':False,'llm_understanding':False,'semantic_query':text.strip()[:500]}


WORK_TYPES=[('装修恢复','装修恢复'),('恢复','装修恢复'),('改造','改造工程'),('维修','维修工程'),('维保','维保服务'),('维护','维保服务'),('新建','新建工程'),('更换','更换工程'),('清洗','清洗服务')]
WORK_ITEMS=['拆除','吊顶','石膏板','矿棉板','乳胶漆','涂料','墙面','地面','地毯','地砖','墙砖','石材','木饰面','隔墙','玻璃','门','防水','卫生间','洁具','空调','风机盘管','风管','新风','通风','照明','灯具','电气','配电','弱电','消防','喷淋','给排水','管道','标识','绿植']


def describe(text):
    """Display-only facts read from the wording; never used for pricing or matching."""
    text=str(text or '')
    facts={}
    building=re.search(r'(?<![A-Za-z])([ABCＡＢＣ]座)',text)
    floor=re.search(r'(\d{1,2}(?:\s*[-~至、]\s*\d{1,2})?)\s*(?:层|F|楼)(?!梯)',text)
    if building or floor:facts['位置']=(building[1] if building else '')+((floor[1].replace(' ','')+'层') if floor else '')
    area=re.search(r'(\d+(?:\.\d+)?)\s*(㎡|m²|m2|平方米|平米)',text)
    if area:facts['面积']=area[1]+'㎡'
    kind=next((label for word,label in WORK_TYPES if word in text),'')
    if kind:facts['工程类型']=kind
    items=[w for w in WORK_ITEMS if w in text]
    if items:facts['施工内容']='、'.join(items)
    return facts
