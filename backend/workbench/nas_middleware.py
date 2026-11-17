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
