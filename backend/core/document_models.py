"""Scoped document capabilities. No account grants are created at import or migration."""
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q
from .models import CheckedModel

ACTIONS = ('search', 'preview', 'download', 'copy', 'upload', 'review_upload', 'export', 'ai')

class DocumentAccessRule(CheckedModel):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT)
    group = models.ForeignKey('auth.Group', null=True, blank=True, on_delete=models.PROTECT)
    cluster = models.ForeignKey('core.CaseCluster', null=True, blank=True, on_delete=models.PROTECT)
    folder = models.TextField(blank=True)
    occurrence = models.ForeignKey('core.SourceOccurrence', null=True, blank=True, on_delete=models.PROTECT)
    actions = models.JSONField(default=list)
    effect = models.CharField(max_length=5, choices=[('allow', '允许'), ('deny', '禁止')])
    reason = models.CharField(max_length=300)
    revoked_at = models.DateTimeField(null=True, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, related_name='+', on_delete=models.PROTECT)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=(Q(user__isnull=False, group__isnull=True) | Q(user__isnull=True, group__isnull=False)), name='document_rule_one_subject'),
        ]

    def clean(self):
        if bool(self.user_id) == bool(self.group_id):
            raise ValidationError('请选择一个用户或角色')
        if sum([bool(self.cluster_id), bool(self.folder), bool(self.occurrence_id)]) != 1:
            raise ValidationError('请选择一个项目、目录或文件范围')
        if not isinstance(self.actions, list) or not self.actions or any(a not in ACTIONS for a in self.actions):
            raise ValidationError('请选择有效的资料操作权限')
        if self.folder:
            from backend.workbench.document_access import canonical_folder
            self.folder = canonical_folder(self.folder)

class DocumentUpload(CheckedModel):
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+')
    folder = models.TextField()
    cluster = models.ForeignKey('core.CaseCluster', null=True, blank=True, on_delete=models.PROTECT)
    filename = models.CharField(max_length=200)
    sha256 = models.CharField(max_length=64)
    size_bytes = models.PositiveBigIntegerField()
    storage_key = models.CharField(max_length=100, unique=True)
    status = models.CharField(max_length=10, default='pending', choices=[('pending','待审核'),('approved','已入库'),('rejected','已拒绝')])
    reviewed_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, related_name='+', on_delete=models.PROTECT)
    reviewed_at = models.DateTimeField(null=True, blank=True)
    review_note = models.CharField(max_length=500, blank=True)
    occurrence = models.OneToOneField('core.SourceOccurrence', null=True, blank=True, on_delete=models.PROTECT)
