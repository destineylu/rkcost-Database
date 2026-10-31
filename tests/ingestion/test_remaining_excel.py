import tempfile,hashlib
from pathlib import Path
from types import SimpleNamespace
from django.test import TestCase,override_settings
from scripts.ingest_native_reorganized_excel import load_workbook
from openpyxl import Workbook
from backend.ingestion.native_excel_integration import parse_workbook,headers

class RemainingExcelTests(TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.path=Path(self.tmp.name)/'synthetic.xlsx'
        self.source=SimpleNamespace(building_hint='UNKNOWN',document_stage_candidate='OTHER')

    def parse(self):return parse_workbook(self.path,self.source,allow_summary_unit_rates=True,force_review_evidence=True)

    def test_explicit_annual_unit_prices_in_summary_are_only_review_evidence(self):
        w=Workbook();s=w.active;s.title='维保汇总';s.append(['序号','维保项目','一年维保单价（元）','单位','工程量','含税总价（元）']);s.append([1,'模拟楼控系统',100,'年',2,200]);s.append(['合计','','','','',200]);w.save(self.path)
        full,partial,_=self.parse();self.assertEqual(full,[]);self.assertEqual(len(partial),1)
        self.assertEqual(partial[0]['unit_price_raw'],'100');self.assertEqual(partial[0]['unit_raw'],'年')
        self.assertEqual(partial[0]['evidence_kind'],'EXPLICIT_RATE_CONTEXT_REVIEW')

    def test_material_tax_columns_keep_separate_context_without_fabricated_unit(self):
        w=Workbook();s=w.active;s.append(['名称','面料成份','不含税单价（元）/件','税率','含税单价（元）/件']);s.append(['模拟上衣','合成面料',100,.13,113]);w.save(self.path)
        full,partial,_=self.parse();self.assertFalse(full);self.assertEqual(len(partial),2)
        self.assertEqual({r['unit_price_raw'] for r in partial},{'100','113'})
        self.assertTrue(all(r['unit_raw']=='' for r in partial));self.assertTrue(all(r['quantity_raw']=='' for r in partial))

    def test_preferred_project_name_and_work_description_do_not_cancel_table(self):
        w=Workbook();s=w.active;s.append(['项目名称','工作内容','单位','数量','含税综合单价（元/m）','合价']);s.append(['模拟管道','合成做法','m',2,15,30]);w.save(self.path)
        full,partial,_=self.parse();self.assertFalse(full);self.assertEqual(len(partial),1);self.assertEqual(partial[0]['item_name'],'模拟管道')

    def test_analysis_sheets_are_not_relabelled_as_contract_unit_prices(self):
        w=Workbook();s=w.active;s.title='综合单价分析';s.append(['项目名称','单位','数量','材料单价','合价']);s.append(['模拟材料','kg',2,15,30]);w.save(self.path)
        full,partial,_=self.parse();self.assertFalse(full);self.assertFalse(partial)

    def test_physical_merged_name_header_resolves_sequence_and_preserves_evidence(self):
        w=Workbook();s=w.active;s.append(['维保项目',None,'单位','数量','单价','合价']);s.merge_cells('A1:B1');s.append(['2.1','模拟冷机','台',2,50,100]);w.save(self.path)
        _,rows,_=self.parse();self.assertEqual(len(rows),1);self.assertEqual(rows[0]['item_name'],'模拟冷机')
        self.assertEqual(rows[0]['source_columns']['name'],2);self.assertEqual(rows[0]['source_columns']['name_header_merge']['original_sequence'],'2.1')

    def test_sequence_without_physical_merge_is_not_an_item_name(self):
        w=Workbook();s=w.active;s.append(['维保项目',None,'单价']);s.append(['2.1','不允许猜测相邻名称',50]);w.save(self.path)
        self.assertEqual(self.parse()[1],[])

    def test_conflicting_unit_and_quantity_are_not_silently_swapped(self):
        w=Workbook();s=w.active;s.append(['项目名称','数量','单位','单价','合价']);s.append(['模拟设备','项',1,50,50]);w.save(self.path)
        _,rows,_=self.parse();self.assertEqual(rows[0]['unit_raw'],'');self.assertEqual(rows[0]['quantity_raw'],'项')
        self.assertEqual(rows[0]['source_columns']['unit_column_conflict']['raw_unit_cell'],'1')

    def test_component_rates_keep_distinct_source_labels_and_device_is_a_data_name(self):
        w=Workbook();s=w.active;s.append(['项目名称','单位','材料单价','安装单价','合计单价']);s.append(['设备','台',100,20,120]);w.save(self.path)
        _,rows,_=self.parse();self.assertEqual(len(rows),3)
        self.assertEqual(len({r['specification'] for r in rows}),3)
        self.assertTrue(all(r['item_name']=='设备' for r in rows))

    def test_parallel_review_columns_keep_own_quantity_unit_and_parent_heading(self):
        w=Workbook();s=w.active;s.append(['项目名称','报审',None,None,None,'审定',None,None,None]);s.merge_cells('B1:E1');s.merge_cells('F1:I1')
        s.append([None,'数量','单位','单价','合价','数量','单位','单价','合价']);s.append(['模拟拆除',2,'台',100,200,3,'项',90,270]);w.save(self.path)
        _,rows,_=self.parse();self.assertEqual(len(rows),2)
        self.assertEqual([(r['quantity_raw'],r['unit_raw'],r['unit_price_raw']) for r in rows],[('2','台','100'),('3','项','90')])
        self.assertIn('报审',rows[0]['rate_header']);self.assertIn('审定',rows[1]['rate_header'])

    def test_annual_management_percentage_is_not_a_unit_price(self):
        w=Workbook();s=w.active;s.append(['服务内容','费用/年']);s.append(['维保服务费',100]);s.append(['管理费',.1]);s.append(['利润',.1]);w.save(self.path)
        _,rows,_=self.parse();self.assertEqual([r['item_name'] for r in rows],['维保服务费'])
