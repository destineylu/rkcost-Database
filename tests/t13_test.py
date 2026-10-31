from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase, Client

from backend.t12 import create_request, revise_request
from backend.t13 import NEEDS_MORE_INFO, NOT_COMPARABLE, POTENTIAL_MATCH, match


class T13MatchingTests(TestCase):
    def setUp(self):
        self.actor = get_user_model().objects.create_user(username='t13-a', password='pass')
        self.other = get_user_model().objects.create_user(username='t13-b', password='pass')
        self.client = Client()

    def confirmed(self, text='拆除吊顶50㎡，新建石膏板吊顶45㎡'):
        request, draft = create_request(self.actor, text)
        revise_request(self.actor, request.id, draft.snapshot, confirm=True)
        return request

    def row(self, name='拆除吊顶', unit='m2', specification='轻钢龙骨吊顶拆除'):
        return {'candidate_id': 'c1', 'revision_id': 'r1', 'revision': 1,
                'snapshot_sha256': 'a' * 64, 'project_name': '历史项目', 'stage': 'contract',
                'name': name, 'specification': specification, 'unit': unit,
                'source_file': '融科/历史.xlsx', 'status': 'HUMAN_CONFIRMED',
                'fields': {'name': name, 'specification': specification, 'unit_raw': unit},
                'context': []}

    @patch('backend.t13.search')
    def test_confirmed_snapshot_is_input_and_metadata_preserved(self, search):
        search.return_value = [self.row()]
        result = match(self.actor, self.confirmed().id)
        self.assertEqual(result['revision'], 2)
        self.assertEqual(len(result['snapshot_sha256']), 64)
        self.assertEqual(len(result['work_items']), 2)
        self.assertEqual(search.call_count, 2)

    def test_draft_is_rejected(self):
        request, _ = create_request(self.actor, '拆除吊顶50㎡')
        with self.assertRaises(ValueError):
            match(self.actor, request.id)

    @patch('backend.t13.search')
    def test_unit_conflict_and_unknown_are_explicit(self, search):
        search.return_value = [self.row(unit='m')]
        request = self.confirmed('拆除吊顶50㎡')
        item = match(self.actor, request.id)['work_items'][0]
        self.assertEqual(item['candidates'][0]['comparability'], NOT_COMPARABLE)
        self.assertIn('计量单位', item['candidates'][0]['different_conditions'])

        search.return_value = [self.row(specification='')]
        request = self.confirmed('拆除吊顶50㎡')
        candidate = match(self.actor, request.id)['work_items'][0]['candidates'][0]
        self.assertIn('规格/技术参数', candidate['unknown_conditions'])

    @patch('backend.t13.search')
    def test_no_work_item_and_no_result(self, search):
        empty = self.confirmed('A座8层装修恢复，约50㎡')
        result = match(self.actor, empty.id)
        self.assertFalse(result['has_work_items'])
        self.assertEqual(result['message'], '请先补充具体工作内容。')
        search.return_value = []
        request = self.confirmed('拆除吊顶50㎡')
        item = match(self.actor, request.id)['work_items'][0]
        self.assertEqual(item['status'], NEEDS_MORE_INFO)
        self.assertFalse(item['candidates'])

    @patch('backend.t13.search')
    def test_multi_item_candidates_stay_on_their_item(self, search):
        search.side_effect = lambda actor, query, **kwargs: [self.row(name=query)]
        result = match(self.actor, self.confirmed().id)
        self.assertEqual([item['candidates'][0]['name'] for item in result['work_items']],
                         ['拆除 吊顶', '新建石膏板吊顶'])

    def test_request_idor_is_rejected(self):
        request = self.confirmed()
        with self.assertRaises(Exception):
            match(self.other, request.id)

    def test_http_foreign_missing_revision_and_draft_are_404(self):
        request = self.confirmed('拆除吊顶50㎡')
        self.client.force_login(self.other)
        self.assertEqual(self.client.get(f'/requests/{request.id}/historical-cases/').status_code, 404)
        self.client.force_login(self.actor)
        self.assertEqual(self.client.get(f'/requests/{request.id}/historical-cases/?revision=999').status_code, 404)
        draft, _ = create_request(self.actor, '拆除吊顶50㎡')
        self.assertEqual(self.client.get(f'/requests/{draft.id}/historical-cases/').status_code, 404)
        self.assertEqual(self.client.get(f'/requests/{request.id}/historical-cases/?revision=nope').status_code, 404)

    @patch('backend.t13.search')
    def test_unit_aliases_and_unknown_status(self, search):
        search.return_value = [self.row(unit='㎡')]
        candidate = match(self.actor, self.confirmed('拆除吊顶50㎡').id)['work_items'][0]['candidates'][0]
        self.assertIn('计量单位', candidate['same_conditions'])
        search.return_value = [self.row(unit='台')]
        candidate = match(self.actor, self.confirmed('更换风机盘管1台').id)['work_items'][0]['candidates'][0]
        self.assertIn('计量单位', candidate['same_conditions'])
        search.return_value = [self.row(unit='未知单位')]
        candidate = match(self.actor, self.confirmed('拆除吊顶50㎡').id)['work_items'][0]['candidates'][0]
        self.assertEqual(candidate['comparability'], NEEDS_MORE_INFO)

    @patch('backend.t13.search')
    def test_reversed_word_order_uses_composed_query_without_conflict(self, search):
        search.return_value = [self.row(name='吊顶拆除', unit='m2')]
        result = match(self.actor, self.confirmed('拆除吊顶50㎡').id)
        self.assertEqual(search.call_args.args[1], '拆除 吊顶')
        self.assertEqual(result['work_items'][0]['candidates'][0]['comparability'], POTENTIAL_MATCH)
