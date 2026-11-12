from django.middleware.csrf import CsrfViewMiddleware


class LoopbackCsrfMiddleware(CsrfViewMiddleware):
    """The in-app sandbox reports Origin:null. Cookie/token checks still apply.

    Only this loopback HTTP configuration accepts that opaque Origin. No CORS
    permission is emitted, ordinary foreign origins remain forbidden, and this
    class is not used by the production/PostgreSQL settings.
    """
    def _origin_verified(self,request):
        if request.META.get('HTTP_ORIGIN')=='null' and not request.is_secure() and request.META.get('REMOTE_ADDR') in ['127.0.0.1','::1']:
            host=request.get_host().split(':')[0]
            if host in ['127.0.0.1','localhost']:return True
        return super()._origin_verified(request)


class WorkbenchHeaders:
    def __init__(self,get_response):self.get_response=get_response
    def __call__(self,request):
        from django.http import HttpResponseForbidden
        if request.META.get('REMOTE_ADDR') not in ['127.0.0.1','::1']:
            return HttpResponseForbidden('仅允许本机访问。')
        return security_headers(self.get_response(request))


class NasDemoHeaders:
    """Docker bridge requests are not loopback. Compose binds host loopback only."""
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        from django.http import HttpResponseBadRequest
        try:
            request.get_host()  # Always invoke Django ALLOWED_HOSTS validation.
        except Exception:
            return HttpResponseBadRequest('Invalid host')
        return security_headers(self.get_response(request))


def security_headers(response):
    response['Cache-Control']='no-store, private'
    response['Pragma']='no-cache'
    # Keep referrer information within the same origin when explicitly enabled.
    # The UI preview uses HTTPS through Tailscale Serve: no-referrer turns a
    # normal browser form POST into Origin: null, which Django CSRF must reject.
    from django.conf import settings
    response['Referrer-Policy'] = getattr(settings, 'WORKBENCH_REFERRER_POLICY', 'no-referrer')
    response['X-Content-Type-Options']='nosniff'
    response['Content-Security-Policy']="default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; frame-src 'self'; frame-ancestors 'none'; object-src 'none'; base-uri 'self'; form-action 'self'"
    response['Permissions-Policy']='camera=(), microphone=(), geolocation=()'
    return response

