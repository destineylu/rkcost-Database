"""Authenticated self-service password changes; no administrator knows new passwords."""
import uuid
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.contrib.auth import update_session_auth_hash
from django.contrib.auth.decorators import login_required
from django.contrib.auth.forms import PasswordChangeForm
from django.contrib.auth.password_validation import (
    validate_password, UserAttributeSimilarityValidator, MinimumLengthValidator,
    CommonPasswordValidator, NumericPasswordValidator,
)
from django.shortcuts import render, redirect
from django.views.decorators.http import require_http_methods

from backend.core.models import AuditEvent


class SelfPasswordChangeForm(PasswordChangeForm):
    """Apply the same explicit minimum password policy used when adding a user."""

    def __init__(self, user, *args, **kwargs):
        super().__init__(user, *args, **kwargs)
        for name, label, autocomplete in (
            ('old_password', '当前密码', 'current-password'),
            ('new_password1', '新密码', 'new-password'),
            ('new_password2', '确认新密码', 'new-password'),
        ):
            self.fields[name].label = label
            self.fields[name].widget.attrs['autocomplete'] = autocomplete
            self.fields[name].widget.attrs['required'] = True
        self.fields['new_password1'].help_text = (
            '密码需满足系统安全策略；不要与账号相近，不要使用常见密码或纯数字。'
        )

    def clean(self):
        cleaned = super().clean()
        new_password = cleaned.get('new_password2')
        if new_password:
            try:
                from django.conf import settings
                validators = None if getattr(settings, 'NAS_DEPLOYMENT', False) else [
                    UserAttributeSimilarityValidator(),
                    MinimumLengthValidator(8),
                    CommonPasswordValidator(),
                    NumericPasswordValidator(),
                ]
                validate_password(new_password, self.user, password_validators=validators)
            except ValidationError as exc:
                self.add_error('new_password2', exc)
        return cleaned


@login_required
@require_http_methods(['GET', 'POST'])
def change_password(request):
    form = SelfPasswordChangeForm(request.user, request.POST if request.method == 'POST' else None)
    if request.method == 'POST' and form.is_valid():
        user = form.save()
        update_session_auth_hash(request, user)
        # Only account ID and operation are recorded. Never log current or new passwords.
        AuditEvent.objects.create(
            actor=user, operation='system.self_password_change',
            entity_type='User', entity_id=uuid.uuid4(),
            idempotency_key=uuid.uuid4(),
            payload={'user_id': user.pk, 'self_service': True},
        )
        messages.success(request, '密码已修改，当前登录状态保持有效。下次请使用新密码登录。')
        return redirect('workbench:change_password')
    return render(request, 'workbench/account_password.html', {
        'form': form, 'nav': 'system_settings',
    })



def csrf_failure(request, reason=''):
    """Give a stale login form a safe recovery path without retrying its POST."""
    from django.views.csrf import csrf_failure as default_failure
    from django.urls import reverse

    if request.path_info != reverse('workbench:login'):
        return default_failure(request, reason=reason)
    return render(request, 'workbench/login_csrf_failure.html', status=403)
