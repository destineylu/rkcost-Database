"""Test-only stdio relay to the isolated loopback WSGI; never a listening service."""
import base64
import http.client
import json
import sys

for line in sys.stdin:
    try:
        packet=json.loads(line)
        path=packet['path']
        if not path.startswith('/') or path.startswith('//'):raise ValueError()
        connection=http.client.HTTPConnection('127.0.0.1',18913,timeout=110)
        body=base64.b64decode(packet['body']) if packet.get('body') is not None else None
        connection.request(packet['method'],path,body,packet['headers'])
        response=connection.getresponse();data=response.read(16*1024*1024+1)
        if len(data)>16*1024*1024:raise ValueError()
        result={'status':response.status,'headers':response.getheaders(),'body':base64.b64encode(data).decode()}
        connection.close()
    except Exception as error:
        result={'status':502,'headers':[['Content-Type','text/plain']],'body':base64.b64encode(b'Isolated test relay failed').decode(),'error_type':type(error).__name__}
    print(json.dumps(result),flush=True)
