"""NAS ingress and desktop-helper isolation."""
import logging
from django.conf import settings
from django.http import HttpResponseBadRequest, HttpResponseForbidden
from .middleware import security_headers

logger = logging.getLogger(__name__)

class NasBusinessHeaders:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        try:
            request.get_host()
        except Exception:
            return HttpResponseBadRequest('Invalid host')
        from .cloudflare_access import verify
        if not verify(request):
            logger.warning('access_origin_denied assertion_present=%s',
                           bool(request.META.get('HTTP_CF_ACCESS_JWT_ASSERTION')))
            return security_headers(HttpResponseForbidden('Cloudflare Access verification required.'))
        response = self.get_response(request)
        if (response.status_code == 302
                and response.get('Location', '').startswith(settings.LOGIN_URL + '?next=')
                and getattr(request, 'cloudflare_access_identity', None)
                and not getattr(request, '_public_identity_changed', False)
                and not request.user.is_authenticated):
            logger.info('access_login_required session_cookie_present=%s',
                        settings.SESSION_COOKIE_NAME in request.COOKIES)
        return security_headers(response)

    def process_view(self, request, view_func, view_args, view_kwargs):
        if request.resolver_match.url_name in {'contract_folder_open', 'contract_unregistered_open', 'contract_file_open'}:
            return HttpResponseForbidden('NAS 请通过资料库预览或按授权下载原件。')

class PublicAccessSessionBinding:
    """Keep a Django session tied to the Access identity that signed in."""
    session_key = '_public_access_identity'

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        identity = getattr(request, 'cloudflare_access_identity', None)
        if identity and request.user.is_authenticated:
            if request.session.get(self.session_key) != identity:
                from django.contrib.auth import logout
                from django.middleware.csrf import rotate_token
                from django.shortcuts import redirect
                from django.contrib.auth.views import redirect_to_login
                from django.urls import reverse

                logger.info('access_session_binding_mismatch')
                request._public_identity_changed = True
                logout(request)
                rotate_token(request)
                login_url = reverse('workbench:login')
                # Do not send a rejected POST (or its data) through Access again.
                if request.method not in ('GET', 'HEAD') or request.path == login_url:
                    return redirect(login_url)
                return redirect_to_login(request.get_full_path(), login_url)
        return self.get_response(request)
