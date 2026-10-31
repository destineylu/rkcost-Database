"""Explicit role choices only; never grants accounts during migration or startup."""
READ=['core.view_nativeexcelpricecandidate','core.view_nativeexcelpartialpriceevidence','core.view_excelpriceintake','core.view_machinepriceintake']
ROLES={
    'master':('主数据审核员',['suppliers.review_business_master','suppliers.view_businessmastercandidate','suppliers.view_supplier']),
    'coordinator':('合同与工单经办人',READ+['suppliers.view_supplier','core.view_business_settlement','core.confirm_contract_authority','core.add_catalogchange','core.confirm_catalog_link','core.add_pricedraftrevision','core.confirm_framework_terms','core.submit_work_order']),
    'source_manager':('业务原件登记及授权管理员',['suppliers.view_supplier','core.manage_business_sources','core.add_catalogchange','core.confirm_catalog_link']),
    'price_reviewer':('价格独立审核员',READ+['suppliers.view_supplier','core.view_business_settlement','core.add_reviewdecision']),
    'price_publisher':('价格独立发布人',READ+['suppliers.view_supplier','core.view_business_settlement','core.publish_price']),
    'rule_confirmer':('协议规则独立确认人',['suppliers.view_supplier','core.view_business_settlement','core.confirm_framework_terms']),
    'quantity':('工程量审核员',['suppliers.view_supplier','core.view_business_settlement','core.review_work_quantity']),
    'settlement_reviewer':('结算复核员',['suppliers.view_supplier','core.view_business_settlement','core.review_settlement']),
    'settlement_approver':('结算审批人',['suppliers.view_supplier','core.view_business_settlement','core.approve_settlement']),
    'cost_analyst':('造价分析员',READ+['suppliers.view_supplier','core.view_business_settlement']),
    'indicator_preparer':('结算指标编制人',['suppliers.view_supplier','core.view_business_settlement','core.prepare_cost_indicator']),
    'indicator_confirmer':('结算指标独立确认人',['suppliers.view_supplier','core.view_business_settlement','core.confirm_cost_indicator'])}
