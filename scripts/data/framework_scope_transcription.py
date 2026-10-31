"""Visual scope summaries for review. Not exact full text or approved matching rules."""
from pathlib import Path
import json

ROOT=Path(__file__).resolve().parents[2]
scopes={}
def add(code,name,spec='',note=''):
    assert code not in scopes
    scopes[code]={'name_candidate':name,'specification_candidate':spec,'scope_note_candidate':note}
def group(start,name,dns,connection='',note='',prefix='3'):
    for offset,dn in enumerate(dns):add(f'{prefix}.{start+offset}',name,f'DN{dn}; {connection}'.strip('; '),note)

for n,name,spec in [
 (1,'吊顶拆除','纸面石膏板、矿棉板；金属龙骨'),(2,'吊顶拆除','吸音板；金属龙骨'),
 (3,'吊顶拆除','格栅；金属龙骨'),(4,'吊顶恢复','纸面石膏板、矿棉板；金属龙骨；面层做法与原有吊顶保持一致'),
 (5,'吊顶恢复','吸音板利旧；金属龙骨'),(6,'吊顶恢复','更换新吸音板；金属龙骨'),
 (7,'吊顶恢复','格栅利旧；金属龙骨'),(8,'吊顶恢复','更换格栅；金属龙骨'),
 (9,'天棚开检查口、洞口','铝合金检修口供应及安装；400×400mm')]:add(f'1.{n}',name,spec)
group(1,'原旧螺纹阀门拆除',[15,20,25,32,40],note='不区分阀门形式，综合考虑报价',prefix='2')
group(6,'原旧法兰阀门拆除',[50,65,80,70,80,100,125,150,200,250,300],note='不区分阀门形式；2.9原表似DN70，不纠正为常见规格',prefix='2')
group(17,'原旧管道拆除',[15,20,25,32,40,50,65,80,100,125,150,200,250,300],connection='钢管',note='不区分连接方式；含管件、管道泄水及相应支架拆除',prefix='2')
group(31,'原旧管道拆除',[32,40,50,75,100,150],connection='塑料管',note='不区分连接方式；含管件、管道泄水及相应支架拆除',prefix='2')
for n,dn in [(37,50),(38,125),(39,300)]:add(f'2.{n}','管道保温拆除',f'≤DN{dn}；含阀门保温、渣土消纳及外运','包含保温层拆除；范围重叠须确认分档')
add('3.1','冷站水系统更换水锤止回阀','含拆除、供应及安装','备注提及DN250消音缓闭型及全主材/辅材等一切所需')
group(2,'手柄蝶阀',[50,65,80,100,125,150,200,250,300,350,400],connection='法兰连接',note='原文阀型首字及备注合并单元格边界待逐字复核；国标、法兰另列项')
add('3.13','手柄蝶阀','DN50；法兰连接','原表本行仍为手柄型，不能按后续组自动改为涡轮型')
group(14,'涡轮蝶阀',[65,80,100,125,150,200,250,300,350,400],connection='法兰连接',note='包含阀门供应安装；国标、法兰另列项；合并备注边界待核')
group(24,'闸阀',[65,80,100,125,150,200,250,300,350,400],connection='法兰连接',note='阀门供应安装；国标、法兰另列项；合并备注边界待核')
group(34,'铜截止阀',[15,20,25,32,40,50],connection='螺纹连接')
group(40,'铜闸阀',[15,20,25,32,40,50],connection='螺纹连接')
group(46,'PP-R管',[50,40,32,25,20],note='含主材、管件、支架、辅材等一切所需；合并备注适用边界待核')
group(51,'PP-R截止阀',[50,40,32,25,20],note='合并备注边界待核')
group(56,'PP-R双活接球阀',[50,40,32,25,20],note='合并备注边界待核')
group(61,'粘接UPVC管',[200,150,125,100,75,'50以内'],note='除新增管道外，维修更换配件等一切所需；合并备注边界待核')
group(67,'新增、维修更换铸铁管',[200,150,100,80,50],note='原表以Φ标规格；含管件、弯头、三通、支架、堵头、抱箍等一切所需')
group(72,'排水铸铁三通更换',[50,75,100,125,150,200,250],note='单独更换管件时适用；包含旧管件拆除及更换新管件全部费用')
group(79,'排水铸铁弯头更换',[50,75,100,125,150,200,250],note='单独更换管件时适用；包含旧管件拆除及更换新管件全部费用')
group(86,'排水铸铁变径更换',[50,75,100,125,150,200,250],note='规格按最大管径；单独更换管件时适用，含旧管件拆除及更换')
group(93,'排水铸铁检查口更换',[75,100,125,150,200,250],note='单独更换管件时适用；包含旧管件拆除及更换新管件全部费用')
add('3.99','沟槽式法兰安装','DN200','除新增管道外，维修更换配件等一切所需')
group(101,'沟槽式法兰安装',[150,125,100,80,65,50],note='除新增管道外，维修更换配件等一切所需')
for start,name in [(107,'沟槽式三通安装'),(109,'沟槽式变径三通安装'),(111,'沟槽式弯头安装'),(113,'沟槽式变径弯头安装')]:
    add(f'3.{start}',name,'DN200至100MM','原文为范围，具体口径组合须询问；除新增管道外维修更换配件等一切所需')
    add(f'3.{start+1}',name,'DN80–50MM','原文为范围，具体口径组合须询问；除新增管道外维修更换配件等一切所需')
group(115,'沟槽式镀锌钢管安装',[200,150,125,100,80,65,50],note='含管件、弯头、三通、支架、堵头、抱箍等一切所需')
group(122,'镀锌钢管',[15,20,25,32,40,50,65,80,100,125,150],connection='螺纹连接',note='含管件、弯头、三通、支架、堵头、抱箍等；技术要求DN50及以上焊接存在适用冲突，不能直接等价')
group(133,'无缝钢管',[32,40,50,65,80,100,125,150,250,300,325,350,400],connection='焊接',note='厚度须符合规范、招标文件、甲方及验收要求；含管件/支架等；原表未列DN200，不生成补行')
for n,name,spec in [(146,'墙面开孔','砖墙；孔径120以内'),(147,'墙面开孔','混凝土墙300mm以下；孔径101以下'),(148,'地面开孔','直径100以下'),(149,'地面开孔','直径100以上'),(150,'楼板开洞','按面积'),(151,'楼板封堵','楼板承重350kg/m²；包含钢筋、混凝土、地面装饰修复等')]:
    add(f'3.{n}',name,spec,'包含对应墙/地面装饰修复；单位见价表；146/147原文尺寸表达须复核')
group(152,'法兰供应及安装',[50,65,80,100,125,150,200,250,300],connection='焊接',note='包含螺栓等完成本项工作全部内容')
group(161,'法兰供应及安装',[50,65,80,100,125,150,200],connection='螺纹连接',note='包含螺栓等完成本项工作全部内容')
add('3.168','钢管打磨除锈','除锈方式综合现场情况报价','须满足招标文件、甲方及相应验收要求')
for n,name,layer in [(169,'管道刷防锈漆','第一遍'),(170,'管道刷防锈漆','第二遍'),(171,'管道刷氟碳漆','第一遍'),(172,'管道刷氟碳漆','第二遍')]:add(f'3.{n}',name,layer,'颜色及品牌满足招标文件、甲方及相应验收要求')
for start,name in [(173,'管道橡塑保温'),(176,'管道防结露橡塑保温'),(179,'管道玻璃棉保温')]:
    for offset,dn in enumerate([50,125,300]):add(f'3.{start+offset}',name,f'≤DN{dn}；含阀门保温及其他附属内容（原文逐字待复核）','不区分保温厚度，以立方米报价；各≤口径范围重叠须确认')
add('3.182','管道电伴热','','含主材、支架、辅材等一切所需；含电伴热盘')
add('3.183','电伴热控制器','含温控传感器','含主材、辅材等一切所需')
add('3.184','玻璃丝布及防火涂料','','含主材、辅材等一切所需')
for n,spec in [(185,'10m以内'),(186,'10m–100m以内'),(187,'100m以外')]:add(f'3.{n}','管道打压试验',spec,'按项；10m边界重叠应确认，不擅改区间')
add('3.188','计日工','备注9小时','报价说明8小时与此处冲突；禁止正式工时折算')

facts=json.loads((ROOT/'data/gold/framework-086/price-facts.json').read_text(encoding='utf8'))
assert set(scopes)=={f['code'] for f in facts},(set(scopes)^{f['code'] for f in facts})
rows=[]
for f in facts:
    rows.append({'fact_id':f['fact_id'],'code':f['code'],'page':f['page'],**scopes[f['code']],
        'unit_candidate':f['unit_raw'],'unit_price_candidate':f['unit_price_raw'],
        'evidence':{**f['evidence'],'locator':f"PDF p{f['page']} 子目{f['code']} 项目名称/规格/单位/价格/备注列；摘要，非全文抄录"},'related_scan':f['related_scan'],
        'image':f"tmp/gold/ocr-images/F3529-p{f['page']:02}.png",
        'page_ocr':f"tmp/gold/ocr/F3529-p{f['page']:02}.json",
        'transcription_kind':'visual_scope_summary; not_full_verbatim_original',
        'full_description_component_and_note_reconciliation':'pending',
        'reviewer_1':None,'reviewer_2':None,'business_approved':False,'publishable':False})
out=ROOT/'data/gold/framework-086/supplement-02/scope-candidates.json'
if out.exists():
    prior=json.loads(out.read_text(encoding='utf8'))
    if any(r.get('business_approved') or r.get('reviewer_1') or r.get('reviewer_2') for r in prior):
        raise ValueError('Human-reviewed scope candidates require a new version; refusing overwrite')
out.parent.mkdir(parents=True,exist_ok=True)
out.write_text(json.dumps(rows,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
print(f'{len(rows)} scope candidates; all publication disabled')
