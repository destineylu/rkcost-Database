"""V31/V32 audit dashboard, page-first and contract-group-first, no approval actions.

Existing V9/Registry exact source grants strictly limit counts, row detail and
PDF opening. The database stores provisional machine evidence, not human review.
"""
from django.contrib.auth.decorators import login_required
from django.http import Http404
from django.views.decorators.http import require_GET
from django.core.paginator import Paginator
from django.shortcuts import render

from .machine_catalog_views import readonly,scoped_sources

def scoped_condition(scope,alias='p'):
    if scope is None:return '',[]
    if not scope:raise Http404
    return ' AND '+alias+'.source_sha256 IN ('+','.join('?' for _ in scope)+')',sorted(scope)

@require_GET
@login_required(login_url='/login/')
def overview(request):
    scope=scoped_sources(request)
    con=readonly()
    try:
        where,values=scoped_condition(scope,'p')
        stats=dict(con.execute('''SELECT count(*) AS n,count(DISTINCT p.source_sha256) AS sources,
             sum(p.candidate_rows) AS candidates,sum(p.first_machine_pass) AS arith_only,
             sum(p.native_number_supported) AS direct_native,
             sum(p.exceptions) AS exceptions,
             sum(p.p0_p1_source_recall) AS urgent_pages
             FROM v31_page_review_packets p WHERE 1=1'''+where,values).fetchone())
        # Scoped aggregates only. Unassigned sources do not leak into user counts.
        sql='''SELECT p.group_key,
            count(DISTINCT p.source_sha256) AS sources,count(*) AS pages,
            sum(p.candidate_rows) AS rows,
            sum(p.first_machine_pass) AS arithmetic_only,
            sum(p.native_number_supported) AS native_text_supported,
            sum(p.exceptions) AS risk_rows,
            sum(p.p0_p1_source_recall) AS urgent_pages,
            max(p.priority) AS highest_risk,
            max(g.suggested_contract_code) AS suggested_code
          FROM v31_page_review_packets p
          JOIN v32_machine_group_packages g ON g.group_key=p.group_key
          WHERE 1=1'''+where+''' GROUP BY p.group_key
          ORDER BY urgent_pages DESC, highest_risk DESC,rows DESC'''
        groups=[dict(x) for x in con.execute(sql,values)]
        page=Paginator(groups,25).get_page(request.GET.get('page'))
    finally:con.close()
    return render(request,'workbench/pdf_auto_review_dashboard.html',{
        'nav':'machine_catalog','stats':stats,'groups':page,'group_count':len(groups)})

@require_GET
@login_required(login_url='/login/')
def critical_pages(request):
    """718 critical pages split into narrow human-now vs machine-follow-up queues."""
    scope=scoped_sources(request)
    chosen=request.GET.get('queue','manual')
    if chosen not in ('manual','machine','all'):chosen='manual'
    con=readonly()
    try:
        clause,values=scoped_condition(scope,'t')
        extra={'manual':' AND t.manual_first=1',
               'machine':' AND t.manual_first=0','all':''}[chosen]
        sql='''SELECT t.source_sha256,t.source_id,t.page,t.original_risk AS original_action,
         t.final_action AS action_route,t.manual_first AS requires_manual_immediately,
         t.independent_visual_state AS independent_raster_visual_status,
         v.independently_OCR_agreed_possible_new_lines AS possible_new,
         v.OCR_numeric_conflict_candidate_lines AS digit_conflicts,
         v.unresolved_candidate_overlap_or_duplicate AS overlap,
         v.quote_header_aligned_records AS header_aligned,
         v.quote_header_ambiguous_records AS header_ambiguous,
         e.candidate_numeric_rows AS recovered_candidates,
         e.strict_name_unit_original_ROI AS strict_name_unit,
         e.wider_crop_field_corroboration AS extra_name_unit,
         e.remaining_name_unit_crop_conflicts AS name_unit_disagreements,
         e.machine_rows_not_targeted_for_GPU_name_unit AS not_targeted_fields,
         k.submitted_rows AS submitted_columns,
         k.audit_determined_rows AS audit_columns,
         k.still_ambiguous_column_rows AS still_ambiguous_columns,
         p.group_key,p.priority
         FROM v39_visual_adjusted_critical_actions t
         JOIN v36_critical_page_automated_actions v ON v.source_sha256=t.source_sha256 AND v.page=t.page
         JOIN v31_page_review_packets p ON p.source_sha256=t.source_sha256 AND p.page=t.page
         LEFT JOIN v45_page_name_unit_auto_audit e ON e.source_sha256=t.source_sha256 AND e.page=t.page
         LEFT JOIN v45_page_column_role_audit k ON k.source_sha256=t.source_sha256 AND k.page=t.page
         WHERE 1=1'''+clause+extra+''' ORDER BY p.priority DESC,t.source_id,t.page''' 
        rows=[dict(x) for x in con.execute(sql,values)]
        page=Paginator(rows,40).get_page(request.GET.get('page'))
        all_count=con.execute('SELECT count(*) FROM v39_visual_adjusted_critical_actions t WHERE 1=1'+clause,values).fetchone()[0]
        human=con.execute('SELECT count(*) FROM v39_visual_adjusted_critical_actions t WHERE t.manual_first=1'+clause,values).fetchone()[0]
    finally:con.close()
    return render(request,'workbench/pdf_auto_review_critical.html',{
        'nav':'machine_catalog','rows':page,'queue':chosen,
        'critical_total':all_count,'human_total':human,'machine_total':all_count-human})

@require_GET
@login_required(login_url='/login/')
def group_pages(request,group_key):
    scope=scoped_sources(request)
    if not group_key.startswith(('CODE:','NO_CODE:','AMBIGUOUS:')):raise Http404
    con=readonly()
    try:
        where,values=scoped_condition(scope,'p')
        sql='''SELECT p.source_sha256,p.source_id,p.page,p.candidate_rows,
             p.first_machine_pass,p.exceptions,p.native_number_supported,
             p.page_recall_action,p.p0_p1_source_recall,p.priority
             FROM v31_page_review_packets p WHERE p.group_key=?'''+where+'''
             ORDER BY p.priority DESC,p.source_id,p.page'''
        records=[dict(x) for x in con.execute(sql,[group_key]+values)]
        if not records:raise Http404
        page=Paginator(records,40).get_page(request.GET.get('page'))
        totals={
            'pages':len(records),'candidate_rows':sum(r['candidate_rows'] for r in records),
            'urgent_pages':sum(r['p0_p1_source_recall'] for r in records),
            'original_text_numeric_rows':sum(r['native_number_supported'] for r in records)}
    finally:con.close()
    return render(request,'workbench/pdf_auto_review_group.html',{
        'nav':'machine_catalog','group_key':group_key,'totals':totals,
        'pages':page})
