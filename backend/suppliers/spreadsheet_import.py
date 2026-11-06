"""Controlled CSV / XLSX business ledger ingest with stdlib workbook reader.

All-or-nothing; bounded, no macros, formulas are never executed; imported
contracts/adjustments always start '待核实', regardless of spreadsheet claims.
No external PDF/OCR, no simulated transactions, no overwriting existing keys.
"""
import csv,io,json,zipfile,datetime,re,posixpath,xml.etree.ElementTree as ET
from django.db import transaction
from django.core.exceptions import ValidationError
from .forms import FORMS
from .models import Supplier,SupplierProject,SupplierContract,SupplierQuoteSource,SupplierChangeLog
from django.forms.models import model_to_dict

MAX_BYTES=8*1024*1024
MAX_ROWS=1000
ALIASES={
 'supplier':{'供应商编号':'supplier_code','供应商名称':'name','统一社会信用代码':'unified_credit_code','业务类别':'business_category','地区':'region','联系人':'contact_name','联系电话':'contact_phone','备注':'notes'},
 'project':{'项目编号':'project_code','项目名称':'name','地区':'region','项目类型':'project_type','业务类别':'business_category','备注':'notes'},
 'contract':{'合同编号':'contract_number','合同名称':'title','供应商编号':'supplier_code','项目编号':'project_code','签订日期':'signed_date','合同金额':'base_amount','业务类别':'business_category','合同状态':'lifecycle','来源依据':'evidence_reference','备注':'notes'},
 'adjustment':{'主合同编号':'contract_number','补充协议编号':'adjustment_number','生效日期':'effective_date','变更金额':'amount_delta','来源依据':'evidence_reference','备注':'notes'},
 'quotation':{'Excel来源编号':'excel_source_id','供应商编号':'supplier_code','项目编号':'project_code','报价阶段':'price_stage','备注':'notes'}
}
FIELDS={
 'supplier':['supplier_code','name','unified_credit_code','business_category','region','contact_name','contact_phone','notes'],
 'project':['project_code','name','region','project_type','business_category','notes'],
 'contract':['contract_number','title','supplier_code','project_code','signed_date','base_amount','business_category','lifecycle','evidence_reference','notes'],
 'adjustment':['contract_number','adjustment_number','effective_date','amount_delta','evidence_reference','notes'],
 'quotation':['excel_source_id','supplier_code','project_code','price_stage','notes']
}
REQUIRED={
 'supplier':['supplier_code','name'],
 'project':['project_code','name'],
 'contract':['contract_number','title','supplier_code','project_code','base_amount'],
 'adjustment':['contract_number','adjustment_number','amount_delta'],
 'quotation':['excel_source_id','supplier_code']
}
NS='{http://schemas.openxmlformats.org/spreadsheetml/2006/main}'
PKG_REL='{http://schemas.openxmlformats.org/package/2006/relationships}'
REL='{http://schemas.openxmlformats.org/officeDocument/2006/relationships}'

def xlsx_rows(raw):
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        members=archive.infolist()
        if any(m.file_size>16*1024*1024 for m in members) or sum(x.file_size for x in members)>28*1024*1024:
            raise ValueError('Excel解压后的内容过大，建议拆分工作簿')
        names=set(archive.namelist())
        if 'xl/workbook.xml' not in names:raise ValueError('不是有效的Excel xlsx文件')
        book=ET.fromstring(archive.read('xl/workbook.xml'))
        sheets=book.findall(f'.//{NS}sheet')
        if len(sheets)!=1:raise ValueError('导入模板必须只有一个工作表，避免误选不相关数据')
        source_id=sheets[0].get(REL+'id')
        rel_root=ET.fromstring(archive.read('xl/_rels/workbook.xml.rels'))
        targets={x.get('Id'):x.get('Target') for x in rel_root.findall(PKG_REL+'Relationship')}
        target=targets.get(source_id,'')
        if not target:raise ValueError('找不到Excel工作表内容')
        path=target.lstrip('/') if target.startswith('/') else posixpath.normpath(posixpath.join('xl',target))
        if path not in names or not path.startswith('xl/worksheets/'):raise ValueError('Excel工作表引用位置不合法')
        strings=[]
        if 'xl/sharedStrings.xml' in names:
            xml=ET.fromstring(archive.read('xl/sharedStrings.xml'))
            for si in xml.findall(f'{NS}si'):
                strings.append(''.join(t.text or '' for t in si.iter(f'{NS}t')))
        doc=ET.fromstring(archive.read(path))
        output=[]
        for row in doc.findall(f'.//{NS}sheetData/{NS}row'):
            vals={}
            for cell in row.findall(f'{NS}c'):
                if cell.find(f'{NS}f') is not None:
                    raise ValueError('模板含公式单元格，请复制为数值后导入，避免误用公式缓存')
                address=cell.get('r','')
                label=''.join(ch for ch in address if ch.isalpha()).upper()
                if not label:continue
                n=0
                for ch in label:n=n*26+ord(ch)-64
                if n>60:raise ValueError('导入模板列数超过上限')
                val=cell.find(f'{NS}v')
                datatype=cell.get('t')
                if datatype=='inlineStr':
                    texts=cell.find(f'{NS}is')
                    result=''.join(x.text or '' for x in texts.iter(f'{NS}t')) if texts is not None else ''
                elif val is None:result=''
                elif datatype=='s':
                    index=int(val.text or 0)
                    if not 0<=index<len(strings):raise ValueError('无效共享字符串索引')
                    result=strings[index]
                elif datatype=='b':result='1' if val.text=='1' else '0'
                elif datatype=='e':raise ValueError('Excel包含错误值单元格')
                else:result=val.text or ''
                vals[n-1]=str(result).strip()
            if vals:
                output.append([vals.get(i,'') for i in range(max(vals)+1)])
            if len(output)>MAX_ROWS+1:raise ValueError('一次最多导入1000条台账')
        return output

def read_rows(upload):
    if upload.size>MAX_BYTES:raise ValueError('Excel文件不得超过8MB')
    raw=upload.read()
    ext=upload.name.lower().rsplit('.',1)[-1]
    if ext=='xlsx':return xlsx_rows(raw)
    if ext=='csv':
        try:source=raw.decode('utf-8-sig')
        except UnicodeDecodeError:source=raw.decode('gb18030')
        return list(csv.reader(io.StringIO(source)))
    raise ValueError('仅支持 .xlsx 和 .csv，旧版.xls请另存为.xlsx')

def normalize(rows,kind):
    if not rows:raise ValueError('工作簿中没有数据')
    headers=[ALIASES[kind].get(x.strip(),x.strip()) for x in rows[0]]
    if len(headers)!=len(set(headers)):raise ValueError('模板存在重复字段名')
    allowed=set(FIELDS[kind])
    unexpected=[h for h in headers if h and h not in allowed]
    if unexpected:raise ValueError('模板有未知列：'+','.join(unexpected[:5]))
    if not all(k in headers for k in REQUIRED[kind]):
        raise ValueError('缺少必要列：'+','.join(k for k in REQUIRED[kind] if k not in headers))
    clean=[]
    for i,values in enumerate(rows[1:],start=2):
        if not any(str(x).strip() for x in values):continue
        if len(values)>len(headers) and any(str(x).strip() for x in values[len(headers):]):
            raise ValueError(f'第{i}行多出未声明的列')
        item=dict(zip(headers,list(values)+['']*max(0,len(headers)-len(values))))
        if any(not str(item.get(k,'')).strip() for k in REQUIRED[kind]):
            raise ValueError(f'第{i}行存在必填字段缺失')
        clean.append((i,item))
    if not clean:raise ValueError('没有有效台账记录')
    if len(clean)>MAX_ROWS:raise ValueError('最多支持1000条')
    return clean

def excel_date(value):
    raw=str(value or '').strip()
    if not raw:return None
    if re.fullmatch(r'\d+(?:\.0)?',raw):
        number=int(float(raw))
        if not 20000<=number<=95000:raise ValueError('Excel日期序号超出可接受范围')
        return (datetime.date(1899,12,30)+datetime.timedelta(days=number)).isoformat()
    try:return datetime.date.fromisoformat(raw.replace('/','-')).isoformat()
    except ValueError:raise ValueError('日期应为YYYY-MM-DD格式')

def import_file(upload,kind,actor):
    if kind not in FORMS:raise ValueError('选择导入的数据类型')
    from django.conf import settings
    if settings.WORKBENCH_MODE!='registry':raise ValueError('导入只允许正式Registry')
    model,form_class,_=FORMS[kind]
    if not actor.has_perm('suppliers.add_'+model._meta.model_name):
        raise ValueError('当前账号没有对应台账导入权限')
    entries=normalize(read_rows(upload),kind)
    result=[]
    with transaction.atomic():
        for index,row in entries:
            row=dict(row)
            if kind=='contract':
                code=row.pop('supplier_code').strip()
                pcode=row.pop('project_code').strip()
                try:row['supplier']=Supplier.objects.get(supplier_code=code).pk
                except Supplier.DoesNotExist:raise ValueError(f'第{index}行供应商编号未建档：{code}')
                try:row['project']=SupplierProject.objects.get(project_code=pcode).pk
                except SupplierProject.DoesNotExist:raise ValueError(f'第{index}行项目编号未建档：{pcode}')
                row['signed_date']=excel_date(row.get('signed_date'))
                row['record_state']='draft' # Batch import is never a contract confirmation.
            if kind=='adjustment':
                number=row.pop('contract_number').strip()
                try:row['contract']=SupplierContract.objects.get(contract_number=number).pk
                except SupplierContract.DoesNotExist:raise ValueError(f'第{index}行没有匹配的主合同：{number}')
                row['effective_date']=excel_date(row.get('effective_date'))
                row['record_state']='draft'
            if kind=='quotation':
                code=row.pop('supplier_code').strip()
                try:row['supplier']=Supplier.objects.get(supplier_code=code).pk
                except Supplier.DoesNotExist:raise ValueError(f'第{index}行供应商编号未建档：{code}')
                project_code=row.pop('project_code','').strip()
                if project_code:
                    try:row['project']=SupplierProject.objects.get(project_code=project_code).pk
                    except SupplierProject.DoesNotExist:raise ValueError(f'第{index}行找不到项目：{project_code}')
                else:row['project']=''
            row={k:v for k,v in row.items() if k in form_class.base_fields}
            form=form_class(row)
            if not form.is_valid():
                raise ValueError(f'第{index}行校验未通过：'+str(dict(form.errors))[:320])
            obj=form.save()
            SupplierChangeLog.objects.create(actor=actor,action='excel_batch_import',
                object_type=type(obj).__name__,object_id=obj.pk,
                snapshot=json.loads(json.dumps(model_to_dict(obj),default=str,ensure_ascii=False)))
            result.append(str(obj.pk))
    return {'created':len(result),'kind':kind,'records':result[:10]}

# The business ledgers this importer takes, in the order they must be imported.
KIND_LABELS = (('supplier', '供应商档案'), ('project', '合作项目'), ('contract', '主合同台账'),
               ('adjustment', '补充协议金额调整'), ('quotation', 'Excel报价来源关联'))


def batch_allowed(actor):
    """A batch spans suppliers, so an account limited to some suppliers may not run one."""
    from .services import supplier_scope
    return supplier_scope(actor) is None


def detect_kind(upload):
    """The ledger template a file follows, or None when it is not a ledger (a price list)."""
    try:rows=read_rows(upload)
    except (ValueError,KeyError,zipfile.BadZipFile,ET.ParseError,UnicodeDecodeError):return None
    finally:upload.seek(0)
    header={str(x).strip() for x in (rows[0] if rows else [])};best=None
    for kind,aliases in ALIASES.items():
        needed={label for label,field in aliases.items() if field in REQUIRED[kind]}
        if needed<=header and (best is None or len(needed)>len(best[1])):best=(kind,needed)
    return best[0] if best else None
