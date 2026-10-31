"""Validate public dependency bytes against PyPI; no project data is uploaded."""
import json,hashlib,urllib.request,shutil
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2];OUT=ROOT/'runtime/registry/production-readiness';PRIVATE=OUT/'private-backups'
assert 'Ran 242 tests' in (OUT/'security-patch-regression.log').read_text(encoding='utf8')
assert '\nOK\n' in (OUT/'security-patch-regression.log').read_text(encoding='utf8')
packages=[]
for version in ['5.2.17','5.2.18']:
    url=f'https://pypi.org/pypi/Django/{version}/json'
    with urllib.request.urlopen(url,timeout=30) as response:metadata=json.load(response)
    path=PRIVATE/'wheels'/f'django-{version}-py3-none-any.whl';sha=hashlib.sha256(path.read_bytes()).hexdigest();release=next(x for x in metadata['urls'] if x['filename']==path.name);assert sha==release['digests']['sha256']
    packages.append({'version':version,'wheel':path.name,'sha256':sha,'pypi_json':url,'matches_pypi':True})
# The previous delivery code snapshot is the known pre-change application baseline.
baseline=PRIVATE/'code-before-readiness.zip'
if baseline.exists() and not (PRIVATE/'code-during-backup-completion.zip').exists():baseline.rename(PRIVATE/'code-during-backup-completion.zip')
shutil.copyfile(ROOT/'runtime/registry/business-phase/code-after-business-phase.zip',baseline)
requirements=PRIVATE/'requirements-before-readiness.txt'
if not requirements.exists():shutil.copyfile(ROOT/'requirements.txt',requirements)
(OUT/'security-patch.json').write_text(json.dumps({'before':'5.2.17','after':'5.2.18','packages':packages,'installed_wheel_pypi_sha256_verified':True,'isolated_regression_tests':242,'isolated_regression_log':'security-patch-regression.log','scope':'only this project virtualenv; no database migrations or approval changes','official_release_notes':'https://docs.djangoproject.com/en/5.2/releases/5.2.18/','data_sent_to_external_model':False},ensure_ascii=False,indent=2),encoding='utf8')
print('Both rollback and update wheels verified against PyPI SHA256; isolated 242 tests passed.')
