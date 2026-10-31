"""Read-only machine text preview for anomaly rows with blank V9 fields.

This never pre-populates human-reviewed fields or silently fixes prices.
Only displays the frozen machine's original project label and unit next to
the source evidence, clearly marked UNVERIFIED.
"""
from __future__ import annotations
from contextlib import closing
from pathlib import Path
import sqlite3
from . import v9_queue_store as store

MACHINE_DB=store.ROOT/"data/pdf-corpus-full-completion-01/machine-all-14265-bulk-20261017/machine-drafts.sqlite3"

def previews(rows):
    candidates=[r for r in rows if r["category"]=="amount_anomaly"
                and r["original"].get("draft_id")]
    if not candidates or not MACHINE_DB.is_file():return {}
    by_id={str(r["original"]["draft_id"]):r for r in candidates}
    result={}
    sql="""SELECT draft_id,source_id,page_number,source_sha256,
                  item_name,unit,project_feature
           FROM machine_row_drafts WHERE draft_id IN ({})""".format(
           ",".join(["?"]*len(by_id)))
    with closing(sqlite3.connect("file:"+MACHINE_DB.resolve().as_posix()+"?mode=ro",
                                 uri=True,timeout=5)) as db:
        for draft,sid,page,sha,name,unit,feature in db.execute(sql,list(by_id)):
            record=by_id.get(str(draft))
            if not record or (str(sid),int(page),str(sha))!=(
                        record["source_id"],record["page"],record["source_sha"]):
                continue
            result[record["key"]]=dict(original_machine_name=str(name or "").strip(),
                original_machine_unit=str(unit or "").strip(),
                original_machine_spec=str(feature or "").strip(),
                verified_human=False)
    return result
