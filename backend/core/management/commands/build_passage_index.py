"""Builds or updates the full-text passage index of the originals (backend/assistant/passages.py).

Only new or changed files (by content hash) are read; the originals are opened read-only and
nothing in the business database changes. Safe to re-run; delete the index folder to rebuild.
"""
from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError

from backend.assistant import passages
from backend.workbench.data_progress import ledger_rows


def approved_uploads():
    """Files accepted through 上传审核 live in the quarantine store, not under 融科; each is read
    from the path the document service resolves, which re-checks its content hash."""
    try:
        from backend.core.document_models import DocumentUpload
        from backend.workbench.document_views import source
    except ImportError:  # document permissions not installed
        return []
    rows = []
    for upload in DocumentUpload.objects.filter(status='approved', occurrence__isnull=False).select_related('occurrence__asset'):
        try:
            path = source(upload.occurrence)
        except Exception:  # missing or altered file: skipped, never indexed
            continue
        # Read from the stored file; named by the folder it was approved into, so its project and
        # folder names find it like any other original.
        rows.append({'display_path': upload.occurrence.original_path, 'path': str(path), 'suffix': path.suffix.lower(),
                     'sha256': upload.occurrence.asset.sha256})
    return rows


class Command(BaseCommand):
    help = '建立或更新原件全文段落索引（只读原件，不改业务数据）'

    def add_arguments(self, parser):
        parser.add_argument('--user', default='RK', help='读取其资料台账的账号（应能看到全部资料）')
        parser.add_argument('--limit', type=int, default=None, help='本次最多读取的新文件数')

    def handle(self, *args, **options):
        actor = get_user_model().objects.filter(username=options['user'], is_active=True).first()
        if actor is None or not actor.is_superuser:
            # The index is shared and filtered per user when searching; it is built from everything.
            raise CommandError('请使用启用的系统管理员账号建立索引')
        rows = ledger_rows(actor) + approved_uploads()
        counts = passages.build(rows, limit=options['limit'],
                                report=lambda done, total, c: self.stdout.write(f'{done}/{total} {c}'))
        self.stdout.write(f'本次：{counts}')
        self.stdout.write(f'索引：{passages.stats()}  位置：{passages.index_path()}')
