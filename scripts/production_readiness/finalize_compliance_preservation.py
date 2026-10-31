"""Read-only preservation audit and online final backup, no approvals or imports."""
import sqlite3,json,hashlib,zipfile
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2];OUT=ROOT/'runtime/registry/full-compliance';before_path=OUT/'private-backups/registry-before.sqlite3';main=ROOT/'runtime/registry/registry.sqlite3'
def state(path):
    c=sqlite3.connect(path);result={}
    for (table,) in c.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"):
        rows=list(c.execute('SELECT * FROM "'+table+'" ORDER BY rowid'));result[table]={'count':len(rows),'sha256':hashlib.sha256(json.dumps(rows,default=str,ensure_ascii=False).encode()).hexdigest()}
    assert c.execute('pragma integrity_check').fetchone()[0]=='ok';assert not c.execute('pragma foreign_key_check').fetchall();c.close();return result
before=state(before_path);after=state(main);expected=['django_migrations','django_content_type','auth_permission','django_session','auth_user']
changed=[t for t in before if before[t]!=after[t]];unexpected=[t for t in changed if t not in expected]
assert not unexpected,unexpected
a=sqlite3.connect(before_path);b=sqlite3.connect(main)
columns=[x[1] for x in a.execute('pragma table_info(auth_user)') if x[1]!='last_login'];sql='SELECT '+','.join('"'+x+'"' for x in columns)+' FROM auth_user ORDER BY id'
assert a.execute(sql).fetchall()==b.execute(sql).fetchall();a.close()
backup=OUT/'private-backups/registry-after.sqlite3';d=sqlite3.connect(backup);b.backup(d);d.close();b.close()
assert state(backup)==after
with zipfile.ZipFile(OUT/'private-backups/code-after.zip','w',zipfile.ZIP_DEFLATED) as z:
    for folder in ['backend','scripts','tests','docs']:
        for p in (ROOT/folder).rglob('*'):
            if p.is_file() and '__pycache__' not in p.parts and p.suffix!='.pyc':z.write(p,p.relative_to(ROOT).as_posix())
report={'passed':True,'existing_business_and_permission_links_preserved':True,'unexpected_changed_tables':unexpected,
    'metadata_and_login_tables_changed':changed,'user_password_roles_active_flags_preserved':True,
    'original_quotes':after['quotation_quotedraft']['count'],'original_quote_lines':after['quotation_quoteline']['count'],
    'real_price_publications':after['core_pricepublication']['count'],'real_review_decisions':after['core_reviewdecision']['count'],
    'real_settlements':after['core_settlementdraft']['count'],'real_indicator_candidates':after['core_settlementindicatorcandidate']['count'],
    'main_analysis_reports':after['core_costanalysisreport']['count'],'main_framework_control_proposals':after['core_frameworkcontrolproposal']['count'],
    'integrity':'ok','foreign_key_errors':0,'backup_exactly_matches_main':True,'all_before_after_tables':{'before':before,'after':after}}
(OUT/'main-preservation.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
manifest={p.name:{'bytes':p.stat().st_size,'sha256':hashlib.sha256(p.read_bytes()).hexdigest()} for p in (OUT/'private-backups').iterdir() if p.suffix in ('.sqlite3','.zip')}
(OUT/'backup-manifest.json').write_text(json.dumps(manifest,indent=2),encoding='utf-8')
print(json.dumps({k:v for k,v in report.items() if k!='all_before_after_tables'},ensure_ascii=False))
