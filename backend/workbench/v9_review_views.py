"""Restricted, registry-only V9 staging views; no price publication endpoint."""
import io
from hashlib import sha256
from pathlib import Path

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required,permission_required
from django.core.paginator import Paginator
from django.http import Http404,FileResponse
from django.core.exceptions import PermissionDenied
from django.shortcuts import redirect,render
from django.views.decorators.http import require_GET,require_POST
from django.urls import reverse
from . import v9_queue_store as store
from . import v9_review_triage as triage
from . import v9_group_review as group_review
from . import v9_review_coverage as coverage
from . import v9_anomaly_preview as anomaly_preview

REVIEW_PERMISSION="core.review_v9_stage"
def registry_only():
    if getattr(settings,"WORKBENCH_MODE","demo")!="registry":
        raise Http404("Registry only")
def find_item(request,key):
    row=store.item(key)
    if row is None or not store.source_granted(request.user.pk,row["source_sha"]):
        raise Http404("Review record unavailable or source not granted")
    return row

def verified_pdf(row):
    p=Path(row["source_file"])
    if p.suffix.lower()!=".pdf" or not p.is_file() or p.is_symlink():
        raise Http404("Original PDF unavailable")
    with p.open("rb") as handle:
        h=sha256()
        while block:=handle.read(1024*1024):
            h.update(block)
    if h.hexdigest()!=row["source_sha"]:
        raise Http404("Original PDF checksum mismatch")
    return p
def original_fields(row):
    o=row["original"]
    if row["category"]=="recovered":
        return {k:str(o.get(k) or "") for k in
                ("item_name","unit","quantity","unit_price","amount")}
    return dict(quantity=str(o["quantity"]),unit_price=str(o["unit_price"]),
                amount=str(o["machine_amount"]))

@login_required
@permission_required(REVIEW_PERMISSION,raise_exception=True)
@require_GET
def index(request):
    registry_only()
    states=set(store.STATES)
    status=request.GET.get("state","")
    category=request.GET.get("category","")
    source=request.GET.get("source","")
    if status not in states:status=""
    if category not in ("recovered","amount_anomaly"):category=""
    if len(source)>30:source=""
    allowed=store.permitted_sources(request.user.pk)
    if not allowed:raise PermissionDenied("No V9 source-specific access grant")
    rows=[x for x in store.listing(state=status,category=category,source=source)
          if x["source_sha"] in allowed]
    summary=[x for x in store.listing() if x["source_sha"] in allowed]
    for g in triage.grouped(rows):
        g["coverage"]=coverage.source_page_coverage(
            g["source_id"],g["page"],g["category"],g["rows"])
    groups=triage.grouped(summary)
    for g in groups:
        g["group_url"]=reverse("workbench:v9_group",args=[g["source_id"],g["page"]])
        g["coverage"]=coverage.source_page_coverage(
            g["source_id"],g["page"],g["category"],g["rows"])
    natural=lambda x:(x["source_id"],x["page"],triage.ordinal_key(x))
    rows.sort(key=natural)
    page_size=request.GET.get("page_size","20")
    if page_size not in ("20","50","100","200"):page_size="20"
    page=Paginator(rows,int(page_size)).get_page(request.GET.get("page"))
    originals=anomaly_preview.previews(list(page))
    for r in page:
        pre=originals.get(r["key"],{})
        r["machine_preview"]=pre
        r["name"]=(r["current"]["item_name"] or
                   pre.get("original_machine_name") or
                   str(r["original"].get("item_name") or "项目名称待核对"))
        r["display_spec"]=r["current"]["specification"] or pre.get("original_machine_spec") or "缺规格"
        r["display_unit"]=r["current"]["unit"] or pre.get("original_machine_unit") or "待核单位"
        r["amount_display"]=r["current"]["amount"]
        r["detail_url"]=reverse("workbench:v9_review_detail",args=[r["key"]])
    params=request.GET.copy();params.pop("page",None)
    return render(request,"workbench/v9_queue.html",dict(nav="v9_review",page=page,
        params=params.urlencode(),state=status,category=category,source=source,
        selected_page_size=page_size,
        all_total=len(summary),total_recovered=sum(r["category"]=="recovered" for r in summary),
        total_anomalies=sum(r["category"]=="amount_anomaly" for r in summary),
        counts={k:sum(r["state"]==k for r in summary) for k in store.STATES},
        allowed_states=store.STATES,
        source_ids=sorted({r["source_id"] for r in summary}),
        source_groups=groups,
        machine_cross_text=sum(triage.row_triage(r)["risk"]=="CROSS_TEXT_ARITHMETIC"
                               for r in summary),
        machine_scanned=sum(triage.row_triage(r)["risk"]=="SCAN_NAME_UNIT" for r in summary),
        machine_native_extra=sum(triage.row_triage(r)["risk"]=="SOURCE_NATIVE_ADDENDUM" for r in summary),
        machine_image_ocr_proof=sum(triage.row_triage(r)["risk"]=="SOURCE_IMAGE_OCR_CROSSCHECKED"
                                    for r in summary),
        machine_image_ocr_hold=sum(triage.row_triage(r)["risk"]=="SOURCE_NATIVE_OCR_HOLD"
                                   for r in summary),
        machine_exception=sum(triage.row_triage(r)["risk"]=="EXCEPTION_MANUAL"
                              for r in summary),
        machine_v12_provisional=sum(
            triage.row_triage(r)["risk"]=="V12_BOC_OCR_SOURCE_ROW_PROVISIONAL"
            for r in summary),
        v12_held_count=237 if any(r["original"].get("version") in
                            ("V12_BOQ_STRICT_OCR_SOURCE_ROW_PROPOSAL_01",
                             "V13_BOQ_OCRV5_OCRV6_ITEMCODE_UNIT_CORROBORATED_01")
                             for r in summary) else 0,
        machine_v13_dual_ocr=sum(
            triage.row_triage(r)["risk"]=="V13_DUAL_OCR_CODE_UNIT_MACHINE_PROVISIONAL"
            for r in summary)))

@login_required
@permission_required(REVIEW_PERMISSION,raise_exception=True)
@require_GET
def group(request,source_id,page):
    registry_only()
    allowed=store.permitted_sources(request.user.pk)
    rows=[x for x in store.listing(source=source_id) if x["page"]==page
          and x["source_sha"] in allowed]
    if not rows:raise Http404("No authorized V9 source page")
    if len({x["source_sha"] for x in rows})!=1:
        raise Http404("Ambiguous source page")
    verified_pdf(rows[0])
    recovered=sorted((x for x in rows if x["category"]=="recovered"),key=triage.ordinal_key)
    exceptions=[x for x in rows if x["category"]=="amount_anomaly"]
    previews=anomaly_preview.previews(exceptions)
    for row in exceptions:
        row["machine_preview"]=previews.get(row["key"],{})
        row["display_spec"]=row["current"]["specification"] or row["machine_preview"].get("original_machine_spec") or "规格待核"
        row["display_unit"]=row["current"]["unit"] or row["machine_preview"].get("original_machine_unit") or "单位待核"
    page_coverage=coverage.source_page_coverage(source_id,page,
                           "recovered" if recovered else "amount_anomaly",
                           recovered if recovered else exceptions)
    for row in rows:
        row["triage"]=triage.row_triage(row)
        row["detail_url"]=reverse("workbench:v9_review_detail",args=[row["key"]])
    image_url=reverse("workbench:v9_review_image",args=[rows[0]["key"]])
    return render(request,"workbench/v9_group.html",dict(
        nav="v9_review",source_id=source_id,page_number=page,
        rows=rows,recovered=recovered,exceptions=exceptions,image_url=image_url,
        page_count=len(rows),page_coverage=page_coverage,
        numeric_consistent=sum(x["triage"]["arithmetic_checked"] for x in rows),
        warning="自动校验只是筛选线索，不表示每条已经人工审核。",
        batch_url=reverse("workbench:v9_group_batch",args=[source_id,page])))

@login_required
@permission_required(REVIEW_PERMISSION,raise_exception=True)
@require_POST
def group_batch(request,source_id,page):
    registry_only()
    selections=request.POST.getlist("selected")
    if len(set(selections))!=len(selections):
        return render(request,"workbench/error.html",
               {"message":"同一条记录不能重复选择"},status=400)
    rows=store.listing(source=source_id)
    chosen={x["key"]:x for x in rows if x["key"] in selections}
    if not selections or len(chosen)!=len(selections):
        return render(request,"workbench/error.html",
               {"message":"本页记录选择无效"},status=400)
    for row in chosen.values():
        if row["page"]!=page or not store.source_granted(request.user.pk,row["source_sha"]):
            raise Http404("No source review grant")
    verified_pdf(next(iter(chosen.values())))
    versions={key:request.POST.get("v_"+key,"") for key in selections}
    try:
        count=group_review.batch_needs_evidence(
            source_id=source_id,page=page,selected_versions=versions,actor=request.user.pk,
            reason=request.POST.get("reason",""),
            inspected_page=request.POST.get("page_checked")=="yes",
            common_fields={k:request.POST.get(k,"") for k in group_review.COMMON_FIELDS})
    except (ValueError,TypeError,KeyError) as error:
        return render(request,"workbench/error.html",
               {"message":"批量留痕未保存："+str(error)},status=409)
    messages.success(request,f"本页已为{count}项记录保存共同审核依据与待补证状态。"
                     "未批准任何价格，仍需完成缺失字段及正式独立审批。")
    return redirect("workbench:v9_group",source_id=source_id,page=page)

@login_required
@permission_required(REVIEW_PERMISSION,raise_exception=True)
@require_GET
def detail(request,key):
    registry_only()
    r=find_item(request,key)
    verified_pdf(r)
    original=original_fields(r)
    source=r["original"]
    machine_preview=anomaly_preview.previews([r]).get(r["key"],{})
    evidence=source.get("source_evidence") or {}
    bbox=evidence.get("fields") or evidence.get("native_pdf_word_boxes") or {}
    original_crop=source.get("source_crop") or {}
    preview=reverse("workbench:v9_review_image",args=[key])
    links=[dict(label="原图明细区域（或整页）",url=preview)]
    if original_crop.get("original_source_crop"):
        links.append(dict(label="查看完整原PDF页面",url=preview+"?mode=page"))
    history=store.events(key)
    for event in history:
        import json
        before=json.loads(event["before_json"])
        after=json.loads(event["after_json"])
        event["field_changes"]=[{"key":k,"before":before.get(k,""),"after":after.get(k,"")} for k in store.FIELDS]
    return render(request,"workbench/v9_detail.html",dict(nav="v9_review",r=r,
        fields=[dict(name=k,value=r["current"].get(k,""),original=original.get(k,""),
                     label={"item_name":"项目名称","specification":"规格/工艺","unit":"计量单位",
                     "quantity":"工程量/报价数量","unit_price":"单价","amount":"合价",
                     "tax_basis":"含税/不含税及税率","supply_mode":"供料方/甲供",
                     "price_stage":"报价/合同/维保阶段"}[k]) for k in store.FIELDS],
        source_name=Path(r["source_file"]).name,machine_preview=machine_preview,
        source_evidence=bbox,review_note=source.get("source_image_ai_note") or "",
        visual_category=source.get("visual_issue_category") or "",
        printed_ordinal=source.get("printed_ordinal") or "",
        links=links,events=history,allowed_states=store.USER_STATES,
        error=None))

@login_required
@permission_required(REVIEW_PERMISSION,raise_exception=True)
@require_POST
def decide(request,key):
    registry_only()
    row=find_item(request,key)
    verified_pdf(row)
    try:
        data={k:request.POST.get(k,"") for k in store.FIELDS}
        # Never silently fill missing unit, stage, tax, specifications.
        store.save(key,expected_version(request),request.user.pk,
                   request.POST.get("state",""),request.POST.get("reason",""),
                   data,request.POST.get("source_checked")=="yes")
    except (ValueError,KeyError,TypeError) as error:
        return render(request,"workbench/error.html",
               {"message":"未保存V9审核："+str(error)},status=409)
    messages.success(request,"V9审核决议已记录，保存为候选历史；并未发布正式造价单价。")
    return redirect("workbench:v9_review_detail",key=key)

def expected_version(request):
    return int(request.POST.get("version","-1"))

@login_required
@permission_required(REVIEW_PERMISSION,raise_exception=True)
@require_GET
def image(request,key):
    registry_only()
    row=find_item(request,key)
    verified_pdf(row)
    source=row["original"]
    crop=(source.get("source_crop") or {})
    mode=request.GET.get("mode","")
    if crop and mode!="page":
        p=Path(crop.get("original_source_crop") or "")
        try:p.resolve().relative_to(store.SOURCE.resolve())
        except ValueError:raise Http404("Untrusted V9 crop path")
        if not p.is_file() or p.is_symlink():
            raise Http404("Original evidence crop missing")
        expected=crop.get("crop_sha256") or source.get("source_row_crop_sha256")
        if not expected or sha256(p.read_bytes()).hexdigest()!=expected:
            raise Http404("Original evidence image checksum mismatch")
        return FileResponse(p.open("rb"),content_type="image/jpeg")
    p=verified_pdf(row)
    try:
        import pypdfium2 as pdfium
        doc=pdfium.PdfDocument(str(p))
        try:
            page_num=row["page"]-1
            if page_num<0 or page_num>=len(doc):raise Http404("Bad original PDF page")
            bitmap=doc[page_num].render(scale=1.55)
            picture=bitmap.to_pil()
            stream=io.BytesIO()
            picture.convert("RGB").save(stream,format="JPEG",quality=83)
            stream.seek(0)
        finally:doc.close()
    except (OSError,ValueError,RuntimeError):
        raise Http404("Unable to render verified original PDF")
    return FileResponse(stream,content_type="image/jpeg")
