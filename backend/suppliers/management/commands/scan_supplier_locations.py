"""Record location candidates from the contract originals (LOCATION-EVIDENCE-1). Never confirms anything."""
from django.core.management.base import BaseCommand

from backend.suppliers import geo


class Command(BaseCommand):
    help = '从合同原件读取供应商统一社会信用代码、地址及工程地点，生成待确认的地域信息候选'

    def handle(self, *args, **options):
        self.stdout.write(str(geo.scan()))
