"""One-PDF-page assisted review: atomic, audited batch context capture ONLY.

Batching never marks rows REVIEWED_FOR_HANDOFF, EXCLUDED or HUMAN_CONFIRMED.
An actual reviewer must inspect the entire original page and explicitly
affirm that the provided contextual values come from that same PDF/context.
"""
from __future__ import annotations
from contextlib import closing
from pathlib import Path
from hashlib import sha256
import json
from . import v9_queue_store as store

COMMON_FIELDS=("tax_basis","supply_mode","price_stage")

def _hash_file(path):
    h=sha256()
    with Path(path).open("rb") as f:
        while part:=f.read(1024*1024):
            h.update(part)
    return h.hexdigest()

def batch_needs_evidence(*,source_id,page,selected_versions,actor,reason,
                         inspected_page,common_fields,path=store.DB):
    if inspected_page is not True:
        raise ValueError("必须实际查看整张来源PDF页面")
    if not 16<=len(reason.strip())<=2000:
        raise ValueError("说明查看的整页、仍缺少的证据与处理理由（至少16字符）")
    if not str(actor).strip():raise ValueError("必须有审核人账号")
    if not isinstance(selected_versions,dict) or not (1<=len(selected_versions)<=56):
        raise ValueError("选择本页需要集中记录的明细，最多56行")
    values={k:str(common_fields.get(k,"")).strip() for k in COMMON_FIELDS}
    if any(len(v)>1600 or "\0" in v for v in values.values()):
        raise ValueError("共同字段过长或格式错误")
    # Enforce a single consistent page, SHA and review authority in the same
    # transaction; no blanket selection by source id across other PDF pages.
    with closing(store.connection(path)) as db:
        db.execute("BEGIN IMMEDIATE")
        try:
            rows=[]
            keys=list(selected_versions)
            for key in keys:
                item=db.execute("SELECT * FROM items WHERE key=?",(key,)).fetchone()
                if not item or item["category"]!="recovered" or item["source_id"]!=source_id or int(item["page"])!=int(page):
                    raise ValueError("跨来源/跨页/金额异常不可批量处理")
                if item["state"] not in ("PENDING","NEEDS_EVIDENCE"):
                    raise ValueError("已排除或已移交记录不得批量改写")
                if item["version"]!=int(selected_versions[key]):
                    raise ValueError("有记录已被其他审核人更新，请刷新")
                if not db.execute("SELECT 1 FROM reviewer_grants WHERE actor_id=? AND source_sha=? AND can_review=1",
                                   (str(actor),item["source_sha"])).fetchone():
                    raise ValueError("未取得对应PDF来源预审权限")
                if store.digest(json.loads(item["original_json"]))!=item["original_sha"]:
                    raise ValueError("原始机器证据哈希异常")
                store._verify_event_chain(db,key)
                rows.append(item)
            if len({r["source_sha"] for r in rows})!=1 or len({r["source_file"] for r in rows})!=1:
                raise ValueError("文件证据不能跨不同SHA批量操作")
            pdf=Path(rows[0]["source_file"])
            if pdf.suffix.lower()!=".pdf" or not pdf.is_file() or pdf.is_symlink() or _hash_file(pdf)!=rows[0]["source_sha"]:
                raise ValueError("原PDF文件不可用或者内容变化，批次取消")
            changed=0
            for item in rows:
                before=item["current_json"]
                current=json.loads(before)
                for key,val in values.items():
                    if not val:continue
                    old=str(current.get(key,"")).strip()
                    if old and old!=val:
                        raise ValueError("共同字段与现有行不一致，必须逐条处理")
                    current[key]=val
                after=store.canonical(current)
                v=item["version"]+1
                existing=store._verify_event_chain(db,item["key"])
                previous=existing[-1]["event_hash"] if existing else ""
                stamp=store.timestamp()
                updated=db.execute("""UPDATE items SET current_json=?,state='NEEDS_EVIDENCE',
                     version=?,reviewer=?,updated=? WHERE key=? AND version=?""",
                     (after,v,str(actor),stamp,item["key"],item["version"]))
                if updated.rowcount!=1:raise ValueError("并发冲突")
                group_reason=f"[SAME_PDF_PAGE {source_id} P{page}] {reason.strip()}"
                payload=dict(key=item["key"],version=v,actor=str(actor),
                             action="NEEDS_EVIDENCE",reason=group_reason,
                             before_json=before,after_json=after,
                             created=stamp,previous_hash=previous)
                db.execute("""INSERT INTO events(key,version,actor,action,reason,
                       before_json,after_json,created,previous_hash,event_hash)
                       VALUES(?,?,?,?,?,?,?,?,?,?)""",
                       (item["key"],v,str(actor),"NEEDS_EVIDENCE",group_reason,
                        before,after,stamp,previous,store.digest(payload)))
                changed+=1
            db.commit()
            return changed
        except Exception:
            db.rollback()
            raise
