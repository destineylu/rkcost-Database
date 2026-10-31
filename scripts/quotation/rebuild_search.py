"""Explicit repeatable text projection rebuild, never a price confirmation."""
import argparse,json,os,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT))
os.environ['WORKBENCH_MODE']='registry';os.environ['DJANGO_SETTINGS_MODULE']='backend.settings_workbench'
import django;django.setup()
from django.contrib.auth import get_user_model
from backend.quotation.search_index import ensure_index
if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--user',default='RK');args=parser.parse_args()
    actor=get_user_model().objects.get(username=args.user,is_active=True)
    path,meta=ensure_index(actor,force=True)
    print(json.dumps({'index':str(path),**meta,'business_fact_writes':0},ensure_ascii=False))
