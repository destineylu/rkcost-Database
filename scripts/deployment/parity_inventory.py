"""Enumerate every named route with source evidence; route existence is not a PASS."""
import argparse
import ast
import csv
import hashlib
import json
from pathlib import Path

def module(route):
    if route.startswith(('file-library','data/','contract-search','business/master','human-review','contracts/')):
        return '资料中心'
    if route.startswith(('assistant','analysis','analytics','prices','price-candidates','catalog','documents','evidence','machine-catalog')):
        return '查价与分析'
    if route.startswith(('quotations',)):
        return '工程报价'
    if route.startswith(('business','framework','review-center','price-review')):
        return '框架协议结算'
    if route.startswith(('suppliers','projects')):
        return '供应商看板'
    if route.startswith(('system','ops','help','history','account')):
        return '系统管理'
    return '工作台'

def routes(root):
    result={}
    for path in [root/'backend/workbench/urls.py', root/'backend/urls_web.py']:
        tree=ast.parse(path.read_text(encoding='utf-8-sig'))
        for node in ast.walk(tree):
            if not isinstance(node,ast.Call) or not isinstance(node.func,ast.Name) or node.func.id!='path' or len(node.args)<2:
                continue
            names=[k.value.value for k in node.keywords if k.arg=='name' and isinstance(k.value,ast.Constant)]
            if not names or not isinstance(node.args[0],ast.Constant):
                continue
            result[names[0]]={'route':node.args[0].value,'callback':ast.unparse(node.args[1]),'source':path.relative_to(root).as_posix()+':'+str(node.lineno)}
    return result

def main():
    p=argparse.ArgumentParser();p.add_argument('windows');p.add_argument('nas');p.add_argument('output')
    args=p.parse_args();win,nas=Path(args.windows),Path(args.nas);out=Path(args.output);out.mkdir(parents=True,exist_ok=True)
    a,b=routes(win),routes(nas)
    with (out/'routes.csv').open('w',encoding='utf-8-sig',newline='') as f:
        writer=csv.DictWriter(f,fieldnames=['module','name','route','windows_callback','nas_declared_callback','same_declaration','code_evidence','status','note']);writer.writeheader()
        for name in sorted(a.keys()|b.keys()):
            old,new=a.get(name,{}),b.get(name,{})
            writer.writerow({'module':module(new.get('route',old.get('route',''))),'name':name,'route':new.get('route',old.get('route','')),
                'windows_callback':old.get('callback'),'nas_declared_callback':new.get('callback'),
                'same_declaration':old.get('callback')==new.get('callback'),'code_evidence':new.get('source',old.get('source')),
                'status':'UNVERIFIED','note':'声明相同不证明中间件分派、权限、写入或导出等价；详见业务功能清单与动态证据'})
    changes=[]
    for path in sorted((win/'backend').rglob('*')):
        if not path.is_file() or path.suffix not in ('.py','.html','.js','.css'):
            continue
        rel=path.relative_to(win);target=nas/rel
        if not target.exists() or path.read_text(encoding='utf-8-sig')!=target.read_text(encoding='utf-8-sig'):
            changes.append({'path':rel.as_posix(),'nas_exists':target.exists()})
    (out/'source-comparison.json').write_text(json.dumps({'windows_routes':len(a),'nas_routes':len(b),'added':sorted(b.keys()-a.keys()),'removed':sorted(a.keys()-b.keys()),
        'changed_declared_callbacks':[n for n in a.keys()&b.keys() if a[n]['callback']!=b[n]['callback']],
        'changed_windows_backend_files':changes},ensure_ascii=False,indent=2))
    w=json.loads((out/'windows-database.json').read_text());n=json.loads((out/'nas-live-database.json').read_text())
    differences={k:{'windows':w['tables'].get(k),'nas':n['tables'].get(k)} for k in w['tables'].keys()|n['tables'].keys() if w['tables'].get(k)!=n['tables'].get(k)}
    (out/'database-differences.json').write_text(json.dumps({'windows_integrity':w['quick_check'],'nas_integrity':n['quick_check'],'differences':differences,
        'identical_tables':sum(w['tables'].get(k)==n['tables'].get(k) for k in w['tables'].keys()&n['tables'].keys())},ensure_ascii=False,indent=2))
    print(json.dumps({'windows_routes':len(a),'nas_routes':len(b),'backend_differences':len(changes),'database_differences':list(differences)},ensure_ascii=False))

if __name__=='__main__':main()
