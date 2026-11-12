"""AnythingLLM-inspired improvements: model routing, explicit memory, workflows and feedback.

All tests use synthetic prices and a model stub. No external model calls, OCR,
formal registry, preview registry, or actual business document is accessed.
"""
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import SimpleTestCase, TestCase, override_settings

from backend.assistant import agent, config, llm, memory, routing, workflows
from backend.core.models import AssistantFeedback, AssistantPreference, AssistantTurn, AuditEvent, SystemConfiguration
from tests.workbench.test_assistant import scripted
from tests.workbench import test_function_integration as fixture


class ModelRouteTests(SimpleTestCase):
    def setUp(self):
        self.settings = {
            'models': [
                {'id': 'base', 'purpose': 'general'},
                {'id': 'doc', 'purpose': 'documents'},
                {'id': 'vendor', 'purpose': 'suppliers'},
                {'id': 'price', 'purpose': 'prices'},
            ],
            'assistant_routing_enabled': True,
            'connections': [
                {'id': key, 'label': key, 'model': key, 'endpoint': 'https://provider.invalid',
                 'ai_key_env': 'FAKE_TEST_KEY'}
                for key in ('base', 'doc', 'vendor', 'price')],
        }

    def test_auto_routing_uses_only_admin_enabled_connections(self):
        for question, expected in [('合同质保期怎样计算？', 'doc'), ('供应商的历史项目', 'vendor'),
                                   ('供应商已经签了哪些合同？', 'vendor'),
                                   ('石膏板吊顶历史单价', 'price'), ('你好', 'base')]:
            chosen, reason = routing.select(self.settings, question)
            self.assertEqual(chosen['connections'][0]['id'], expected)
            self.assertEqual(len(chosen['connections']), 4)
            self.assertEqual(len(self.settings['connections']), 4)
        self.assertEqual(routing.select(self.settings, '合同质保期', 'default')[0]['connections'][0]['id'], 'base')
        self.settings['assistant_routing_enabled'] = False
        self.assertEqual(routing.select(self.settings, '合同质保期')[0]['connections'][0]['id'], 'base')

    def test_legacy_single_connection_remains_compatible(self):
        old = {'endpoint': 'https://legacy.example/v1', 'model': 'old-v1', 'ai_key_env': 'OLD_KEY'}
        selected, explanation = routing.select(old, '合同质保期', 'auto')
        self.assertEqual(selected, old)
        self.assertIn('默认模型', explanation)
        with self.assertRaises(ValidationError):
            routing.select(old, '合同', 'unknown-connection')

    def test_manual_choice_requires_active_connection_and_keeps_fallback(self):
        chosen, reason = routing.select(self.settings, '你好', 'vendor')
        self.assertEqual([c['id'] for c in chosen['connections']], ['vendor', 'base', 'doc', 'price'])
        self.assertIn('手动', reason)
        with self.assertRaises(ValidationError):
            routing.select(self.settings, '合同', 'disabled')
        tried = []
        def fake(messages, connection, *, max_tokens=4000, on_text=None):
            tried.append(connection['id'])
            if connection['id'] == 'vendor':
                raise ValidationError('模拟不可用')
            return {'answer': '合成'}, {'model': connection['model'], 'endpoint': connection['endpoint']}
        with mock.patch.object(llm, 'call_one', fake):
            response, meta = llm.chat([], chosen)
        self.assertEqual(tried, ['vendor', 'base'])
        self.assertEqual(meta['model'], 'base')
        self.assertEqual(len(meta['fallback']), 1)


@override_settings(WORKBENCH_MODE='registry')
class AssistantPlatformTests(TestCase):
    setUp = fixture.FunctionIntegrationTests.setUp

    def test_private_opt_in_memory_is_enumerated_and_can_be_cleared(self):
        self.assertEqual(memory.prompt(self.actor), '')
        response = self.client.post('/assistant/preferences/', {
            'action': 'save', 'enabled': 'yes', 'length': 'brief', 'citations': 'detailed',
            'units': 'source', 'next': '/assistant/'})
        self.assertEqual(response.status_code, 302)
        self.assertIn('回答简洁', memory.prompt(self.actor))
        other = get_user_model().objects.create_user('memory-other')
        self.assertEqual(memory.prompt(other), '')
        call = scripted({'answer': '合成答复'})
        agent.ask(self.actor, '合成问答', call=call)
        self.assertIn('回答简洁', call.sent[0][0]['content'])
        self.assertEqual(self.client.post('/assistant/preferences/', {
            'action': 'save', 'enabled': 'yes', 'length': '任意业务结论',
            'citations': 'standard', 'units': 'source'}).status_code, 400)
        self.assertIn('回答简洁', memory.prompt(self.actor))
        self.assertEqual(self.client.post('/assistant/preferences/', {
            'action': 'clear'}).status_code, 302)
        self.assertEqual(memory.prompt(self.actor), '')
        self.assertFalse(AssistantPreference.objects.filter(owner=self.actor).exists())

    def test_business_workflow_uses_only_existing_readonly_tools(self):
        question = '合成价格'
        turn = agent.start(self.actor, question, workflow='price')
        call = scripted({'answer': '请按查询结果对比' })
        agent.run(turn, stream=False, call=call)
        turn.refresh_from_db()
        self.assertEqual(turn.status, 'done')
        self.assertEqual(turn.steps[0]['tool'], 'business_workflow:price')
        text = str(call.sent[0][-1])
        self.assertIn('search_prices', text)
        self.assertIn('price_stats', text)
        self.assertNotIn('sql_query', text)
        self.assertEqual(SystemConfiguration.objects.count(), 0)
        with self.assertRaises(ValidationError):
            agent.start(self.actor, '合成项目', workflow='publish_business_approval')

    def test_feedback_is_owned_and_evaluated_by_admin_only(self):
        turn = agent.ask(self.actor, '合成问题', call=scripted({'answer': '合成回答'}))
        other = get_user_model().objects.create_user('review-outside')
        self.assertEqual(self.client.post(f'/assistant/turns/{turn.pk}/feedback/',
                          {'rating': 'incorrect', 'note': '没有注明数据来源'}).status_code, 302)
        report = AssistantFeedback.objects.get(turn=turn)
        self.assertEqual((report.owner, report.rating), (self.actor, 'incorrect'))
        self.assertTrue(AuditEvent.objects.filter(operation='assistant.feedback', actor=self.actor).exists())
        self.client.force_login(other)
        self.assertIn(self.client.post(f'/assistant/turns/{turn.pk}/feedback/',
                          {'rating': 'helpful'}).status_code, (403, 404))
        self.assertEqual(self.client.get('/assistant/quality/').status_code, 403)
        report.refresh_from_db()
        self.assertEqual(report.rating, 'incorrect')
        self.client.force_login(self.actor)
        quality = self.client.get('/assistant/quality/')
        self.assertEqual(quality.status_code, 200)
        self.assertContains(quality, '没有注明数据来源')
        self.assertEqual(self.client.post(f'/assistant/turns/{turn.pk}/feedback/',
                          {'rating': 'invalid'}).status_code, 400)
        self.assertEqual(self.client.post(f'/assistant/turns/{turn.pk}/feedback/',
                          {'rating': 'helpful', 'note': '已复核'}).status_code, 302)
        self.assertEqual(AssistantFeedback.objects.get(turn=turn).rating, 'helpful')
        self.assertEqual(AssistantFeedback.objects.count(), 1)

    def test_review_queue_requires_admin_and_changes_no_business_facts(self):
        turn = agent.ask(self.actor, 'test-only answer', call=scripted({'answer': 'test-only reply'}))
        self.client.post(f'/assistant/turns/{turn.pk}/feedback/',
                         {'rating': 'incorrect', 'note': 'needs source reference'})
        item = AssistantFeedback.objects.get(turn=turn)
        outsider = get_user_model().objects.create_user('feedback-review-outsider')
        self.client.force_login(outsider)
        self.assertEqual(self.client.post(f'/assistant/quality/{item.pk}/review/',
                          {'state': 'resolved', 'resolution': 'x'}).status_code, 403)
        self.client.force_login(self.actor)
        self.assertEqual(self.client.post(f'/assistant/quality/{item.pk}/review/',
                          {'state': 'regression', 'resolution': 'include in human regression'}).status_code, 302)
        item.refresh_from_db()
        self.assertEqual(item.review_status, 'regression')
        self.assertEqual(item.reviewed_by, self.actor)
        self.assertIsNotNone(item.reviewed_at)
        self.assertEqual(turn.answer, 'test-only reply')
        self.assertTrue(AuditEvent.objects.filter(operation='assistant.feedback_review').exists())
        self.assertContains(self.client.get('/assistant/quality/?state=regression'), 'include in human regression')
        # A new user correction re-opens the human review queue, without altering the cited source.
        self.client.post(f'/assistant/turns/{turn.pk}/feedback/',
                         {'rating': 'incorrect', 'note': 'correction updated'})
        item.refresh_from_db()
        self.assertEqual(item.review_status, 'pending')
        self.assertIsNone(item.reviewed_by)

    def test_opted_in_memory_remembers_workflow_selection_not_source_facts(self):
        AssistantPreference.objects.create(owner=self.actor, enabled=True, values={'length': 'brief'})
        turn = agent.start(self.actor, 'synthetic price quote', workflow='price')
        pref = AssistantPreference.objects.get(owner=self.actor)
        self.assertEqual(pref.values['last_workflow'], 'price')
        self.assertNotIn('synthetic price quote', str(pref.values))
        call = scripted({'answer': 'stub'})
        agent.run(turn, stream=False, call=call)
        page = self.client.get('/assistant/')
        self.assertContains(page, 'option value="price"')
        self.assertContains(page, '我的 AI 偏好记忆')

    def test_routing_model_choice_and_UI_are_wired(self):
        values = {'ai_active': 'a', 'assistant_routing_enabled': True,
                  'ai_models': [
                      {'id': 'a', 'label': '主', 'endpoint': 'https://a.example/v1', 'model': 'm-a',
                       'key_env': 'A_KEY', 'enabled': True, 'purpose': 'general'},
                      {'id': 'b', 'label': '合同模型', 'endpoint': 'https://b.example/v1', 'model': 'm-b',
                       'key_env': 'B_KEY', 'enabled': True, 'purpose': 'documents'}]}
        SystemConfiguration.objects.create(key='workbench', values=values)
        model_call = scripted({'answer': '合成回答'})
        turn = agent.start(self.actor, '合同质保金比例')
        agent.run(turn, stream=False, call=model_call)
        self.assertEqual(model_call.sent[0][0]['role'], 'system')
        # This stub gets the selected route through its config (not token/network).
        seen = []
        def fake(messages, cfg, max_tokens=4000):
            seen.append(cfg['connections'][0]['id'])
            return {'answer': 'stub'}, {'model': 'm-b', 'endpoint': 'https://b.example/v1', 'sent_chars': 10}
        agent.ask(self.actor, 'contract clause', call=fake)
        self.assertEqual(seen, ['a'])
        agent.ask(self.actor, '\u5408\u540c\u8d28\u4fdd\u671f', call=fake)
        self.assertEqual(seen, ['a', 'b'])
        response = self.client.get('/assistant/')
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, '\u4f7f\u7528\u6a21\u578b')
        self.assertContains(response, '\u6211\u7684 AI \u504f\u597d\u8bb0\u5fc6')
        self.assertContains(response, '\u4e1a\u52a1\u6d41\u7a0b')
        response = self.client.get('/system/settings/')
        self.assertContains(response, '\u6309\u4e1a\u52a1\u7c7b\u578b\u81ea\u52a8\u9009\u62e9')

    def test_disabled_model_between_start_and_execution_finishes_the_turn(self):
        models = [
            {'id': 'a', 'label': 'main', 'endpoint': 'https://a.invalid/v1',
             'model': 'm-a', 'key_env': 'A_KEY', 'enabled': True},
            {'id': 'b', 'label': 'manual', 'endpoint': 'https://b.invalid/v1',
             'model': 'm-b', 'key_env': 'B_KEY', 'enabled': True},
        ]
        configuration = SystemConfiguration.objects.create(
            key='workbench', values={'ai_active': 'a', 'ai_models': models})
        turn = agent.start(self.actor, '合同质保期', model_choice='b')
        models[1]['enabled'] = False
        configuration.values = {'ai_active': 'a', 'ai_models': models}
        configuration.save(update_fields=['values'])
        result = agent.run(turn, call=scripted({'answer': 'never called'}), stream=False)
        self.assertEqual(result.status, 'failed')
        self.assertIn('已停用', result.error)
        self.assertNotEqual(result.status, 'running')

    def test_model_preference_not_available_fails_closed(self):
        with self.assertRaises(ValidationError):
            agent.start(self.actor, 'contract lookup', model_choice='model-that-is-not-enabled')
