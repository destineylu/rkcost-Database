"""One local Django process; no shell, external service or public binding."""
import argparse
import os
from pathlib import Path
import sys
ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT))
parser=argparse.ArgumentParser();parser.add_argument('--mode',choices=['registry','demo'],required=True)
parser.add_argument('--port',type=int,required=True);args=parser.parse_args()
if not 1024<=args.port<=65535:raise SystemExit('Invalid loopback port')
os.environ['WORKBENCH_MODE']=args.mode;os.environ['DJANGO_SETTINGS_MODULE']='backend.settings_workbench'
from django.core.management import execute_from_command_line
execute_from_command_line(['workbench','runserver',f'127.0.0.1:{args.port}','--noreload'])

