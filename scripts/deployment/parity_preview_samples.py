"""Select existing registered previews by verified sample SHA, no source mutation."""
import json
from pathlib import Path
import sqlite3
import uuid

ROOT=Path('/volume1/docker/rongke-workbench')
STAGE=ROOT/'functional-parity-prep-20261117'
manifest=json.loads((ROOT/'office-path-prep-20261117/samples/manifest.json').read_text())
db=sqlite3.connect((STAGE/'data/database/registry.sqlite3').as_uri()+'?mode=ro',uri=True)
rows=[]
for name,kind in [('b-standard.doc','word'),('real-0.xlsx','excel')]:
    sample=next(m for m in manifest if m['sample']==name)
    row=db.execute('SELECT o.id,o.original_path,a.sha256 FROM core_sourceoccurrence o JOIN core_sourceasset a ON a.id=o.asset_id WHERE a.sha256=? LIMIT 1',(sample['sha256'],)).fetchone()
    rows.append({'id':str(uuid.UUID(row[0])),'sha':row[2],'kind':kind,'suffix':Path(name).suffix})
row=db.execute("SELECT o.id,a.sha256 FROM core_sourceoccurrence o JOIN core_sourceasset a ON a.id=o.asset_id WHERE lower(a.extension)='.pdf' AND o.original_path LIKE '%卫生间%' AND a.size_bytes BETWEEN 1000 AND 4000000 ORDER BY a.size_bytes LIMIT 1").fetchone()
rows.append({'id':str(uuid.UUID(row[0])),'sha':row[1],'kind':'pdf','suffix':'.pdf'})
(STAGE/'evidence/preview-sources.json').write_text(json.dumps(rows))
print('Selected three existing real preview samples')
