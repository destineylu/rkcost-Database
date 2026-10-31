"""Domain rows and selected originals are independent of authorized account setup."""
import hashlib
import json
from pathlib import Path
from django.core.serializers.json import DjangoJSONEncoder
from backend.core import models

DOMAIN_MODELS=['SourceAsset','SourceOccurrence','Evidence','ExtractionSnapshot','CaseCluster','ContractVersion',
    'CatalogChange','DocumentLinkRevision','PriceLine','PriceRevision','PricePublication','ReviewDecision','RuleVersion']
def domain_fingerprints():
    result={}
    for name in DOMAIN_MODELS:
        rows=list(getattr(models,name).objects.order_by('id').values())
        raw=json.dumps(rows,cls=DjangoJSONEncoder,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode('utf8')
        result[name]={'count':len(rows),'sha256':hashlib.sha256(raw).hexdigest()}
    return result

def original_fingerprints(root):
    from backend.ingestion.storage import beneath,digest_stream
    manifest=json.loads((root/'data/catalog/input-manifest.json').read_text(encoding='utf8'))
    result={}
    for row in manifest['records']:
        with beneath(root,row['path']).open('rb') as stream:sha,size=digest_stream(stream)
        assert (sha,size)==(row['sha256'],row['bytes'])
        result[row['id']]={'sha256':sha,'bytes':size}
    return result

