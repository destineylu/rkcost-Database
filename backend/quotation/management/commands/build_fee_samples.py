"""Rebuild the fee sample table from the source workbooks (read-only on the sources, writes only FeeSample)."""
from pathlib import Path

from django.core.management.base import BaseCommand
from django.db import transaction

from backend.ingestion.source_paths import SOURCE_HOME
from backend.quotation import fee_samples as fs
from backend.quotation.models import FeeSample


class Command(BaseCommand):
    help = 'Extract balanced fee summaries (分部分项/措施/规费/税金) from the source quotation workbooks.'

    def add_arguments(self, parser):
        parser.add_argument('--root', default=str(SOURCE_HOME))
        parser.add_argument('--dry-run', action='store_true')

    def handle(self, root, dry_run, **_):
        root = Path(root)
        rows, failures, files = [], [], 0
        for path in sorted(root.rglob('*')):
            if path.suffix.lower() not in ('.xls', '.xlsx', '.xlsm') or path.name.startswith('~$'):
                continue
            files += 1
            relative = str(path.relative_to(root))
            try:
                found = fs.scan_file(path, relative)
            except Exception as exc:       # unreadable workbook: reported, never guessed
                failures.append(f'{relative}: {type(exc).__name__}')
                continue
            for item in found:
                # Title plus file name: file names often carry the real scope ("…风机盘管、风管及空调腐蚀管道更换工程").
                category = fs.category_of(item['project'] + ' ' + path.stem)
                if category == 'other':
                    category = fs.category_of(relative)
                rows.append(FeeSample(original_path=str(path), relative_path=relative, source_sha256=item['sha256'],
                    sheet=item['sheet'], header_row=item['header_row'], project=item['project'], category=category,
                    stage=fs.stage_of(relative), business_year=fs.year_of(relative), table_format=item['format'],
                    amounts=item['amounts'], cells=item['cells'], implied_tax_rate=item['implied_tax_rate'],
                    tax_method=item['tax_method'], stated_tax=item['stated_tax'],
                    content_key=fs.content_key(item['amounts']), extractor_version=fs.EXTRACTOR_VERSION))
        # The same figures filed in several places (contract copy, attachment, settlement folder) count once:
        # keep the most authoritative stage, the others point to it.
        primary = {}
        for row in sorted(rows, key=lambda r: (fs.STAGE_PRIORITY[r.stage], r.relative_path)):
            primary.setdefault(row.content_key, row)
        distinct = len(primary)
        self.stdout.write(f'files={files} samples={len(rows)} distinct={distinct} unreadable={len(failures)}')
        for line in failures[:20]:
            self.stdout.write('  unreadable: ' + line)
        if dry_run:
            return
        with transaction.atomic():
            FeeSample.objects.all().delete()
            keep = list(primary.values())
            FeeSample.objects.bulk_create(keep)
            for row in rows:
                if primary[row.content_key] is not row:
                    row.duplicate_of = primary[row.content_key]
                    row.save()
        self.stdout.write(self.style.SUCCESS(f'stored {len(rows)} samples ({distinct} distinct)'))
