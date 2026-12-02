"""会话续问回归：换场地继承拍摄事项、权限收回不泄露、数值不串轮、旧俗称时限记忆。"""

import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from unittest import TestCase

from locationclause.desk import PermitDesk
from locationclause.schema import ContractError, PermitQuestion, PermitReview
from locationclause.shoot_terms import rewrite as rewrite_engine


DATA = json.loads(
    (Path(__file__).resolve().parents[1] / 'sample_data' / 'warehouse_location_permits.json')
    .read_text(encoding='utf-8')
)
CLOCK = DATA['demand']['at']
OLD_FACTS = dict(DATA['demand']['facts'])
SWITCH_FACTS = {
    'location_id': 'west-yard',
    'shoot_context': ['night', 'lighting'],
    'permit_at': CLOCK,
    'min_area_capacity': 28.0,
    'max_lot_distance': 30.0,
    'min_escort_count': 2.0,
}


def colloquial_world():
    """两个场地、一条旧俗称词条的最小可检索台账。"""
    return {
        'command': 'seed-colloquial',
        'expected': 0,
        'reason': '会话俗称记忆回归',
        'operations': {
            'shoot_terms': [
                {'ref': 'term-night', 'form': '夜拍', 'expansions': ['夜间拍摄'],
                 'scope': 'desk', 'priority': 4, 'starts': 19700},
                {'ref': 'term-alias', 'form': '棚里拍', 'expansions': ['夜拍'],
                 'scope': 'desk', 'priority': 6, 'starts': 19700},
            ],
            'permit_passages': [
                {'ref': 'p-old', 'label': '二号厂房夜拍条款', 'group': 'north',
                 'location_code': 'plant-2',
                 'field': '夜拍 照明须使用低温灯具。二号厂房 人员从东门登记。',
                 'keywords': ['场地许可', '夜间拍摄'], 'starts': 19700, 'ends': None,
                 'quality': 0.86, 'topics': ['night', 'lighting'],
                 'access_class': 'site', 'clause_family': 'fam-night',
                 'issued_at': 19988, 'clause_version': 'v-old',
                 'area_capacity': 24.0, 'lot_distance': 36.0,
                 'security_escort': 1.0, 'lighting_noise': 42.0},
                {'ref': 'p-new', 'label': '南库夜拍条款', 'group': 'south',
                 'location_code': 'store-south',
                 'field': '南库 夜拍 照明应在离场前办理验收。',
                 'keywords': ['场地许可', '夜间拍摄'], 'starts': 19700, 'ends': None,
                 'quality': 0.76, 'topics': ['night', 'lighting'],
                 'access_class': 'site', 'clause_family': 'fam-night',
                 'issued_at': 19990, 'clause_version': 'v-new',
                 'area_capacity': 28.0, 'lot_distance': 29.75,
                 'security_escort': 2.0, 'lighting_noise': 37.5},
            ],
            'location_context': [
                {'ref': 'lc-1', 'starts': 19100, 'weight': 0.55,
                 'tags': ['night', 'lighting'], 'minimum': 0.12, 'boost': 0.7},
            ],
            'permit_entitlement': [
                {'ref': 'ep-site', 'starts': 19100, 'weight': 0.55,
                 'target': 'site', 'actors': ['operator'], 'allowed': True},
            ],
            'revision_embargo': [
                {'ref': 're-1', 'starts': 19100, 'weight': 0.55,
                 'field': 'issued_at', 'ceiling': 20200, 'tenure': 1},
            ],
            'citation_spans': [
                {'ref': 'cs-1', 'starts': 19100, 'weight': 0.55,
                 'sentences': 2, 'minimum': 1, 'limit': 132},
            ],
            'permit_answer': [
                {'ref': 'pa-1', 'starts': 19880, 'group_cap': 2, 'min_score': 0},
            ],
        },
    }


class TestSessionContinuity(TestCase):
    def setUp(self):
        self.root = TemporaryDirectory()
        self.addCleanup(self.root.cleanup)
        self.engine = PermitDesk(Path(self.root.name) / 'session.sqlite3')

    def ask(self, query, thread, at, facts, actor='operator', scope='desk'):
        return self.engine.lookup({
            'query': query, 'at': at, 'actor': actor, 'scope': scope,
            'limit': 5, 'facts': facts, 'thread': thread,
        })

    def latest_clue(self, thread, actor='operator', scope='desk'):
        db = sqlite3.connect(self.engine.journal.filename)
        try:
            row = db.execute(
                'SELECT clue FROM lookups WHERE actor=? AND thread=? AND scope=? '
                'ORDER BY id DESC LIMIT 1',
                (actor, thread, scope),
            ).fetchone()
        finally:
            db.close()
        return json.loads(row[0]) if row and row[0] else {}

    def test_venue_switch_carries_shoot_matters_without_old_venue_or_thresholds(self):
        self.engine.publish(DATA['seed'])
        first = self.ask(DATA['demand']['query'], 'venue-switch', CLOCK, OLD_FACTS)
        self.assertEqual([item['ref'] for item in first['result']], ['replacement-a'])

        follow = self.ask('那条呢', 'venue-switch', CLOCK + 10, SWITCH_FACTS)
        self.assertEqual([item['ref'] for item in follow['result']], ['replacement-b'])
        self.assertEqual(
            follow['result'][0]['citations'][0]['excerpt'],
            '夜拍 照明 应在离场前办理验收。',
        )
        self.assertTrue(follow['context']['continued'])
        rewritten = follow['context']['rewritten']
        self.assertNotIn('二号厂房', rewritten)
        self.assertNotIn('east-yard', rewritten)
        self.assertNotRegex(rewritten, r'[0-9０-９]')
        self.assertIn('夜拍', rewritten)
        self.assertIn('照明', rewritten)

        memory = self.latest_clue('venue-switch')
        self.assertEqual(memory['v'], 1)
        self.assertEqual(memory['venue']['location_id'], 'west-yard')
        self.assertFalse(any('二号厂房' in token or any(c.isdigit() for c in token)
                             for token in memory['cues']))

    def test_changed_headcount_and_distance_do_not_reuse_old_values(self):
        self.engine.publish(DATA['seed'])
        self.ask(DATA['demand']['query'], 'numbers', CLOCK, OLD_FACTS)
        # 新人数/距离下，旧东厂条款因新门槛被淘汰，南库条款满足新数值并被逐条引用。
        follow = self.ask('那条呢', 'numbers', CLOCK + 10, SWITCH_FACTS)
        self.assertEqual([item['ref'] for item in follow['result']], ['replacement-b'])
        criteria = follow['result'][0].get('criteria', {})
        self.assertEqual(criteria['min_area_capacity']['request'], 28.0)
        self.assertEqual(criteria['max_lot_distance']['request'], 30.0)
        self.assertEqual(criteria['min_escort_count']['request'], 2.0)
        self.assertNotIn('conflicting_query_measurement', json.dumps(follow))

    def test_old_colloquial_alias_survives_dictionary_update_within_window(self):
        self.engine.publish(colloquial_world())
        facts_old = {'location_id': 'plant-2', 'shoot_context': ['night'],
                     'permit_at': CLOCK, 'min_area_capacity': 24.0,
                     'max_lot_distance': 36.0, 'min_escort_count': 1.0}
        first = self.ask('棚里拍', 'colloquial', CLOCK, facts_old)
        self.assertEqual([item['ref'] for item in first['result']], ['p-old'])
        self.assertEqual(first['result'][0]['citations'][0]['excerpt'],
                         '夜拍 照明须使用低温灯具。')

        # 词典更新：旧俗称词条被删除，新词典不再包含“棚里拍”。
        self.engine.publish({
            'command': 'drop-colloquial', 'expected': 1,
            'reason': '词典更新移除旧俗称',
            'operations': {'shoot_terms': [{'ref': 'term-alias', 'delete': True}]},
        })

        follow = self.ask('那条呢', 'colloquial', CLOCK + 50, facts_old)
        self.assertEqual([item['ref'] for item in follow['result']], ['p-old'])
        self.assertTrue(follow['context']['continued'])
        self.assertEqual(follow['context']['alias_memory'], ['term-alias'])
        self.assertEqual(follow['result'][0]['citations'][0]['source'], 'p-old')

        # 续问中直接复用先前俗称（自然句式）同样能在时限内认出。
        repeat = self.ask('棚里拍还有什么条款', 'colloquial', CLOCK + 60, facts_old)
        self.assertEqual([item['ref'] for item in repeat['result']], ['p-old'])

        # 超出 900 秒记忆窗口后，旧俗称不再被继承。
        expired = self.ask('那条呢', 'colloquial', CLOCK + 1000, facts_old)
        self.assertEqual(expired['result'], [])
        self.assertNotIn('continued', expired['context'])

    def test_revoked_entitlement_keeps_unauthorized_clauses_out_of_recall(self):
        self.engine.publish(DATA['seed'])
        initial = self.ask(DATA['demand']['query'], 'counter-11', CLOCK, OLD_FACTS)
        source = initial['result'][0]['citations'][0]['source']
        self.engine.publish(DATA['change'])

        hidden = self.ask(DATA['degraded']['query'], 'counter-11',
                          DATA['degraded']['at'], DATA['degraded']['facts'])
        self.assertEqual(hidden['result'], [])
        self.assertTrue(hidden['context']['continued'])
        self.assertEqual(hidden['context']['recall'],
                         {'terms': 0, 'location_context': 0})
        self.assertNotIn(source, json.dumps(hidden['result'], ensure_ascii=False))

        self.engine.publish(DATA['restore'])
        recheck = self.ask(DATA['recheck']['query'], 'counter-11',
                           DATA['recheck']['at'], DATA['recheck']['facts'])
        self.assertEqual(recheck['result'], [])

        guest = self.engine.lookup(DATA['recheck'] | {'actor': 'guest', 'scope': 'other'})
        self.assertNotIn('continued', guest['context'])

    def test_lookup_only_returns_clauses_and_never_opens_approval(self):
        self.engine.publish(DATA['seed'])
        answer = self.ask(DATA['demand']['query'], 'approval-guard', CLOCK, OLD_FACTS)
        self.assertTrue(answer['result'])
        for item in answer['result']:
            self.assertTrue(item['citations'])
        blob = json.dumps(answer, ensure_ascii=False)
        for forbidden in ('审批单', 'approval_ticket', 'work_order', 'ticket'):
            self.assertNotIn(forbidden, blob)
        with self.assertRaises(ContractError) as seen:
            self.engine.feedback({'exposure': 1})
        self.assertEqual(seen.exception.code, 'unsupported_feedback')

    def test_legacy_plain_clue_is_sanitized_on_carry(self):
        request = DATA['demand']
        frame = PermitReview(PermitQuestion.parse(request))
        frame.earlier_question = {
            'clue': '二号厂房 夜拍 照明 min_escort_count 1 人',
            'scope': 'desk', 'search_at': CLOCK - 1,
        }
        carried = rewrite_engine.carry_context(frame, '那条呢')
        self.assertNotIn('二号厂房', carried)
        self.assertNotIn('min_escort_count', carried)
        self.assertNotIn('1', carried)
        self.assertIn('夜拍', carried)
        self.assertTrue(frame.internal['carried'])
