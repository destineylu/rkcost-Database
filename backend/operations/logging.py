import logging
import time


class SafeFormatter(logging.Formatter):
    """Operational metadata only: never serialize query/body or exception values."""
    def formatException(self,info):
        return 'exception_type='+info[0].__name__


class AccessLog:
    def __init__(self,get_response):self.get_response=get_response
    def __call__(self,request):
        start=time.monotonic()
        try:
            response=self.get_response(request)
        except Exception:
            logging.getLogger('rongke.operations').exception('request_failed')
            raise
        # Route name, not arbitrary URL, usernames, query values or file paths.
        route=getattr(getattr(request,'resolver_match',None),'url_name',None) or 'unmatched'
        logging.getLogger('rongke.access').info('route=%s method=%s status=%s duration_ms=%.1f',route,request.method,response.status_code,(time.monotonic()-start)*1000)
        return response
