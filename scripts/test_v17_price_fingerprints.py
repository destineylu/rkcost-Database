"""V17 exact-value fingerprint regressions, no production mutations."""
import unittest,sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from scripts import v17_group_source_candidate_fingerprints as f

class TestPriceFingerprints(unittest.TestCase):
    def test_decimal_representation_not_duplicate_observation(self):
        a=f.key("不锈钢井盖采购","个","18","2315.25","41674.50")
        b=f.key("不锈钢井盖采购","个","18.00","2,315.250","41,674.5")
        self.assertEqual(a,b)
        self.assertEqual(f.id_for(a),f.id_for(b))
    def test_unit_not_changed_semantically(self):
        a=f.key("消防钢管","m²","1","10","10")
        b=f.key("消防钢管","㎡","1.0","10.00","10.0")
        self.assertEqual(a,b)
        self.assertNotEqual(a,f.key("消防钢管","m","1","10","10"))
    def test_item_variation_not_forced_duplicate(self):
        self.assertNotEqual(f.key("喷淋管道","m","1","20","20"),
                            f.key("空调管道","m","1","20","20"))
    def test_same_amount_different_unit_price_not_collapsed(self):
        self.assertNotEqual(f.key("风机","台","2","100","200"),
                            f.key("风机","台","1","200","200"))
    def test_blank_or_invalid_numeric_abstains(self):
        self.assertIsNone(f.key("风机","台","2","","200"))
        self.assertIsNone(f.key("","台","2","100","200"))
        self.assertIsNone(f.key("风机","台","2","NaN","200"))
if __name__=="__main__":unittest.main()
