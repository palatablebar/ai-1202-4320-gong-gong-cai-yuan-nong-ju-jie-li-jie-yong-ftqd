from toolturn.desk import principal
from toolturn.primitives import Problem
from tests import Workspace


def make_row(key, waiting_since, *, at, closes=None, revision=1, label=None):
    return {
        'key': key, 'revision': revision, 'label': label or f'农具-{key}',
        'market': 'garden', 'group': 'north',
        'opens': at - 3600, 'closes': closes or at + 30000,
        'audience': ['reader', 'reviewer'], 'tags': ['菜园', '工具'],
        'body': '菜园工具短柄除草锄在北区交接，轮值员须等清土后登记下一个借用人。',
        'fields': {'capacity': 1, 'cleaning_min': 12, 'handoff': 'north',
                   'material': 'soil', 'minutes': 180, 'tool_type': 'hoe',
                   'waiting_since': waiting_since},
    }


class TestRelayPagination(Workspace):
    """续翻（follows 接力）必须在实时换榜下做到无重无漏。"""

    base_facts = {
        'tool_types': ['hoe'], 'material': 'soil',
        'start': 1796177100, 'end': 1796181300,
        'station': 'north', 'walk_penalty': 15, 'borrower': 'gardener-a',
    }

    def catalog(self, keys_with_wait):
        at = self.at
        rows = [make_row(key, at - offset, at=at) for key, offset in keys_with_wait]
        self.desk.stage({'batch': 'relay-shipment', 'rows': rows})
        self.desk.release({'batch': 'relay-shipment', 'expected': 0,
                           'aliases': self.case['aliases'], 'at': at})

    def page(self, request, follows=None, at=None, limit=2):
        body = {'at': self.at if at is None else at, 'request': request,
                'query': '借 菜园小锄' if follows is None else '还有呢',
                'facts': self.base_facts, 'limit': limit}
        if follows:
            body['follows'] = follows
        return self.desk.lookup(body, self.reader)

    def test_follow_pages_cover_each_offer_exactly_once(self):
        # 沿前单续翻：已出示的农具不再出现，前后页无重无漏。
        self.catalog([('t1', 900), ('t2', 600), ('t3', 300), ('t4', 60)])
        first = self.page('p1')
        self.assertEqual([row['key'] for row in first['rows']], ['t1', 't2'])
        self.assertTrue(first['continuation']['has_more'])
        self.assertEqual(first['continuation']['shown'], ['t1', 't2'])

        second = self.page('p2', follows='p1')
        self.assertEqual([row['key'] for row in second['rows']], ['t3', 't4'])
        self.assertFalse(second['continuation']['has_more'])
        # 第二页把首页两件计入 skipped，不再重复出示。
        self.assertEqual(second['continuation']['skipped_already_shown'], 2)

        third = self.page('p3', follows='p2')
        self.assertEqual(third['rows'], [])
        self.assertEqual(third['status'], 'insufficient_evidence')

        shown = [row['key'] for page in (first, second, third) for row in page['rows']]
        self.assertEqual(shown, ['t1', 't2', 't3', 't4'])
        self.assertEqual(len(shown), len(set(shown)))

    def test_chain_longer_than_one_page_keeps_rank_order(self):
        self.catalog([('t1', 800), ('t2', 500), ('t3', 200)])
        p1 = self.page('c1', limit=1)
        p2 = self.page('c2', follows='c1', limit=1)
        p3 = self.page('c3', follows='c2', limit=1)
        p4 = self.page('c4', follows='c3', limit=1)
        self.assertEqual([r['key'] for r in p1['rows']], ['t1'])
        self.assertEqual([r['key'] for r in p2['rows']], ['t2'])
        self.assertEqual([r['key'] for r in p3['rows']], ['t3'])
        self.assertEqual(p4['rows'], [])
        # 每张回执都把链上累计的已出示集合带在 continuation 里。
        self.assertEqual(p3['continuation']['shown'], ['t1', 't2', 't3'])

    def test_withdrawn_or_occupied_alternatives_drop_immediately(self):
        # 报修撤回 / 借具时段被占满：旧备选立即失效，从排位撤下。
        later = self.at + 120
        start, end = self.base_facts['start'], self.base_facts['end']
        closes = start + 5400
        at = self.at
        rows = [make_row('t1', at - 900, at=at, closes=closes),
                make_row('t2', at - 600, at=at, closes=closes),
                make_row('t3', at - 300, at=at, closes=closes),
                make_row('t4', at - 60, at=at, closes=closes)]
        self.desk.stage({'batch': 'relay-shipment', 'rows': rows})
        self.desk.release({'batch': 'relay-shipment', 'expected': 0,
                           'aliases': self.case['aliases'], 'at': at})
        first = self.page('w1')
        self.assertEqual([r['key'] for r in first['rows']], ['t1', 't2'])

        self.desk.update({'event': 'block-t3', 'kind': 'block', 'target': 't3',
                          'revision': 1, 'at': later - 70, 'data': {}})
        # 预约窗口与借用窗口完全重叠，挂牌尾部放不下第二轮，t4 时段被占满。
        self.desk.update({'event': 'book-t4', 'kind': 'reservation', 'target': 't4',
                          'revision': 1, 'at': later - 60,
                          'data': {'request': 'other-gardener', 'opens': start, 'closes': end}})
        second = self.page('w2', follows='w1', at=later)
        self.assertEqual(second['rows'], [])
        self.assertEqual(second['filters'].get('CLEANING_HANDOFF_OCCUPIED'), 1)
        self.assertNotIn('t3', second['continuation']['shown'])
        self.assertNotIn('t4', [r['key'] for r in second['rows']])

    def test_restored_tool_is_recallable_but_shown_ones_stay_deduped(self):
        # 提前归还并清理完（resume）的农具这轮还能翻到；曾出示过的不重复。
        self.catalog([('t1', 900), ('t2', 600), ('t3', 300), ('t4', 60)])
        later = self.at + 120
        self.page('r1')
        self.desk.update({'event': 'block-t3', 'kind': 'block', 'target': 't3',
                          'revision': 1, 'at': later - 70, 'data': {}})
        blocked = self.page('r2', follows='r1', at=later)
        self.assertNotIn('t3', [r['key'] for r in blocked['rows']])
        self.assertEqual([r['key'] for r in blocked['rows']], ['t4'])

        self.desk.update({'event': 'resume-t3', 'kind': 'resume', 'target': 't3',
                          'revision': 1, 'at': later + 10, 'data': {}})
        recalled = self.page('r3', follows='r2', at=later + 20)
        self.assertEqual([r['key'] for r in recalled['rows']], ['t3'])
        # t1/t2 早已出示，即便排位变化也不会再次出现。
        again = self.page('r4', follows='r3', at=later + 30)
        self.assertEqual(again['rows'], [])

    def test_newly_listed_compliant_tool_enters_later_page_without_duplicates(self):
        # 实时换榜：新上架且排在最前的备选不能挤掉已出示项，也不能漏。
        self.catalog([('t1', 900), ('t2', 600), ('t3', 300), ('t4', 60)])
        first = self.page('n1')
        self.assertEqual([r['key'] for r in first['rows']], ['t1', 't2'])

        self.desk.stage({'batch': 'relay-added',
                         'rows': [make_row('t0', self.at - 100000, at=self.at)]})
        self.desk.release({'batch': 'relay-added', 'expected': 1, 'at': self.at + 10})
        second = self.page('n2', follows='n1', at=self.at + 20)
        self.assertEqual([r['key'] for r in second['rows']], ['t0', 't3'])
        third = self.page('n3', follows='n2', at=self.at + 30)
        self.assertEqual([r['key'] for r in third['rows']], ['t4'])
        union = [r['key'] for page in (first, second, third) for r in page['rows']]
        self.assertEqual(sorted(union), ['t0', 't1', 't2', 't3', 't4'])

    def test_relay_chain_is_scoped_to_owner_and_rejects_loops(self):
        self.catalog([('t1', 900), ('t2', 600)])
        self.page('o1')
        other = principal('reader', 'another-reader')
        body = {'at': self.at, 'request': 'o2', 'query': '还有呢',
                'follows': 'o1', 'facts': self.base_facts, 'limit': 2}
        with self.assertRaisesRegex(Problem, 'UNKNOWN_PREVIOUS_REQUEST'):
            self.desk.lookup(body, other)
        # 自引用在请求层就被拒绝（使用独立请求号，避免先撞幂等键冲突）。
        with self.assertRaisesRegex(Problem, 'SELF_REFERENCE'):
            self.page('o3', follows='o3')
