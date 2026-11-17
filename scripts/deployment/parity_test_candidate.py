"""Full candidate test runner. No production data, Docker socket or external network."""
from pathlib import Path
import subprocess
ROOT=Path('/volume1/docker/rongke-workbench/functional-parity-prep-20261117')
args=['docker','run','--rm','--name','rongke-parity-tests-20261117','--network','none',
    '--read-only','--cap-drop','ALL','--security-opt','no-new-privileges:true','--memory','4g','--no-healthcheck',
    '--tmpfs','/tmp:rw,nosuid,size=1g,uid=1000,gid=10',
    '--tmpfs','/app/tmp:rw,nosuid,size=2g,uid=1000,gid=10',
    '--tmpfs','/app/runtime:rw,nosuid,size=16m,uid=1000,gid=10']
for src,dst in [(ROOT/'source/tests','/app/tests'),(ROOT/'test-fixtures/data','/app/data'),(ROOT/'test-fixtures/eval','/app/eval'),
    (ROOT/'test-fixtures/docs/data','/app/docs/data'),(ROOT/'source/.dockerignore','/app/.dockerignore'),
    (ROOT/'source/Dockerfile.nas-demo','/app/Dockerfile.nas-demo'),(ROOT/'source/compose.nas-demo.yml','/app/compose.nas-demo.yml'),
    (Path('/usr/bin/docker'),'/usr/bin/docker'),(Path('/usr/libexec/docker/cli-plugins/docker-compose'),'/usr/libexec/docker/cli-plugins/docker-compose')]:
    args+=['-v',str(src)+':'+dst+':ro']
args+=['rongke-business:functional-parity-20261117','sh','-c',
    'mkdir -p /app/runtime/registry; touch /app/runtime/registry/registry.sqlite3; python manage.py test tests.workbench tests.settlement tests.pricing tests.catalog --settings=backend.settings_web_test --noinput --verbosity=1']
with (ROOT/'evidence/final-candidate-tests.log').open('w') as out:
    result=subprocess.run(args,stdout=out,stderr=subprocess.STDOUT)
print((ROOT/'evidence/final-candidate-tests.log').read_text()[-1600:])
raise SystemExit(result.returncode)
