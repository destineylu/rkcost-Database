import json
import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "demo-excel-expansion"


def test_expansion_build_is_read_only_and_complete():
    result = subprocess.run([sys.executable, str(ROOT / "scripts" / "build_demo_data_expansion.py")], cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace")
    assert result.returncode == 0, result.stderr
    stats = json.loads(result.stdout)
    assert stats["excel_records"] == 4282
    assert stats["deduplicated_records"] == 4282
    assert stats["cross_batch_location_overlap_records"] >= 43
    assert stats["zero_unit_price_review"] == 5
    assert stats["display_rounding_records"] == 1423
    assert stats["sample_source_files"] == 15
    assert stats["sample_human_reviewed"] == 0
    payload = (OUT / "data.js").read_text(encoding="utf-8")
    samples = json.loads(payload.split("window.DEMO_SAMPLES=", 1)[1].split(";window.DEMO_STATS=", 1)[0])
    assert len(samples) == len({item["source_id"] for item in samples}) == 15
    assert all(item["human_review_status"] == "NOT_REVIEWED" for item in samples)
    assert stats["pipeline_status"] == "IN_PROGRESS"
    assert stats["review_status"] == "EXTRACTED_UNREVIEWED"
    assert stats["formal_writes"] == 0
    assert stats["human_confirmed"] == 0
    assert stats["feature_recovered_records"] < 4035
    assert stats["feature_missing_records"] > 247
    assert stats["item_code_recovered_records"] > 0
    assert (OUT / "data.js").exists()


def test_static_demo_has_required_workflows():
    html = (OUT / "index.html").read_text(encoding="utf-8")
    for marker in ("搜索候选子目", "加入清单", "删除", "保存草稿", "导出演示 CSV", "EXTRACTED_UNREVIEWED", "localStorage", "专业", "来源项目", "ZERO_UNIT_PRICE_REVIEW", "historical_quantity", "demo_line_amount", "item_feature_raw", "feature_source_locator", "项目特征待核对"):
        assert marker in html


def test_static_demo_has_complete_base_and_quote_css():
    html = (OUT / "index.html").read_text(encoding="utf-8")
    css = html.split("</style>", 1)[0]
    for marker in (
        ":root", "body{", ".top{", ".notice{", ".layout{", ".panel{",
        ".controls{", ".results{", ".row{", ".meta{", ".tag{",
        ".row .price{", ".actions{", ".statgrid{", ".stat{",
        ".quote-table-wrap{overflow-x:auto", ".quote-table{",
        "@media(max-width:900px)",
    ):
        assert marker in css, marker
    assert "grid-template-columns:minmax(0,1.35fr) minmax(360px,.85fr)" in css
    assert "min-width:700px" in css
    assert "<th>单价</th><th>工程量</th><th>金额</th><th>操作</th>" in html


def test_recovered_feature_rows_are_distinct_and_searchable():
    payload = (OUT / "data.js").read_text(encoding="utf-8")
    rows = json.loads(payload.split("window.DEMO_ROWS=", 1)[1].split(";window.DEMO_SAMPLES=", 1)[0])
    rows = [r for r in rows if r["source_id"] == "F0831" and r["original_row"] in (13, 14, 15) and r["item_name"] == "电气配管"]
    assert [(r["item_code"], r["unit_price"]) for r in rows] == [("930210003001", "35.729999999999997"), ("930210003002", "40.67"), ("930210003003", "45.86")]
    assert "JDG20" in rows[0]["item_feature_raw"]
    assert "JDG25" in rows[1]["item_feature_raw"]
    assert "JDG40" in rows[2]["item_feature_raw"]
    assert all(r["feature_source_locator"].endswith(f"!D{r['original_row']}") for r in rows)


def test_layout_quantity_and_unit_columns_never_become_features():
    payload = (OUT / "data.js").read_text(encoding="utf-8")
    rows = json.loads(payload.split("window.DEMO_ROWS=", 1)[1].split(";window.DEMO_SAMPLES=", 1)[0])
    f1017 = [r for r in rows if r["source_id"] == "F1017"]
    f0146 = [r for r in rows if r["source_id"] == "F0146" and r["worksheet"] == "施工项目清单"]
    assert all(r["item_feature_raw"] == "UNKNOWN" for r in f1017)
    assert all(r["item_feature_raw"] == "UNKNOWN" for r in f0146)
    assert not any(r["feature_source_locator"].endswith("!D3") for r in f1017)


def test_c_column_specification_layout_is_preserved_and_codes_are_not_guessed():
    payload = (OUT / "data.js").read_text(encoding="utf-8")
    rows = json.loads(payload.split("window.DEMO_ROWS=", 1)[1].split(";window.DEMO_SAMPLES=", 1)[0])
    candidates = [r for r in rows if r["source_id"] == "F0146"]
    assert candidates
    assert all(r["feature_source_locator"].split("!")[-1].startswith("C") for r in candidates if r["item_feature_raw"] != "UNKNOWN")
    assert all(r["item_code"] == "UNKNOWN" for r in candidates)


def test_f0146_actual_sensing_sheet_keeps_c_features_and_d_unit_out():
    payload = (OUT / "data.js").read_text(encoding="utf-8")
    rows = json.loads(payload.split("window.DEMO_ROWS=", 1)[1].split(";window.DEMO_SAMPLES=", 1)[0])
    # The extracted fixture preserves the worksheet identity; this row is the
    # verified `分部分项清单-感知场` sheet even when a legacy source string is
    # displayed with replacement characters in the demo payload.
    rows = [r for r in rows if r["source_id"] == "F0146" and r["original_row"] == 6 and r["feature_source_locator"].endswith("!C6")]
    assert rows
    assert any("钢骨架" in r["item_feature_raw"] for r in rows)
    assert all(r["feature_source_locator"].split("!")[-1].startswith("C") for r in rows)
    assert all(not r["item_feature_raw"] == r["unit"] for r in rows)


def test_missing_code_or_feature_header_does_not_bind_values():
    payload = (OUT / "data.js").read_text(encoding="utf-8")
    rows = json.loads(payload.split("window.DEMO_ROWS=", 1)[1].split(";window.DEMO_SAMPLES=", 1)[0])
    f1017 = [r for r in rows if r["source_id"] == "F1017"]
    assert f1017 and all(r["item_code"] == "UNKNOWN" for r in f1017)
    assert all(r["item_feature_raw"] == "UNKNOWN" for r in f1017)

