"""Prepare only an isolated multi-work-order upload; never approve anything."""
import sqlite3,json,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT));OUT=ROOT/'runtime/registry/business-phase'
from scripts.ingest_native_reorganized_excel import load_workbook
from openpyxl import Workbook
evidence=json.loads((OUT/'business-browser.json').read_text(encoding='utf8'));contract=evidence['agreement'].strip('/').split('/')[-1].replace('-','')
db=sqlite3.connect(ROOT/'tmp/business-phase-acceptance/registry-test.sqlite3')
pubs=list(db.execute('select p.id,r.name_raw,r.unit_raw,r.unit_price_raw from core_pricepublication p join core_pricerevision r on p.price_id=r.id join core_priceline l on r.line_id=l.id where l.contract_id=? order by r.unit_price_raw',(contract,)))
wb=Workbook();ws=wb.active;ws.title='工单批次';ws.append(['工单编号','工程项目','工作日期','项目名称','规格型号','单位','工程量','协议单价编号'])
import uuid
for index,row in enumerate(pubs,1):ws.append([f'SIM-BATCH-W{index}','模拟多工单维护项目','2026-10-25',row[1],'保留原始规格'+str(index),row[2],2,str(uuid.UUID(row[0]))])
wb.save(OUT/'模拟多工单批次.xlsx');db.close();print('Two-work-order upload fixture prepared in isolated acceptance directory.')
