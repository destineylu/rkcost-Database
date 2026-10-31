"""Deterministic native-BOQ projections; immutable cells are never overwritten.

Only the existing cent-level amount comparison is applied to monetary totals.
Quantity/rate precision is never rounded. Unknown units never become guessed units.
"""
from decimal import Decimal,InvalidOperation,localcontext,ROUND_HALF_UP
from django.core.exceptions import ValidationError
from backend.workbench.pdf_formal_publication import UNIT_ALIASES,money

RULE='NATIVE-TECHNICAL-v1'
CENT=Decimal('.01')
# Deliberately narrow: kg/t are not existing Registry unit IDs; Nos/Sum/Lm
# require explicit interpretation and are not guessed from an English abbreviation.
UNIT_TEXT={'M2':'m2','M²':'m2','M3':'m3','M³':'m3','M':'m',
           'Set':'set','Sets':'set','sets':'set','Job':'job',
           'cm²':'cm2','cm2':'cm2','平方厘米':'cm2'}

def decimal_literal(raw):
    if not isinstance(raw,str) or not raw.strip() or ',' in raw or '￥' in raw:
        raise ValueError('需要原始十进制数值，不能自动猜测分隔符或货币符号')
    try:value=Decimal(raw)
    except InvalidOperation:raise ValueError('原始数值无法解析')
    if not value.is_finite() or abs(value)>=Decimal('1e18'):
        raise ValueError('数值非有限值或超过现有存储容量')
    return value

def represent(raw,field):
    value=decimal_literal(raw)
    try:money(raw);return value,None
    except ValueError:pass
    with localcontext() as ctx:
        ctx.prec=max(70,len(value.as_tuple().digits)+5)
        exact=value.normalize()
        if exact.as_tuple().exponent>=-10:
            return value,{'field':field,'raw':raw,'effective':format(exact,'f'),'rule':'EXACT_TRAILING_ZERO_REMOVAL'}
        if field=='amount':
            cents=value.quantize(CENT,rounding=ROUND_HALF_UP)
            return cents,{'field':field,'raw':raw,'effective':format(cents,'f'),'rule':'EXISTING_AMOUNT_CENT_COMPARISON',
                          'rounding':'ROUND_HALF_UP','original_decimal_retained':True}
    raise ValueError('数量或单价超过10位小数，需核对原始计价精度；不自动舍入')

def inspect(row):
    issues=[];changes=[];values={}
    resolution=getattr(row,'technical_resolution',None)
    if resolution and resolution.disposition=='COST_ANALYSIS_NOT_BOQ':
        return {'ok':False,'excluded':True,'issues':[{'kind':'composition','message':'组成分析行不是主清单'}],'changes':[],'values':{}}
    rate=resolution.verified_rate_raw if resolution and resolution.disposition=='COLUMN_ALIGNED_ARITHMETIC' else row.unit_price_raw
    for field,raw in [('quantity',row.quantity_raw),('rate',rate),('amount',row.amount_raw)]:
        try:
            values[field],change=represent(raw,field)
            if change:changes.append(change)
        except ValueError as exc:issues.append({'kind':'precision' if '精度' in str(exc) else 'numeric','field':field,'message':str(exc)})
    unit=row.unit.strip()
    normalized=next((key for key,aliases in UNIT_ALIASES.items() if unit in aliases),None)
    if normalized is None and unit in UNIT_TEXT:
        normalized=UNIT_TEXT[unit];changes.append({'field':'unit','raw':row.unit,'effective':normalized,'rule':'EXPLICIT_UNIT_TEXT_ALIAS'})
    if normalized is None:issues.append({'kind':'unit','message':'单位尚无明确文字规范规则，不换算或猜测：'+row.unit})
    values['unit_id']=normalized
    if all(k in values for k in ('quantity','rate','amount')):
        with localcontext() as ctx:
            ctx.prec=80
            calculated=(values['quantity']*values['rate']).quantize(CENT,rounding=ROUND_HALF_UP)
            amount=values['amount'].quantize(CENT,rounding=ROUND_HALF_UP)
        if values['quantity']<0 or values['rate']<=0:
            issues.append({'kind':'numeric','message':'数量负数或单价非正数，需专项业务核对'})
        if calculated!=amount:issues.append({'kind':'arithmetic','message':'数量×单价与原合价到分不一致','calculated':format(calculated,'f'),'amount':format(amount,'f')})
    return {'ok':not issues,'excluded':False,'issues':issues,'changes':changes,'values':values}

def adapted(row):
    report=inspect(row)
    if not report['ok']:raise ValidationError('；'.join(i['message'] for i in report['issues']))
    values=report['values']
    # The canonical literal for exact-zero removal must itself fit DecimalField.
    for c in report['changes']:
        if c['field'] in values:values[c['field']]=Decimal(c['effective'])
    return values,report['changes']
