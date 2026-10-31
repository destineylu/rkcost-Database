"""T02 read-only inventory and controlled archive copies. No external services."""
import csv
import hashlib
import json
import subprocess
import sys
import zlib
import zipfile
from collections import Counter
from pathlib import Path, PurePosixPath

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'tmp/analysis/deps'))
import rarfile

sys.stdout.reconfigure(encoding='utf-8')
INDEX=json.loads((ROOT/'docs/plans/evidence/inventory.json').read_text(encoding='utf-8'))
BY_ID={r['id']:r for r in INDEX}
OUT=ROOT/'docs/data'
COPIES=ROOT/'tmp/pilot-sources'
TAR=Path('C:/Windows/system32/tar.exe')

def dump(path,value):
    path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(json.dumps(value,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')

def csv_file(path,rows):
    path.parent.mkdir(parents=True,exist_ok=True)
    with path.open('w',encoding='utf-8-sig',newline='') as stream:
        writer=csv.DictWriter(stream,fieldnames=list(rows[0]))
        writer.writeheader();writer.writerows(rows)

def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()

def pilot_pack(record):
    if '/011 A座9层南翼租区恢复（NI)/1、装修恢复/' in record['path']:
        return 'restoration-A9'
    if 'RK-F-GC-2026-086' in record['path']:
        return 'framework-086'
    if '/011 A座9层南翼租区恢复（NI)/2、地面剔凿/' in record['path']:
        return 'related-separate-floor-demolition'
    return ''

def stage(path):
    if '/招标文件/' in path:return 'tender'
    if '/评标/' in path:return 'bid_evaluation'
    if '/变更/' in path:return 'change_and_report; authority_not_confirmed'
    if '/合同/' in path or 'RK-F-GC-2026-086' in path:return 'contract_candidate'
    if '竣工图' in path:return 'as_built_drawing_candidate'
    return 'unclassified'

def disposition(record):
    ext=record['extension'];status=record['status']
    if ext in ('.dwl','.dwl2') or status=='temporary_lock':return 'auxiliary_lock; no_business_body_claim'
    if status=='parse_failed':return 'parse_failure_queue'
    if ext in ('.dwg','.gbq6','.gbq7','.gsh6'):return 'native_export_required; do_not_claim_read'
    if ext in ('.zip','.rar','.7z'):return 'member_manifest_only; member_body_queue'
    if ext in ('.jpg','.jpeg','.png'):return 'image_visual_read_queue'
    if status=='ocr_required':return 'local_ocr_and_page_review_queue'
    if status.startswith('text_extracted') or status=='legacy_excel_values_extracted':return 'text_or_cells_extracted; business_reading_queue'
    return 'format_triage_queue'

hash_first={}
coverage=[]
for record in INDEX:
    pack=pilot_pack(record)
    if pack:
        hash_first[record['id']]=sha(ROOT/record['path'])
        if hash_first[record['id']]!=record['sha256']:raise ValueError('Source changed '+record['id'])
    coverage.append({'source_id':record['id'],'path':record['path'],'sha256':record['sha256'],
        'extension':record['extension'],'pilot_pack':pack,'stage_candidate':stage(record['path']),
        'extraction_status':record['status'],'body_review_status':'not_claimed_complete',
        'disposition':disposition(record),'source_pages':record.get('pages',''),
        'source_worksheets':len(record.get('sheets',[])) if 'sheets' in record else '',
        'original_hash_checked_this_step':bool(pack),
        'binding_and_authority':'pending_business_confirmation',
        'priority':'P0' if pack in ('restoration-A9','framework-086') else 'related_scope_only' if pack else 'full_library_backlog'})

members=[]
old_members={m['member_id']:m for m in json.loads((OUT/'archive-members.json').read_text(encoding='utf-8'))} if (OUT/'archive-members.json').exists() else {}
if any(m.get('business_approved') or m.get('reviewer_1') or m.get('reviewer_2') for m in old_members.values()):
    raise ValueError('Human review present; create a new coverage version rather than overwrite')
for source_id in ('F2138','F2139','F2160','F2193'):
    record=BY_ID[source_id];archive_path=ROOT/record['path'];before=sha(archive_path)
    is_zip=archive_path.suffix.lower()=='.zip'
    with (zipfile.ZipFile(archive_path) if is_zip else rarfile.RarFile(archive_path)) as archive:
        for index,info in enumerate(archive.infolist(),1):
            member_name=info.filename.replace('\\','/')
            if is_zip and not info.flag_bits & 0x800:
                try:member_name=member_name.encode('cp437').decode('gbk')
                except (UnicodeError,LookupError):pass
            parts=PurePosixPath(member_name).parts
            if member_name.startswith('/') or any(part in ('..','.') or ':' in part for part in parts):
                raise ValueError('Unsafe archive member '+member_name)
            entry={'member_id':f'{source_id}-M{index:03}','parent_source_id':source_id,
                'parent_sha256':before,'original_member_path':member_name,
                'kind':'directory' if (info.is_dir() if is_zip else info.isdir()) else 'file','bytes':info.file_size,
                'copy_path':None,'sha256':None,'crc32_verified':None,
                'status':'directory_only' if (info.is_dir() if is_zip else info.isdir()) else 'pending',
                'business_approved':False}
            if entry['kind']=='file':
                if getattr(info,'is_symlink',lambda:False)():raise ValueError('Archive symlink not copied')
                # tar writes only to stdout; member paths never become output paths.
                if is_zip:
                    content=archive.read(info)
                else:
                    operation=subprocess.run([str(TAR),'-xOf',str(archive_path),'--',info.filename],capture_output=True,timeout=90)
                    if operation.returncode!=0:raise ValueError(f'Cannot read {entry["member_id"]}: '+operation.stderr.decode('gb18030',errors='replace'))
                    content=operation.stdout
                if len(content)!=info.file_size:raise ValueError('Member size mismatch '+entry['member_id'])
                expected_crc=getattr(info,'CRC',None)
                if expected_crc is not None and zlib.crc32(content)&0xffffffff != expected_crc:
                    raise ValueError('Member CRC mismatch '+entry['member_id'])
                extension=PurePosixPath(member_name).suffix.lower()
                if not extension.isascii() or len(extension)>12:extension='.bin'
                target=COPIES/source_id/(entry['member_id']+extension)
                target.parent.mkdir(parents=True,exist_ok=True)
                if target.exists() and target.read_bytes()!=content:raise ValueError('Existing copy changed '+str(target))
                target.write_bytes(content)
                entry.update(copy_path=target.relative_to(ROOT).as_posix(),sha256=hashlib.sha256(content).hexdigest(),
                             crc32_verified=expected_crc is not None,status='extracted_copy_not_business_reviewed')
                print(entry['member_id'],extension,info.file_size,flush=True)
            previous=old_members.get(entry['member_id'])
            if previous:
                if previous['sha256']!=entry['sha256']:raise ValueError('Member identity changed')
                entry={**previous,**entry}
                # Preserve enriched extraction / review fields across regeneration.
            members.append(entry)
    if sha(archive_path)!=before:raise ValueError('Archive modified')

for record in coverage:
    if record['source_id'] in ('F2138','F2139','F2160','F2193'):
        record['disposition']='members_extracted_to_controlled_copies; body_review_in_progress'
csv_file(OUT/'coverage-register.csv',coverage)
dump(OUT/'archive-members.json',members)
csv_file(OUT/'pilot-file-register.csv',[r for r in coverage if r['pilot_pack']])
integrity=[]
for source_id,before in hash_first.items():
    after=sha(ROOT/BY_ID[source_id]['path'])
    integrity.append({'source_id':source_id,'before':before,'after':after,'unchanged':before==after})
    if before!=after:raise ValueError('Original changed '+source_id)
summary={'date':'2026-10-04','global_files_registered':len(coverage),
    'pilot_or_related_files':dict(Counter(r['pilot_pack'] for r in coverage if r['pilot_pack'])),
    'source_originals_hash_checked':len(integrity),'archive_entries':len(members),
    'archive_files_copied':sum(m['kind']=='file' for m in members),
    'archive_directory_entries':sum(m['kind']=='directory' for m in members),
    'original_integrity':integrity,'scope':'This is a coverage register, not an assertion that all business bodies are fully read.'}
dump(OUT/'step-02-inventory-verification.json',summary)
print(json.dumps({k:v for k,v in summary.items() if k!='original_integrity'},ensure_ascii=False,indent=2))
