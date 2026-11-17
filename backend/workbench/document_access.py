"""One document policy service. Fresh accounts and grants are used on every operation."""
import hashlib
import json
import ntpath
import uuid
from pathlib import Path
from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Q
from backend.core.models import SourceOccurrence, SourceGrant, AuditEvent
from backend.core.document_models import DocumentAccessRule, ACTIONS

LABELS = dict(zip(ACTIONS, ('文件检索','在线预览','原件下载','复制预览文字','文件上传','上传文件审核','文件导出','AI读取资料')))
TEMPLATES = {
    'reader': ('普通查阅人员', ['search','preview','copy']),
    'restricted': ('受限查阅人员', ['search','preview']),
    'downloader': ('查阅下载人员', ['search','preview','copy','download','export','ai']),
    'uploader': ('资料上传人员', ['search','preview','upload']),
    'manager': ('资料管理员', list(ACTIONS)),
}
ADMIN_GROUP = '资料·系统管理员'

def enabled():
    return getattr(settings, 'DOCUMENT_PERMISSIONS_ENABLED', False)

def fresh(user):
    if not user or not getattr(user, 'is_authenticated', False):
        return None
    return get_user_model().objects.filter(pk=user.pk, is_active=True).first()

def is_admin(user):
    user = fresh(user)
    return bool(user and (user.is_superuser or user.groups.filter(name=ADMIN_GROUP).exists()))

def require_admin(user):
    if not is_admin(user):
        raise PermissionDenied('需要系统权限管理员授权')

def canonical_path(path):
    from backend.ingestion.source_paths import local_original, PROJECT_ROOT
    value = local_original(str(path), consolidated=False)
    # Rules are persisted in ntpath's canonical spelling. On Linux a rooted
    # backslash path is still an absolute canonical identity, not /app/<path>.
    if not value.is_absolute() and not ntpath.isabs(str(value)):
        value = PROJECT_ROOT / value
    return ntpath.normcase(ntpath.normpath(str(value))).rstrip('\\/')

def canonical_folder(path):
    from backend.ingestion.source_paths import SOURCE_HOME
    value = canonical_path(path)
    roots = [canonical_path(SOURCE_HOME), canonical_path(Path(settings.WORKBENCH_ROOT) / 'document-library')]
    if not any(value == r or value.startswith(r + '\\') for r in roots):
        raise ValidationError('目录必须位于受控资料目录中')
    return value

def scope_matches(rule, occurrence=None, *, folder='', cluster_id=None):
    if rule.occurrence_id:
        return bool(occurrence and rule.occurrence_id == occurrence.pk)
    cluster_id = occurrence.cluster_id if occurrence else cluster_id
    if rule.cluster_id:
        if not cluster_id or str(rule.cluster_id) != str(cluster_id):
            return False
        if occurrence is None and folder:
            # Project upload grants cannot be combined with another project's path.
            target = canonical_path(folder)
            parents = {ntpath.dirname(canonical_path(p)) for p in SourceOccurrence.objects.filter(cluster_id=cluster_id).values_list('original_path', flat=True)}
            return any(target == parent or target.startswith(parent + '\\') for parent in parents)
        return True
    path = canonical_path(occurrence.original_path) if occurrence else canonical_path(folder)
    base = canonical_path(rule.folder)
    return path == base or path.startswith(base + '\\')

class Policy:
    """One-operation snapshot; never put a Policy in a shared cache."""
    def __init__(self, user):
        self.user = fresh(user)
        self.admin = bool(self.user and (self.user.is_superuser or self.user.groups.filter(name=ADMIN_GROUP).exists()))
        self.rules = list(DocumentAccessRule.objects.filter(
            Q(user=self.user) | Q(group__user=self.user), revoked_at__isnull=True).distinct()) if self.user else []
        self.legacy = set(SourceGrant.objects.filter(user=self.user, revoked_at__isnull=True).values_list('occurrence_id', flat=True)) if self.user else set()

    def allows(self, action, occurrence=None, *, folder='', cluster_id=None):
        if not self.user or action not in ACTIONS:
            return False
        if self.admin:
            return True
        if action in ('ai','export') and not self.allows('copy',occurrence,folder=folder,cluster_id=cluster_id):
            return False
        matching = [r for r in self.rules if action in r.actions and scope_matches(r, occurrence, folder=folder, cluster_id=cluster_id)]
        if any(r.effect == 'deny' for r in matching):
            return False
        if any(r.effect == 'allow' for r in matching):
            return True
        # Legacy read grants remain read grants. They never imply download, export or AI.
        return bool(occurrence and occurrence.pk in self.legacy and action in ('search','preview','copy'))

    def occurrences(self, action):
        qs = SourceOccurrence.objects.select_related('asset','cluster')
        if self.admin:
            return qs
        ids = [o.pk for o in qs.iterator() if self.allows(action, o)]
        return qs.filter(pk__in=ids)

def allowed(user, action, occurrence=None, **scope):
    return Policy(user).allows(action, occurrence, **scope)

def audit(user, operation, occurrence=None, **payload):
    actor = fresh(user)
    if actor:
        AuditEvent.objects.create(actor=actor, operation='document.' + operation,
            entity_type='SourceOccurrence' if occurrence else 'DocumentAccess',
            entity_id=occurrence.pk if occurrence else uuid.uuid4(), idempotency_key=uuid.uuid4(), payload=payload)

def require(user, action, occurrence=None, **scope):
    if not allowed(user, action, occurrence, **scope):
        audit(user, 'denied', occurrence, action=action)
        raise PermissionDenied('资料不存在或未获该操作授权')
    return occurrence

def fingerprint(user):
    actor = fresh(user)
    if not actor:
        return ''
    data = {
        'user': [actor.pk, actor.is_active, actor.is_superuser, actor.password],
        'groups': list(actor.groups.order_by('pk').values_list('pk', flat=True)),
        'rules': list(DocumentAccessRule.objects.filter(Q(user=actor) | Q(group__user=actor)).order_by('pk').values()),
        'legacy': list(SourceGrant.objects.filter(user=actor).order_by('pk').values()),
    }
    return hashlib.sha256(json.dumps(data, sort_keys=True, default=str).encode()).hexdigest()

def occurrence_for(path, sha, user=None, action=None):
    identity = canonical_path(path)
    items = SourceOccurrence.objects.select_related('asset','cluster').filter(asset__sha256=sha)
    matched = [o for o in items if canonical_path(o.original_path) == identity]
    if action:
        policy = Policy(user)
        matched = [o for o in matched if policy.allows(action, o)]
    return matched[0] if matched else None

def filter_price_sources(native, partial, old, pdf, user, action='copy'):
    """Filter before the price UNION, by path AND hash rather than shared hash alone."""
    from backend.core.models import NativeExcelSource
    policy = Policy(user)
    if policy.admin:
        return native, partial, old, pdf
    occurrences = list(policy.occurrences(action))
    if action in ('ai', 'export'):
        occurrences = [o for o in occurrences if policy.allows('copy', o)]
    pairs = {(canonical_path(o.original_path), o.asset.sha256) for o in occurrences}
    shas = {sha for path, sha in pairs}
    ids = [s.pk for s in NativeExcelSource.objects.filter(source_sha256__in=shas)
           if (canonical_path(Path(s.original_root) / s.relative_path), s.source_sha256) in pairs]
    old_ids = [r.pk for r in old.filter(source_sha256__in=shas).only('pk','source_path','source_sha256')
               if (canonical_path(r.source_path), r.source_sha256) in pairs]
    pdf_ids = [r.pk for r in pdf.filter(source_sha256__in=shas).select_related('occurrence')
               if (canonical_path(r.occurrence.original_path), r.source_sha256) in pairs]
    return native.filter(source_id__in=ids), partial.filter(source_id__in=ids), old.filter(pk__in=old_ids), pdf.filter(pk__in=pdf_ids)
