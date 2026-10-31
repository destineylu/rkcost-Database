"""Export current review quality; never claim completion while humans are pending."""
import os,sys,json
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT))
os.environ['WORKBENCH_MODE']='registry';os.environ['DJANGO_SETTINGS_MODULE']='backend.settings_workbench'
import django;django.setup()
from django.contrib.auth import get_user_model
from backend.pricing.review_batch import quality_report
data=quality_report(get_user_model().objects.get(username='RK',is_active=True))
out=ROOT/'docs/price-review-step-3-5/current-quality-report.json'
out.write_text(json.dumps(data,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
print(json.dumps({k:data[k] for k in ['phase','total','counts','unprocessed','eligible']},ensure_ascii=True))
