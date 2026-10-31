"""Readable local evidence index generated from saved OCR snapshots, not file names."""
import json
import os
from pathlib import Path
import sys
ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT));sys.stdout.reconfigure(encoding='utf8')
os.environ['DJANGO_SETTINGS_MODULE']='backend.settings_registry'
import django
django.setup()
from backend.core.models import ExtractionSnapshot
pilot=json.loads((ROOT/'docs/ocr/pilot-verification.json').read_text(encoding='utf8'))
inventory={r['id']:r for r in json.loads((ROOT/'docs/plans/evidence/inventory.json').read_text(encoding='utf8'))}
rows={r['sample_id']:r for info in pilot['snapshots'] for r in ExtractionSnapshot.objects.get(pk=info['snapshot_id']).payload['rows']}
lines=['# T08 本地扫描候选复核入口','',
    '17个风险子目、两份相关扫描、34条工程复核任务。旧价和OCR值全部未批准；空值为未知，不是零。', '',
    '[评测结论](../../eval/ocr-comparison.md) · [字段及空白复核任务](../../data/ocr/review.csv) · [全部对照与耗时](pilot-verification.json)', '',
    '以下图片为本地受控原件重新渲染的衍生证据，文件路径仅用于当前已获授权的本机阅读；后续网页必须调用权限服务，不公开 runtime 目录。', '',
    '| 子目 | 来源/页 | 旧候选价 | 整行OCR数字候选 | 单价列OCR数字候选 | 核对入口 |',
    '|---|---|---|---|---|---|']
for c in pilot['comparisons']:
    r=rows[c['sample_id']];sid=c['source_id']
    def link(label,path):return f'[{label}](<{(ROOT/path).as_posix()}>)'
    targets=' · '.join([link('原PDF',inventory[sid]['path']),
        link('完整页','runtime/registry/ocr-images/'+r['page_image']['key']),
        link('原行','runtime/registry/ocr-images/'+r['row_crop']['key']),
        link('单价区','runtime/registry/ocr-images/'+r['price_crop']['key'])])
    values=[c[k] if c[k] is not None else '未知/未识别' for k in ['previous_unapproved_price','row_price_diagnostic','column_price_diagnostic']]
    lines.append(f"| {c['code']} | {sid} p{c['page']} | {' | '.join(values)} | {targets} |")
lines+=['','复核顺序：先核原行编号及页内位置，再核单位、规格、费用组成与单价；最后看完整页中的合并备注、印章及相邻行。',
    '整行OCR和单价列OCR都读成289.50的3.56，原行可见289.55；一致不能自动通过。3.188可见540.00/工日和9小时，OCR读成510.00；8/9小时合同冲突仍待决议。',
    '旧六个未知价格仍为未知；未新增3.100；未根据费用组成反算单价；未把旧摘要当完整技术条件。','']
(ROOT/'docs/ocr/source-index.md').write_text('\n'.join(lines),encoding='utf8')
inspection={'task':'T08','method':'assistant visual inspection, not independent human gold or business approval',
    'scope':'12 complete rendered pilot pages viewed for table layout, seals, merged notes and readability; selected rows additionally enlarged',
    'pages':[{'source_id':sid,'page':page,'image_sha256':image['sha256']}
        for (sid,page),image in {(r['source_id'],r['page']):r['page_image'] for r in rows.values()}.items()],
    'selected_rows_enlarged':['F2047-3.50','F3529-3.56','F3529-3.188'],
    'observations':['Page headers show separate unit, quantity, components A-D and final price E; E is column index 8, not a component sum reconstructed by software.',
        'Thin one-line rows, small unit glyphs and seal overlap cause real OCR omissions/misreadings.',
        'Merged right-side notes require full-page context; empty cropped note is not absence of contractual scope.',
        '3.56 visible 289.55 vs two local OCR variants 289.50; 3.188 visible 540.00 and 9 hours vs OCR 510.00.'],
    'business_approved':False,'gold_rows_added':0,'full_document_verbatim_reconciliation':False}
(ROOT/'docs/ocr/visual-inspection.json').write_text(json.dumps(inspection,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
print('indexed',len(rows),'rows; visual inspection logged',len(inspection['pages']),'pages')
