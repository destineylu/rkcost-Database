"""Resume the frozen remaining-306 batch; each workbook is transactional."""
import csv
import json
import os
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'backend.settings_workbench')
os.environ.setdefault('WORKBENCH_MODE', 'registry')
import django
django.setup()
from backend.core.models import NativeExcelSource, PricePublication
from backend.ingestion.native_excel_integration import ingest_source, VERSION

OUT = ROOT / 'runtime/registry/reorganized_2025_2026_excel/final-integration'


def main():
    OUT.mkdir(exist_ok=True, parents=True)
    manifest_path = OUT / 'frozen-306-manifest.json'
    if not manifest_path.exists():
        rows = list(csv.DictReader(open(OUT.parent / 'native_ingest/v5-remaining-306-triage.csv', encoding='utf-8-sig')))
        assert len(rows) == 306
        manifest_path.write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding='utf8')
    manifest = json.loads(manifest_path.read_text(encoding='utf8'))
    formal = PricePublication.objects.count()
    counts = Counter()
    for i, row in enumerate(manifest, 1):
        source = NativeExcelSource.objects.get(pk=row['source_id'])
        assert source.source_sha256 == row['source_sha256']
        result = ingest_source(source)
        if result.status == 'ERROR' and result.attempts < 3:
            result = ingest_source(source)
        counts[result.status] += 1
        if i % 20 == 0:
            print('INTEGRATION', i, dict(counts), flush=True)
    assert PricePublication.objects.count() == formal
    (OUT / '306-execution-summary.json').write_text(json.dumps({'version': VERSION, 'counts': dict(counts)}, indent=2), encoding='utf8')
    print('FINISHED', dict(counts), flush=True)


if __name__ == '__main__':
    main()
