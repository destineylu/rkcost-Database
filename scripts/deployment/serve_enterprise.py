import os,sys,argparse
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT))
ap=argparse.ArgumentParser();ap.add_argument('--config',required=True);ap.add_argument('--port',type=int,default=8878);args=ap.parse_args()
if not 1024<=args.port<=65535:raise SystemExit('Invalid backend port')
os.environ['RONGKE_ENTERPRISE_CONFIG']=str(Path(args.config).resolve());os.environ['DJANGO_SETTINGS_MODULE']='backend.settings_enterprise'
from django.core.wsgi import get_wsgi_application
from waitress import serve
app=get_wsgi_application()
serve(app,host='127.0.0.1',port=args.port,threads=16,connection_limit=128,max_request_body_size=64*1024*1024,
      channel_timeout=180,expose_tracebacks=False,clear_untrusted_proxy_headers=True,ident='Rongke-enterprise')
