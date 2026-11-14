"""Editable quotation drafts; never historical price facts or settlement approval."""
import uuid
from django.conf import settings
from django.db import models
from django.db.models import Q

DISCIPLINES = [('demolition', '拆除工程'), ('decoration', '装饰工程'),
    ('hvac', '通风空调工程'), ('electrical', '电气工程'), ('other', '其他')]


class QuoteDraft(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    name = models.CharField(max_length=200)
    building = models.CharField(max_length=80, blank=True)
    floor = models.CharField(max_length=80, blank=True)
    notes = models.TextField(blank=True)
    pricing_options = models.JSONField(default=dict, blank=True)
    version = models.PositiveIntegerField(default=1)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)


class QuoteLine(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    quote = models.ForeignKey(QuoteDraft, on_delete=models.CASCADE, related_name='lines')
    reference = models.ForeignKey('core.PriceDraftRevision', on_delete=models.PROTECT, null=True, blank=True)
    pdf_reference = models.ForeignKey('core.PriceRevision', on_delete=models.PROTECT,
        null=True, blank=True, related_name='quotation_lines')
    origin = models.CharField(max_length=10, choices=[('history','已批准历史引用'),
        ('manual','本次手工录入')], default='history')
    # Original source, exact unit price, unit, conditions and revision fingerprint.
    reference_snapshot = models.JSONField()
    discipline = models.CharField(max_length=20, choices=DISCIPLINES, default='other')
    # SQLite numeric affinity would otherwise lose long decimal input precision.
    # Validate as Decimal in the service and persist its exact decimal text.
    quantity = models.CharField(max_length=120, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.CheckConstraint(
            condition=(Q(origin='manual',reference__isnull=True,pdf_reference__isnull=True)|
                       Q(origin='history',reference__isnull=False,pdf_reference__isnull=True)|
                       Q(origin='history',reference__isnull=True,pdf_reference__isnull=False)),
            name='quotation_exactly_one_history_reference')]


class FeeSample(models.Model):
    """One balanced fee summary read from a real quotation workbook (分部分项/措施/其他/规费/税金 and total).

    Amounts are exact decimal text as stated in the source; rates are derived on use. The source file is identified by
    its stored path and SHA-256 and the figures by sheet and row, so every derived rate can be traced and reopened.
    """
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    original_path = models.CharField(max_length=500)
    relative_path = models.CharField(max_length=500)
    source_sha256 = models.CharField(max_length=64, db_index=True)
    sheet = models.CharField(max_length=120)
    header_row = models.PositiveIntegerField()
    project = models.CharField(max_length=160)
    project_folder = models.CharField(max_length=200, blank=True)
    category = models.CharField(max_length=20)
    stage = models.CharField(max_length=20)
    business_year = models.PositiveIntegerField(null=True, blank=True)
    table_format = models.CharField(max_length=20)
    amounts = models.JSONField()
    cells = models.JSONField()
    implied_tax_rate = models.CharField(max_length=20, blank=True)
    tax_method = models.CharField(max_length=20)
    stated_tax = models.JSONField(null=True, blank=True)
    content_key = models.CharField(max_length=200, db_index=True)
    duplicate_of = models.ForeignKey('self', null=True, blank=True, on_delete=models.SET_NULL, related_name='duplicates')
    extractor_version = models.CharField(max_length=40)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['source_sha256', 'original_path', 'sheet'], name='quotation_fee_sample_once')]
