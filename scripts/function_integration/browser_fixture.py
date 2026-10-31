"""Synthetic Excel fixture and source identifier only; no writes to Registry."""
import json,sqlite3,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT))
from scripts.ingest_native_reorganized_excel import load_workbook
from openpyxl import Workbook
out=ROOT/'runtime/registry/function-integration'
wb=Workbook();ws=wb.active;ws.title='工程量清单'
ws.append(['项目名称','规格型号','单位','工程量'])
ws.append(['合成第一项','原始规格一','项',2.5]);ws.append(['合成第二项','原始规格二','台',3])
wb.save(out/'验收C-无价清单.xlsx')
db=sqlite3.connect(ROOT/'tmp/function-integration-acceptance/registry-test.sqlite3')
source=db.execute("select id from core_nativeexcelsource where relative_path like '%2026-005%' limit 1").fetchone()[0]
import uuid
(out/'browser-fixture.json').write_text(json.dumps({'source_key':'NATIVE:'+str(uuid.UUID(source))}),encoding='utf8')
db.close()
