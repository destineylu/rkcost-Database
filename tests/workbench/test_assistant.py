"""AI assistant: tool loop, read-only tools, answer checks, call log, and quote hand-off. No real model calls."""
import json
from decimal import Decimal
from unittest import mock

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.exceptions import ValidationError
from django.test import TestCase, override_settings

from backend.assistant import agent, tools
from backend.core.models import AssistantTurn, SystemConfiguration
from backend.quotation.models import QuoteDraft
from tests.workbench import test_function_integration as fixture


def scripted(*replies):
    """A stand-in for the model that returns the given replies in order and records what it was sent."""
    sent = []

    def call(messages, config, max_tokens=4000):
        sent.append([dict(m) for m in messages])
        return replies[len(sent) - 1], {'model': 'fake', 'endpoint': 'https://example.invalid', 'usage': {'total_tokens': 10}, 'sent_chars': 100}
    call.sent = sent
    return call


@override_settings(WORKBENCH_MODE='registry')
class AssistantTests(TestCase):
    setUp = fixture.FunctionIntegrationTests.setUp

    def first_price(self):
        ctx = {'actor': self.actor, 'allowed_pdf': [], 'records': set(), 'files_read': set(), 'files': None, 'can_sql': True}
        return tools.run('search_prices', ctx, {'q': '合成'})['rows'][0]

    def test_the_model_calls_tools_then_answers_with_checked_citations(self):
        row = self.first_price()
        call = scripted({'calls': [{'tool': 'search_prices', 'args': {'q': '合成'}}], 'note': '查吊顶价格'},
                        {'answer': f"吊顶历史单价 {row['rate']} 元，另有 99999 元。", 'records': [row['id'], 'NATIVE:00000000-0000-0000-0000-000000000000'],
                         'choices': [{'id': row['id'], 'work_item': '合成', 'quantity': '50', 'reason': '同类'}],
                         'calculations': [{'expression': f"{row['rate']} × 2", 'result': str(Decimal(row['rate']) * 2)}]})
        turn = agent.ask(self.actor, '吊顶多少钱？', call=call)
        self.assertEqual(turn.error, '')
        self.assertEqual(turn.result['records'], [row['id']])
        self.assertEqual(turn.result['choices'][0]['row']['rate'], row['rate'])
        self.assertIn('99999', turn.result['unverified'])
        self.assertNotIn(row['rate'], turn.result['unverified'])
        self.assertTrue(turn.result['calculations'][0]['ok'])
        self.assertEqual([s['tool'] for s in turn.steps], ['search_prices'])
        self.assertIn('result', turn.steps[0])
        # The model saw the tool result as data in the second call.
        self.assertIn(row['id'], call.sent[1][-1]['content'])
        self.assertTrue(AssistantTurn.objects.filter(pk=turn.pk, owner=self.actor).exists())

    def test_tool_errors_go_back_to_the_model_and_the_step_limit_forces_an_answer(self):
        SystemConfiguration.objects.update_or_create(key='workbench', defaults={'values': {'assistant_max_steps': 2}})
        call = scripted({'calls': [{'tool': 'no_such_tool', 'args': {}}]}, {'calls': [{'tool': 'search_prices', 'args': {}}]},
                        {'answer': '数据不足。'})
        turn = agent.ask(self.actor, '随便问问', call=call)
        self.assertEqual([s['ok'] for s in turn.steps], [False, False])
        self.assertIn('上限', call.sent[2][-1]['content'])
        self.assertEqual(turn.answer, '数据不足。')

    def test_desensitized_scope_and_disabled_assistant(self):
        SystemConfiguration.objects.update_or_create(key='workbench', defaults={'values': {'assistant_data_scope': 'desensitized'}})
        call = scripted({'calls': [{'tool': 'search_prices', 'args': {'q': '合成'}}]}, {'answer': '好'}, {'answer': '好'})
        turn = agent.ask(self.actor, '合成', call=call)
        self.assertEqual(turn.data_scope, 'desensitized')
        self.assertIn('RK-F-GC-2026-999', json.dumps(tools.run('search_prices', {'actor': self.actor, 'allowed_pdf': [], 'records': set(), 'files_read': set(), 'files': None, 'can_sql': True}, {'q': '合成'}), ensure_ascii=False))
        self.assertNotIn('RK-F-GC-2026-999', call.sent[1][-1]['content'])
        SystemConfiguration.objects.filter(key='workbench').update(values={'assistant_enabled': False})
        with self.assertRaises(ValidationError):
            agent.ask(self.actor, '合成', call=call)

    def test_a_model_failure_is_logged_not_raised(self):
        def broken(*args, **kwargs):
            raise ValidationError('模型服务连接失败')
        turn = agent.ask(self.actor, '合成', call=broken)
        self.assertIn('连接失败', turn.error)
        self.assertEqual(turn.answer, '')

    def test_a_truncated_answer_is_asked_again_shorter(self):
        from backend.assistant import llm
        replies = [llm.Truncated('太长'), {'answer': '简短回答'}]

        def call(messages, config, max_tokens=4000):
            reply = replies.pop(0)
            if isinstance(reply, Exception):
                raise reply
            call.last = messages[-1]['content']
            return reply, {'sent_chars': 1}
        turn = agent.ask(self.actor, '合成', call=call)
        self.assertEqual(turn.answer, '简短回答')
        self.assertIn('1500', call.last)

    def test_an_answer_without_citations_is_asked_for_them_once(self):
        row = self.first_price()
        call = scripted({'calls': [{'tool': 'search_prices', 'args': {'q': '合成'}}]}, {'answer': '单价见下表'},
                        {'answer': '单价见下表', 'records': [row['id']], 'choices': [{'id': row['id'], 'work_item': '合成'}]})
        turn = agent.ask(self.actor, '合成报价', call=call)
        self.assertEqual(turn.result['records'], [row['id']])
        self.assertEqual(len(turn.result['choices']), 1)
        self.assertIn('records', call.sent[2][-1]['content'])

    def test_earlier_turns_in_the_conversation_are_context(self):
        first = agent.ask(self.actor, '第一问', call=scripted({'answer': '第一答'}))
        call = scripted({'answer': '第二答'})
        agent.ask(self.actor, '第二问', conversation=first.conversation, call=call)
        contents = [m['content'] for m in call.sent[0]]
        self.assertIn('第一问', contents)
        self.assertTrue(any('第一答' in c for c in contents))

    def test_sql_is_read_only_and_cannot_read_accounts(self):
        ctx = {'actor': self.actor, 'allowed_pdf': [], 'records': set(), 'files_read': set(), 'files': None, 'can_sql': True}
        self.assertTrue(tools.run('sql_query', ctx, {'sql': 'select count(*) from core_nativeexcelpricecandidate'})['rows'])
        for bad in ('delete from core_auditevent', 'select * from auth_user', 'select 1; drop table core_auditevent', 'pragma table_info(core_auditevent)'):
            with self.assertRaises(tools.ToolError):
                tools.run('sql_query', ctx, {'sql': bad})

    def test_files_outside_the_users_ledger_cannot_be_read(self):
        ctx = {'actor': self.actor, 'allowed_pdf': [], 'records': set(), 'files_read': set(), 'files': [], 'can_sql': False}
        with self.assertRaises(tools.ToolError):
            tools.run('read_file', ctx, {'path': r'C:\Windows\win.ini'})

    @override_settings(ASSISTANT_RUN_INLINE=True)
    def test_page_asks_and_chosen_prices_become_a_quote(self):
        row = self.first_price()
        self.client.force_login(self.actor)
        # A record the model cites must come from a tool result; feed one through a tool call first.
        fake = scripted({'calls': [{'tool': 'search_prices', 'args': {'q': '合成'}}]},
                        {'answer': '推荐如下', 'choices': [{'id': row['id'], 'work_item': '合成', 'quantity': '12', 'reason': '同类'}]})
        with mock.patch('backend.assistant.llm.chat', fake):
            response = self.client.post('/assistant/', {'question': '吊顶报价'})
        self.assertEqual(response.status_code, 302)
        turn = AssistantTurn.objects.get()
        page = self.client.get(response['Location'].split('#')[0])
        self.assertContains(page, '推荐如下')
        self.assertContains(page, '生成报价')
        self.assertEqual(page.context['nav_module']['key'], 'reference')
        response = self.client.post(f'/assistant/turns/{turn.pk}/quote/', {'selection': [row['id']], 'qty-' + row['id']: '12', 'quote': 'new', 'name': '测试报价'})
        self.assertEqual(response.status_code, 302)
        quote = QuoteDraft.objects.get(name='测试报价')
        line = quote.lines.get()
        self.assertEqual(str(line.quantity), '12')
        self.assertEqual(line.reference_snapshot['status'], 'USER_SELECTED_REFERENCE_UNAPPROVED')
        self.assertEqual(line.reference_snapshot['unit_price'], row['rate'])

    def test_a_record_without_a_unit_needs_the_person_to_state_it(self):
        from backend.ingestion.unified_prices import unified_queryset
        rid = 'NATIVE:' + str(self.rows[1].pk)
        # A partial-price row in the real data has no unit; the same record with its unit blank stands in for it.
        blank = {**unified_queryset({'kind': 'NATIVE', 'record': str(self.rows[1].pk)}).first(), 'unit_value': ''}
        found = mock.Mock(); found.first.return_value = blank
        patcher = mock.patch('backend.workbench.assistant_views.unified_queryset', return_value=found)
        patcher.start(); self.addCleanup(patcher.stop)
        turn = AssistantTurn.objects.create(owner=self.actor, conversation='00000000-0000-0000-0000-000000000002', question='q', answer='a',
                                            result={'choices': [{'id': rid, 'work_item': '阀门', 'quantity': '2', 'unit': '台', 'row': {'id': rid, 'unit': ''}}], 'rows': []})
        self.client.force_login(self.actor)
        response = self.client.post(f'/assistant/turns/{turn.pk}/quote/', {'selection': [rid], 'quote': 'new', 'name': '缺单位报价'}, follow=True)
        self.assertContains(response, '没有计量单位')
        self.assertFalse(QuoteDraft.objects.filter(name='缺单位报价').exists())
        self.client.post(f'/assistant/turns/{turn.pk}/quote/', {'selection': [rid], 'unit-' + rid: '台', 'quote': 'new', 'name': '缺单位报价'})
        line = QuoteDraft.objects.get(name='缺单位报价').lines.get()
        self.assertEqual(line.reference_snapshot['unit'], '台')
        self.assertTrue(line.reference_snapshot['reference_evidence']['unit_supplied_by_user'])

    def test_only_offered_records_can_be_added(self):
        turn = AssistantTurn.objects.create(owner=self.actor, conversation='00000000-0000-0000-0000-000000000001', question='q', answer='a',
                                            result={'choices': [], 'rows': []})
        self.client.force_login(self.actor)
        before = QuoteDraft.objects.count()
        self.client.post(f'/assistant/turns/{turn.pk}/quote/', {'selection': ['NATIVE:00000000-0000-0000-0000-000000000000'], 'quote': 'new'})
        self.assertEqual(QuoteDraft.objects.count(), before)

    def test_answer_text_renders_tables_and_lists_safely(self):
        from backend.workbench.templatetags.assistant_text import answer_html
        html = answer_html('**结论**\n\n| 口径 | 单价 |\n|---|---|\n| 拆除 | 35 |\n\n- 第一点\n- <script>x</script>')
        self.assertIn('<strong>结论</strong>', html)
        self.assertIn('<td>拆除</td>', html)
        self.assertIn('<li>第一点</li>', html)
        self.assertNotIn('<script>', html)


@override_settings(WORKBENCH_MODE='registry')
class AssistantRunTests(TestCase):
    """Background runs: progress, streaming text, cancel, recovery after an interruption, retry."""
    setUp = fixture.FunctionIntegrationTests.setUp

    def test_progress_events_are_recorded_for_each_step(self):
        call = scripted({'calls': [{'tool': 'search_prices', 'args': {'q': '合成'}}], 'note': '先查价格'}, {'answer': '完成', 'records': []}, {'answer': '完成'})
        turn = agent.ask(self.actor, '合成', call=call)
        texts = [e['text'] for e in turn.progress['events']]
        self.assertEqual(turn.status, 'done')
        self.assertIn('计划：先查价格', texts)
        self.assertTrue(any(t.startswith('查历史价格：合成') for t in texts))
        self.assertEqual(texts[-1], '完成')

    def test_streamed_text_becomes_the_partial_answer_and_cancel_stops_the_run(self):
        from backend.assistant import llm
        turn = agent.start(self.actor, '合成')
        seen = []

        def call(messages, config, max_tokens=4000, on_text=None):
            on_text('{"answer":"第一段')
            seen.append(AssistantTurn.objects.get(pk=turn.pk).progress.get('partial'))
            AssistantTurn.objects.filter(pk=turn.pk).update(status='cancelling')
            import time as clock
            clock.sleep(1.1)
            on_text('{"answer":"第一段第二段')
            return {'answer': '不应到这里'}, {}
        result = agent.run(turn, call=call)
        self.assertEqual(seen, ['第一段'])
        self.assertEqual((result.status, result.error), ('cancelled', '已取消'))
        self.assertEqual(result.answer, '')

    def test_a_second_question_waits_for_the_first_and_a_stale_run_is_recovered(self):
        from datetime import timedelta
        from django.utils import timezone
        first = agent.start(self.actor, '第一问')
        with self.assertRaises(ValidationError):
            agent.start(self.actor, '第二问')
        AssistantTurn.objects.filter(pk=first.pk).update(updated_at=timezone.now() - timedelta(seconds=agent.STALE_SECONDS + 5))
        first.refresh_from_db()
        self.assertEqual(agent.recover(first).status, 'failed')
        self.assertIn('中断', first.error)
        agent.start(self.actor, '第二问')

    @override_settings(ASSISTANT_RUN_INLINE=True)
    def test_status_cancel_and_retry_endpoints(self):
        self.client.force_login(self.actor)
        turn = agent.start(self.actor, '合成问题')
        data = self.client.get(f'/assistant/turns/{turn.pk}/status/').json()
        self.assertEqual(data['status'], 'running')
        self.assertTrue(data['events'])
        page = self.client.get(f'/assistant/c/{turn.conversation}/')
        self.assertContains(page, 'data-status-url')
        self.client.post(f'/assistant/turns/{turn.pk}/cancel/')
        turn.refresh_from_db()
        self.assertEqual(turn.status, 'cancelled')
        # The background run finishing later keeps the cancellation.
        finished = agent.run(turn, call=scripted({'answer': '迟到的回答'}), stream=False)
        self.assertEqual((finished.status, finished.answer), ('cancelled', ''))
        with mock.patch('backend.assistant.llm.chat', scripted({'answer': '重试成功'})):
            response = self.client.post(f'/assistant/turns/{turn.pk}/retry/')
        self.assertEqual(response.status_code, 302)
        retried = AssistantTurn.objects.exclude(pk=turn.pk).get()
        self.assertEqual((retried.question, retried.conversation, retried.answer, retried.status), (turn.question, turn.conversation, '重试成功', 'done'))
        other = get_user_model().objects.create_user('someone-else', password='fixture-only')
        self.client.force_login(other)
        self.assertEqual(self.client.get(f'/assistant/turns/{turn.pk}/status/').status_code, 404)
        self.assertEqual(self.client.post(f'/assistant/turns/{turn.pk}/cancel/').status_code, 404)

    def test_partial_answer_and_stream_reader(self):
        import io
        from backend.assistant import llm
        self.assertEqual(agent.partial_answer(r'{"answer":"结论：\n- 吊顶 \"255\" 元'), '结论：\n- 吊顶 "255" 元')
        self.assertEqual(agent.partial_answer('{"calls":[{"tool"'), '')
        lines = [rb'data: {"choices":[{"delta":{"content":"{\"answer\":"}}]}' + b'\n',
                 rb'data: {"choices":[{"delta":{"content":"\"ok\"}"},"finish_reason":"stop"}]}' + b'\n', b'data: [DONE]\n']
        seen = []
        content, finish, _ = llm.read_stream(io.BytesIO(b''.join(lines)), seen.append)
        self.assertEqual((content, finish), ('{"answer":"ok"}', 'stop'))
        self.assertEqual(seen[-1], '{"answer":"ok"}')
