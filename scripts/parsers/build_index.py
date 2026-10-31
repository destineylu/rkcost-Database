"""Human-readable, local source index. Does not publish or grant source access."""
import json
from pathlib import Path

ROOT=Path(__file__).resolve().parents[2]
pilot=json.loads((ROOT/'docs/parsers/pilot-verification.json').read_text(encoding='utf8'))
manifest=json.loads((ROOT/'data/parsers/pilot-manifest.json').read_text(encoding='utf8'))
extensions={r['id']:r['extension'] for r in manifest['records']}
lines=['# T07 真实资料索引','',
       '仅供具备本地工作区访问权限的操作者查看；不是公开下载列表，也不代表业务资料授权或批准。',
       '24份源文件均有受控副本和源SHA；解析状态以当前T07-native-v2回执为准。价格仍未批准。','',
       '| F编号 | 格式 | 状态 | 表数/正文块 | 当前证据数 | 原件 |',
       '|---|---|---|---|---|---|']
for source in pilot['sources']:
    path=(ROOT/source['original_path']).as_posix()
    assert Path(path).exists()
    count=f"{source['worksheet_count']}表" if source['worksheet_count'] else f"{source['body_block_count']}正文块"
    lines.append(f"| {source['source_id']} | {extensions[source['source_id']]} | {source['state']} | {count} | {source['evidence_count']} | [查看原件](<{path}>) |")
lines+=['','两个PDF尚待T08；旧DOC尚待转换，旧XLS只取保存值/格式、公式未恢复。上述资料均不能因登记或OCR候选自动变为有效价格。','',
        '快照UUID、结果SHA、源SHA与原路径见[逐份回执](pilot-verification.json)；110清单行每字段精确位置见[字段定位](../../data/parsers/native-row-evidence.json)。',
        '长数值词元与旧读取器短文本的35处差异见[差异记录](numeric-token-differences.json)。']
(ROOT/'docs/parsers/source-index.md').write_text('\n'.join(lines)+'\n',encoding='utf8')
