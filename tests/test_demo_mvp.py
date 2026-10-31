from django.test import SimpleTestCase

from backend.demo.services import match, parse_request, records, stats


class DemoMvpTests(SimpleTestCase):
    def test_demo_pages_are_reachable(self):
        for path in ('/demo/', '/demo/indicators/', '/demo/reference/',
                     '/demo/reference/report/', '/demo/framework/',
                     '/demo/framework/work-order/', '/demo/review/'):
            with self.subTest(path=path):
                self.assertEqual(self.client.get(path).status_code, 200)

    def test_adapter_has_real_excel_pdf_and_framework_candidates(self):
        rows = records()
        self.assertTrue(any(row['source_type'] == 'EXCEL' for row in rows))
        self.assertTrue(any(row['source_type'] == 'PDF' for row in rows))
        self.assertTrue(any(row['source_type'] == 'FRAMEWORK_ATTACHMENT' for row in rows))
        self.assertTrue(all(row['demo_only'] for row in rows))
        self.assertTrue(all(row['review_status'] != 'HUMAN_CONFIRMED' for row in rows))
        self.assertGreater(stats(rows)['pending'], 0)

    def test_request_parser_preserves_unknowns(self):
        parsed = parse_request('A座8层装修恢复，约50㎡')
        self.assertEqual(parsed['quantity'], '50')
        self.assertEqual(parsed['unit'], '㎡')
        self.assertEqual(parsed['location'], 'A座')

    def test_reference_post_returns_explainable_result(self):
        response = self.client.post('/demo/reference/', {'prompt': '吊顶拆除 50㎡'})
        self.assertEqual(response.status_code, 200)
        self.assertIn('匹配案例', response.content.decode())

    def test_default_query_has_four_candidates_and_even_median(self):
        result = match('电气配管约20m')
        self.assertEqual(len(result['candidates']), 4)
        self.assertEqual(result['interval']['min'], '19.01')
        self.assertEqual(result['interval']['median'], '20.84')
        self.assertEqual(result['interval']['max'], '22.72')

    def test_framework_attachment_is_excluded_from_interval(self):
        result = match('电气配管约20m')
        self.assertFalse(any(row['source_type'] == 'FRAMEWORK_ATTACHMENT' for row in result['candidates']))
        self.assertEqual(result['interval']['source_count'], 4)

    def test_pdf_sidecar_is_read_only_and_source_is_preserved(self):
        sidecar = [row for row in records() if row['source_type'] == 'PDF']
        self.assertEqual(len(sidecar), 3)
        self.assertEqual({row['source_id'] for row in sidecar}, {'F3165'})
        self.assertTrue(all(row['review_status'] == 'EXTRACTED_UNREVIEWED' for row in sidecar))

    def test_compound_work_item_word_order_is_equivalent(self):
        first = match('拆除吊顶50㎡')['candidates']
        second = match('吊顶拆除50㎡')['candidates']
        self.assertGreater(len(first), 0)
        self.assertGreater(len(second), 0)
        self.assertEqual({row['project_name'] for row in first}, {row['project_name'] for row in second})

    def test_results_include_source_identity_and_locator(self):
        row = match('电气配管约20m')['candidates'][0]
        for key in ('candidate_id', 'source_id', 'source_file', 'source_locator', 'review_status'):
            self.assertIn(key, row)

    def test_work_order_runs_a0_a1_a2_and_preview(self):
        response = self.client.post('/demo/framework/work-order/', {
            'work_date': '2026-10-01', 'price_code': '1.1',
            'quantity_raw': '2.5', 'unit_raw': 'm²',
        })
        self.assertEqual(response.status_code, 302)
        preview = self.client.get(response['Location'])
        self.assertEqual(preview.status_code, 200)
        body = preview.content.decode()
        self.assertIn('HYPOTHESIS ONLY', body)
        self.assertIn('INDICATOR_CANDIDATE_ONLY', body)
        self.assertNotIn('SettlementDraft', body)
        self.assertNotIn('HUMAN_CONFIRMED', body)

    def test_insufficient_price_data_does_not_fabricate_interval(self):
        result = match('A座8层装修恢复，约50㎡')
        self.assertFalse(result['interval']['available'])
        self.assertIn('没有足够', result['interval']['message'])
