from django.conf import settings
from django.db import migrations, models
import uuid
import backend.core.models


class Migration(migrations.Migration):
    dependencies = [('core', '0006_contract_authority_permissions')]

    operations = [
        migrations.CreateModel(name='T12Request', fields=[
            ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
            ('created_at', models.DateTimeField(auto_now_add=True)),
            ('request_key', models.UUIDField(default=uuid.uuid4, unique=True)),
            ('raw_text', models.TextField(blank=True)),
            ('status', models.CharField(choices=[('draft', 'draft'), ('confirmed', 'confirmed')], default='draft', max_length=20)),
            ('current_revision', models.PositiveIntegerField(default=1)),
            ('actor', models.ForeignKey(on_delete=models.deletion.PROTECT, to=settings.AUTH_USER_MODEL)),
        ]),
        migrations.CreateModel(name='T12RequestRevision', fields=[
            ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
            ('created_at', models.DateTimeField(auto_now_add=True)),
            ('revision', models.PositiveIntegerField()),
            ('state', models.CharField(choices=[('draft', 'draft'), ('confirmed', 'confirmed')], default='draft', max_length=20)),
            ('snapshot', models.JSONField(default=dict, validators=[backend.core.models.json_object])),
            ('snapshot_sha256', models.CharField(max_length=64, validators=[backend.core.models.SHA])),
            ('confirmed_at', models.DateTimeField(blank=True, null=True)),
            ('confirmed_by', models.ForeignKey(blank=True, null=True, on_delete=models.deletion.PROTECT, related_name='+', to=settings.AUTH_USER_MODEL)),
            ('request', models.ForeignKey(on_delete=models.deletion.PROTECT, related_name='revisions', to='core.t12request')),
            ('supersedes', models.OneToOneField(blank=True, null=True, on_delete=models.deletion.PROTECT, related_name='next_revision', to='core.t12requestrevision')),
        ]),
        migrations.AddConstraint(model_name='t12requestrevision', constraint=models.UniqueConstraint(fields=('request', 'revision'), name='t12_request_revision_unique')),
        migrations.AddConstraint(model_name='t12requestrevision', constraint=models.CheckConstraint(condition=models.Q(('state', 'draft')) | (models.Q(('confirmed_by__isnull', False)) & models.Q(('confirmed_at__isnull', False))), name='t12_confirmed_has_actor_time')),
    ]
