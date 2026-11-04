"""Shows what the model would receive for a requirement, and whether it may be sent. Local only.

Usage: .venv/Scripts/python.exe scripts/workbench/preflight_analysis.py "工程需求" [输出JSON路径]
"""
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
os.environ['WORKBENCH_MODE'] = 'registry'
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'backend.settings_ui_preview')


def main():
    import django
    django.setup()
    from django.contrib.auth.models import User
    from backend.analysis import estimate
    result = estimate.build(User.objects.get(username='RK'), sys.argv[1], {}, [])
    for item in result['work_items']:
        if item['required']:
            print(f"{item['title']}：{item['status_label']}；分组 {len(item['cohorts'])}，可用 {item['reliable_cohorts']}，有效价格 {item['comparable_samples']}，仅参考 {item['reference_distinct']}")
            for cohort in item['cohorts'][:8]:
                print(f"  {'可用' if cohort['reliable'] else '观察'} {cohort['name']}：{cohort['samples']} 个价格，{cohort['sources']} 个来源，{cohort.get('low')}-{cohort.get('high')}，中位 {cohort.get('median')}")
    preflight = result['preflight']
    print('预检：' + ('阻断，不发送' if preflight['blocked'] else '通过'))
    for check in preflight['checks']:
        print(f"  [{check['state']}] {check['name']}：{check['detail']}")
    if len(sys.argv) > 2:
        Path(sys.argv[2]).write_text(json.dumps(preflight, ensure_ascii=False, indent=1), encoding='utf-8')


if __name__ == '__main__':
    main()
