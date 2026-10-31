"""Local source observations only. Never OCR, join suppliers or approve facts."""
import re,json,hashlib,zipfile
from pathlib import Path
from collections import deque,Counter
from xml.etree import ElementTree as ET

COMPANY=re.compile(r'[\u4e00-\u9fffA-Za-z0-9（）()·]{4,60}(?:有限责任公司|股份有限公司|有限公司|工程队)')
CODE=re.compile(r'RK[-－—]\s*[A-ZＡ-Ｚ]{1,3}[-－—][A-ZＡ-Ｚ]{1,4}[-－—]\d{4}[-－—]\d{2,4}(?:[-－—]\d{1,2})?',re.I)
DATES=re.compile(r'20\d{2}[年./-]\s*\d{1,2}[月./-]\s*\d{1,2}日?')
MONEY=re.compile(r'(?:合同金额|合同总价|签约合同价|含税总价|合计|总计)[：:\s人民币￥¥]*([0-9][0-9,，]*[.．]?[0-9]*)\s*(万元|元)?')
VERSION='BUSINESS-SOURCE-CANDIDATE-1'

def enrich_packages(packages):
    """Only enrich saved observations; no second source parse or data import."""
    regrouped={}
    for package in packages:
        root=Path(package['package'].split('::',1)[0])
        for source in package['sources']:
            path=Path(source['path']);key=str(root)+'::'+package_key(root,path)
            group=regrouped.setdefault(key,{'package':key,'title':package_key(root,path).split('/')[-1],'sources':[],
                'supplier_names':[],'dates':[],'amounts':[],'contract_codes':[],'technical_only':True,'rule_version':VERSION})
            group['sources'].append(source)
            for field in ('supplier_names','dates','amounts'):group[field]+=[item for item in package.get(field,[]) if item.get('source_path')==source['path']]
            group['contract_codes']=sorted(set(group['contract_codes']+[m.group(0) for m in CODE.finditer(str(path.relative_to(root)))]))
    packages=list(regrouped.values())
    for package in packages:
        package['is_supplement_candidate']=bool(re.search(r'补充|增补|变更',package['title']))
        package['contract_type_candidate']='framework' if '框架' in package['title'] else 'supplement' if package['is_supplement_candidate'] else 'contract'
        for source in package['sources']:
            path=source['path']
            source['building_candidates']=list(dict.fromkeys(re.findall(r'[ABCＤEABＣ、和及]{1,12}座',path)))
            source['floor_candidates']=list(dict.fromkeys(re.findall(r'(?:地下|地上)?(?:B\d{1,2}|\d{1,2})(?:[-至、](?:B)?\d{1,2})?层',path,re.I)))
            hints=observe_text(Path(path).stem,{'kind':'file'},'FILE_NAME_HINT_UNVERIFIED')
            known={(x['value'],x['source_path'],x.get('method')) for x in package['supplier_names']}
            for hint in hints['supplier_names']:
                record={**hint,'source_path':path,'source_sha256':source['sha256']}
                if (record['value'],path,record['method']) not in known:package['supplier_names'].append(record)
    return packages

def digest_file(path):
    h=hashlib.sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda:stream.read(1048576),b''):h.update(chunk)
    return h.hexdigest()

def observe_text(text,location,method):
    return {'supplier_names':[{'value':m.group(0),'locator':location,'method':method} for m in COMPANY.finditer(text)][:30],
        'dates':[{'value':m.group(0),'locator':location,'method':method} for m in DATES.finditer(text)][:30],
        'amounts':[{'value':m.group(1),'scale':m.group(2) or 'UNKNOWN','locator':location,'method':method} for m in MONEY.finditer(text)][:30]}

def document_observations(path):
    result={'supplier_names':[],'dates':[],'amounts':[]};state='PATH_ONLY'
    try:
        if path.suffix.lower()=='.docx':
            with zipfile.ZipFile(path) as archive:
                member=archive.getinfo('word/document.xml')
                if member.file_size>12*1024*1024:raise ValueError('document XML too large')
                xml=ET.fromstring(archive.read(member))
            blocks=xml.findall('.//{http://schemas.openxmlformats.org/wordprocessingml/2006/main}p')
            for n,p in enumerate(blocks,1):
                text=''.join(p.itertext())
                row=observe_text(text,{'kind':'body','block':'p:'+str(n)},'DOCX_SAVED_PARAGRAPH')
                for key in result:result[key]+=row[key]
            state='DOCX_TEXT_EXTRACTED'
        elif path.suffix.lower()=='.doc':
            # Binary text is deliberately weak evidence, never a signed field assertion.
            data=path.read_bytes()[:8*1024*1024];text=data.decode('utf-16le',errors='ignore')
            result=observe_text(text,{'kind':'file'},'BINARY_UTF16_NAME_HINT_UNVERIFIED');state='BINARY_HINT_ONLY'
    except Exception as exc:state='READ_ERROR:'+type(exc).__name__
    return result,state

def package_key(root,path):
    relative=path.relative_to(root)
    parents=list(relative.parts[:-1])
    for n,part in enumerate(parents):
        if CODE.search(part):return '/'.join(parents[:n+1])
    return str(relative.parent).replace('\\','/') if relative.parent!=Path('.') else path.stem

def extract_packages(roots,native_sources,progress=None):
    bypath={str((Path(s['original_root'])/s['relative_path']).resolve()):s for s in native_sources}
    packages={};technical={};read_errors=[];processed=0
    from scripts.ingest_native_reorganized_excel import iter_workbook,text
    for root in roots:
        root=Path(root)
        if not root.exists():read_errors.append({'path':str(root),'issue':'ROOT_MISSING'});continue
        for path in root.rglob('*'):
            if not path.is_file() or path.is_symlink() or path.name.startswith('~$') or path.suffix.lower() not in ('.xlsx','.xls','.xlsm','.doc','.docx','.pdf'):continue
            key=str(root)+'::'+package_key(root,path);package=packages.setdefault(key,{'package':key,'title':package_key(root,path).split('/')[-1],'sources':[],'supplier_names':[],'dates':[],'amounts':[],'contract_codes':[],'technical_only':True,'rule_version':VERSION})
            try:sha=digest_file(path)
            except OSError as exc:read_errors.append({'path':str(path),'issue':str(exc)});continue
            source={'path':str(path),'sha256':sha,'bytes':path.stat().st_size,'extension':path.suffix.lower()}
            native=bypath.get(str(path.resolve()));observed={'supplier_names':[],'dates':[],'amounts':[]};state='PATH_ONLY'
            if native:
                source['native_id']=native['id'];source['stage']=native['document_stage_candidate'];source['project']=native['project_group_candidate'];source['building']=native['building_hint']
            if path.suffix.lower() in ('.xlsx','.xls','.xlsm'):
                sheet_reports=[]
                try:
                    for sheet,stream,error in iter_workbook(path):
                        if error or stream is None:sheet_reports.append({'sheet':sheet,'error':error});continue
                        nonempty=0;numeric=0;price_headers=0;formula_count=0;head=[];tail=deque(maxlen=30);maxrow=0
                        for rid,values in stream:
                            vals=[text(v) for v in values[:100]];joined=' | '.join(vals);maxrow=rid
                            if joined.strip(' |'):
                                nonempty+=1;numeric+=sum(bool(re.fullmatch(r'-?\d+(?:\.\d+)?',v)) for v in vals)
                                price_headers+=bool(re.search(r'单价|综合单价|unit.?price',joined,re.I));formula_count+=sum(v.startswith('=') for v in vals)
                                entry=(rid,joined)
                                if len(head)<35:head.append(entry)
                                else:tail.append(entry)
                            if rid>35000:break
                        for rid,joined in head+list(tail):
                            row=observe_text(joined,{'kind':'excel','worksheet':sheet,'cell_range':f'A{rid}:CV{rid}'},'NATIVE_SAVED_CELLS')
                            for field in observed:observed[field]+=row[field]
                        category='NON_PRICE_DOCUMENT' if any(x in (sheet+' '+path.stem) for x in ['进度计划','材料计划','施工组织','人员','验收记录']) and price_headers==0 else 'BLANK_TEMPLATE' if nonempty<5 or price_headers and numeric==0 else 'PRICE_TABLE_NEEDS_EVIDENCE' if price_headers else 'NO_EXPLICIT_PRICE_HEADER'
                        sheet_reports.append({'sheet':sheet,'physical_last_row':maxrow,'nonempty_rows':nonempty,'numeric_cells':numeric,'price_header_rows':price_headers,'formula_texts':formula_count,'category':category})
                    state='NATIVE_TEXT_OBSERVED';technical[sha]={'path':str(path),'sheets':sheet_reports,'technical_only':True,'sha256':sha}
                except Exception as exc:state='READ_ERROR:'+type(exc).__name__
            elif path.suffix.lower() in ('.doc','.docx'):observed,state=document_observations(path)
            source['observation_state']=state;package['sources'].append(source)
            for field in observed:
                package[field]+=[{**record,'source_path':str(path),'source_sha256':sha} for record in observed[field]]
            package['contract_codes']=sorted(set(package['contract_codes']+[m.group(0) for m in CODE.finditer(str(path.relative_to(root)))]))
            processed+=1
            if progress and processed%50==0:progress(processed)
    for p in packages.values():
        p['sources'].sort(key=lambda s:s['path']);p['is_supplement_candidate']=bool(re.search(r'补充|增补|变更',p['title']))
        p['contract_type_candidate']='framework' if '框架' in p['title'] else 'supplement' if p['is_supplement_candidate'] else 'contract'
        p['supplier_names']=list({(x['value'],x['source_path'],json.dumps(x['locator'],sort_keys=True)):x for x in p['supplier_names']}.values())
    return list(packages.values()),technical,read_errors
