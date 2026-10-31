"""Small deterministic association candidates, not legal identity decisions."""
from pathlib import PurePosixPath
from .identity import compare_identities,normalized

VERSION='T09-proposals-v4'


def relation_kind(source,root,*,allow_summary_only=True):
    if source['source_id']==root['source_id'] and source['extension']=='.pdf':return 'archived_contract_package'
    name=PurePosixPath(source['path'].replace('\\','/')).name
    if '技术要求' in name:return 'technical_requirement'
    if '报价说明' in name:return 'pricing_explanation'
    if source['extension'] in ['.doc','.docx']:return 'contract_text'
    if source['extension']=='.pdf':return 'quote_attachment'
    if source['extension'] in ['.xlsx','.xlsm','.xls']:
        if allow_summary_only and not any(n.startswith('4.7') for n in source.get('worksheets',[])) and any(n.startswith(('4.4','4.5','4.6')) for n in source.get('worksheets',[])):
            return 'summary_attachment'
        return 'summary_attachment' if any(n.startswith('4.4') for n in source.get('worksheets',[])) else 'boq_detail'
    return 'unclassified'


def propose(source,roots,*,compare_excel_title_as_project=False,policy_version=None):
    # v1 replay exists only for the frozen engineering packet. New proposals
    # treat an Excel 工程名称 as a unit-engineering label, not contract identity.
    rule_version=policy_version or ('T09-proposals-v1' if compare_excel_title_as_project else VERSION)
    if rule_version not in ['T09-proposals-v1','T09-proposals-v2','T09-proposals-v3',VERSION]:raise ValueError('Unsupported proposal version')
    multiplicity=rule_version in ['T09-proposals-v3',VERSION]
    choices=[]
    for root in roots:
        unit_title=source['extension'] in ['.xlsx','.xlsm','.xls'] and not compare_excel_title_as_project
        observations=[o for o in source['observations'] if o['field']!='project_title'] if unit_title else source['observations']
        comparison=compare_identities(observations,root['observations'],check_multiplicity=multiplicity)
        reasons=list(comparison['reasons']);conflicts=list(comparison['conflicts'])
        title_differs=unit_title and 'project_title_differs' in compare_identities(source['observations'],root['observations'],check_multiplicity=multiplicity)['conflicts']
        path=source['path'].replace('\\','/').casefold()
        in_package=any(path.startswith(p.rstrip('/').casefold()+'/') for p in root['package_directories'])
        if source['source_id']==root['source_id']:reasons.append('representative_source_of_case_candidate')
        if in_package:reasons.append('same_business_package_directory_weak')
        rank=(3 if 'explicit_contract_number_agrees' in reasons else 2 if 'explicit_project_title_agrees' in reasons else
              1 if in_package or source['source_id']==root['source_id'] else 0)
        if title_differs:reasons.append('spreadsheet_title_is_unit_engineering_label')
        if rank:choices.append((rank,root,reasons,conflicts,title_differs))
    if not choices:return {'cluster_key':None,'contract_id':None,'state':'unknown','relation_kind':'unclassified',
        'reasoning':{'rule_version':rule_version,'reasons':['no_supported_case_candidate'],'blockers':['outside_current_case_scope'],
            'authority_confirmed':False,'formal_probability':None}}
    best=max(c[0] for c in choices);best_choices=[c for c in choices if c[0]==best]
    if len(best_choices)!=1:
        return {'cluster_key':None,'contract_id':None,'state':'unknown','relation_kind':'unclassified',
            'reasoning':{'rule_version':rule_version,'reasons':['multiple_possible_case_candidates'],'candidate_count':len(best_choices),
                'blockers':['ambiguous_case_identity'],'authority_confirmed':False,'formal_probability':None}}
    _,root,reasons,conflicts,title_differs=best_choices[0]
    kind=relation_kind(source,root,allow_summary_only=rule_version==VERSION)
    # Identity disagreement remains visible even if a directory or contract number agrees.
    blockers=list(conflicts)
    if title_differs:blockers.append('title_granularity_requires_review')
    if source['extension']=='.doc':blockers.append('legacy_doc_body_not_parsed')
    blockers.append('document_version_binding_requires_human_review')
    return {'cluster_key':root['cluster_key'],'contract_id':root['contract_id'],
        'state':'conflicted' if conflicts or source['extension']=='.doc' else 'candidate','relation_kind':kind,
        'reasoning':{'rule_version':rule_version,'reasons':reasons,'blockers':blockers,'authority_confirmed':False,
            'formal_probability':None,'document_representation_equivalence':'not_confirmed',
            'no_chronology_from_mtime':True}}
