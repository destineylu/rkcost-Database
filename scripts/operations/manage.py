"""Local operations CLI. Credentials and source contents never go to stdout."""
import argparse,json,sys,shutil
from pathlib import Path
from datetime import datetime,timezone
ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT))
from backend.operations.backup import create_backup,restore,atomic_json,reject_link,digest
OUT=ROOT/'runtime/registry/operations-hardening';STATE=ROOT/'runtime/registry/operations'


def entries():
    runtime=ROOT/'runtime/registry'
    roots={'original-old':ROOT/'融科/融科','original-new':ROOT/'融科/融科2025-2026合同成本','registry':runtime,'local-model-config':ROOT/'runtime/local-models','application':ROOT}
    records=json.loads((runtime/'data-completion/source-inventory.json').read_text(encoding='utf-8'));result=[]
    frozen={str(Path(r['path']).resolve()).casefold():r for r in records}
    # Back up newly added originals too; backup does not import them into Registry.
    for name in ['original-old','original-new']:
        for path in roots[name].rglob('*'):
            reject_link(path)
            if not path.is_file():continue
            saved=frozen.get(str(path.resolve()).casefold());stat=path.stat()
            entry={'root':name,'relative_path':path.relative_to(roots[name]).as_posix(),'source':path}
            if saved and (stat.st_size,stat.st_mtime_ns)==(saved['bytes'],saved['mtime_ns']):entry['sha256']=saved['sha256']
            result.append(entry)
    paths=[]
    for folder in ['evidence','native-uploads','quote-uploads','formal-work-uploads']:
        paths.extend(p for p in (runtime/folder).rglob('*') if p.is_file())
    for name in ['web-session.key','rk-access-lifecycle.json','model-provider/private/api.key',
                 'data-completion/source-inventory.json','data-completion/main-coverage.json','data-completion/main-summary.json',
                 'data-completion/main-residual-recovery.json','data-completion-continued/main-recovery.json',
                 'data-completion-continued/main-dispositions.json','operations/config.json']:
        p=runtime/name
        if p.is_file():paths.append(p)
    for p in sorted(set(paths)):
        result.append({'root':'registry','relative_path':p.relative_to(runtime).as_posix(),'source':p})
    key=roots['local-model-config']/'service.key'
    if key.is_file():result.append({'root':'local-model-config','relative_path':'service.key','source':key})
    model_root=roots['local-model-config']
    for p in [model_root/'manifest.json',model_root/'bge-small-zh-v1.5-q8_0.gguf',*(model_root/'llama').rglob('*')]:
        if p.is_file() and (p.suffix.lower() in ('.json','.gguf','.exe','.dll','.txt','.md')):
            result.append({'root':'local-model-config','relative_path':p.relative_to(model_root).as_posix(),'source':p})
    for folder in ['backend','scripts']:
        for p in (ROOT/folder).rglob('*'):
            if p.is_file() and '__pycache__' not in p.parts and p.suffix!='.pyc':
                result.append({'root':'application','relative_path':p.relative_to(ROOT).as_posix(),'source':p})
    for name in ['requirements.txt','requirements-dev.txt','requirements-runtime.lock.txt']:
        p=ROOT/name
        result.append({'root':'application','relative_path':name,'source':p})
    return roots,result


def main():
    ap=argparse.ArgumentParser();ap.add_argument('command',choices=['backup','verify','restore','status'])
    ap.add_argument('--store',type=Path);ap.add_argument('--snapshot',type=Path);ap.add_argument('--destination',type=Path)
    args=ap.parse_args();STATE.mkdir(parents=True,exist_ok=True)
    config=STATE/'config.json'
    cfg=json.loads(config.read_text(encoding='utf-8-sig')) if config.exists() else {}
    store=reject_link(args.store or Path(cfg.get('backup_store',str(ROOT/'runtime/operations-backup-unconfigured'))))
    if args.command=='status':
        status=STATE/'status.json';print(status.read_text(encoding='utf-8') if status.exists() else '{"status":"not_checked"}');return
    try:
        if args.command=='backup':
            if args.store is None and 'backup_store' not in cfg:raise ValueError('backup_store_not_configured')
            roots,files=entries()
            snapshot,manifest=create_backup(ROOT/'runtime/registry/registry.sqlite3',store,files,roots=roots,
                progress=lambda n:print(json.dumps({'files_processed':n}),flush=True))
            pointer=json.loads((store/'latest.json').read_text(encoding='utf-8'))
            assert digest(snapshot/'manifest.json')==pointer['manifest_sha256']
            verification=restore(snapshot,ROOT/'tmp/operations-unused-verify-target',verify_only=True)
            report={'status':'ok','completed_at':datetime.now(timezone.utc).isoformat(),'snapshot':str(snapshot),
                'original_paths':sum(e['root'].startswith('original-') for e in files),'files':manifest['files_count'],**verification,'off_disk':cfg.get('different_physical_disk',False),
                'retention':'append_only; no automatic deletion; low space alerts stop backup'}
            atomic_json(STATE/'last-backup.json',report);atomic_json(OUT/'off-disk-backup.json',report);print(json.dumps(report))
        else:
            snapshot=args.snapshot
            if snapshot is None:
                ptr=json.loads((store/'latest.json').read_text(encoding='utf-8'));snapshot=store/'snapshots'/ptr['snapshot']
                if digest(snapshot/'manifest.json')!=ptr['manifest_sha256']:raise ValueError('manifest_hash_mismatch')
            if args.command=='restore' and args.destination is None:raise ValueError('restore_destination_required')
            report=restore(snapshot,args.destination or ROOT/'tmp/unused-verify',verify_only=args.command=='verify')
            atomic_json(OUT/('restore-drill.json' if args.command=='restore' else 'backup-verify.json'),report);print(json.dumps(report))
    except Exception as exc:
        # Report type only: exceptions can contain private source paths or values.
        atomic_json(STATE/'backup-alert.json',{'status':'failed','exception_type':type(exc).__name__,'time':datetime.now(timezone.utc).isoformat()})
        raise


if __name__=='__main__':main()
