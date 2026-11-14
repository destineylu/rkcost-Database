from django.urls import path
from . import views
from . import intake_views
from . import assistant_views
from . import supplier_mgmt_views as smv
from . import machine_catalog_views
from . import pdf_release_readiness_views
from . import pdf_source_link_views
from . import pdf_formal_publication_views
from . import pdf_contract_groups_views
from . import pdf_auto_review_views
from . import pdf_price_intake_views
from . import excel_price_intake_views
from . import reorganized_excel_views
from . import native_excel_price_views
from . import unified_price_views
from . import quote_integration_views
from . import integration_admin_views
from . import pdf_release_batches_views
from . import price_views
from . import draft_views
from . import authority_views
from . import workflow_views
from . import real_review_views
from . import history_query_views
from . import batch_views
from . import file_review_views
from . import file_exception_views
from . import quotation_views
from backend.suppliers import views as supplier_views
from backend.suppliers import integration_views as supplier_integration_views
from . import business_views
from backend.demo import views as demo_views
from . import simulation_views, repair_views, summary_views
from . import supplier_history_views
from . import supplier_cockpit_views
from . import analysis_views, framework_control_views, framework_agreement_views, source_preview_views, contract_search_views
from . import document_views, document_upload_preview
from . import account_views
app_name='workbench'
urlpatterns=[
    path('file-library/',document_views.library,name='document_library'),
    path('data/document-uploads/<uuid:upload_id>/preview/',document_upload_preview.preview,name='document_upload_preview'),
    path('system/document-permissions/',document_views.manage,name='document_manage'),
    path('data/document-uploads/',document_views.uploads,name='document_uploads'),
    path('file-library/<uuid:occurrence_id>/preview/',document_views.preview,name='document_preview'),
    path('file-library/<uuid:occurrence_id>/image/',document_views.image,name='document_image'),
    path('file-library/<uuid:occurrence_id>/text/',document_views.text,name='document_text'),
    path('file-library/<uuid:occurrence_id>/download/',document_views.download,name='document_download'),
    path('suppliers/',supplier_cockpit_views.page,name='supplier_dashboard'),
    path('suppliers/ledger-stats/',supplier_views.dashboard,name='supplier_dashboard_classic'),
    path('suppliers/cockpit/data/',supplier_cockpit_views.data,name='supplier_cockpit_data'),
    path('suppliers/cockpit/profile/<uuid:supplier_id>/',supplier_cockpit_views.profile,name='supplier_cockpit_profile'),
    path('suppliers/cockpit/ask/',supplier_cockpit_views.ask,name='supplier_cockpit_ask'),
    path('suppliers/cockpit/locations/',supplier_cockpit_views.locations,name='supplier_cockpit_locations'),
    path('suppliers/cockpit/assets/cockpit.js',supplier_cockpit_views.script,name='supplier_cockpit_js'),
    path('suppliers/cockpit/assets/echarts.js',supplier_cockpit_views.echarts,name='supplier_cockpit_echarts'),
    path('suppliers/cockpit/assets/geo/<str:name>.json',supplier_cockpit_views.geojson,name='supplier_cockpit_geo'),
    path('suppliers/records/',smv.records,name='supplier_records'),
    path('suppliers/records/<uuid:supplier_id>/',smv.record,name='supplier_record'),
    path('suppliers/records/<uuid:supplier_id>/action/',smv.record_action,name='supplier_record_action'),
    path('suppliers/admissions/',smv.admissions,name='supplier_admissions'),
    path('suppliers/admissions/new/',smv.admission,name='supplier_admission_new'),
    path('suppliers/admissions/<uuid:admission_id>/',smv.admission,name='supplier_admission'),
    path('suppliers/performance/',smv.performance,name='supplier_performance'),
    path('suppliers/history/',supplier_history_views.index,name='supplier_history'),
    path('suppliers/history/amounts/',supplier_history_views.amounts,name='supplier_history_amounts'),
    path('suppliers/history/<uuid:pk>/',supplier_history_views.detail,name='supplier_history_detail'),
    path('suppliers/performance/<uuid:contract_id>/',smv.contract_performance,name='supplier_contract_performance'),
    path('suppliers/evaluations/',smv.evaluations,name='supplier_evaluations'),
    path('suppliers/evaluations/new/',smv.evaluation_new,name='supplier_evaluation_new'),
    path('suppliers/evaluations/<uuid:evaluation_id>/',smv.evaluation,name='supplier_evaluation'),
    path('suppliers/ratings/new/',smv.rating,name='supplier_rating'),
    path('suppliers/risk/',smv.approvals,name='supplier_approvals'),
    path('suppliers/risk/<uuid:approval_id>/',smv.approval,name='supplier_approval'),
    path('suppliers/risk/settings/',smv.approval_settings,name='supplier_approval_settings'),
    path('suppliers/risk/cleanup/',smv.cleanup,name='supplier_cleanup'),
    path('suppliers/ledger/',smv.ledger_page,name='supplier_ledger'),
    path('analysis/',analysis_views.reference,name='analysis_reference'),
    path('contract-search/',contract_search_views.index,name='contract_search'),
    path('contract-search/folders/<str:folder_key>/open/',contract_search_views.open_folder,name='contract_folder_open'),
    path('contract-search/unregistered/<str:file_key>/open/',contract_search_views.open_unregistered_file,name='contract_unregistered_open'),
    path('contract-search/files/<str:file_key>/open/',contract_search_views.open_file,name='contract_file_open'),
    path('assistant/',assistant_views.index,name='assistant'),
    path('assistant/c/<uuid:conversation>/',assistant_views.index,name='assistant_conversation'),
    path('assistant/turns/<uuid:turn_id>/quote/',assistant_views.to_quote,name='assistant_to_quote'),
    path('assistant/turns/<uuid:turn_id>/status/',assistant_views.status,name='assistant_status'),
    path('assistant/turns/<uuid:turn_id>/cancel/',assistant_views.cancel,name='assistant_cancel'),
    path('assistant/turns/<uuid:turn_id>/retry/',assistant_views.retry,name='assistant_retry'),
    path('assistant/records/<str:record_id>/',assistant_views.record,name='assistant_record'),
    path('assistant/log/',assistant_views.log,name='assistant_log'),
    path('assistant/preferences/',assistant_views.save_preferences,name='assistant_preferences'),
    path('assistant/turns/<uuid:turn_id>/feedback/',assistant_views.feedback,name='assistant_feedback'),
    path('assistant/quality/',assistant_views.quality,name='assistant_quality'),
    path('assistant/quality/<int:feedback_id>/review/',assistant_views.quality_review,name='assistant_quality_review'),
    path('data/upload/',intake_views.upload,name='intake_upload'),
    path('data/pending/',intake_views.pending,name='intake_pending'),
    path('data/pending/auto-confirm/',intake_views.auto_confirm,name='intake_auto_confirm'),
    path('data/pending/contracts/',intake_views.master_batch,name='intake_master_batch'),
    path('business/contracts/<uuid:contract_id>/controls/',framework_control_views.index,name='framework_controls'),
    path('analysis/reports/<uuid:report_id>/',analysis_views.report,name='analysis_report'),
    path('analysis/reports/<uuid:report_id>/ask/',analysis_views.report_ask,name='analysis_report_ask'),
    path('analysis/quotations/<uuid:quote_id>/',analysis_views.quote_assist,name='quote_assist'),
    path('analytics/',analysis_views.analytics,name='cost_analytics'),
    path('analytics/groups/<str:group_id>/',analysis_views.indicator_group,name='cost_indicator_group'),
    path('analytics/settlements/<uuid:draft_id>/prepare/',analysis_views.indicator_prepare,name='indicator_prepare'),
    path('analytics/indicators/<uuid:candidate_id>/',analysis_views.indicator_detail,name='indicator_detail'),
    path('assets/business-selection.js',business_views.selection_javascript,name='business_selection_js'),
    path('business/master-data/',business_views.master_index,name='business_master_index'),
    path('business/master-data/<uuid:candidate_id>/',business_views.master_detail,name='business_master_detail'),
    path('business/master-data/<uuid:candidate_id>/source/<int:index>/',business_views.candidate_source,name='business_candidate_source'),
    path('business/contracts/new/',business_views.authority_new,name='business_authority_new'),
    path('business/contracts/<uuid:contract_id>/',business_views.contract_detail,name='business_contract'),
    path('business/contracts/<uuid:contract_id>/status/',business_views.agreement_state,name='business_agreement_state'),
    path('business/contracts/<uuid:contract_id>/prices/<uuid:source_id>/submit/',business_views.native_submission,name='business_native_submission'),
    path('business/price-batches/<uuid:batch_id>/',business_views.price_batch,name='business_price_batch'),
    path('business/contracts/<uuid:contract_id>/rules/new/',business_views.rule_new,name='business_rule_new'),
    path('business/rules/<uuid:rule_id>/',business_views.rule_detail,name='business_rule'),
    path('business/contracts/<uuid:contract_id>/work-orders/new/',business_views.work_new,name='business_work_new'),
    path('business/contracts/<uuid:contract_id>/repair/new/',repair_views.repair_new,name='business_repair_new'),
    path('business/work-orders/<uuid:work_id>/',business_views.work_detail,name='business_work'),
    path('business/settlements/<uuid:draft_id>/',business_views.settlement_detail,name='business_settlement'),
    path('business/quality/',business_views.quality,name='business_quality'),
    path('account/password/',account_views.change_password,name='change_password'),
    path('system/settings/',integration_admin_views.settings_page,name='integration_settings'),
    path('system/users/',integration_admin_views.users,name='integration_users'),
    path('system/audit/',integration_admin_views.audit,name='integration_audit'),
    path('review-center/',integration_admin_views.reviews,name='integration_reviews'),
    path('review-center/<str:target>/',integration_admin_views.review_group,name='integration_review_group'),
    path('framework/',business_views.framework_list,name='framework_hub'),
    path('framework/simulation/',simulation_views.records,name='simulation_records'),
    path('framework/summary/',summary_views.by_agreement,name='framework_summary'),
    path('framework/agreements/',framework_agreement_views.index,name='framework_agreements'),
    path('framework/agreements/<str:key>/',framework_agreement_views.detail,name='framework_agreement_detail'),
    path('projects/',supplier_integration_views.projects,name='projects'),
    path('suppliers/<uuid:supplier_id>/prices/',supplier_integration_views.prices,name='supplier_prices'),
    path('prices/unified/', unified_price_views.search, name='unified_prices'),
    path('prices/unified/upload/', unified_price_views.upload, name='native_excel_upload'),
    path('prices/unified/<str:kind>/<uuid:item_id>/', unified_price_views.relations, name='unified_price_relations'),
    path('prices/unified/<str:kind>/<uuid:item_id>/sheet/', source_preview_views.preview, name='source_preview'),
    path('prices/unified/<str:kind>/<uuid:item_id>/original/', source_preview_views.download, name='source_download'),
    path('suppliers/<uuid:supplier_id>/',supplier_views.supplier_detail,name='supplier_detail'),
    path('suppliers/contracts/',supplier_views.contracts,name='supplier_contracts'),
    path('suppliers/contracts/<uuid:contract_id>/',supplier_views.contract_detail,name='supplier_contract_detail'),
    path('suppliers/new/<str:kind>/',supplier_views.edit,name='supplier_new'),
    path('suppliers/edit/<str:kind>/<uuid:object_id>/',supplier_views.edit,name='supplier_edit'),
    path('suppliers/import/template/<str:kind>/',supplier_views.download_template,name='supplier_import_template'),
    path('machine-catalog/readiness/',pdf_release_readiness_views.overview,name='pdf_release_readiness'),path('machine-catalog/release-batches/',pdf_release_batches_views.index,name='pdf_release_batches'),path('machine-catalog/release-batches/<uuid:batch_id>/',pdf_release_batches_views.detail,name='pdf_release_batch_detail'),path('machine-catalog/auto-review/',pdf_auto_review_views.overview,name='pdf_auto_review'),path('machine-catalog/auto-review/critical/',pdf_auto_review_views.critical_pages,name='pdf_auto_review_critical'),path('machine-catalog/auto-review/group/<str:group_key>/',pdf_auto_review_views.group_pages,name='pdf_auto_review_group'),path('machine-catalog/contract-groups/',pdf_contract_groups_views.index,name='pdf_contract_groups'),path('machine-catalog/contract-groups/<str:group_key>/propose/',pdf_contract_groups_views.propose_group,name='pdf_contract_group_propose'),path('machine-catalog/contract-groups/<str:group_key>/',pdf_contract_groups_views.detail,name='pdf_contract_group_detail'),path('machine-catalog/',machine_catalog_views.index,name='machine_catalog'),path('machine-catalog/source-pages/',machine_catalog_views.source_pages,name='machine_source_pages'),path('machine-catalog/source/<str:sha>/pdf/',machine_catalog_views.original_source_pdf,name='machine_source_pdf'),path('machine-catalog/source/<str:sha>/controlled-pdf/',machine_catalog_views.controlled_source_pdf,name='machine_controlled_source_pdf'),path('machine-catalog/source/<str:sha>/link-propose/',pdf_source_link_views.propose,name='pdf_source_link_propose'),path('machine-catalog/source/<str:sha>/page/<int:page>/attest/',machine_catalog_views.attest_source_page,name='machine_source_attest'),path('machine-catalog/source/<str:sha>/page/<int:page>/sign/',machine_catalog_views.sign_page_rows,name='machine_source_sign'),path('machine-catalog/source/<str:sha>/page/<int:page>/',machine_catalog_views.source_page,name='machine_source_page'),path('machine-catalog/<str:kind>/<path:record_id>/publish/',pdf_formal_publication_views.publication,name='pdf_formal_publication'),path('machine-catalog/<str:kind>/<path:record_id>/',machine_catalog_views.detail,name='machine_catalog_detail'),
    path('',views.home,name='home'),path('catalog/',views.catalog,name='catalog'),path('login/',views.sign_in,name='login'),
    path('demo/indicators/', demo_views.indicators, name='demo_indicators'),
    path('demo/reference/', demo_views.reference, name='demo_reference'),
    path('demo/reference/report/', demo_views.reference_report, name='demo_report'),
    path('demo/framework/', demo_views.framework, name='demo_framework'),
    path('demo/framework/work-order/', demo_views.work_order, name='demo_work_order'),
    path('demo/framework/preview/', demo_views.preview, name='demo_preview'),
    path('quotations/',quotation_views.index,name='quotations'),
    path('quotations/<uuid:quote_id>/reference-candidates/',quote_integration_views.candidates,name='quote_reference_candidates'),
    path('quotations/<uuid:quote_id>/options/',quote_integration_views.options,name='quote_options'),
    path('quotations/<uuid:quote_id>/export/',quote_integration_views.export,name='quote_export'),
    path('quotations/<uuid:quote_id>/history/',quote_integration_views.history,name='quote_history'),
    path('quotations/<uuid:quote_id>/history/restore/',quote_integration_views.restore_line,name='quote_restore_line'),
    path('quotations/<uuid:quote_id>/import-bill/',quote_integration_views.import_boq,name='quote_import_boq'),
    path('quotations/<uuid:quote_id>/',quotation_views.detail,name='quote_detail'),
    path('quotations/<uuid:quote_id>/add/',quotation_views.add,name='quote_add'),
    path('quotations/<uuid:quote_id>/manual/',quotation_views.manual_line,name='quote_manual_line'),
    path('logout/',views.sign_out,name='logout'),path('documents/<uuid:revision_id>/',views.detail,name='detail'),
    path('evidence/<uuid:evidence_id>/',views.evidence,name='evidence'),
    path('evidence/<uuid:evidence_id>/download/',views.download,name='download'),
    path('evidence/<uuid:evidence_id>/page/',views.page_image,name='page_image'),
    path('evidence/<uuid:evidence_id>/row/',views.row_image,name='row_image'),
    path('associations/change/',views.change,name='change'),path('history/',views.history,name='history'),
    path('history/<uuid:change_id>/undo/',views.undo,name='undo'),path('help/',views.help_page,name='help'),
    path('assets/workbench.css',views.stylesheet,name='stylesheet'),
    path('assets/app.js',views.app_javascript,name='app_js'),
    path('assets/quotation.js',quotation_views.javascript,name='quotation_js'),
    path('assets/fee-calculator.js',quote_integration_views.fee_javascript,name='fee_js'),
    path('assets/file-review.js',file_review_views.javascript,name='file_review_js'),
    path('assets/human-review.js',real_review_views.javascript,name='human_review_js'),
    path('human-review-files/<str:source_id>/',file_review_views.review,name='file_review'),
    path('human-review-files/<str:source_id>/state/',file_review_views.state,name='file_review_state'),
    path('human-review-files/<str:source_id>/exception/save/',file_exception_views.save,name='file_exception_save'),
    path('price-candidates/native-excel/',native_excel_price_views.prices,name='native_excel_prices'),
    path('price-candidates/native-excel/partial/',native_excel_price_views.partial_prices,name='native_excel_partial_prices'),
    path('price-candidates/native-excel/partial/<uuid:item_id>/',native_excel_price_views.partial_detail,name='native_excel_partial_detail'),
    path('price-candidates/native-excel/quality/',native_excel_price_views.quality,name='native_excel_quality'),
    path('price-candidates/native-excel/row/<uuid:item_id>/',native_excel_price_views.price_detail,name='native_excel_price_detail'),
    path('price-candidates/native-excel/source/<uuid:source_id>/',native_excel_price_views.source_detail,name='native_excel_source_detail'),
    path('price-candidates/reorganized-excel/',reorganized_excel_views.index,name='reorganized_excel_catalog'),
    path('price-candidates/reorganized-excel/2025-077/',reorganized_excel_views.pilot_ac,name='reorganized_excel_pilot_ac'),
    path('price-candidates/excel-intake/',excel_price_intake_views.index,name='excel_price_intake'),
    path('price-candidates/excel-intake/<uuid:item_id>/',excel_price_intake_views.detail,name='excel_price_intake_detail'),
    path('price-candidates/pdf-intake/',pdf_price_intake_views.intake,name='pdf_price_intake'),
    path('price-candidates/pdf-intake/<uuid:item_id>/',pdf_price_intake_views.intake_detail,name='pdf_price_intake_detail'),
    path('price-candidates/',price_views.candidates,name='prices'),
    path('price-candidates/<str:candidate_id>/',price_views.candidate_detail,name='price_detail'),
    path('price-candidates/<str:candidate_id>/edit/',draft_views.edit,name='price_edit'),
    path('price-candidates/<str:candidate_id>/history/',draft_views.history,name='price_history'),
    path('price-candidates/<str:candidate_id>/human-review/',real_review_views.review,name='real_review'),
    path('contracts/',authority_views.index,name='authorities'),
    path('contracts/<uuid:version_id>/',authority_views.detail,name='authority_detail'),
    path('contracts/<uuid:version_id>/review/',authority_views.review,name='authority_review'),
    path('price-candidates/<str:candidate_id>/submit/',workflow_views.submit,name='price_submit'),
    path('historical-cases/',history_query_views.index,name='historical_cases'),
    path('human-review-batch/',batch_views.index,name='review_batch'),
    path('human-review-batch/report/',batch_views.report,name='review_batch_report'),
    path('price-review/',workflow_views.index,name='price_reviews'),
    path('price-review/<uuid:price_id>/',workflow_views.detail,name='price_review')]
