"""Report sections shared by the analysis page and its Excel export, so both show the same thing."""

def case_sections(rows):
    """Report rows grouped by work step, keeping main, more and accessory cases apart."""
    sections=[];by_label={}
    for row in rows:
        label=row.get('work_item') or ''
        if label not in by_label:
            by_label[label]={'label':label,'main':[],'more':[],'accessory':[]};sections.append(by_label[label])
        by_label[label][row.get('case_role') if row.get('case_role') in ('more','accessory') else 'main'].append(row)
    from backend.analysis.work_steps import project_folder
    for row in rows:row['project_folder']=project_folder(row)
    for section in sections:section['summary']=step_summary(section) if section['label'] and section['label']!='其他相关案例' else None
    return sections

def step_summary(section):
    """Observed per-㎡ prices for one work step. Only area-priced cases without a cited difference
    count; different contracts with unconfirmed tax and scope are observations, not a fair price."""
    from decimal import Decimal,InvalidOperation
    from backend.analysis.work_steps import is_area_unit
    clean=[];flagged=0
    for row in section['main']+section['more']:
        if not is_area_unit(row.get('unit_value')):continue
        if row.get('scope_notes'):flagged+=1;continue
        try:clean.append((Decimal(str(row['rate'])),row))
        except (InvalidOperation,KeyError):continue
    clean.sort(key=lambda x:x[0]);values=[v for v,_ in clean];n=len(values)
    summary={'count':n,'flagged':flagged,'projects':len({r.get('project_folder') for _,r in clean}),'sufficient':n>=3,
             'cases':[r for _,r in clean]}
    if n:
        q=lambda v:format(v.quantize(Decimal('0.01')),'f')
        summary.update(low=q(values[0]),high=q(values[-1]),median=q((values[n//2]+values[(n-1)//2])/2),
                       low_item=clean[0][1].get('item'),high_item=clean[-1][1].get('item'))
        middle=(values[n//2]+values[(n-1)//2])/2
        # Same rule as the strict groups: beyond twice or under half the median needs checking.
        summary['outliers']=[q(v) for v in values if n>=3 and (v>middle*2 or v<middle/2)]
        # The warning travels with the case itself, not only with the summary line.
        for value,row in clean:
            if n>=3 and middle and (value>middle*2 or value<middle/2):
                row['outlier_note']=f"离群值：约为本工序中位数{q(middle)}元/㎡的{(value/middle).quantize(Decimal('0.1'))}倍，请先核对原表特征描述与范围"
        summary['median_value']=q(middle)
    return summary
