"""Evidence-backed identity observations. No inference of authority, payment or dates.

Bank accounts, tax IDs, phone numbers and named staff are not identity features.
Source raw text remains in the original parser evidence, not in broad catalog search.
"""
import re
import unicodedata

VERSION='T09-identity-v2'
NUMBER=r'RK[-‐‑–—－]F[-‐‑–—－]GC[-‐‑–—－]\d{4}[-‐‑–—－]\d{3}'


def normalized(value):
    return re.sub(r'\s+','',unicodedata.normalize('NFKC',value or '')).replace('—','-').replace('–','-').replace('－','-')


def observe_text_v1(text,evidence_id,locator):
    """Only explicitly labeled fields; dates retain the role indicated in text."""
    result=[]
    def add(field,value,role='body_text'):
        result.append({'field':field,'value_raw':value,'evidence_id':str(evidence_id),'locator':locator,
            'basis':role,'business_confirmed':False})
    value=unicodedata.normalize('NFKC',text)
    for match in re.finditer(r'合同编号\s*[:：]\s*([^\s\t]+)?',value):
        token=match.group(1)
        add('contract_number',token if token and re.fullmatch(NUMBER,token) else None)
    title=re.search(r'工程名称\s*[:：]\s*([^\t\r\n]+)',text)
    if title:add('project_title',title.group(1).strip())
    for field,pattern in [('party_a',r'^\s*(?:甲\s*方|发包人(?:\s*\(全称\))?)\s*[:：]\s*(.+)$'),
                          ('party_b',r'^\s*(?:乙\s*方\s*[:：]\s*)+(.+)$'),
                          ('party_b',r'^\s*承包人(?:\s*\(全称\))?\s*[:：]\s*(.+)$')]:
        match=re.search(pattern,value)
        if match:add(field,match.group(1).strip())
    for role in ['计划开工日期','计划竣工日期','签订日期','签约日期','合同有效期']:
        if role not in value:continue
        dates=re.findall(r'(\d{4})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日',value)
        for year,month,day in dates:add('date_mention',f'{year}-{int(month):02}-{int(day):02}',role)
    for match in re.finditer(r'(20\d{2})\s*年\s*[《<]',value):
        add('standard_reference_year',match.group(1),'referenced_standard_not_contract_date')
    for match in re.finditer(r'(?:人民币\s*\(小写\)|含税价|除税价)\s*[:：]?\s*([\d,]+\.\d+)',value):
        add('amount_mention',match.group(1),'labeled_amount_raw_not_paid_or_normalized')
    if '工日' in value:
        for match in re.finditer(r'(\d+)\s*小时',value):add('workday_hours',match.group(1),'pricing_scope_not_contract_identity')
    return result


def observe_text(text,evidence_id,locator):
    """Keep signature placeholders/fragments apart from explicitly named parties.

    v1 remains callable only to reproduce its frozen, unapproved packet.
    Party values in v2 preserve original punctuation; comparison normalizes later.
    """
    result=[r for r in observe_text_v1(text,evidence_id,locator) if r['field'] not in ['party_a','party_b']]
    labels=list(re.finditer(r'(?:甲\s*方|乙\s*方|发包人|承包人)\s*(?:[（(]全称[）)])?\s*[:：]',text))
    # Repeated identical 乙方 labels are a document typo, whereas two different
    # parties on one signature-form line can contain truncated company names.
    kinds={re.sub(r'\s','',m.group(0)).split('：')[0].split(':')[0] for m in labels}
    if len(kinds)>1:
        return result+[{'field':'party_form_line','value_raw':text,'evidence_id':str(evidence_id),'locator':locator,
            'basis':'signature_form_or_multi_party_line_not_identity','business_confirmed':False}]
    patterns=[('party_a',r'^\s*(?:甲\s*方|发包人(?:\s*[（(]全称[）)])?)\s*[:：]\s*(.+)$'),
              ('party_b',r'^\s*(?:乙\s*方\s*[:：]\s*)+(.+)$'),
              ('party_b',r'^\s*承包人(?:\s*[（(]全称[）)])?\s*[:：]\s*(.+)$')]
    for field,pattern in patterns:
        match=re.search(pattern,text)
        if not match:continue
        value=match.group(1).strip()
        form=bool(re.fullmatch(r'[（(](?:盖章|签章|签字)[）)]\s*_*',value))
        result.append({'field':'party_form_line' if form else field,'value_raw':value,
            'evidence_id':str(evidence_id),'locator':locator,'basis':'signature_placeholder_not_identity' if form else 'body_text',
            'business_confirmed':False})
    return result


def filename_observations(path,evidence_id):
    observations=[{'field':'path_contract_number','value_raw':m.group(0),'basis':'filename_only_weak',
        'evidence_id':str(evidence_id),'locator':{'kind':'file'},'business_confirmed':False} for m in re.finditer(NUMBER,path)]
    return observations+[{'field':'directory_year','value_raw':m.group(1),'basis':'directory_only_not_contract_date',
        'evidence_id':str(evidence_id),'locator':{'kind':'file'},'business_confirmed':False} for m in re.finditer(r'(?:^|[\\/])(20\d{2})年(?:[\\/]|$)',path)]


def compare_identities(source,anchor,*,check_multiplicity=True):
    """Reasons/conflicts, never a percentage or an automatic business decision."""
    reasons=[];conflicts=[]
    for field in ['contract_number','party_a','party_b','project_title']:
        left={normalized(r['value_raw']) for r in source if r['field']==field and r['value_raw']}
        right={normalized(r['value_raw']) for r in anchor if r['field']==field and r['value_raw']}
        if not left or not right:continue
        if left & right:reasons.append('explicit_'+field+'_agrees')
        else:conflicts.append(field+'_differs')
        if check_multiplicity and (len(left)>1 or len(right)>1):conflicts.append(field+'_multiple_values')
    directory={r['value_raw'] for r in source if r['field']=='directory_year'}
    signing={r['value_raw'][:4] for r in source if r['field']=='date_mention' and r['basis'] in ['签订日期','签约日期']}
    if directory and signing and not directory & signing:conflicts.append('directory_year_differs_from_explicit_signing_date')
    # A 2021 reference standard in a 2026 folder is not a 2021 signing date.
    return {'reasons':reasons,'conflicts':conflicts,'decision':'candidate_only','formal_accuracy':None}
