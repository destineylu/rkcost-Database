"""Manual acceptance defects: Enter deleting a bill line, and history prices that could not be found."""
import io
import re
import tempfile
import uuid
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from openpyxl import load_workbook

from backend.analysis import quotation as assist
from backend.core.models import AuditEvent, MachinePriceIntake, NativeExcelPriceCandidate, NativeExcelSource
from backend.ingestion.storage import IngestionError
from backend.ingestion.unified_prices import line_query, line_spec, query_terms, unified_queryset
from backend.quotation import services as quotes
from backend.quotation.export import export_quote
from backend.quotation.models import QuoteLine
from backend.workbench.unified_price_views import pricing_block

SECOND_BATCH = r'D:\程序\database\融科\融科2025-2026合同成本'
FIRST_BATCH = r'D:\程序\database\融科\融科'


@override_settings(WORKBENCH_MODE='registry')
class QuoteFixture(TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.override = override_settings(WORKBENCH_ROOT=Path(self.temp.name))
        self.override.enable();self.addCleanup(self.override.disable)
        self.actor = get_user_model().objects.create_superuser('acceptance-test', password='fixture-12345')
        self.client.login(username=self.actor.username, password='fixture-12345')
        self.quote = quotes.create(self.actor, '合成拆除报价')

    def line(self, name, unit='m2', price='10', quantity='2', specification=''):
        self.quote.refresh_from_db()
        return quotes.manual_add(self.actor, self.quote.pk, self.quote.version, name=name, specification=specification,
            unit=unit, unit_price=price, quantity=quantity, discipline='demolition')

    def url(self):
        return f'/quotations/{self.quote.pk}/'

    def save(self, lines, quantities):
        self.quote.refresh_from_db()
        data = {'action': 'save', 'version': self.quote.version}
        for line, quantity in zip(lines, quantities):
            data['qty_' + str(line.id)] = quantity;data['discipline_' + str(line.id)] = 'demolition'
        return self.client.post(self.url(), data, headers={'X-Requested-With': 'XMLHttpRequest'})


class EnterNeverDeletesTests(QuoteFixture):
    def form_buttons(self):
        html = self.client.get(self.url()).content.decode()
        form = html[html.index('id="quote-lines-form"'):html.index('</form>', html.index('id="quote-lines-form"'))]
        return re.findall(r'<button[^>]*>', form)

    def test_only_submit_button_in_the_bill_form_is_save(self):
        self.line('拆除地面');self.line('拆除隔墙')
        buttons = self.form_buttons()
        submits = [b for b in buttons if 'type="submit"' in b]
        self.assertEqual(len(submits), 1)
        self.assertIn('value="save"', submits[0])
        self.assertTrue(all('type=' in b for b in buttons), 'a button without a type defaults to submit')
        self.assertFalse([b for b in buttons if 'remove:' in b])

    def test_script_handles_enter_and_needs_confirmation(self):
        script = (Path(quotes.__file__).parents[1] / 'workbench/static/workbench/quotation.js').read_text(encoding='utf8')
        self.assertNotIn('event.submitter', script)
        self.assertIn("event.key !== 'Enter'", script)
        self.assertIn("data.set('confirm_remove', 'yes')", script)

    def test_removal_without_confirmation_is_refused(self):
        first, second = self.line('拆除地面'), self.line('拆除隔墙')
        self.quote.refresh_from_db();version = self.quote.version
        response = self.client.post(self.url(), {'action': 'remove:' + str(first.id), 'version': version},
            headers={'X-Requested-With': 'XMLHttpRequest'})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(self.quote.lines.count(), 2)
        self.quote.refresh_from_db();self.assertEqual(self.quote.version, version)

    def test_confirmed_removal_deletes_only_the_chosen_line(self):
        first, second = self.line('拆除地面'), self.line('拆除隔墙')
        self.quote.refresh_from_db()
        response = self.client.post(self.url(), {'action': 'remove:' + str(second.id), 'version': self.quote.version,
            'confirm_remove': 'yes'}, headers={'X-Requested-With': 'XMLHttpRequest'})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(list(self.quote.lines.values_list('id', flat=True)), [first.id])

    def test_consecutive_quantities_recalculate_each_line_and_total(self):
        lines = [self.line('拆除地面', price='12.5'), self.line('拆除隔墙', price='8'), self.line('拆除顶棚', price='3.33')]
        for quantities, total in [(['10', '2', '3'], '150.99'), (['10', '2.5', '3'], '154.99'), (['0.1', '2.5', ''], '21.25')]:
            result = self.save(lines, quantities).json()
            self.assertTrue(result['ok'])
            expected = [Decimal(q) * Decimal(p) if q else None for q, p in zip(quantities, ['12.5', '8', '3.33'])]
            for line, amount in zip(lines, expected):
                shown = result['amounts'][str(line.id)]
                self.assertEqual(shown, None if amount is None else format(amount.quantize(Decimal('.01')), 'f'))
            self.assertEqual(quotes.summary(self.quote)['total'], total)
        self.assertEqual(self.quote.lines.count(), 3)


class RestoreRemovedLineTests(QuoteFixture):
    def remove(self, line):
        self.quote.refresh_from_db()
        quotes.remove(self.actor, self.quote.pk, self.quote.version, str(line.id))
        return AuditEvent.objects.filter(entity_id=self.quote.pk, operation='quotation.remove').latest('created_at')

    def test_restores_unchanged_and_in_place_then_appears_in_history(self):
        lines = [self.line('拆除地面'), self.line('拆除隔墙', quantity='7.5', price='33'), self.line('拆除顶棚')]
        before = quotes.summary(self.quote)['total']
        snapshot = lines[1].reference_snapshot
        event = self.remove(lines[1])
        page = self.client.get(f'/quotations/{self.quote.pk}/history/').content.decode()
        self.assertIn('恢复“拆除隔墙”', page)
        self.quote.refresh_from_db()
        response = self.client.post(f'/quotations/{self.quote.pk}/history/restore/',
            {'version': self.quote.version, 'event': str(event.pk), 'line': str(lines[1].id)})
        self.assertEqual(response.status_code, 302)
        ordered = list(self.quote.lines.order_by('created_at', 'id'))
        self.assertEqual([l.id for l in ordered], [l.id for l in lines])
        self.assertEqual(ordered[1].quantity, '7.5');self.assertEqual(ordered[1].reference_snapshot, snapshot)
        self.assertEqual(ordered[1].origin, 'manual');self.assertEqual(quotes.summary(self.quote)['total'], before)
        page = self.client.get(f'/quotations/{self.quote.pk}/history/').content.decode()
        self.assertIn('恢复已删除子目', page);self.assertIn('“拆除隔墙”已恢复', page)

    def test_first_line_goes_back_first(self):
        lines = [self.line('施工围挡'), self.line('拆除地面')]
        event = self.remove(lines[0])
        self.quote.refresh_from_db()
        quotes.restore_line(self.actor, self.quote.pk, self.quote.version, event.pk, str(lines[0].id))
        self.assertEqual([l.id for l in self.quote.lines.order_by('created_at', 'id')], [l.id for l in lines])

    def test_restoring_twice_is_refused_and_changes_nothing(self):
        line = self.line('拆除地面');self.line('拆除隔墙')
        event = self.remove(line)
        self.quote.refresh_from_db()
        quotes.restore_line(self.actor, self.quote.pk, self.quote.version, event.pk, str(line.id))
        self.quote.refresh_from_db();version = self.quote.version
        with self.assertRaises(IngestionError):
            quotes.restore_line(self.actor, self.quote.pk, version, event.pk, str(line.id))
        self.quote.refresh_from_db();self.assertEqual(self.quote.version, version);self.assertEqual(self.quote.lines.count(), 2)

    def test_event_of_another_quote_cannot_restore_here(self):
        line = self.line('拆除地面')
        event = self.remove(line)
        other = quotes.create(self.actor, '另一份报价')
        with self.assertRaises(IngestionError):
            quotes.restore_line(self.actor, other.pk, other.version, event.pk, str(line.id))
        self.assertFalse(QuoteLine.objects.filter(pk=line.id).exists())


class SearchTermTests(TestCase):
    def test_location_note_is_dropped_and_action_split_from_object(self):
        self.assertEqual(line_query('拆除地面（一层厨房）'), '拆除 地面')
        self.assertEqual(line_query('拆除隔墙(二层)'), '拆除 隔墙')
        self.assertEqual(line_query('地面保护地毯'), '地面 保护 地毯')
        self.assertEqual(line_query('强弱电管线设备拆除'), '强弱电管线设备 拆除')

    def test_a_name_that_is_only_a_note_is_kept(self):
        self.assertEqual(line_query('（一层）'), '一层')

    def test_spec_labels_are_not_search_words(self):
        self.assertEqual(line_spec('规格型号：300厚；做法说明：含积水清扫'), '300厚 含积水清扫')

    def test_user_terms_split_on_brackets_too(self):
        self.assertEqual(query_terms('风机盘管（吊顶式） DN20'), ['风机盘管', '吊顶式', 'DN20'])


class PriceFixture(QuoteFixture):
    def setUp(self):
        super().setUp()
        self.second = self.source('c', SECOND_BATCH, '2026/B座拆除报价.xlsx', '二贵工程')
        self.first = self.source('d', FIRST_BATCH, '2024/其他工程.xlsx', '老项目')
        self.count = 0

    def source(self, mark, root, path, project):
        return NativeExcelSource.objects.create(source_key=mark * 64, relative_path=path, original_root=root,
            source_sha256=mark * 64, size_bytes=1, document_stage_candidate='QUOTATION', project_group_candidate=project,
            business_directory='合成', building_hint='B座', parser_version='FIXTURE', parsing_state='PARSED',
            findings={'synthetic': True})

    def price(self, source, name, unit='m2', rate='25', specification=''):
        self.count += 1
        return NativeExcelPriceCandidate.objects.create(source=source, worksheet='清单', source_row=self.count + 1,
            table_header_row=1, item_name=name, specification=specification, unit=unit, quantity_raw='2', unit_price_raw=rate,
            amount_raw='50', recomputed_amount='50', amount_check='MONEY_MATCH', source_columns={'name': 1},
            price_stage_candidate='QUOTATION_UNCONFIRMED', row_fingerprint=format(self.count, '064d'))

    def search(self, **params):
        return self.client.get('/prices/unified/', params)

    def bill(self, name='拆除地面（一层厨房）', unit='m2', specification=''):
        self.line(name, unit=unit, specification=specification)
        return self.quote.lines.order_by('-created_at').first()


class PriceSearchTests(PriceFixture):
    def test_bill_name_finds_history_written_in_other_word_orders(self):
        wanted = [self.price(self.second, '地面拆除'), self.price(self.second, '拆除原有地面砖'),
                  self.price(self.second, '铲除', specification='拆除地面基层')]
        self.price(self.second, '拆除隔墙')
        rows = list(unified_queryset({'q': line_query('拆除地面（一层厨房）')}))
        self.assertEqual({r['item_id'].replace('-', '') for r in rows}, {r.pk.hex for r in wanted})

    def test_second_batch_first_then_first_batch_and_name_hits_lead(self):
        self.price(self.first, '拆除地面')
        spec_only = self.price(self.second, '基层处理', specification='拆除地面')
        named = self.price(self.second, '拆除地面')
        rows = [r for r in unified_queryset({'q': '拆除 地面'}) if not r['basis']]
        self.assertEqual([r['tier'] for r in rows], [1, 1, 2])
        self.assertEqual(rows[0]['item_id'].replace('-', ''), named.pk.hex)
        self.assertEqual(rows[1]['item_id'].replace('-', ''), spec_only.pk.hex)

    def test_conditions_combine(self):
        self.price(self.second, '拆除隔墙', unit='㎡', specification='24厚陶粒砖墙')
        self.price(self.second, '拆除隔墙', unit='m', specification='24厚陶粒砖墙')
        self.price(self.second, '拆除隔墙', unit='㎡', specification='轻钢龙骨')
        self.price(self.first, '拆除隔墙', unit='平方米', specification='24厚陶粒砖墙')
        rows = list(unified_queryset({'q': '拆除隔墙', 'spec': '陶粒', 'unit': 'm2', 'project': '二贵'}))
        self.assertEqual(len(rows), 1);self.assertEqual(rows[0]['unit_value'], '㎡')
        self.assertEqual(len(list(unified_queryset({'q': '拆除隔墙', 'spec': '陶粒', 'unit': 'm2'}))), 2)

    def test_every_match_is_reachable_by_page_without_a_cap(self):
        for n in range(95):self.price(self.second, f'拆除地面{n}')
        seen = set()
        for number in (1, 2, 3):
            page = self.search(q='拆除 地面', page=number).context['page']
            self.assertEqual(page.paginator.count, 95)
            seen |= {row['item_id'] for row in page.object_list}
        self.assertEqual(len(seen), 95)

    def test_paging_keeps_quote_line_and_conditions(self):
        target = self.bill()
        for n in range(45):self.price(self.second, f'拆除地面{n}')
        html = self.search(quote=self.quote.pk, replace=target.pk, q='拆除 地面', unit='m2').content.decode()
        link = re.search(r'href="(\?[^"]*page=2[^"]*)"', html).group(1)
        self.assertIn(f'quote={self.quote.pk}', link);self.assertIn(f'replace={target.pk}', link);self.assertIn('unit=m2', link)

    def test_old_pdf_candidates_stay_out_by_default(self):
        self.price(self.second, '拆除地面')
        kinds = {r['kind'] for r in unified_queryset({'q': '拆除'})}
        self.assertEqual(kinds, {'NATIVE'})
        sql = str(unified_queryset({'q': '拆除'}).query)
        self.assertNotIn(MachinePriceIntake._meta.db_table + '"."item_name', sql)
        self.assertIn(MachinePriceIntake._meta.db_table + '"."item_name', str(unified_queryset({'q': '拆除', 'include_pdf': '1'}).query))

    def test_unapproved_rows_are_shown_and_labelled_with_source_position(self):
        self.price(self.second, '拆除地面')
        html = self.search(q='拆除 地面').content.decode()
        self.assertIn('历史原件价', html);self.assertIn('第二批原生Excel', html)
        self.assertIn('清单 · 第2行', html);self.assertIn('金额已核验', html)
        self.assertNotIn('人工参考，未批准', html);self.assertNotIn('（待核）', html)
        self.assertIn('B座拆除报价.xlsx', html)

    def test_row_that_cannot_be_priced_stays_visible_without_a_selector(self):
        no_rate = self.price(self.second, '拆除地面', rate='-5')
        usable = self.price(self.second, '拆除地面石材')
        html = self.search(quote=self.quote.pk, q='拆除 地面').content.decode()
        self.assertIn('无有效单价', html)
        self.assertNotIn(f'value="NATIVE:{no_rate.pk}"', html)
        self.assertIn(f'value="NATIVE:{usable.pk}"', html)
        self.assertEqual(pricing_block({'kind': 'PARTIAL', 'rate': '12', 'unit_value': ' '}), '缺计量单位')
        self.assertEqual(pricing_block({'kind': 'PDF', 'rate': '12', 'unit_value': 'm2'}), '仅供追溯，不能组价')

    def test_bill_line_conditions_are_carried_in_and_editable(self):
        target = self.bill(specification='规格型号：300厚；做法说明：含积水清扫')
        response = self.search(quote=self.quote.pk, replace=target.pk, auto=1)
        self.assertEqual(response.status_code, 302)
        page = self.client.get(response['Location'])
        html = page.content.decode()
        self.assertEqual(page.context['filters']['q'], '拆除 地面');self.assertEqual(page.context['filters']['unit'], 'm2')
        self.assertEqual(page.context['filters']['prefer'], '300厚 含积水清扫')
        self.assertIn('正在为第1行选价', html);self.assertIn('name="q" value="拆除 地面"', html);self.assertIn('name="unit" value="m2"', html)

    def test_specification_ranks_first_and_never_hides_other_prices(self):
        other = self.price(self.second, '拆除地面', specification='地砖')
        fit = self.price(self.second, '拆除地面', specification='300厚含积水清扫做法')
        target = self.bill(specification='300厚')
        page = self.client.get(self.search(quote=self.quote.pk, replace=target.pk, auto=1)['Location'])
        rows = [r['item_id'].replace('-', '') for r in page.context['page'].object_list]
        self.assertEqual(rows, [fit.pk.hex, other.pk.hex])
        self.assertEqual(page.context['target']['spec_matches'], 1)
        narrowed = self.client.get('/prices/unified/' + page.context['target']['spec_url'])
        self.assertEqual(narrowed.context['page'].paginator.count, 1)

    def test_paged_search_keeps_the_preferred_specification(self):
        target = self.bill(specification='300厚')
        for n in range(45):self.price(self.second, f'拆除地面{n}')
        page = self.client.get(self.search(quote=self.quote.pk, replace=target.pk, auto=1)['Location'])
        html = page.content.decode()
        self.assertIn('name="prefer" value="300厚"', html)
        self.assertIn('prefer=300', re.search(r'href="(\?[^"]*page=2[^"]*)"', html).group(1))

    def test_quote_line_link_uses_the_carried_conditions(self):
        target = self.bill()
        self.assertIn(f'replace={target.pk}&amp;auto=1', self.client.get(self.url()).content.decode())

    def test_foreign_or_unknown_line_is_not_found(self):
        self.assertEqual(self.search(quote=self.quote.pk, replace=uuid.uuid4(), auto=1).status_code, 404)
        self.assertEqual(self.search(quote=self.quote.pk, replace='not-a-uuid').status_code, 404)


    def test_quote_detail_full_excel_search_is_default_and_preserves_quote(self):
        self.price(self.second, 'LED筒灯供货安装', unit='套', rate='325')
        html = self.client.get(self.url()).content.decode()
        self.assertIn('id="quote-all-search-form"', html)
        self.assertIn('href="#quote-search"', html)
        self.assertIn(f'action="/quotations/{self.quote.pk}/"', html)
        self.assertIn('name="excel_search" value="1"', html)
        self.assertIn('name="excel_q"', html)
        self.assertIn('查询全部Excel历史价格', html)
        self.assertIn('人工参考，未批准', html)
        self.assertIn('仅查询已批准历史单价', html)
        response = self.search(quote=self.quote.pk, q='LED筒灯')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['page'].paginator.count, 1)
        self.assertIn('LED筒灯供货安装', response.content.decode())
        self.assertIn('人工参考，未批准', response.content.decode())
        within = self.client.get(self.url(), {'excel_search': '1', 'excel_q': 'LED筒灯'})
        self.assertEqual(within.status_code, 200)
        self.assertEqual(within.context['excel_page'].paginator.count, 1)
        self.assertContains(within, '引用')
        self.assertContains(within, 'LED筒灯供货安装')
        self.assertContains(within, 'name="single_selection"')
        self.assertNotIn('name="include_pdf"', within.content.decode())
        script = (Path(quotes.__file__).parents[1] / 'workbench/static/workbench/quotation.js').read_text(encoding='utf8')
        self.assertIn('allSearchForm.addEventListener', script)
        self.assertIn('await saveDirty();', script)


class QuoteInlineExcelReferenceTests(PriceFixture):
    def test_search_stays_in_quote_and_row_reference_returns_to_the_line(self):
        one = self.price(self.second, '风机盘管', specification='FCU-03', unit='台', rate='429.74')
        other = self.price(self.second, '风机盘管送回风', specification='镀锌薄钢板', unit='m2', rate='153.93')
        page = self.client.get(self.url(), {'excel_search':'1', 'excel_q':'风机盘管'})
        html = page.content.decode()
        self.assertEqual(page.status_code, 200)
        self.assertEqual(page.context['excel_page'].paginator.count, 2)
        self.assertIn(f'name="single_selection" value="NATIVE:{one.pk}"', html)
        self.assertIn(f'name="single_selection" value="NATIVE:{other.pk}"', html)
        self.assertIn('name="reference_ack" value="yes" required', html)
        self.assertIn(f'action="/quotations/{self.quote.pk}/reference-candidates/"', html)
        self.assertNotIn('action="/prices/unified/"', html[html.index('id="quote-all-search-form"'):])
        version = self.quote.version
        data = {'single_selection': f'NATIVE:{one.pk}', 'version':version,
                'request_key':str(uuid.uuid4()), 'reference_ack':'yes'}
        response = self.client.post(f'/quotations/{self.quote.pk}/reference-candidates/', data)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.quote.lines.count(), 1)
        line = self.quote.lines.get()
        self.assertIn(f'focus={line.pk}', response['Location'])
        self.assertEqual(line.reference_snapshot['unit_price'], '429.74')
        self.assertEqual(line.reference_snapshot['status'], 'USER_SELECTED_REFERENCE_UNAPPROVED')
        self.assertEqual(line.reference_snapshot['name'], '风机盘管')
        self.quote.refresh_from_db()
        data['request_key'] = str(uuid.uuid4());data['version'] = self.quote.version
        duplicate = self.client.post(f'/quotations/{self.quote.pk}/reference-candidates/', data)
        self.assertEqual(duplicate.status_code, 302)
        self.assertEqual(self.quote.lines.count(), 1)
        self.assertIn(f'focus={line.pk}', duplicate['Location'])

    def test_ineligible_price_has_no_inline_reference_button(self):
        invalid = self.price(self.second,'风机盘管',rate='-5')
        valid = self.price(self.second,'风机盘管安装',rate='210')
        page = self.client.get(self.url(), {'excel_search':'1','excel_q':'风机盘管'})
        html=page.content.decode()
        self.assertIn('无有效单价，不能引用', html)
        self.assertNotIn(f'value="NATIVE:{invalid.pk}"', html)
        self.assertIn(f'name="single_selection" value="NATIVE:{valid.pk}"', html)
        self.assertEqual(self.quote.lines.count(), 0)

    def test_post_without_explicit_ack_cannot_change_quote(self):
        price = self.price(self.second,'风机盘管',rate='429.74')
        version = self.quote.version
        response=self.client.post(f'/quotations/{self.quote.pk}/reference-candidates/', {
            'single_selection':f'NATIVE:{price.pk}', 'version':version, 'request_key':str(uuid.uuid4())})
        self.assertEqual(response.status_code, 400)
        self.quote.refresh_from_db();self.assertEqual(self.quote.version, version)
        self.assertEqual(self.quote.lines.count(), 0)

    def test_paging_stays_within_quote_and_keeps_search_terms(self):
        for n in range(23):self.price(self.second,f'风机盘管{n}',rate='210')
        first=self.client.get(self.url(),{'excel_search':'1','excel_q':'风机盘管','excel_unit':'m2'})
        self.assertEqual(first.context['excel_page'].paginator.count,23)
        self.assertIn('excel_page=2', first.context['excel_next_url'])
        self.assertIn('excel_unit=m2', first.context['excel_next_url'])
        self.assertIn(f'/quotations/{self.quote.pk}/?',first.context['excel_next_url'])
        second=self.client.get(first.context['excel_next_url'])
        self.assertEqual(second.context['excel_page'].number,2)
        self.assertEqual(len(second.context['excel_page']),3)

    def test_full_price_library_still_supports_batch_and_one_row_actions(self):
        usable=self.price(self.second,'风机盘管',rate='210')
        blocked=self.price(self.second,'风机盘管缺单价',rate='-6')
        page=self.search(quote=self.quote.pk,q='风机盘管')
        html=page.content.decode()
        self.assertIn(f'name="single_selection" value="NATIVE:{usable.pk}"',html)
        self.assertNotIn(f'name="single_selection" value="NATIVE:{blocked.pk}"',html)
        self.assertIn('name="selection"',html)
        self.assertIn('加入当前报价（所选清单）',html)


class AdoptedReferenceStaysLabelledTests(PriceFixture):
    def adopt(self, target, price):
        self.quote.refresh_from_db()
        return self.client.post(f'/quotations/{self.quote.pk}/reference-candidates/', {'single_selection': f'NATIVE:{price.pk}',
            'version': self.quote.version, 'request_key': str(uuid.uuid4()), 'reference_ack': 'yes', 'replace': str(target.pk)})

    def test_equivalent_unit_is_adopted_and_marked_unapproved_everywhere(self):
        target = self.bill();target.quantity = '4';target.save(update_fields=['quantity'])
        price = self.price(self.second, '拆除地面', unit='㎡', rate='30')
        response = self.adopt(target, price)
        self.assertEqual(response.status_code, 302);self.assertIn(f'focus={target.pk}', response['Location'])
        target.refresh_from_db();snapshot = target.reference_snapshot
        self.assertEqual(snapshot['unit'], 'm2');self.assertEqual(snapshot['name'], '拆除地面（一层厨房）')
        self.assertEqual(snapshot['unit_price'], '30');self.assertEqual(snapshot['status'], 'USER_SELECTED_REFERENCE_UNAPPROVED')
        self.assertEqual(target.quantity, '4');self.assertEqual(target.origin, 'manual')
        evidence = snapshot['reference_evidence']
        self.assertEqual((evidence['sheet'], evidence['row'], evidence['status']), ('清单', price.source_row, 'MONEY_MATCH'))
        self.assertEqual(evidence['path'], '2026/B座拆除报价.xlsx')
        html = self.client.get(self.url()).content.decode()
        self.assertIn('<span class="tag tag-warn">人工参考，未批准</span>', html)
        self.assertIn('清单 · 第2行', html)
        history = self.client.get(f'/quotations/{self.quote.pk}/history/').content.decode()
        self.assertIn('人工参考，未批准', history)
        book = load_workbook(io.BytesIO(export_quote(self.quote)))
        main = [c.value for c in book['工程报价书'][8]]
        self.assertEqual((main[6], main[8]), (30, '人工参考，未批准'))
        source = [c.value for c in book['来源参考记录'][2]]
        self.assertEqual(source[1], '人工参考，未批准');self.assertEqual(source[8], '人工参考，未批准')
        self.assertEqual((source[3], source[4], source[5]), ('2026/B座拆除报价.xlsx', '清单', price.source_row))

    def test_a_different_unit_is_still_refused(self):
        target = self.bill()
        price = self.price(self.second, '拆除地面', unit='m', rate='30')
        self.assertEqual(self.adopt(target, price).status_code, 400)
        target.refresh_from_db();self.assertIsNone(target.reference_snapshot.get('reference_evidence'))

    def test_saved_lines_from_before_this_wording_export_the_same_label(self):
        target = self.bill()
        price = self.price(self.second, '拆除地面', rate='30')
        self.adopt(target, price)
        target.refresh_from_db();target.reference_snapshot['stage_label'] = '人工参考组价；不是已批准历史引用'
        target.save(update_fields=['reference_snapshot'])
        book = load_workbook(io.BytesIO(export_quote(self.quote)))
        self.assertEqual(book['工程报价书'][8][8].value, '人工参考，未批准')


class BatchSuggestionTests(PriceFixture):
    def suggest(self):
        with patch('backend.analysis.semantic.scores', side_effect=lambda actor, documents, text: [0.5] * len(documents)):
            return assist.suggest(self.actor, self.quote.pk, [])[1]

    def test_lists_more_than_five_and_counts_all_matches(self):
        self.bill()
        for n in range(30):self.price(self.second, f'拆除地面石材{n}', rate=str(20 + n))
        row = self.suggest()[0]
        self.assertGreater(len(row['matches']), 5);self.assertEqual(row['total'], 30)

    def test_page_shows_source_status_and_a_way_to_everything(self):
        target = self.bill()
        self.price(self.second, '拆除地面石材')
        with patch('backend.analysis.semantic.scores', side_effect=lambda actor, documents, text: [0.5] * len(documents)):
            html = self.client.post(f'/analysis/quotations/{self.quote.pk}/', {'action': 'suggest'}).content.decode()
        self.assertIn('人工参考，未批准', html);self.assertIn('清单 · 第2行', html)
        self.assertIn(f'replace={target.pk}&amp;auto=1', html);self.assertIn('共 <b>1</b> 条', html)
