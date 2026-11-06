"""Recompute only the contract amount candidates of the historical contracts (CONTRACT-AMOUNT-1).

Uses the saved amounts first, then the amount clauses of the contract documents already linked to each contract,
read only when the file's SHA256 matches. No OCR, no supplier re-identification, no ledger change.
"""
from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError

from backend.suppliers import contract_amounts


class Command(BaseCommand):
    help = 'Recompute the traceable contract amount candidates of the historical contracts.'

    def add_arguments(self, parser):
        parser.add_argument('--actor', required=True, help='Username recorded as the operator in the audit log.')

    def handle(self, *args, **options):
        actor = get_user_model().objects.filter(username=options['actor'], is_active=True).first()
        if actor is None:
            raise CommandError('找不到操作人账号')
        for key, value in sorted(contract_amounts.build(actor).items()):
            self.stdout.write(f'{key}: {value}')
