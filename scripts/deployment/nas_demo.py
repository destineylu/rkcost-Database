"""Prepare and serve synthetic-only NAS demo with a separate private volume."""
import hashlib
import os
import secrets
import sys
import zipfile
from pathlib import Path

DATA = Path('/data')
def secure_file(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_symlink():
        raise SystemExit('Refusing a linked secret file')
    if not path.exists():
        with path.open('x', encoding='ascii') as out:
            out.write(value)
        path.chmod(0o600)


def bootstrap():
    if os.environ.get('RONGKE_NAS_DEMO_ONLY') != '1' or os.environ.get('RONGKE_NAS_DATA', '/data') != '/data':
        raise SystemExit('Refusing to run outside isolated /data demo mode')
    DATA.mkdir(parents=True, exist_ok=True)
    marker = DATA / 'NAS_DEMO_ONLY'
    if not marker.exists():
        if any(DATA.iterdir()):
            raise SystemExit('Nonempty unmarked volume: refusing to initialize')
        marker.write_text('Synthetic NAS demonstration data only\n', encoding='utf8')
    if marker.is_symlink():
        raise SystemExit('Demo marker must not be a symlink')
    secure_file(DATA / 'private' / 'session.key', secrets.token_urlsafe(64))
    (DATA / 'runtime').mkdir(parents=True, exist_ok=True)
    os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'backend.settings_nas_demo')
    import django
    django.setup()
    from django.core.management import call_command
    call_command('migrate', interactive=False, verbosity=0)
    from django.contrib.auth import get_user_model
    from backend.core.models import CaseCluster, SourceAsset, SourceOccurrence, SystemConfiguration
    users = get_user_model().objects
    account = users.filter(username='nas-demo-admin').first()
    if not account:
        password = secrets.token_urlsafe(18)
        account = users.create_superuser(username='nas-demo-admin', email='', password=password)
        secure_file(DATA / 'private' / 'initial-login.txt',
                    'NAS DEMO ONLY\nusername: nas-demo-admin\npassword: ' + password + '\n')
    SystemConfiguration.objects.get_or_create(
        key='workbench', defaults={'values': {
            'assistant_enabled': False, 'assistant_routing_enabled': False}})
    folder = DATA / 'runtime' / 'document-library' / '演示项目'
    folder.mkdir(parents=True, exist_ok=True)
    project, _ = CaseCluster.objects.get_or_create(
        key='nas-demo-synthetic-project', defaults={'name': 'NAS 演示项目（合成）', 'kind': 'project'})
    samples = {
        '合成施工合同.docx': '本合同为合成演示资料。第七条 付款方式：验收后十五日内付清。第八条 质保期为两年。',
        '合成维保协议.docx': '本协议为合成演示资料。服务期限一年，服务期满由双方确认。金额和期限均为演示，不代表真实工程。',
    }
    for name, content in samples.items():
        file = folder / name
        if not file.exists():
            escaped = content.replace('&', '&amp;').replace('<', '&lt;')
            xml = ('<?xml version="1.0" encoding="utf-8"?>'
                   '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>'
                   '<w:p><w:r><w:t>' + escaped + '</w:t></w:r></w:p></w:body></w:document>')
            with zipfile.ZipFile(file, 'w') as archive:
                archive.writestr('word/document.xml', xml)
        sha = hashlib.sha256(file.read_bytes()).hexdigest()
        asset, _ = SourceAsset.objects.get_or_create(
            sha256=sha, defaults={'size_bytes': file.stat().st_size, 'extension': '.docx'})
        SourceOccurrence.objects.get_or_create(
            registry_namespace='nas-demo-synthetic', registry_id=sha,
            defaults={'asset': asset, 'cluster': project, 'original_path': str(file)})
    from backend.assistant import passages
    from backend.workbench.data_progress import ledger_rows
    passages.build(ledger_rows(account))


def main():
    if len(sys.argv) != 2 or sys.argv[1] not in ('serve', 'prepare'):
        raise SystemExit('Usage: nas_demo.py serve|prepare')
    bootstrap()
    if sys.argv[1] == 'serve':
        from django.core.wsgi import get_wsgi_application
        from waitress import serve
        serve(get_wsgi_application(), host='0.0.0.0', port=8080, threads=4,
              connection_limit=48, max_request_body_size=40 * 1024 * 1024,
              expose_tracebacks=False, clear_untrusted_proxy_headers=True,
              ident='Rongke-NAS-Demo')


if __name__ == '__main__':
    main()
