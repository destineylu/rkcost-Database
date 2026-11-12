"""Original Registry facts and immutable versions, with controlled business services."""
import uuid
from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import RegexValidator
from django.db import models
from django.db.models import Q, F
from .validation import json_object, typed_attributes, locator_contract, issue_list, quantity_contract, canonical_digest, exact_decimal

SHA = RegexValidator(r'^[0-9a-f]{64}$', 'Lowercase SHA256 required')
CATEGORIES = [(v, v) for v in ['restoration', 'repair', 'alteration', 'procurement', 'maintenance', 'unknown']]
QSTATES = [(v, v) for v in ['unknown', 'provided_unconfirmed', 'confirmed', 'confirmed_zero', 'conflicted']]
PROFESSIONS = [(v, v) for v in ['demolition', 'decoration', 'electrical', 'low_voltage', 'hvac', 'water', 'fire', 'unclassified']]
UNIT_IDS = [(v, v) for v in ['m', 'mm', 'cm', 'm2', 'cm2', 'm3', 'L', 'item', 'equipment', 'set', 'door', 'system', 'job', 'workday', 'hour', 'day', 'month', 'year', 'piece']]
STAGES = [(v, v) for v in ['estimate', 'tender_initial', 'tender_revised', 'contract_attachment_candidate', 'contract_signed',
                          'change_submitted', 'audit_opinion', 'final_approved', 'paid', 'framework_quote_attachment']]


def decimal_field():
    return models.DecimalField(max_digits=28, decimal_places=10, null=True, blank=True)


class CheckedModel(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        abstract = True

    def save(self, *args, **kwargs):
        for field in self._meta.concrete_fields:
            if isinstance(field, models.DecimalField) and isinstance(getattr(self, field.attname), (float, bool)):
                raise ValidationError(field.name + ': use Decimal from an exact string, not float/bool')
        self.full_clean()
        return super().save(*args, **kwargs)


class SnapshotModel(CheckedModel):
    """Existing snapshots cannot be overwritten through model.save()."""
    class Meta:
        abstract = True

    def save(self, *args, **kwargs):
        if not self._state.adding:
            before = type(self).objects.get(pk=self.pk)
            changed = [f.name for f in self._meta.concrete_fields
                       if f.name != 'created_at' and getattr(before, f.attname) != getattr(self, f.attname)]
            if changed:
                raise ValidationError('Create a new revision; immutable snapshot: ' + ', '.join(changed))
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError('Snapshot deletion is not a business operation')


class CaseCluster(CheckedModel):
    key = models.CharField(max_length=120, unique=True)
    name = models.TextField()
    kind = models.CharField(max_length=20, choices=[('project', 'project'), ('framework', 'framework')])
    identity_status = models.CharField(max_length=20, choices=[('candidate', 'candidate'), ('confirmed', 'confirmed')], default='candidate')


class SourceAsset(CheckedModel):
    sha256 = models.CharField(max_length=64, unique=True, validators=[SHA])
    size_bytes = models.PositiveBigIntegerField()
    extension = models.CharField(max_length=20)
    storage_key = models.TextField(null=True, blank=True)
    verified_sha256 = models.CharField(max_length=64, null=True, blank=True, validators=[SHA])

    def clean(self):
        if not self._state.adding:
            previous = type(self).objects.get(pk=self.pk)
            if any(getattr(previous, k) != getattr(self, k) for k in ['sha256', 'size_bytes', 'extension']):
                raise ValidationError('Content identity is immutable; register a new asset')
        if self.verified_sha256 and (self.verified_sha256 != self.sha256 or not self.storage_key):
            raise ValidationError('Controlled-copy verification needs matching hash and storage key')


class SourceOccurrence(SnapshotModel):
    asset = models.ForeignKey(SourceAsset, on_delete=models.PROTECT)
    registry_namespace = models.CharField(max_length=80)
    registry_id = models.CharField(max_length=160)
    original_path = models.TextField()
    cluster = models.ForeignKey(CaseCluster, on_delete=models.PROTECT, null=True, blank=True)
    parent = models.ForeignKey('self', on_delete=models.PROTECT, null=True, blank=True)
    member_path = models.TextField(null=True, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['registry_namespace', 'registry_id'], name='occurrence_registry_unique'),
                       models.CheckConstraint(condition=(Q(parent__isnull=True, member_path__isnull=True) | Q(parent__isnull=False, member_path__isnull=False)), name='archive_parent_member_pair')]

    def clean(self):
        if self.parent_id == self.pk or bool(self.parent_id) != bool(self.member_path):
            raise ValidationError('Archive member needs a parent and member path; no self-parent')
        ancestor = self.parent if self.parent_id else None
        seen = {self.pk}
        while ancestor:
            if ancestor.pk in seen:
                raise ValidationError('Archive lineage cycle')
            seen.add(ancestor.pk); ancestor = ancestor.parent


class Evidence(SnapshotModel):
    occurrence = models.ForeignKey(SourceOccurrence, on_delete=models.PROTECT)
    key = models.CharField(max_length=200)
    locator_raw = models.TextField()
    locator = models.JSONField(validators=[locator_contract])
    extraction_method = models.CharField(max_length=100)
    extraction_version = models.CharField(max_length=100)
    raw_text = models.TextField(null=True, blank=True)
    raw_observation = models.JSONField(default=dict, blank=True, validators=[json_object])

    class Meta:
        constraints = [models.UniqueConstraint(fields=['occurrence', 'key', 'extraction_version'], name='evidence_version_unique')]


class SourceGrant(CheckedModel):
    occurrence = models.ForeignKey(SourceOccurrence, on_delete=models.PROTECT)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    can_review = models.BooleanField(default=False)
    revoked_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['occurrence', 'user'], name='source_user_grant_unique')]


class ContractVersion(SnapshotModel):
    supplier_contract = models.ForeignKey('suppliers.SupplierContract', on_delete=models.PROTECT, null=True, blank=True)
    cluster = models.ForeignKey(CaseCluster, on_delete=models.PROTECT)
    version = models.PositiveIntegerField()
    business_number = models.CharField(max_length=200, null=True, blank=True)
    name = models.TextField()
    primary_evidence = models.ForeignKey(Evidence, on_delete=models.PROTECT, null=True, blank=True)
    supersedes = models.OneToOneField('self', on_delete=models.PROTECT, null=True, blank=True)
    authority_state = models.CharField(max_length=30, choices=[('candidate', 'candidate'), ('confirmed', 'confirmed')], default='candidate')
    pricing_mode = models.CharField(max_length=80, default='not_confirmed')
    validity_from = models.DateField(null=True, blank=True)
    validity_to = models.DateField(null=True, blank=True)
    applicability_confirmed = models.BooleanField(default=False)
    snapshot = models.JSONField(default=dict, blank=True, validators=[json_object])

    class Meta:
        permissions = [('propose_contract_authority', 'Save evidence-backed contract authority candidates'),
                       ('confirm_contract_authority', 'Confirm contract identity or applicability; not price approval')]
        constraints = [models.UniqueConstraint(fields=['cluster', 'version'], name='contract_cluster_version_unique'),
                       models.CheckConstraint(condition=Q(version__gte=1), name='contract_version_positive'),
                       models.CheckConstraint(condition=Q(validity_from__isnull=True, validity_to__isnull=True) | Q(validity_from__isnull=False, validity_to__isnull=False, validity_to__gte=F('validity_from')), name='contract_validity_pair'),
                       models.CheckConstraint(condition=Q(applicability_confirmed=False) | Q(authority_state='confirmed', primary_evidence__isnull=False, validity_from__isnull=False, validity_to__isnull=False), name='contract_confirmed_applicability')]

    def clean(self):
        if self.supersedes_id and (self.supersedes.cluster_id != self.cluster_id or self.version <= self.supersedes.version):
            raise ValidationError('Contract successor must belong to same cluster with greater revision')
        from backend.catalog.authority_schema import SCHEMA,snapshot_contract
        if self.snapshot.get('schema')==SCHEMA:snapshot_contract(self)

    def save(self,*args,**kwargs):
        if not self._state.adding and self.created_at != type(self).objects.get(pk=self.pk).created_at:
            raise ValidationError('Contract snapshot time is immutable')
        return super().save(*args,**kwargs)


class ScopeZone(SnapshotModel):
    contract = models.ForeignKey(ContractVersion, on_delete=models.PROTECT)
    key = models.CharField(max_length=120)
    business_category = models.CharField(max_length=30, choices=CATEGORIES, default='unknown')
    location = models.JSONField(default=dict, blank=True, validators=[json_object])
    scope = models.JSONField(default=dict, blank=True, validators=[json_object])
    area_raw = models.TextField(null=True, blank=True)
    area_value = decimal_field()
    area_basis = models.CharField(max_length=80, default='unknown')
    area_state = models.CharField(max_length=30, default='unknown')
    evidence = models.ForeignKey(Evidence, on_delete=models.PROTECT, null=True, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['contract', 'key'], name='contract_zone_unique')]


class PriceLine(SnapshotModel):
    contract = models.ForeignKey(ContractVersion, on_delete=models.PROTECT)
    zone = models.ForeignKey(ScopeZone, on_delete=models.PROTECT)
    source_line_key = models.CharField(max_length=200)
    line_kind = models.CharField(max_length=30, choices=[('detail', 'detail'), ('measure', 'measure')], default='detail')

    class Meta:
        constraints = [models.UniqueConstraint(fields=['contract', 'source_line_key'], name='contract_line_key_unique')]

    def clean(self):
        if self.zone_id and self.zone.contract_id != self.contract_id:
            raise ValidationError('Zone must belong to the same contract version')


class PriceRevision(SnapshotModel):
    line = models.ForeignKey(PriceLine, on_delete=models.PROTECT, related_name='revisions')
    revision = models.PositiveIntegerField()
    supersedes = models.OneToOneField('self', on_delete=models.PROTECT, null=True, blank=True)
    input_key = models.CharField(max_length=200)
    snapshot_sha256 = models.CharField(max_length=64, validators=[SHA])
    primary_evidence = models.ForeignKey(Evidence, on_delete=models.PROTECT)
    supporting_evidence = models.ManyToManyField(Evidence, related_name='supported_prices', blank=True)
    field_evidence = models.JSONField(default=dict, blank=True, validators=[json_object])
    code_raw = models.CharField(max_length=200, null=True, blank=True)
    name_raw = models.TextField(null=True, blank=True)
    specification_raw = models.TextField(null=True, blank=True)
    name_candidate = models.TextField(null=True, blank=True)
    specification_candidate = models.TextField(null=True, blank=True)
    text_kind = models.CharField(max_length=60, choices=[('original_saved_excel_cells', 'original_saved_excel_cells'), ('visual_summary_not_verbatim', 'visual_summary_not_verbatim'), ('reviewed_transcription', 'reviewed_transcription')])
    stage = models.CharField(max_length=50, choices=STAGES)
    profession = models.CharField(max_length=30, choices=PROFESSIONS, default='unclassified')
    work_family = models.CharField(max_length=100, null=True, blank=True)
    unit_raw = models.CharField(max_length=100, null=True, blank=True)
    unit_id = models.CharField(max_length=40, choices=UNIT_IDS, null=True, blank=True)
    quantity_basis_kind = models.CharField(max_length=50)
    quantity_raw = models.TextField(null=True, blank=True)
    quantity_value = decimal_field()
    unit_price_raw = models.TextField(null=True, blank=True)
    unit_price_value = decimal_field()
    amount_raw = models.TextField(null=True, blank=True)
    amount_value = decimal_field()
    currency = models.CharField(max_length=3, null=True, blank=True)
    tax_basis = models.CharField(max_length=20, choices=[(x, x) for x in ['unknown', 'included', 'excluded', 'conflicted']], default='unknown')
    pricing_mode = models.CharField(max_length=100, default='not_confirmed')
    components_raw = models.JSONField(default=dict, blank=True, validators=[json_object])
    business_date = models.DateField(null=True, blank=True)
    business_date_kind = models.CharField(max_length=30, choices=[(x, x) for x in ['unknown', 'quotation', 'contract', 'actual_work', 'audit', 'payment']], default='unknown')
    supply_mode = models.CharField(max_length=50, default='not_confirmed')
    measurement_basis = models.CharField(max_length=100, default='unknown')
    attributes = models.JSONField(default=dict, blank=True, validators=[typed_attributes])
    scope = models.JSONField(default=dict, blank=True, validators=[json_object])
    field_states = models.JSONField(default=dict, blank=True, validators=[json_object])
    blocking_issues = models.JSONField(default=list, blank=True, validators=[issue_list])
    source_snapshot = models.JSONField(validators=[json_object])

    class Meta:
        constraints = [models.UniqueConstraint(fields=['line', 'revision'], name='price_line_revision_unique'),
                       models.UniqueConstraint(fields=['line', 'snapshot_sha256'], name='price_snapshot_unique'),
                       models.CheckConstraint(condition=Q(revision__gte=1), name='price_revision_positive'),
                       models.CheckConstraint(condition=Q(unit_price_raw__isnull=True, unit_price_value__isnull=True) | Q(unit_price_raw__isnull=False, unit_price_value__isnull=False), name='price_raw_numeric_pair')]
        indexes = [models.Index(fields=['stage', 'profession', 'work_family']), models.Index(fields=['input_key'])]

    def clean(self):
        if self.supersedes_id and (self.supersedes.line_id != self.line_id or self.revision <= self.supersedes.revision):
            raise ValidationError('Price successor must belong to same logical line with greater revision')
        if self.snapshot_sha256 != canonical_digest(self.source_snapshot):
            raise ValidationError('Input snapshot fingerprint mismatch')
        for raw_name, value_name in [('quantity_raw', 'quantity_value'), ('unit_price_raw', 'unit_price_value'), ('amount_raw', 'amount_value')]:
            if exact_decimal(getattr(self, raw_name)) != getattr(self, value_name):
                raise ValidationError(raw_name + ': raw and normalized values disagree')
        if self.primary_evidence_id and self.line_id:
            cluster = self.primary_evidence.occurrence.cluster_id
            if cluster and cluster != self.line.contract.cluster_id:
                raise ValidationError('Price evidence is from another contract cluster')


class ReviewDecision(SnapshotModel):
    price = models.ForeignKey(PriceRevision, on_delete=models.PROTECT, related_name='reviews')
    reviewer = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    round = models.PositiveIntegerField(default=1)
    slot = models.CharField(max_length=20, choices=[('review_1', 'review_1'), ('review_2', 'review_2'), ('arbitration', 'arbitration')])
    outcome = models.CharField(max_length=30, choices=[('accept', 'accept'), ('reject', 'reject'), ('needs_evidence', 'needs_evidence')])
    label = models.JSONField(validators=[json_object])
    label_sha256 = models.CharField(max_length=64, validators=[SHA])
    reason = models.TextField()
    evidence = models.ForeignKey(Evidence, on_delete=models.PROTECT)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['price', 'round', 'slot'], name='review_slot_unique'),
                       models.UniqueConstraint(fields=['price', 'round', 'reviewer'], name='independent_reviewer_unique')]

    def clean(self):
        if self.label_sha256 != canonical_digest(self.label):
            raise ValidationError('Label fingerprint mismatch')
        if self.price_id and self.reviewer_id and not SourceGrant.objects.filter(
                user=self.reviewer, occurrence=self.price.primary_evidence.occurrence,
                can_review=True, revoked_at__isnull=True).exists():
            raise ValidationError('Explicit source review grant required')


class PricePublication(SnapshotModel):
    price = models.OneToOneField(PriceRevision, on_delete=models.PROTECT, related_name='publication')
    review_1 = models.ForeignKey(ReviewDecision, on_delete=models.PROTECT, related_name='first_publications')
    # Empty for a single confirmation: one person other than the submitter confirms and publishes.
    review_2 = models.ForeignKey(ReviewDecision, on_delete=models.PROTECT, related_name='second_publications', null=True, blank=True)
    arbitration = models.ForeignKey(ReviewDecision, on_delete=models.PROTECT, null=True, blank=True)
    approver = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    approved_scope = models.JSONField(validators=[json_object])
    authority_evidence = models.ForeignKey(Evidence, on_delete=models.PROTECT)
    approved_snapshot_sha256 = models.CharField(max_length=64, validators=[SHA])

    class Meta:
        permissions = [('publish_price', 'Can publish a business-reviewed price')]
        constraints = [models.CheckConstraint(condition=~Q(review_1=F('review_2')), name='publication_distinct_reviews')]

    def clean(self):
        if not all([self.price_id, self.approver_id, self.review_1_id, self.authority_evidence_id]):
            return  # Required field validation reports missing references.
        blockers = publication_blockers(self.price, self.approver)
        if self.approved_snapshot_sha256 != self.price.snapshot_sha256:
            blockers.append('snapshot_changed')
        if not self.review_2_id:
            blockers.extend(single_confirmation_blockers(self))
            if blockers:
                raise ValidationError(blockers)
            return
        reviews = [self.review_1, self.review_2]
        if any(r.price_id != self.price_id or r.outcome != 'accept' for r in reviews):
            blockers.append('reviews_not_accepted_for_this_revision')
        if reviews[0].slot != 'review_1' or reviews[1].slot != 'review_2' or reviews[0].round != reviews[1].round or reviews[0].reviewer_id == reviews[1].reviewer_id:
            blockers.append('independent_reviews_required')
        if reviews[0].label_sha256 != reviews[1].label_sha256:
            if not self.arbitration_id or self.arbitration.price_id != self.price_id or self.arbitration.outcome != 'accept' or self.arbitration.slot != 'arbitration':
                blockers.append('label_disagreement_requires_arbitration')
        if not self.approved_scope:
            blockers.append('approved_use_scope_required')
        if self.approver_id in [r.reviewer_id for r in reviews]:
            blockers.append('approver_must_be_independent')
        from .publication_policy import evidence_use_blockers, fresh_actor
        actor = fresh_actor(self.approver)
        if not can_view_evidence(actor, self.authority_evidence):
            blockers.append('authority_source_permission_required')
        blockers.extend(evidence_use_blockers(self.authority_evidence_id, self.price.line.contract_id,
            actor, prefix='authority_evidence', source_prefix='authority_source'))
        if blockers:
            raise ValidationError(blockers)


def single_confirmation_blockers(publication):
    """One confirmation: the approver made the accepting decision, and is not the submitter."""
    blockers = []
    scope = publication.approved_scope or {}
    review = publication.review_1
    if scope.get('confirmation') != 'single':
        blockers.append('second_review_required')
    if review.price_id != publication.price_id or review.outcome != 'accept' or review.slot != 'review_1':
        blockers.append('confirmation_not_accepted_for_this_revision')
    if review.reviewer_id != publication.approver_id:
        blockers.append('confirmer_must_publish')
    if not scope.get('submitted_by') or scope.get('submitted_by') == str(publication.approver_id):
        blockers.append('confirmer_must_not_be_submitter')
    if not scope.get('description'):
        blockers.append('approved_use_scope_required')
    from .publication_policy import evidence_use_blockers, fresh_actor
    actor = fresh_actor(publication.approver)
    if not can_view_evidence(actor, publication.authority_evidence):
        blockers.append('authority_source_permission_required')
    blockers.extend(evidence_use_blockers(publication.authority_evidence_id, publication.price.line.contract_id,
        actor, prefix='authority_evidence', source_prefix='authority_source'))
    return blockers


def publication_blockers(price, actor=None):
    from .publication_policy import evidence_use_blockers, fresh_actor
    actor = fresh_actor(actor)
    blockers = []
    if actor is None or not actor.is_active or not actor.has_perm('core.publish_price'):
        blockers.append('price_publish_permission_required')
    if price.unit_price_value is None: blockers.append('missing_price')
    if price.unit_id is None: blockers.append('unknown_unit')
    if not price.currency: blockers.append('unknown_currency')
    if price.tax_basis not in ['included', 'excluded']: blockers.append('unknown_tax_basis')
    if price.supply_mode == 'not_confirmed': blockers.append('unknown_supply_mode')
    if price.measurement_basis == 'unknown': blockers.append('unknown_measurement_basis')
    if price.text_kind == 'visual_summary_not_verbatim': blockers.append('source_description_not_reconciled')
    if price.blocking_issues: blockers.append('unresolved_issues')
    required_fields = {'price', 'unit', 'scope', 'stage', 'authority'}
    for key in sorted(required_fields | set(price.field_evidence)):
        if price.field_states.get(key) != 'confirmed': blockers.append('field_not_confirmed:' + key)
        pointer = price.field_evidence.get(key)
        if not pointer:
            blockers.append('field_evidence_required:' + key)
        else:
            blockers.extend(evidence_use_blockers(pointer, price.line.contract_id, actor,
                prefix='field_evidence', suffix=':' + key))
    # Refresh authority rather than trusting a caller's cached related object.
    contract = ContractVersion.objects.get(pk=price.line.contract_id)
    if contract.authority_state != 'confirmed': blockers.append('contract_authority_not_confirmed')
    if not contract.applicability_confirmed: blockers.append('contract_applicability_not_confirmed')
    from backend.catalog.authority_schema import SCHEMA,snapshot_contract
    if contract.snapshot.get('schema')==SCHEMA:
        try:snapshot_contract(contract)
        except (ValidationError,ValueError,TypeError,KeyError,AttributeError):
            blockers.append('contract_authority_snapshot_invalid')
    if not contract.primary_evidence_id:
        blockers.append('contract_authority_evidence_required')
    else:
        blockers.extend(evidence_use_blockers(contract.primary_evidence_id, contract.id, actor,
            prefix='contract_authority_evidence'))
    blockers.extend(evidence_use_blockers(price.primary_evidence_id, contract.id, actor,
        prefix='price_evidence', source_prefix='price_source'))
    if price.pk and not price._state.adding:
        for proof_id in price.supporting_evidence.order_by('id').values_list('id', flat=True):
            blockers.extend(evidence_use_blockers(proof_id, contract.id, actor,
                prefix='supporting_evidence', suffix=':' + str(proof_id)))
    asset = price.primary_evidence.occurrence.asset
    if not asset.storage_key or asset.verified_sha256 != asset.sha256: blockers.append('controlled_source_not_verified')
    if actor and not can_view_evidence(actor, price.primary_evidence): blockers.append('price_source_permission_required')
    return list(dict.fromkeys(blockers))


class RuleVersion(SnapshotModel):
    contract = models.ForeignKey(ContractVersion, on_delete=models.PROTECT)
    version = models.PositiveIntegerField()
    evidence = models.ForeignKey(Evidence, on_delete=models.PROTECT)
    state = models.CharField(max_length=20, choices=[('draft', 'draft'), ('approved', 'approved')], default='draft')
    definition = models.JSONField(validators=[json_object])
    sha256 = models.CharField(max_length=64, validators=[SHA])
    approver = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['contract', 'version'], name='rule_contract_version_unique'),
                       models.CheckConstraint(condition=Q(state='draft') | Q(state='approved', approver__isnull=False), name='rule_approval_actor')]


class RequestSnapshot(SnapshotModel):
    request_key = models.UUIDField(default=uuid.uuid4)
    revision = models.PositiveIntegerField()
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    intent = models.CharField(max_length=30, choices=[(x, x) for x in ['project_reference', 'line_reference', 'framework_draft']])
    raw_description = models.TextField()
    business_category = models.CharField(max_length=30, choices=CATEGORIES, default='unknown')
    location = models.JSONField(default=dict, blank=True, validators=[json_object])
    work_family = models.CharField(max_length=100, null=True, blank=True)
    attributes = models.JSONField(default=dict, blank=True, validators=[typed_attributes])
    conditions = models.JSONField(default=dict, blank=True, validators=[json_object])
    quantity_raw = models.TextField(null=True, blank=True)
    quantity_value = decimal_field()
    quantity_state = models.CharField(max_length=30, choices=QSTATES, default='unknown')
    unit_raw = models.CharField(max_length=100, null=True, blank=True)
    unit_id = models.CharField(max_length=40, choices=UNIT_IDS, null=True, blank=True)
    confirmation_actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, related_name='+')
    confirmed_at = models.DateTimeField(null=True, blank=True)
    measurement_evidence = models.ForeignKey(Evidence, on_delete=models.PROTECT, null=True, blank=True)
    zero_reason = models.TextField(null=True, blank=True)
    agreement_version = models.ForeignKey(ContractVersion, on_delete=models.PROTECT, null=True, blank=True)
    work_date = models.DateField(null=True, blank=True)
    work_date_state = models.CharField(max_length=30, default='unknown')

    class Meta:
        constraints = [models.UniqueConstraint(fields=['request_key', 'revision'], name='request_revision_unique'),
                       models.CheckConstraint(condition=Q(quantity_state='unknown', quantity_value__isnull=True) | (~Q(quantity_state='unknown') & Q(quantity_value__isnull=False)), name='request_quantity_null_state'),
                       models.CheckConstraint(condition=~Q(quantity_state='confirmed_zero') | Q(quantity_value=0, confirmation_actor__isnull=False, confirmed_at__isnull=False, measurement_evidence__isnull=False, zero_reason__isnull=False), name='request_confirmed_zero_proof')]

    def clean(self):
        if exact_decimal(self.quantity_raw) != self.quantity_value:
            raise ValidationError('Request raw and normalized quantities disagree')
        quantity_contract(self.quantity_value, self.quantity_state, self.confirmation_actor_id,
                          self.confirmed_at, self.measurement_evidence_id, self.zero_reason)


class T12Request(CheckedModel):
    """Natural-language request owned by one actor; isolated from the older T05 model."""
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    request_key = models.UUIDField(default=uuid.uuid4, unique=True)
    raw_text = models.TextField(blank=True)
    status = models.CharField(max_length=20, choices=[('draft', 'draft'), ('confirmed', 'confirmed')], default='draft')
    current_revision = models.PositiveIntegerField(default=1)


class T12RequestRevision(SnapshotModel):
    """Immutable structured suggestion/confirmation consumed by future T13 only when confirmed."""
    request = models.ForeignKey(T12Request, on_delete=models.PROTECT, related_name='revisions')
    revision = models.PositiveIntegerField()
    supersedes = models.OneToOneField('self', on_delete=models.PROTECT, null=True, blank=True,
                                      related_name='next_revision')
    state = models.CharField(max_length=20, choices=[('draft', 'draft'), ('confirmed', 'confirmed')], default='draft')
    snapshot = models.JSONField(default=dict, validators=[json_object])
    snapshot_sha256 = models.CharField(max_length=64, validators=[SHA])
    confirmed_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True,
                                     related_name='+')
    confirmed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['request', 'revision'], name='t12_request_revision_unique'),
            models.CheckConstraint(condition=Q(state='draft') | (Q(confirmed_by__isnull=False) & Q(confirmed_at__isnull=False)),
                                   name='t12_confirmed_has_actor_time'),
        ]

    def clean(self):
        if self.snapshot_sha256 != canonical_digest(self.snapshot):
            raise ValidationError('T12 snapshot fingerprint mismatch')
        if self.supersedes_id:
            if self.supersedes.request_id != self.request_id or self.revision != self.supersedes.revision + 1:
                raise ValidationError('T12 revision predecessor mismatch')
        elif self.revision != 1:
            raise ValidationError('T12 first revision is 1')


class WorkOrder(SnapshotModel):
    owner = models.ForeignKey(settings.AUTH_USER_MODEL,on_delete=models.PROTECT,null=True,blank=True,related_name='formal_work_orders')
    # State at snapshot creation; current workflow state is the BusinessAction head.
    status = models.CharField(max_length=30,default='draft')
    source_snapshot = models.JSONField(default=dict,blank=True)
    key = models.CharField(max_length=200)
    revision = models.PositiveIntegerField(default=1)
    supersedes = models.OneToOneField('self', on_delete=models.PROTECT, null=True, blank=True)
    agreement = models.ForeignKey(ContractVersion, on_delete=models.PROTECT)
    request = models.ForeignKey(RequestSnapshot, on_delete=models.PROTECT)
    work_date = models.DateField(null=True, blank=True)
    work_date_state = models.CharField(max_length=30, default='unknown')
    scope = models.JSONField(default=dict, blank=True, validators=[json_object])

    class Meta:
        constraints = [models.UniqueConstraint(fields=['key', 'revision'], name='work_order_revision_unique')]

    def clean(self):
        if self.supersedes_id and (self.supersedes.key != self.key or self.revision <= self.supersedes.revision):
            raise ValidationError('Work order successor needs same key and greater revision')
        if self.agreement.cluster.kind != 'framework':
            raise ValidationError('Work order must bind an explicit framework contract version')
        if self.request.agreement_version_id and self.request.agreement_version_id != self.agreement_id:
            raise ValidationError('Request and work order agreement versions differ')
        if self.source_snapshot.get('schema')=='RONGKE-WORK-ORDER-v1':
            from backend.settlement.services import validate_work_order
            validate_work_order(self)


class SettlementDraft(SnapshotModel):
    work_order = models.ForeignKey(WorkOrder, on_delete=models.PROTECT)
    revision = models.PositiveIntegerField()
    rule = models.ForeignKey(RuleVersion, on_delete=models.PROTECT, null=True, blank=True)
    snapshot = models.JSONField(default=dict, blank=True, validators=[json_object])
    # Missing is not zero; computed amounts require the formal business schema.
    total_value = decimal_field()
    readiness = models.CharField(max_length=40, default='incomplete')

    class Meta:
        constraints = [models.UniqueConstraint(fields=['work_order', 'revision'], name='settlement_revision_unique')]

    def clean(self):
        if self.rule_id and self.rule.contract_id != self.work_order.agreement_id:
            raise ValidationError('Settlement rule and work order agreement versions differ')
        if self.total_value is not None:
            from backend.settlement.services import validate_settlement
            validate_settlement(self)


class SettlementLine(SnapshotModel):
    draft = models.ForeignKey(SettlementDraft, on_delete=models.PROTECT)
    position = models.PositiveIntegerField()
    request = models.ForeignKey(RequestSnapshot, on_delete=models.PROTECT)
    price = models.ForeignKey(PriceRevision, on_delete=models.PROTECT, null=True, blank=True)
    measurement_record = models.JSONField(default=dict, blank=True, validators=[json_object])
    derivation = models.JSONField(default=dict, blank=True, validators=[json_object])
    missing_price_request = models.JSONField(default=dict, blank=True, validators=[json_object])
    amount_value = decimal_field()
    readiness_reasons = models.JSONField(default=list, blank=True, validators=[issue_list])

    class Meta:
        constraints = [models.UniqueConstraint(fields=['draft', 'position'], name='settlement_line_position_unique')]

    def clean(self):
        if self.price_id and self.price.line.contract_id != self.draft.work_order.agreement_id:
            raise ValidationError('Settlement line cannot mix agreement price versions')
        if self.amount_value is not None:
            from backend.settlement.services import validate_settlement_line
            validate_settlement_line(self)


class AuditEvent(SnapshotModel):
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    operation = models.CharField(max_length=100)
    entity_type = models.CharField(max_length=100)
    entity_id = models.UUIDField()
    expected_version = models.PositiveIntegerField(null=True, blank=True)
    idempotency_key = models.UUIDField(unique=True)
    payload = models.JSONField(default=dict, blank=True, validators=[json_object])


class ImportBatch(CheckedModel):
    """Technical ingest receipt; actor is not a business approver."""
    idempotency_key = models.UUIDField(unique=True)
    request_sha256 = models.CharField(max_length=64, validators=[SHA])
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    namespace = models.CharField(max_length=80)
    request = models.JSONField(validators=[json_object])
    state = models.CharField(max_length=20, choices=[(v, v) for v in ['running', 'complete', 'partial', 'failed']], default='running')

    def clean(self):
        if not self._state.adding:
            before = type(self).objects.get(pk=self.pk)
            if any(getattr(before, key) != getattr(self, key) for key in
                   ['idempotency_key', 'request_sha256', 'actor_id', 'namespace', 'request']):
                raise ValidationError('Import request identity is immutable')
            if before.state != 'running' and before.state != self.state:
                raise ValidationError('Finished import receipt is immutable; retry with a new key')


class ImportItem(SnapshotModel):
    batch = models.ForeignKey(ImportBatch, on_delete=models.PROTECT)
    position = models.PositiveIntegerField()
    registry_id = models.CharField(max_length=160)
    original_path = models.TextField()
    expected_sha256 = models.CharField(max_length=64, validators=[SHA])
    state = models.CharField(max_length=20, choices=[('registered', 'registered'), ('failed', 'failed')])
    evidence = models.ForeignKey(Evidence, on_delete=models.PROTECT, null=True, blank=True)
    error_code = models.CharField(max_length=80, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['batch', 'position'], name='import_batch_position_unique'),
                       models.CheckConstraint(condition=(Q(state='registered', evidence__isnull=False, error_code='') |
                                                         Q(state='failed', evidence__isnull=True) & ~Q(error_code='')), name='import_result_consistent')]


class ExtractionSnapshot(SnapshotModel):
    occurrence = models.ForeignKey(SourceOccurrence, on_delete=models.PROTECT)
    input_sha256 = models.CharField(max_length=64, validators=[SHA])
    parser_version = models.CharField(max_length=100)
    state = models.CharField(max_length=20, choices=[(v, v) for v in ['parsed', 'partial', 'unsupported', 'failed']])
    payload = models.JSONField(validators=[json_object])
    payload_sha256 = models.CharField(max_length=64, validators=[SHA])

    class Meta:
        constraints = [models.UniqueConstraint(fields=['occurrence', 'input_sha256', 'parser_version'], name='extraction_input_parser_unique')]

    def clean(self):
        if self.input_sha256 != self.occurrence.asset.sha256:
            raise ValidationError('Extraction input must match registered source SHA')
        if self.payload_sha256 != canonical_digest(self.payload) or self.state != self.payload.get('state'):
            raise ValidationError('Extraction payload/state fingerprint mismatch')


def can_view_evidence(user, evidence):
    from backend.workbench import document_access
    if document_access.enabled():
        return document_access.allowed(user, 'copy', evidence.occurrence)
    # Explicit per-occurrence grants; no role-only or global superuser bypass.
    return bool(user and user.is_authenticated and user.is_active and
                SourceGrant.objects.filter(user=user, user__is_active=True, occurrence=evidence.occurrence,
                                           revoked_at__isnull=True).exists())


class CatalogChange(SnapshotModel):
    """Atomic immutable receipt for a group of document-association revisions."""
    idempotency_key = models.UUIDField(unique=True)
    request_sha256 = models.CharField(max_length=64, validators=[SHA])
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    operation = models.CharField(max_length=20, choices=[(v,v) for v in ['propose','relink','merge','split','retract','confirm','undo']])
    reason = models.TextField()
    request = models.JSONField(validators=[json_object])
    reverts = models.OneToOneField('self', on_delete=models.PROTECT, null=True, blank=True, related_name='undo_change')

    class Meta:
        permissions = [('confirm_catalog_link', 'Confirm a document association; not contract authority or pricing')]

    def clean(self):
        if self.request_sha256 != canonical_digest(self.request):
            raise ValidationError('Catalog request fingerprint mismatch')
        if not isinstance(self.reason,str) or not self.reason.strip() or bool(self.reverts_id) != (self.operation == 'undo'):
            raise ValidationError('Reason and undo target required')


class DocumentLinkRevision(SnapshotModel):
    """One current business-package assignment per occurrence, with preserved history.

    References to a shared standard across contracts are outside this ownership
    relation, not grounds for duplicating the source occurrence or document.
    """
    occurrence = models.ForeignKey(SourceOccurrence, on_delete=models.PROTECT)
    change = models.ForeignKey(CatalogChange, on_delete=models.PROTECT, related_name='revisions')
    revision = models.PositiveIntegerField()
    supersedes = models.OneToOneField('self', on_delete=models.PROTECT, null=True, blank=True, related_name='next_revision')
    cluster = models.ForeignKey(CaseCluster, on_delete=models.PROTECT, null=True, blank=True)
    contract = models.ForeignKey(ContractVersion, on_delete=models.PROTECT, null=True, blank=True)
    relation_kind = models.CharField(max_length=50, choices=[(v,v) for v in [
        'archived_contract_package','contract_text','quote_attachment','pricing_explanation',
        'technical_requirement','boq_detail','summary_attachment','unclassified']])
    state = models.CharField(max_length=20, choices=[(v,v) for v in ['candidate','conflicted','confirmed','unknown','retracted']])
    reasoning = models.JSONField(default=dict, validators=[json_object])
    evidence_ids = models.JSONField(default=list)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['occurrence','revision'],name='document_link_revision_unique'),
            models.CheckConstraint(condition=Q(revision__gte=1),name='document_link_revision_positive'),
            models.CheckConstraint(condition=~Q(state='confirmed') | Q(contract__isnull=False,cluster__isnull=False),name='confirmed_link_has_contract'),
            models.CheckConstraint(condition=~Q(state='unknown') | Q(contract__isnull=True,cluster__isnull=True),name='unknown_link_no_target')]

    def clean(self):
        if self.contract_id and self.contract.cluster_id != self.cluster_id:
            raise ValidationError('Document association contract and cluster must agree')
        if self.state in ['candidate','conflicted'] and not self.cluster_id:
            raise ValidationError('Candidate association requires a case candidate')
        if self.supersedes_id:
            if self.supersedes.occurrence_id != self.occurrence_id or self.revision != self.supersedes.revision+1:
                raise ValidationError('Document revision must replace the previous revision of the same occurrence')
        elif self.revision != 1:
            raise ValidationError('First document revision is 1')
        if not isinstance(self.evidence_ids,list) or not self.evidence_ids or len(self.evidence_ids)>200:
            raise ValidationError('Association evidence list required')
        try: identifiers=[uuid.UUID(v) for v in self.evidence_ids]
        except (ValueError,TypeError,AttributeError):raise ValidationError('Association evidence IDs must be UUID strings')
        if len(set(identifiers))!=len(identifiers) or Evidence.objects.filter(pk__in=identifiers).count()!=len(identifiers):
            raise ValidationError('Unique existing association evidence required')
        if self.state=='confirmed':
            if self.change.operation=='propose':raise ValidationError('A proposal cannot confirm a document')
            from backend.catalog.policy import confirmation_errors
            errors=confirmation_errors(actor=self.change.actor,occurrence=self.occurrence,contract=self.contract,
                cluster=self.cluster,reasoning=self.reasoning,evidence_ids=self.evidence_ids,
                attachment=self.revision==1 and self.reasoning.get('automatic_attachment') is True)
            if errors:raise ValidationError(errors)


class PriceDraftRevision(SnapshotModel):
    """Incomplete raw-string candidate edits; separate from reviewable PriceRevision."""
    occurrence = models.ForeignKey(SourceOccurrence, on_delete=models.PROTECT)
    candidate_key = models.CharField(max_length=200, validators=[RegexValidator(r'^[A-Za-z0-9_.-]+$')])
    revision = models.PositiveIntegerField()
    supersedes = models.OneToOneField('self', on_delete=models.PROTECT, null=True, blank=True, related_name='next_revision')
    association = models.ForeignKey(DocumentLinkRevision, on_delete=models.PROTECT)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    idempotency_key = models.UUIDField()
    request = models.JSONField(validators=[json_object])
    request_sha256 = models.CharField(max_length=64, validators=[SHA])
    snapshot = models.JSONField(validators=[json_object])
    snapshot_sha256 = models.CharField(max_length=64, validators=[SHA])

    class Meta:
        constraints = [models.UniqueConstraint(fields=['occurrence','candidate_key','revision'], name='draft_source_row_revision_unique'),
            models.UniqueConstraint(fields=['actor','idempotency_key'], name='draft_actor_request_unique'),
            models.CheckConstraint(condition=Q(revision__gte=1), name='draft_revision_positive')]

    def clean(self):
        from backend.pricing.draft_validation import snapshot_contract,EDIT_FIELDS
        snapshot_contract(self.snapshot)
        if self.request_sha256!=canonical_digest(self.request) or self.snapshot_sha256!=canonical_digest(self.snapshot):raise ValidationError('Draft fingerprint mismatch')
        origin=self.snapshot['origin']
        request_keys={'schema','candidate_id','base_sha256','expected_revision_id','operation','field','value','reason','evidence_id','locator'}
        if set(self.request)!=request_keys or self.request.get('schema')!='T10-B2-save-v1' or self.request['candidate_id']!=self.candidate_key or self.request['base_sha256']!=canonical_digest(origin):raise ValidationError('Complete draft request and origin fingerprint required')
        if self.request['field'] not in EDIT_FIELDS or self.request['operation'] not in ['value','issue','prepare_review','human_review'] or not isinstance(self.request['reason'],str) or not self.request['reason'].strip():raise ValidationError('Draft operation and reason required')
        if self.request['operation'] in ['prepare_review','human_review']:
            review=self.snapshot.get('real_review')
            if not review or self.candidate_key!=review['candidate_id']:raise ValidationError('Explicit real review metadata required')
            if self.request['operation']=='human_review' and (review['actor_kind']!='human' or self.actor_id!=review['assigned_actor_id']):raise ValidationError('Assigned human reviewer required')
            if self.request['operation']=='prepare_review' and (review['actor_kind']!='program_preparation' or self.actor_id!=review['prepared_by_id']):raise ValidationError('Preparation is not human review')
        if self.request['expected_revision_id']!=(str(self.supersedes_id) if self.supersedes_id else None):raise ValidationError('Draft request predecessor mismatch')
        if origin.get('id')!=self.candidate_key or origin.get('occurrence_id')!=str(self.occurrence_id) or origin.get('association',{}).get('revision_id')!=str(self.association_id):
            raise ValidationError('Draft origin must match source row and association')
        if self.association_id and self.association.occurrence_id!=self.occurrence_id:raise ValidationError('Draft association belongs to another source')
        if self.supersedes_id:
            before=self.supersedes
            if before.occurrence_id!=self.occurrence_id or before.candidate_key!=self.candidate_key or self.revision!=before.revision+1 or before.snapshot['origin']!=origin:
                raise ValidationError('Draft successor must preserve source and exact origin')
        elif self.revision!=1:raise ValidationError('First draft revision is 1')

    def save(self,*args,**kwargs):
        if not self._state.adding and self.created_at!=type(self).objects.get(pk=self.pk).created_at:
            raise ValidationError('Draft timestamp is immutable')
        return super().save(*args,**kwargs)

class MachinePriceIntake(SnapshotModel):
    """Structured, searchable PDF pricing intake; machine values are NEVER approved.

    This is intentionally separate from PriceRevision / PricePublication.
    Real confirmed quotation reference continues to require PricePublication.
    """
    occurrence = models.ForeignKey(SourceOccurrence, on_delete=models.PROTECT, related_name='machine_price_intake')
    evidence = models.OneToOneField(Evidence, on_delete=models.PROTECT, related_name='machine_price_intake')
    source_kind = models.CharField(max_length=16, choices=[('draft', 'OCR/source'), ('supplement', 'possible missing')])
    source_record_id = models.CharField(max_length=200)
    source_id = models.CharField(max_length=80)
    source_sha256 = models.CharField(max_length=64, validators=[SHA])
    page = models.PositiveIntegerField()
    item_name = models.TextField(null=True, blank=True)
    unit_raw = models.TextField(null=True, blank=True)
    quantity_raw = models.TextField(null=True, blank=True)
    unit_price_raw = models.TextField(null=True, blank=True)
    amount_raw = models.TextField(null=True, blank=True)
    preliminary_preflight = models.CharField(max_length=65)
    group_key = models.CharField(max_length=200)
    evidence_snapshot_sha256 = models.CharField(max_length=64, validators=[SHA])
    machine_flags = models.JSONField(default=list, blank=True)
    publication_status = models.CharField(max_length=26, default='UNAPPROVED_MACHINE_INTAKE')

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['source_kind', 'source_record_id'], name='machine_price_intake_source_unique'),
            models.CheckConstraint(condition=Q(publication_status='UNAPPROVED_MACHINE_INTAKE'), name='machine_intake_never_approved'),
            models.CheckConstraint(condition=Q(page__gte=1), name='machine_intake_page_positive')]
        indexes = [
            models.Index(fields=['source_id', 'page'], name='machine_price_src_page'),
            models.Index(fields=['group_key'], name='machine_price_group'),
            models.Index(fields=['preliminary_preflight'], name='machine_price_preflight')]

    def clean(self):
        if self.publication_status != 'UNAPPROVED_MACHINE_INTAKE':
            raise ValidationError('Machine price intake cannot be a formally approved price')
        if self.evidence_id and self.occurrence_id and self.evidence.occurrence_id != self.occurrence_id:
            raise ValidationError('PDF intake source and evidence mismatch')
        if self.occurrence_id and self.occurrence.asset.sha256 != self.source_sha256:
            raise ValidationError('PDF intake SHA does not match its source asset')
        if self.evidence_id and self.evidence.extraction_version != 'PDF-MACHINE-ROW-PROPOSAL-v1':
            raise ValidationError('Only original machine-evidence intake is accepted')
        if self.evidence_id and canonical_digest(self.evidence.raw_observation) != self.evidence_snapshot_sha256:
            raise ValidationError('Machine source evidence fingerprint changed')

class MachinePriceReleaseBatch(SnapshotModel):
    """Immutable grouping of machine PDF records awaiting actual business approval.

    Never a price approval. Membership and evidence fingerprints are frozen
    at assembly, and are checked again before any real publication attempt.
    """
    group_key = models.CharField(max_length=200, unique=True)
    membership = models.JSONField(default=list)
    membership_sha256 = models.CharField(max_length=64, validators=[SHA])
    source_count = models.PositiveIntegerField()
    item_count = models.PositiveIntegerField()
    preliminary_machine_pass = models.PositiveIntegerField()
    publication_state = models.CharField(max_length=30, default='PENDING_HUMAN_AUTHORITY')

    class Meta:
        constraints = [models.CheckConstraint(condition=Q(publication_state='PENDING_HUMAN_AUTHORITY'),
                                            name='pdf_release_batch_no_auto_approve'),
                       models.CheckConstraint(condition=Q(item_count__gt=0),name='pdf_release_batch_nonempty')]

    def clean(self):
        if self.publication_state != 'PENDING_HUMAN_AUTHORITY':
            raise ValidationError('A machine release batch cannot grant a human approval')
        if not isinstance(self.membership,list) or len(self.membership)!=self.item_count:
            raise ValidationError('Frozen membership count mismatch')
        if canonical_digest(self.membership)!=self.membership_sha256:
            raise ValidationError('Machine intake manifest digest differs')
        if self.preliminary_machine_pass>self.item_count:
            raise ValidationError('Machine preflight count inconsistent')

class MachinePriceSourcePlacement(SnapshotModel):
    """Non-authoritative source-document layout for an OCR candidate.

    Separates document, building and exact source row order while preserving the
    original evidence / OCR candidate verbatim. It cannot approve any price.
    """
    intake = models.OneToOneField(MachinePriceIntake, on_delete=models.PROTECT, related_name='source_placement')
    building_label = models.CharField(max_length=40)
    source_page = models.PositiveIntegerField()
    printed_machine_row_number = models.PositiveIntegerField()
    building_sequence_number = models.PositiveIntegerField()
    source_basis = models.CharField(max_length=120)
    confirmation_state = models.CharField(max_length=55, default='SOURCE_LAYOUT_RECONSTRUCTED_PENDING_CONFIRMATION')

    class Meta:
        constraints = [
            models.CheckConstraint(condition=Q(printed_machine_row_number__gte=1), name='machine_placement_row_positive'),
            models.CheckConstraint(condition=Q(building_sequence_number__gte=1), name='machine_placement_section_seq_positive'),
            models.CheckConstraint(condition=Q(confirmation_state='SOURCE_LAYOUT_RECONSTRUCTED_PENDING_CONFIRMATION'), name='machine_placement_no_auto_confirm')]
        indexes = [models.Index(fields=['building_label', 'building_sequence_number'], name='machine_place_building_seq')]

    def clean(self):
        if self.intake_id and self.source_page != self.intake.page:
            raise ValidationError('Source section placement cannot move row across PDF pages')
        if self.confirmation_state!='SOURCE_LAYOUT_RECONSTRUCTED_PENDING_CONFIRMATION':
            raise ValidationError('Layout correction does not imply approved source row or contract price')

class ExcelPriceIntake(SnapshotModel):
    """Stored structured source-cell pricing facts from original Excel workbooks.

    Not a PriceRevision or PricePublication and not authorization to quote as
    contract-approved historical prices. Never combines different source rows.
    """
    extraction_record_id = models.CharField(max_length=110, unique=True)
    extraction_batch_sha256 = models.CharField(max_length=64, validators=[SHA])
    source_id = models.CharField(max_length=60)
    source_path = models.TextField()
    source_sha256 = models.CharField(max_length=64, validators=[SHA])
    worksheet = models.TextField()
    original_row = models.PositiveIntegerField()
    source_coordinate = models.TextField()
    item_name = models.TextField()
    specification = models.TextField(blank=True)
    unit = models.CharField(max_length=100)
    quantity_raw = models.CharField(max_length=180)
    unit_price_raw = models.CharField(max_length=180)
    amount_raw = models.CharField(max_length=180)
    amount_validation = models.CharField(max_length=70)
    price_stage = models.CharField(max_length=80, default='UNKNOWN')
    original_extraction = models.JSONField()
    record_fingerprint_sha256 = models.CharField(max_length=64, validators=[SHA])
    review_state = models.CharField(max_length=32, default='EXTRACTED_UNREVIEWED')

    class Meta:
        constraints = [
            models.CheckConstraint(condition=Q(review_state='EXTRACTED_UNREVIEWED'),name='excel_intake_not_approved'),
            models.CheckConstraint(condition=Q(original_row__gte=1),name='excel_intake_positive_row'),
            models.UniqueConstraint(fields=['source_id','worksheet','original_row'],name='excel_intake_single_source_cell')]
        indexes = [
            models.Index(fields=['source_id'], name='excel_intake_source_idx'),
            models.Index(fields=['source_id','original_row'], name='excel_intake_source_row'),
            models.Index(fields=['review_state'],name='excel_intake_review_idx')]


class NativeExcelSource(SnapshotModel):
    """Immutable receipt for a real path within reorganized cost corpus.

    Same file content at distinct project paths remains distinct source evidence.
    This is not a verified contract nor an approved historical price.
    """
    source_key = models.CharField(max_length=64, unique=True, validators=[SHA])
    relative_path = models.TextField()
    original_root = models.TextField()
    source_sha256 = models.CharField(max_length=64, validators=[SHA])
    size_bytes = models.PositiveBigIntegerField()
    document_stage_candidate = models.CharField(max_length=40)
    project_group_candidate = models.TextField()
    contract_codes_candidate = models.TextField(blank=True)
    business_directory = models.CharField(max_length=120)
    building_hint = models.CharField(max_length=45)
    legacy_sources = models.TextField(blank=True)
    duplicated_content_group = models.CharField(max_length=40,blank=True)
    parser_version = models.CharField(max_length=65)
    parsing_state = models.CharField(max_length=45)
    parsed_sheet_count = models.PositiveIntegerField(default=0)
    detected_price_rows = models.PositiveIntegerField(default=0)
    skipped_existing_rows = models.PositiveIntegerField(default=0)
    findings = models.JSONField(default=dict, validators=[json_object])

    class Meta:
        indexes = [
            models.Index(fields=['source_sha256'],name='native_excel_source_hash'),
            models.Index(fields=['document_stage_candidate'],name='native_excel_source_stage'),
        ]


class NativeExcelPriceCandidate(SnapshotModel):
    """An unapproved native spreadsheet *detail*, never a subtotal or grand total.

    Identity includes source path, sheet and physical row. Multiple buildings and
    multiple tender rounds cannot be merged merely on name or shared unit price.
    """
    source = models.ForeignKey(NativeExcelSource,related_name='price_rows',on_delete=models.PROTECT)
    worksheet = models.TextField()
    source_row = models.PositiveIntegerField()
    original_sequence = models.CharField(max_length=70,blank=True)
    building = models.CharField(max_length=45,default='UNKNOWN')
    table_header_row = models.PositiveIntegerField()
    item_name = models.TextField()
    specification = models.TextField(blank=True)
    unit = models.CharField(max_length=100)
    quantity_raw = models.CharField(max_length=160)
    unit_price_raw = models.CharField(max_length=160)
    amount_raw = models.CharField(max_length=160)
    recomputed_amount = models.CharField(max_length=160)
    amount_check = models.CharField(max_length=48)
    source_columns = models.JSONField(default=dict,validators=[json_object])
    price_stage_candidate = models.CharField(max_length=45)
    row_fingerprint = models.CharField(max_length=64,validators=[SHA])
    review_state = models.CharField(max_length=32,default='EXTRACTED_UNREVIEWED')

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['source','worksheet','source_row'],name='native_excel_detail_location_unique'),
            models.CheckConstraint(condition=Q(review_state='EXTRACTED_UNREVIEWED'),name='native_excel_no_auto_approval'),
            models.CheckConstraint(condition=Q(source_row__gte=1),name='native_excel_positive_row')]
        indexes = [
            models.Index(fields=['building'],name='native_excel_building_idx'),
            models.Index(fields=['price_stage_candidate'],name='native_excel_price_stage_idx'),
            models.Index(fields=['review_state'],name='native_excel_review_idx')]


class NativeExcelPartialPriceEvidence(SnapshotModel):
    """Incomplete original-price evidence, never a complete priced BOQ line.

    Missing business fields remain blank. Previous-contract reference prices are
    explicitly segregated from current contract quotation or signed prices.
    """
    source = models.ForeignKey(NativeExcelSource, on_delete=models.PROTECT,
                               related_name='partial_price_rows')
    worksheet = models.TextField()
    source_row = models.PositiveIntegerField()
    building = models.CharField(max_length=45, default='UNKNOWN')
    item_name = models.TextField()
    specification = models.TextField(blank=True)
    unit_raw = models.CharField(max_length=100, blank=True)
    quantity_raw = models.CharField(max_length=160, blank=True)
    unit_price_raw = models.CharField(max_length=160)
    amount_raw = models.CharField(max_length=160, blank=True)
    evidence_kind = models.CharField(max_length=45)
    rate_header = models.CharField(max_length=240)
    source_columns = models.JSONField(default=dict, validators=[json_object])
    amount_check = models.CharField(max_length=55, default='NOT_APPLICABLE')
    row_fingerprint = models.CharField(max_length=64, validators=[SHA])
    review_state = models.CharField(max_length=32, default='INCOMPLETE_REVIEW_ONLY')

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['source','worksheet','source_row','evidence_kind'],
                                    name='native_excel_partial_unique'),
            models.CheckConstraint(condition=Q(review_state='INCOMPLETE_REVIEW_ONLY'),
                                   name='native_excel_partial_never_approved'),
            models.CheckConstraint(condition=Q(source_row__gte=1),
                                   name='native_excel_partial_positive_row')]
        indexes = [models.Index(fields=['evidence_kind'],name='native_excel_partial_kind_idx')]


class NativeExcelPriceResolution(SnapshotModel):
    """Append-once technical disposition of a machine-extracted native row.

    Never edits the frozen original candidate, never confirms contractual price.
    A changed interpretation requires an independently reviewed new version.
    """
    candidate = models.OneToOneField('NativeExcelPriceCandidate', on_delete=models.PROTECT,
                                    related_name='technical_resolution')
    disposition = models.CharField(max_length=42, choices=[
        ('COST_ANALYSIS_NOT_BOQ', '综合单价组成表，不是主工程量清单'),
        ('COLUMN_ALIGNED_ARITHMETIC', '对照原表已重定位单价列且算术一致')])
    verified_rate_raw = models.CharField(max_length=160, blank=True)
    verified_rate_column = models.PositiveSmallIntegerField(null=True, blank=True)
    verified_amount_check = models.CharField(max_length=45, blank=True)
    source_sheet_heading = models.CharField(max_length=300, blank=True)
    reason = models.TextField()
    rule_id = models.CharField(max_length=80)
    evidence_sha256 = models.CharField(max_length=64, validators=[SHA])
    technical_only = models.BooleanField(default=True)

    class Meta:
        constraints = [models.CheckConstraint(condition=Q(technical_only=True),
                         name='native_technical_resolution_not_approval')]


class ExcelIntegrationRun(CheckedModel):
    """Durable per-file parser checkpoint; original receipts remain immutable."""
    source = models.ForeignKey(NativeExcelSource, on_delete=models.PROTECT, related_name='integration_runs')
    parser_version = models.CharField(max_length=64)
    status = models.CharField(max_length=50, default='PENDING')
    attempts = models.PositiveIntegerField(default=0)
    complete_rows = models.PositiveIntegerField(default=0)
    partial_rows = models.PositiveIntegerField(default=0)
    findings = models.JSONField(default=dict)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['source', 'parser_version'], name='excel_integration_checkpoint')]


class PriceEvidenceRelation(SnapshotModel):
    """Non-authoritative evidence links, never contract or supplier approval."""
    relation_key = models.CharField(max_length=64, unique=True, validators=[SHA])
    left_kind = models.CharField(max_length=20)
    left_key = models.TextField()
    right_kind = models.CharField(max_length=20)
    right_key = models.TextField(blank=True)
    relation = models.CharField(max_length=55)
    confidence = models.DecimalField(max_digits=5, decimal_places=4)
    basis = models.JSONField(default=dict)
    rule_version = models.CharField(max_length=64)

    class Meta:
        indexes = [models.Index(fields=['left_kind', 'relation'], name='price_relation_status'),
                   models.Index(fields=['left_kind', 'left_key'], name='price_relation_left')]


class IntegrationReviewDecision(SnapshotModel):
    actor=models.ForeignKey(settings.AUTH_USER_MODEL,on_delete=models.PROTECT)
    target_key=models.CharField(max_length=150)
    outcome=models.CharField(max_length=30,choices=[('TECHNICALLY_CHECKED','技术已核，业务待审'),('RETURNED','退回核对'),('NEEDS_EVIDENCE','需要补证')])
    note=models.TextField()
    snapshot_sha256=models.CharField(max_length=64,validators=[SHA])
    snapshot=models.JSONField(validators=[json_object])
    idempotency_key=models.UUIDField(unique=True)
    class Meta:
        permissions=[('review_integration_evidence','Can record technical integration reviews')]
        indexes=[models.Index(fields=['target_key','created_at'],name='integration_review_target')]


class SystemConfiguration(CheckedModel):
    key=models.CharField(max_length=40,unique=True,default='workbench')
    version=models.PositiveIntegerField(default=1)
    values=models.JSONField(default=dict,blank=True)


class CostAnalysisReport(SnapshotModel):
    """Advisory result, not a price fact or a business approval."""
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    requirement = models.TextField()
    payload = models.JSONField(validators=[json_object])
    snapshot_sha256 = models.CharField(max_length=64, validators=[SHA])

    def clean(self):
        if self.snapshot_sha256 != canonical_digest(self.payload):
            raise ValidationError('分析成果指纹不一致')


class SettlementIndicatorCandidate(SnapshotModel):
    """An explicitly scoped derivative referencing the original approved settlement."""
    settlement = models.ForeignKey(SettlementDraft, on_delete=models.PROTECT)
    creator = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    payload = models.JSONField(validators=[json_object])
    snapshot_sha256 = models.CharField(max_length=64, validators=[SHA])

    class Meta:
        permissions = [('prepare_cost_indicator', 'Prepare approved-settlement indicator candidates'),
                       ('confirm_cost_indicator', 'Independently confirm indicator applicability')]

    def clean(self):
        if self.snapshot_sha256 != canonical_digest(self.payload):
            raise ValidationError('指标候选指纹不一致')


class IndicatorApplicabilityDecision(SnapshotModel):
    candidate = models.ForeignKey(SettlementIndicatorCandidate, on_delete=models.PROTECT)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    action = models.CharField(max_length=12, choices=[('confirmed','确认适用'),('returned','退回'),('revoked','撤销')])
    scope = models.TextField()
    reason = models.TextField()
    candidate_sha256 = models.CharField(max_length=64, validators=[SHA])
    idempotency_key = models.UUIDField(unique=True)


class FrameworkControlProposal(SnapshotModel):
    """Evidence-backed applicability/measurement metadata; never new price facts."""
    contract = models.ForeignKey(ContractVersion, on_delete=models.PROTECT)
    creator = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    kind = models.CharField(max_length=24, choices=[('version_window','版本适用窗口'),('measurement_allocation','明确工程量分配')])
    payload = models.JSONField(validators=[json_object])
    snapshot_sha256 = models.CharField(max_length=64, validators=[SHA])

    def clean(self):
        if self.snapshot_sha256 != canonical_digest(self.payload):raise ValidationError('框架控制依据指纹不一致')


class FrameworkControlDecision(SnapshotModel):
    proposal = models.ForeignKey(FrameworkControlProposal, on_delete=models.PROTECT)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    action = models.CharField(max_length=12, choices=[('confirmed','独立确认'),('returned','退回'),('revoked','撤销')])
    reason = models.TextField()
    proposal_sha256 = models.CharField(max_length=64, validators=[SHA])
    idempotency_key = models.UUIDField(unique=True)


class ContractPriceSubmission(SnapshotModel):
    """A frozen submission of existing candidate IDs, never another price database."""
    contract=models.ForeignKey(ContractVersion,on_delete=models.PROTECT)
    source=models.ForeignKey(NativeExcelSource,on_delete=models.PROTECT)
    actor=models.ForeignKey(settings.AUTH_USER_MODEL,on_delete=models.PROTECT)
    revision=models.PositiveIntegerField(default=1)
    payload=models.JSONField(validators=[json_object])
    snapshot_sha256=models.CharField(max_length=64,validators=[SHA])
    idempotency_key=models.UUIDField(unique=True)
    def clean(self):
        if self.snapshot_sha256!=canonical_digest(self.payload):raise ValidationError('提交材料指纹不一致')


class BusinessAction(SnapshotModel):
    """Append-only workflow state for the ORIGINAL rule/work-order/settlement tables."""
    target_kind=models.CharField(max_length=20,choices=[('agreement','协议状态'),('rule','协议规则'),('work_order','工单'),('settlement','结算')])
    target_id=models.UUIDField()
    sequence=models.PositiveIntegerField()
    actor=models.ForeignKey(settings.AUTH_USER_MODEL,on_delete=models.PROTECT)
    action=models.CharField(max_length=30)
    reason=models.TextField()
    payload=models.JSONField(default=dict,blank=True)
    payload_sha256=models.CharField(max_length=64,validators=[SHA])
    previous_sha256=models.CharField(max_length=64,blank=True)
    idempotency_key=models.UUIDField(unique=True)
    class Meta:
        constraints=[models.UniqueConstraint(fields=['target_kind','target_id','sequence'],name='business_action_sequence')]
        permissions=[('confirm_framework_terms','Confirm evidence-backed framework terms'),
            ('submit_work_order','Create and submit formal framework work orders'),
            ('review_work_quantity','Independently verify actual work quantities'),
            ('review_settlement','Independently review calculated settlements'),
            ('approve_settlement','Approve and freeze reviewed settlements'),
            ('view_business_settlement','Read authorized framework settlement records'),
            ('manage_business_sources','Assign explicit business source review grants')]
    def clean(self):
        if self.payload_sha256!=canonical_digest(self.payload):raise ValidationError('业务操作快照不一致')
        if len(self.reason.strip())<8:raise ValidationError('需填写可追溯业务说明')


class AssistantTurn(models.Model):
    """One question to the AI assistant and the call log of how it was answered."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    conversation = models.UUIDField(db_index=True)
    question = models.TextField()
    answer = models.TextField(blank=True)
    # records, choices, files, calculations, unverified numbers, follow-up questions
    result = models.JSONField(default=dict, blank=True)
    # each model step and tool call: name, arguments, result size, and the result when logging is on
    steps = models.JSONField(default=list, blank=True)
    model = models.CharField(max_length=150, blank=True)
    endpoint = models.CharField(max_length=500, blank=True)
    data_scope = models.CharField(max_length=20, blank=True)
    sent_chars = models.PositiveIntegerField(default=0)
    usage = models.JSONField(default=dict, blank=True)
    elapsed_seconds = models.FloatField(default=0)
    error = models.TextField(blank=True)
    # running → done | failed | cancelled; 'cancelling' asks a running turn to stop at its next check
    status = models.CharField(max_length=12, default='done')
    # live progress shown while running: {'events': [{'t': seconds, 'text': ...}], 'partial': answer so far}
    progress = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['created_at']
        indexes = [models.Index(fields=['owner', '-created_at'])]


class AssistantPreference(models.Model):
    '''An explicit opt-in, user-editable display preference; never a business fact.'''
    owner = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='assistant_preference')
    enabled = models.BooleanField(default=False)
    values = models.JSONField(default=dict)
    updated_at = models.DateTimeField(auto_now=True)


class AssistantFeedback(models.Model):
    '''A user's rating of their own completed turn, not a model learning instruction.'''
    turn = models.OneToOneField(AssistantTurn, on_delete=models.CASCADE, related_name='feedback')
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    rating = models.CharField(max_length=12, choices=[('helpful', '有用'), ('incorrect', '不准确')])
    note = models.CharField(max_length=500, blank=True)
    review_status = models.CharField(max_length=12, default='pending',
        choices=[('pending', '待复核'), ('resolved', '已复核'), ('regression', '纳入回归复查')])
    resolution = models.CharField(max_length=300, blank=True)
    reviewed_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True,
                                   on_delete=models.SET_NULL, related_name='reviewed_assistant_feedback')
    reviewed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        indexes = [models.Index(fields=['rating', '-created_at'], name='assistant_feedback_rating')]


# Scoped documents share this app and its existing migration history.
from .document_models import DocumentAccessRule, DocumentUpload  # noqa: E402,F401
