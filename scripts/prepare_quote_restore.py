"""Copy existing demo fixtures only. Never open original databases for writing."""
import hashlib
import json
import secrets
import shutil
import sqlite3
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TARGET = ROOT / 'runtime' / 'ui-quote-restore'
TARGET.mkdir(exist_ok=True)
protected = [ROOT/'runtime/registry/registry.sqlite3', ROOT/'runtime/workbench-demo/demo.sqlite3']
def fingerprints():
    return {str(p.relative_to(ROOT)): hashlib.sha256(p.read_bytes()).hexdigest() for p in protected}

if __name__ == '__main__':
    before = fingerprints()
    assert not (TARGET/'protected-before.json').exists(), 'Preserve existing acceptance run'
    (TARGET/'protected-before.json').write_text(json.dumps(before, indent=2), encoding='utf-8')
    fixtures = ROOT/'AI-PRE-ACCEPTANCE-01/isolated-write-e2e-final'
    for source, target, db in [(fixtures, TARGET/'quotation', 'ISOLATED_TEST_ONLY_V3.sqlite3'),
                               (ROOT/'runtime/workbench-demo', TARGET/'product', 'demo.sqlite3')]:
        target.mkdir(exist_ok=False)
        for folder in source.iterdir():
            if folder.is_dir() and folder.name in {'evidence','price-candidates','price-review-batch','workflow-originals','originals','authority-originals','picker-originals','ocr-images'}:
                shutil.copytree(folder, target/folder.name)
        name = 'isolated-quotation.sqlite3' if target.name == 'quotation' else 'isolated-product.sqlite3'
        with closing(sqlite3.connect((source/db).as_uri()+'?mode=ro', uri=True)) as src, closing(sqlite3.connect(target/name)) as dst:
            src.backup(dst)
        (target/'session.key').write_text(secrets.token_urlsafe(48), encoding='ascii')
    assert before == fingerprints()
    print('Created independent product and synthetic quotation copies; protected hashes unchanged.')
