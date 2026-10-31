"""Read-only local rendering for T01. No network, no source modifications."""
import hashlib
import json
from pathlib import Path

import pypdfium2 as pdfium

ROOT = Path(__file__).resolve().parents[2]
INDEX = {r['id']: r for r in json.loads((ROOT/'docs/plans/evidence/inventory.json').read_text(encoding='utf-8'))}
OUTPUT = ROOT/'tmp/gold/ocr-images'
OUTPUT.mkdir(parents=True, exist_ok=True)
for source_id in ('F2047', 'F3529', 'F2137'):
    source = ROOT/INDEX[source_id]['path']
    assert hashlib.sha256(source.read_bytes()).hexdigest() == INDEX[source_id]['sha256'], source_id
    document = pdfium.PdfDocument(source)
    for index in range(len(document)):
        page = document[index]
        bitmap = page.render(scale=min(3, 2500/max(page.get_size())))
        bitmap.to_pil().save(OUTPUT/f'{source_id}-p{index+1:02}.png')
        bitmap.close(); page.close()
    document.close()
    print(source_id, 'rendered', flush=True)
