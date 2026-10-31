import sqlite3,json
from pathlib import Path
root=Path(__file__).resolve().parents[2];db=sqlite3.connect(root/'runtime/registry/registry.sqlite3')
for row in db.execute("select left_key,right_kind,right_key,basis from core_priceevidencerelation where relation='PDF_EXCEL_CONFLICT' limit 2"):
    print(json.dumps({'left_key':row[0],'right_kind':row[1],'right_key':row[2],'basis':json.loads(row[3])},ensure_ascii=False))
db.close()
