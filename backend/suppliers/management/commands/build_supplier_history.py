"""Rebuild 历史合同归集 from the contract candidates already in the database, then the contract amount candidates
(the amount clauses of the linked contract documents, SHA256-checked; no OCR)."""
from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError

from backend.suppliers import history


class Command(BaseCommand):
    help = 'Group contract candidates into de-duplicated historical contracts and link them to suppliers.'

    def add_arguments(self, parser):
        parser.add_argument('--actor', required=True, help='Username recorded as the operator in the change log.')

    def handle(self, *args, **options):
        actor = get_user_model().objects.filter(username=options['actor'], is_active=True).first()
        if actor is None:
            raise CommandError('找不到操作人账号')
        counts = history.build(actor)
        for key in ('candidates', 'contracts', 'auto', 'confirmed', 'pending', 'conflict', 'unidentified', 'income', 'excluded',
                    'suppliers_created', 'kept_decided'):
            self.stdout.write(f'{key}: {counts.get(key, 0)}')
        self.stdout.write(f"amounts: {counts.get('amounts', {})}")
