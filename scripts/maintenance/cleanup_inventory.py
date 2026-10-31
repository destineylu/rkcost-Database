"""Read-only inventory of reclaimable space in the new project. Deletes nothing.

Writes docs/data-sources/cleanup-inventory.json and prints a summary. Hard-linked files
are counted once (their bytes are shared with another path and free nothing on deletion
unless every link is removed).
"""
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def measure(path):
    total = shared = files = 0
    seen = set()
    for dirpath, dirnames, filenames in os.walk(path, followlinks=False):
        for name in filenames:
            try:
                st = os.stat(os.path.join(dirpath, name), follow_symlinks=False)
            except OSError:
                continue
            files += 1
            if st.st_nlink > 1:
                key = (st.st_dev, st.st_ino)
                if key in seen:
                    continue
                seen.add(key)
                shared += st.st_size
                continue
            total += st.st_size
    return files, total, shared


# (relative path, category, recommendation, risk)
CANDIDATES = [
    ('.venv-ocrv6', 'Python环境', '可删除：仅旧PaddleOCR v6试验使用，新版运行不依赖', '低'),
    ('runtime/v16-gpu-venv', 'Python环境', '可删除：PDF GPU OCR专用环境，OCR已停止', '低'),
    ('runtime/v13-paddlex-3.7.2', 'Python环境/OCR模型', '可删除：PaddleX OCR版本，OCR已停止', '低'),
    ('.pytest_cache', '测试缓存', '可删除：自动重建', '无'),
    ('runtime/registry/ocr-images', 'OCR渲染图片', '保留：网页查看PDF原页时的缓存；删除后按需重建，但会变慢', '低'),
    ('runtime/registry/v9-human-review', 'PDF人工复核中间库', '暂保留：V9专项复核页面读取；停用专项后可归档', '中'),
    ('runtime/registry/machine-price-catalog', 'PDF机器识别目录', '保留：11,601条PDF候选的追溯来源', '高'),
    ('runtime/registry/backups', '数据库备份', '保留最近2份，其余可删除', '中'),
    ('runtime/registry/production-readiness', '验收副本', '可删除：历史验收隔离副本（含测试数据库）', '低'),
    ('runtime/registry/final-technical-acceptance', '验收副本', '可归档：保留00-交付索引及报告，private/中的数据库副本可删除', '低'),
    ('runtime/registry/review-efficiency', '验收副本', '可删除：历史验收隔离副本', '低'),
    ('runtime/registry/full-compliance', '验收副本', '可删除：历史验收隔离副本', '低'),
    ('runtime/registry/business-phase', '验收副本', '可删除：历史验收隔离副本', '低'),
    ('runtime/registry/framework-unit-rate-p0', '验收副本', '可删除：历史验收隔离副本', '低'),
    ('runtime/registry/pdf-excel-effective-audit', '验收副本', '可删除：历史审计副本', '低'),
    ('runtime/registry/function-integration', '验收副本', '可删除：历史验收隔离副本', '低'),
    ('runtime/registry/operations-hardening', '验收副本', '可删除：历史验收隔离副本', '低'),
    ('runtime/registry/enterprise-rehearsal', '验收副本', '可删除：部署预演副本', '低'),
    ('runtime/registry/reorganized_2025_2026_excel', 'Excel整理中间件', '保留：第二批Excel整理结果（来源追溯）', '高'),
    ('runtime/registry/data-completion', '入库台账', '保留：资料入库页面数据源', '高'),
    ('runtime/registry/data-completion-continued', '入库台账', '保留：资料入库页面数据源', '高'),
    ('runtime/registry/evidence', '受控原件证据库', '必须保留：价格追溯依据', '禁止'),
    ('runtime/registry/analysis-vectors', '语义缓存', '保留：删除后首次分析需重建', '低'),
    ('runtime/workbench-demo', '演示环境', '保留：隔离演示', '中'),
    ('runtime/real-ui-integration', '验收副本', '可删除：UI集成验收副本', '低'),
    ('runtime/ui-quote-restore', '验收副本', '可删除：报价恢复验收副本', '低'),
    ('data/pdf-corpus-full-completion-01', 'PDF OCR中间文件', '暂保留：历史专项工具（V9/V12/V14/V16页面）仍读取；若停用这些页面可归档', '中'),
    ('data/pdf-ocr-local-benchmark-01', 'PDF OCR中间文件', '可删除：OCR基准测试', '低'),
    ('data/pdf-ocr-local-benchmark-01-v6', 'PDF OCR中间文件', '可删除：OCR基准测试', '低'),
    ('data/pdf-recovery-productive-01', 'PDF OCR中间文件', '可归档后删除', '中'),
    ('data/pdf-vision-data-recovery-completion-check', 'PDF OCR中间文件', '可归档后删除', '中'),
    ('data/pdf-vision-data-recovery-resume-01', 'PDF OCR中间文件', '可归档后删除', '中'),
    ('data/pdf-vision-value-recovery-04', 'PDF OCR中间文件', '可归档后删除', '中'),
    ('data/ocr', 'PDF OCR中间文件', '可归档后删除', '中'),
    ('runtime/local-models/Qwen3-1.7B-Q8_0.gguf.part', '模型下载残留', '可删除：未完成的下载分片', '无'),
    ('runtime/local-models/Qwen3-1.7B-Q8_0.gguf', '本地大模型', '可删除：系统明确不使用Qwen3（仅BGE检索）', '低'),
    ('AI-PRE-ACCEPTANCE-01', '验收材料', '可归档：截图与报告', '低'),
]
PROTECTED = ['融科', 'runtime/registry/registry.sqlite3', 'runtime/registry/evidence', 'backend', 'db', 'scripts', 'tests', '.venv']


def main():
    rows = []
    for rel, category, advice, risk in CANDIDATES:
        path = ROOT / rel
        if not path.exists():
            continue
        files, size, shared = (1, path.stat().st_size, 0) if path.is_file() else measure(path)
        rows.append({'path': rel, 'category': category, 'files': files, 'mb': round(size / 2**20, 1),
                     'hardlinked_mb': round(shared / 2**20, 1), 'recommendation': advice, 'risk': risk})
    for child in sorted((ROOT / 'tmp').iterdir()) if (ROOT / 'tmp').is_dir() else []:
        if child.name == 'uiux':
            files, size, shared = measure(child)
            rows.append({'path': 'tmp/uiux', 'category': '8899预览环境', 'files': files, 'mb': round(size / 2**20, 1),
                         'hardlinked_mb': round(shared / 2**20, 1), 'recommendation': '保留：8899预览（数据库副本＋运行目录）；验收结束后可整体删除', 'risk': '低'})
            continue
        files, size, shared = (1, child.stat().st_size, 0) if child.is_file() else measure(child)
        rows.append({'path': 'tmp/' + child.name, 'category': '临时/历史验收中间件', 'files': files, 'mb': round(size / 2**20, 1),
                     'hardlinked_mb': round(shared / 2**20, 1), 'recommendation': '可删除：历史验收或OCR恢复的临时副本，新版运行不读取', 'risk': '低'})
    registry = ROOT / 'runtime' / 'registry'
    for db in sorted(registry.glob('registry-*.sqlite3')) + sorted(registry.glob('*.sqlite3.*')):
        rows.append({'path': db.relative_to(ROOT).as_posix(), 'category': '数据库恢复副本', 'files': 1,
                     'mb': round(db.stat().st_size / 2**20, 1), 'hardlinked_mb': 0,
                     'recommendation': '可删除：历史操作前快照（保留最近一份）', 'risk': '中'})
    logs = [p for p in registry.glob('*.old')] + [p for p in registry.glob('*.log')]
    if logs:
        rows.append({'path': 'runtime/registry/*.log, *.old', 'category': '日志', 'files': len(logs),
                     'mb': round(sum(p.stat().st_size for p in logs) / 2**20, 1), 'hardlinked_mb': 0,
                     'recommendation': '可删除轮换旧日志', 'risk': '无'})
    reclaim = sum(r['mb'] for r in rows if r['recommendation'].startswith(('可删除', '可归档', '建议归档')))
    result = {'project': str(ROOT), 'protected': PROTECTED, 'items': rows,
              'estimated_reclaim_mb': round(reclaim, 1), 'deleted': 0}
    out = ROOT / 'docs' / 'data-sources' / 'cleanup-inventory.json'
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding='utf-8')
    print(json.dumps({'items': len(rows), 'estimated_reclaim_mb': result['estimated_reclaim_mb']}))


if __name__ == '__main__':
    main()
