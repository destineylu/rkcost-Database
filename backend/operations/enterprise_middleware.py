import hmac,ipaddress
from django.conf import settings
from django.http import HttpResponseForbidden
from backend.workbench.middleware import security_headers


class EnterpriseBoundary:
    def __init__(self,get_response):self.get_response=get_response
    def __call__(self,request):
        def denied():return security_headers(HttpResponseForbidden('企业访问边界校验失败。'))
        if request.META.get('REMOTE_ADDR') not in ('127.0.0.1','::1'):return denied()
        token=request.META.get('HTTP_X_RONGKE_PROXY_TOKEN','')
        if not isinstance(token,str) or not hmac.compare_digest(token,settings.ENTERPRISE_PROXY_TOKEN):return denied()
        if request.META.get('HTTP_X_RONGKE_HTTPS')!='on':return denied()
        try:client=ipaddress.ip_address(request.META.get('HTTP_X_RONGKE_CLIENT_IP',''))
        except ValueError:return denied()
        if not any(client in ipaddress.ip_network(n) for n in settings.ENTERPRISE_CLIENT_NETWORKS):return denied()
        # Existing domain, session, CSRF and source/role controls still run.
        request.enterprise_client_ip=client
        return security_headers(self.get_response(request))
