"""Non-authoritative grouping of 504 controlled PDF sources by explicit contract code.

Only exact, unique RK-F-* business-number tokens are grouped. No fuzzy contract
identity inferred, and no DocumentLinkRevision/ContractVersion is changed.
Every unsupported or ambiguous PDF remains a single-document group.
"""
from pathlib import Path
from datetime import datetime, timezone
import collections, hashlib, json, re, sqlite3

ROOT=Path(__file__).resolve().parents[1]
CAT=ROOT/'runtime/registry/machine-price-catalog/machine-price-catalog.sqlite3'
REGISTRY=ROOT/'runtime/registry/registry.sqlite3'
CODE=re.compile(r'(?<![A-Z0-9])RK[-_ ]?F[-_ ]?[A-Z]{2,3}[-_ ]?20\d{2}[-_ ]?\d{2,4}(?!\d)',re.I)

def code_tokens(path):
    found=set()
    for m in CODE.finditer(path):
        candidate=re.sub('[-_ ]+','-',m.group()).upper()
        found.add(candidate)
    return sorted(found)

def main():
    c=sqlite3.connect(CAT)
    reg=sqlite3.connect('file:'+REGISTRY.resolve().as_posix()+'?mode=ro',uri=True)
    c.execute('PRAGMA busy_timeout=30000')
    c.executescript('''CREATE TABLE IF NOT EXISTS pdf_contract_group_candidates(
    source_sha256 TEXT PRIMARY KEY,source_id TEXT NOT NULL,original_path TEXT NOT NULL,
    group_key TEXT NOT NULL,group_basis TEXT NOT NULL,
    exact_business_number TEXT,contract_version_candidate_id TEXT,
    business_contract_confirmed INTEGER NOT NULL CHECK(business_contract_confirmed=0),
    automatic_price_authority_granted INTEGER NOT NULL CHECK(automatic_price_authority_granted=0));
    CREATE INDEX IF NOT EXISTS idx_pdf_code_group ON pdf_contract_group_candidates(group_key);''')
    registry_paths={sha:path for sha,path in reg.execute("SELECT a.sha256,o.original_path FROM core_sourceoccurrence o JOIN core_sourceasset a ON a.id=o.asset_id WHERE o.registry_namespace='pdf-price-corpus-source-v1'")}
    assert len(registry_paths)==504
    contract_nums=collections.defaultdict(set)
    for ident,number in reg.execute('SELECT id,business_number FROM core_contractversion WHERE business_number IS NOT NULL AND TRIM(business_number)<>\'\''):
        contract_nums[re.sub('[-_ ]+','-',number).upper()].add(str(ident))
    source_ids=dict(c.execute('SELECT source_sha256,min(source_id) FROM (SELECT source_sha256,source_id FROM observations UNION ALL SELECT source_sha256,source_id FROM supplemental_candidates) GROUP BY source_sha256'))
    assert set(source_ids)==set(registry_paths)
    inserted=0;stats=collections.Counter();groups=collections.defaultdict(list)
    c.execute('BEGIN IMMEDIATE')
    for sha,path in sorted(registry_paths.items()):
        codes=code_tokens(path)
        if len(codes)==1:
            group='CODE:'+codes[0]
            basis='EXACT_CONTRACT_CODE_FROM_SOURCE_PATH_NOT_VERIFIED'
            number=codes[0]
            matches=contract_nums.get(number,set())
            candidate=next(iter(matches)) if len(matches)==1 else None
        elif len(codes)>1:
            group='AMBIGUOUS:'+sha
            basis='MULTIPLE_DISTINCT_CODES_REQUIRE_HUMAN_REVIEW'
            number=None;candidate=None
        else:
            group='NO_CODE:'+sha
            basis='NO_UNAMBIGUOUS_CONTRACT_CODE'
            number=None;candidate=None
        value=(sha,source_ids[sha],path,group,basis,number,candidate,0,0)
        old=c.execute('SELECT * FROM pdf_contract_group_candidates WHERE source_sha256=?',(sha,)).fetchone()
        if old:
            if old!=value:raise RuntimeError('Source grouping changed, explicit regrouping required: '+sha)
        else:
            c.execute('INSERT INTO pdf_contract_group_candidates VALUES (?,?,?,?,?,?,?,?,?)',value);inserted+=1
        stats[basis]+=1
        groups[group].append(sha)
    c.commit()
    assert c.execute('SELECT count(*) FROM pdf_contract_group_candidates').fetchone()[0]==504
    assert c.execute('SELECT count(*) FROM pdf_contract_group_candidates WHERE business_contract_confirmed<>0 OR automatic_price_authority_granted<>0').fetchone()[0]==0
    assert c.execute('PRAGMA quick_check').fetchone()[0]=='ok'
    values={
       'created_utc':datetime.now(timezone.utc).isoformat(),
       'sources':504,'groups':len(groups),'new_rows':inserted,
       'distinct_grouped_by_exact_code':sum(1 for k in groups if k.startswith('CODE:')),
       'grouping_coverage':dict(stats),
       'candidate_exact_registry_contract_match_count':c.execute('SELECT count(*) FROM pdf_contract_group_candidates WHERE contract_version_candidate_id IS NOT NULL').fetchone()[0],
       'max_sources_in_one_group':max(len(v) for v in groups.values()),
       'official_contract_links_created':0,'contract_authorities_confirmed':0,
       'historical_prices_published':0,
       'note':'Grouping is only a review suggestion; no source-contract assignment, stage, unit price or authority confirmation is derived from path tokens.'}
    out=CAT.parent/'PDF-CONTRACT-GROUP-CANDIDATES.json'
    out.write_text(json.dumps(values,ensure_ascii=False,indent=2),encoding='utf8')
    print(json.dumps(values,ensure_ascii=False,indent=2))
    c.close();reg.close()
if __name__=='__main__':main()
