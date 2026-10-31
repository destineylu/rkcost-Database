"""Waitress WSGI loopback runner; no public binding or business role changes."""
import argparse,os,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT))
parser=argparse.ArgumentParser();parser.add_argument('--mode',choices=['registry','demo'],required=True)
parser.add_argument('--port',type=int,required=True);args=parser.parse_args()
if not 1024<=args.port<=65535:raise SystemExit('Invalid loopback port')
os.environ['WORKBENCH_MODE']=args.mode;os.environ['DJANGO_SETTINGS_MODULE']='backend.settings_managed_local'
from django.core.wsgi import get_wsgi_application
from waitress import serve
app=get_wsgi_application()
serve(app,host='127.0.0.1',port=args.port,threads=4,connection_limit=64,
      channel_timeout=180,max_request_body_size=64*1024*1024,expose_tracebacks=False,
      clear_untrusted_proxy_headers=True,ident='Rongke-local')
