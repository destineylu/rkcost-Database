"""V12 294 un-staged BOQ OCR candidate read-only review, source SHA protected."""
from __future__ import annotations
from collections import defaultdict,Counter
from functools import lru_cache
from hashlib import sha256
from pathlib import Path
import csv,io

from django.contrib.auth.decorators import login_required,permission_required
from django.core.paginator import Paginator
from django.core.exceptions import PermissionDenied
from django.http import Http404,FileResponse
from django.shortcuts import render
from django.urls import reverse
from django.views.decorators.http import require_GET

from . import v9_queue_store as store
from . import v9_review_views as v9views

HELD=store.ROOT/"data/pdf-corpus-full-completion-01/machine-all-14265-bulk-20261017/quality-precision-20261019/V13-237-UNRESOLVED-DUAL-OCR-SOURCE-REVIEW.csv"

@lru_cache(maxsize=1)
def held_rows():
    if not HELD.is_file():raise Http404("V12 held-source evidence file unavailable")
    with HELD.open("r",encoding="utf-8-sig",newline="") as f:
        rows=list(csv.DictReader(f))
    if len(rows)!=237 or len({r["row_evidence_key"] for r in rows})!=237:
        raise Http404("V12 held-source evidence cohort inconsistent")
    if any(r.get("V12_STATUS")!="SOURCE_OCR_NEEDS_MORE_EVIDENCE_NOT_IN_V9" for r in rows):
        raise Http404("V12 held-source state ambiguous")
    return rows

def authorized_group(request,source_id,page):
    valid=[r for r in held_rows() if r["source_id"]==source_id
           and int(r["source_pdf_page"])==page
           and store.source_granted(request.user.pk,r["source_sha256"])]
    if not valid:raise Http404("V12 un-staged source page unavailable")
    if len({(r["source_sha256"],r["source_pdf"]) for r in valid})!=1:
        raise Http404("Ambiguous source PDF")
    return valid

@login_required
@permission_required("core.review_v9_stage",raise_exception=True)
@require_GET
def list_held(request):
    v9views.registry_only()
    allowed=store.permitted_sources(request.user.pk)
    if not allowed:raise PermissionDenied("No V12 source-specific access grant")
    source=request.GET.get("source","")
    if len(source)>30:source=""
    matches=[r for r in held_rows() if r["source_sha256"] in allowed and
             (not source or r["source_id"]==source)]
    grouped=defaultdict(list)
    for r in matches:
        grouped[(r["source_id"],int(r["source_pdf_page"]),r["source_sha256"])].append(r)
    groups=[]
    for (sid,page,sha),data in grouped.items():
        reasons=Counter(s for row in data
                        for s in row["V12_HOLD_REASONS"].split(";") if s)
        groups.append(dict(source_id=sid,page=page,source_sha=sha,
             held_rows=len(data),reasons="；".join(f"{k} {v}" for k,v in reasons.most_common(3)),
             detail_url=reverse("workbench:v12_held_page",args=[sid,page])))
    groups.sort(key=lambda x:(-x["held_rows"],x["source_id"],x["page"]))
    page=Paginator(groups,50).get_page(request.GET.get("page"))
    return render(request,"workbench/v12_held_list.html",dict(
        nav="v9_review",source_filter=source,page=page,
        v12_total=len(matches),source_pages=len(groups),
        source_ids=sorted({x["source_id"] for x in matches}),
        categories=Counter(r["V12_HOLD_REASONS"].split(";")[0] for r in matches)))

@login_required
@permission_required("core.review_v9_stage",raise_exception=True)
@require_GET
def held_page(request,source_id,page):
    v9views.registry_only()
    rows=authorized_group(request,source_id,page)
    original=[r for r in store.listing(source=source_id) if r["page"]==page
              and r["source_sha"]==rows[0]["source_sha256"]]
    return render(request,"workbench/v12_held_page.html",dict(
        nav="v9_review",source_id=source_id,page_number=page,
        rows=rows,
        source_photo_url=reverse("workbench:v12_held_image",args=[source_id,page]),
        matching_V9_group_url=(
            reverse("workbench:v9_group",args=[source_id,page]) if original else None),
        currently_staged_V9=len(original)))

@login_required
@permission_required("core.review_v9_stage",raise_exception=True)
@require_GET
def held_image(request,source_id,page):
    v9views.registry_only()
    rows=authorized_group(request,source_id,page)
    record=rows[0]
    source=v9views.verified_pdf(dict(source_file=record["source_pdf"],
                                    source_sha=record["source_sha256"]))
    try:
        import pypdfium2 as pdfium
        pdf=pdfium.PdfDocument(str(source))
        try:
            if page<1 or page>len(pdf):
                raise Http404("Invalid original PDF page")
            bitmap=pdf[page-1].render(scale=1.55)
            raw=bitmap.to_pil()
            output=io.BytesIO()
            raw.convert("RGB").save(output,format="JPEG",quality=84)
            output.seek(0)
        finally:pdf.close()
    except (OSError,ValueError,RuntimeError,IndexError):
        raise Http404("Cannot render original verified PDF page")
    return FileResponse(output,content_type="image/jpeg")
