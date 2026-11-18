"""NAS ingress and desktop-helper isolation."""
from django.http import HttpResponseBadRequest, HttpResponseForbidden
from .middleware import security_headers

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
            return security_headers(HttpResponseForbidden('Cloudflare Access verification required.'))
        return security_headers(self.get_response(request))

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

                logout(request)
                rotate_token(request)
                login_url = reverse('workbench:login')
                # Do not send a rejected POST (or its data) through Access again.
                if request.method not in ('GET', 'HEAD') or request.path == login_url:
                    return redirect(login_url)
                return redirect_to_login(request.get_full_path(), login_url)
        return self.get_response(request)
