"""Single-slot, networkless conversion supervisor; all artifacts stay in a private volume."""
import hashlib
import json
import os
from pathlib import Path
import re
import resource
import shutil
import signal
import subprocess
import tempfile
import time

from convert import VERSION, MAX_BYTES
ROOT = Path('/jobs')
JOB = re.compile(r'[a-f0-9]{64}')
DEADLINE = min(90,max(1,int(os.environ.get('OFFICE_CONVERSION_SECONDS','90'))))

def limits():
    resource.setrlimit(resource.RLIMIT_FSIZE,(128*1024*1024,128*1024*1024))
    resource.setrlimit(resource.RLIMIT_NOFILE,(256,256))
    resource.setrlimit(resource.RLIMIT_CORE,(0,0))

def process(job):
    result = {'error':'转换任务无效或超过安全限制'}
    source = None
    try:
        request_path = job/'request.json'
        if request_path.is_symlink() or request_path.stat().st_size > 4096:
            raise ValueError()
        request = json.loads(request_path.read_text())
        ext = request['extension']
        if ext not in ('.xlsx','.xls','.docx','.doc') or request['converter'] != VERSION:
            raise ValueError()
        source = job/('source'+ext)
        if source.is_symlink() or source.stat().st_size > MAX_BYTES:
            raise ValueError()
        digest = hashlib.file_digest(source.open('rb'),'sha256').hexdigest()
        if digest != request['sha256']:
            raise ValueError()
        # Bounded persistent cache; fail closed instead of filling the NAS volume.
        if sum(p.stat().st_size for p in ROOT.glob('*/preview.pdf') if not p.is_symlink()) > 1024**3:
            result={'error':'预览缓存已达1GB安全限额，请管理员清理旧缓存后重试'}
        else:
            with tempfile.TemporaryDirectory(prefix='office-',dir='/tmp') as tmp:
                scratch = Path(tmp); staged = scratch/('input'+ext)
                shutil.copyfile(source,staged)
                child = subprocess.Popen(['/usr/bin/python3','/office/convert.py',str(staged),
                    str(scratch/'preview.pdf'),str(scratch)],stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,start_new_session=True,preexec_fn=limits)
                try:
                    child.wait(timeout=DEADLINE)
                    result = json.loads((scratch/'result.json').read_text())
                    if 'error' not in result:
                        pdf=scratch/'preview.pdf'
                        if pdf.stat().st_size > 100*1024*1024:
                            raise ValueError()
                        shutil.copyfile(pdf,job/'preview.pdf.tmp')
                        os.replace(job/'preview.pdf.tmp',job/'preview.pdf')
                        result.update({'sha256':digest,'parameters':request['parameters'],
                            'pdf_sha256':hashlib.file_digest((job/'preview.pdf').open('rb'),'sha256').hexdigest()})
                except subprocess.TimeoutExpired:
                    result={'error':'Office 转换超过'+str(DEADLINE)+'秒，已终止；请缩小文件或检查打印设置'}
                finally:
                    try:os.killpg(child.pid,signal.SIGKILL)
                    except ProcessLookupError:pass
                    child.wait()
    except Exception:
        pass
    finally:
        if source is not None and source.exists() and not source.is_symlink():source.unlink()
        result['finished_at']=time.time()
        temp=job/'result.json.tmp';temp.write_text(json.dumps(result,ensure_ascii=False))
        os.replace(temp,job/'result.json')

def main():
    os.umask(0o077)
    ROOT.mkdir(exist_ok=True)
    marker=ROOT/'converter-version.tmp';marker.write_text(VERSION)
    os.replace(marker,ROOT/'converter-version')
    while True:
        Path('/tmp/office-heartbeat').touch()
        for job in sorted(ROOT.iterdir()):
            if JOB.fullmatch(job.name) and job.is_dir() and not job.is_symlink() and (job/'request.json').is_file() and not (job/'result.json').exists():
                process(job)
                Path('/tmp/office-heartbeat').touch()
        time.sleep(.2)

if __name__ == '__main__':main()
