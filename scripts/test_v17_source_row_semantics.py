"""Synthetic regressions for isolated V17 geometry binding; no Registry writes."""
import unittest,sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from scripts import v17_source_row_semantics as m

class TestV17(unittest.TestCase):
    def tok(self,text,x,y,idx,score=.99):
        return dict(text=text,x=x,y=y,box=[x-12,y-9,x+12,y+9],
                    confidence=score,index=idx)
    def row(self,y=581.5,xq=667):
        return dict(row_y=str(y),numeric_box_json='{"quantity":['+str(xq-18)+','+
           str(y-8)+','+str(xq+18)+','+str(y+8)+'],"unit_price":['+
           str(xq+70)+','+str(y-8)+','+str(xq+110)+','+str(y+8)+
           '],"amount":['+str(xq+140)+','+str(y-8)+','+str(xq+200)+','+str(y+8)+']}')

    def test_split_name_not_specification(self):
        row=self.row()
        toks=[
          self.tok("不锈钢井盖采",329,569,0),
          self.tok("购",286,587,1),
          self.tok("部做加强筋，规格",462,570,2),
          self.tok("为800*800*80*5厚",462,588,3),
          self.tok("个",584,581,4)]
        res=m.context_bind(row,toks)
        self.assertEqual(res["name"],"不锈钢井盖采购")
        self.assertEqual(res["unit"],"个")
    def test_name_above_quantity_by_23px(self):
        row=self.row(693,763)
        ts=[
            self.tok("新风机组",262,670,0),
            self.tok("风量：6000m3/h，冷",583,680,1),
            self.tok("台",710,686,2),
            self.tok("39G0912",426,676,3)]
        z=m.context_bind(row,ts)
        self.assertEqual(z["name"],"新风机组")
        self.assertEqual(z["unit"],"台")
    def test_name_not_parenthetic_specs(self):
        row=self.row(1082,674.5)
        ts=[self.tok("系统压力试验",330,1083,0),
            self.tok("（气压、水压）",454,1083,1),
            self.tok("项",590,1082,2)]
        z=m.context_bind(row,ts)
        self.assertEqual(z["name"],"系统压力试验")
        self.assertEqual(z["unit"],"项")
    def test_v14_row_y_fallback(self):
        row=self.row(972.5,653)
        row["row_y"]=""
        self.assertEqual(m.get_row_y(row),972.5)
    def test_name_hint_cross_evidence(self):
        self.assertEqual(m.name_hint_consistency("不锈钢井盖采购","不锈钢井盖采")[0],
                         "NAME_HINT_INDEPENDENTLY_CONSISTENT")
        self.assertEqual(m.name_hint_consistency("行考虑","石材台阶铺")[0],
                         "GEOMETRIC_NAME_AND_NEARBY_HINT_DIFFER")
        self.assertEqual(m.name_hint_consistency("门拆除","名称待原图确认")[0],
                         "HINT_MISSING_OR_TOO_SHORT")
    def test_page_clusters_detect_alternative_price_columns(self):
        q=self.row()
        example=dict(source_sha256="a"*64,source_id="F9999",page="8",
                     row_y="581.5",numeric_bbox_json=q["numeric_box_json"],
                     context_name_proposal="测试安装",source_pdf_path="example.pdf")
        rows=[dict(example,quantity="8",unit_price="100",printed_amount="800"),
              dict(example,quantity="8",unit_price="105",printed_amount="840",row_y="584"),
              dict(example,quantity="8",unit_price="12",printed_amount="96",row_y="623")]
        groups=m.page_clusters(rows)
        self.assertEqual(len(groups),1)
        self.assertEqual(rows[0]["same_source_row_cluster_id"],rows[1]["same_source_row_cluster_id"])
        self.assertNotEqual(rows[1]["same_source_row_cluster_id"],rows[2]["same_source_row_cluster_id"])
        self.assertEqual(rows[0]["same_row_price_column_candidate_count"],2)
    def test_no_invalid_empty_ocr_evidence(self):
        r=self.row()
        got=m.context_bind(r,[])
        self.assertEqual(got["status"],"NAME_AND_UNIT_NOT_LINKED")
        self.assertEqual(got["name"],"")
        self.assertEqual(got["unit"],"")
if __name__=="__main__":unittest.main()
