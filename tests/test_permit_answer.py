import json
from pathlib import Path
from unittest import TestCase

from locationclause.schema import PermitQuestion, PermittedPassage, PermitReview
from locationclause.permit_answer import service
from locationclause.permit_answer import publication as engine


DATA = json.loads((Path(__file__).resolve().parents[1] / 'sample_data' / 'warehouse_location_permits.json').read_text(encoding='utf-8'))
ROWS = DATA['seed']['operations']['permit_answer']
BASE_FACTS = ('location_id', 'shoot_context', 'permit_at')
CLOCK = DATA['demand']['at']


def incoming(at=CLOCK, **shoot_facts):
    request = DATA['demand'] | {'at': at, 'facts': {name: value for name, value in DATA['demand']['facts'].items()
                                                    if name in BASE_FACTS} | shoot_facts}
    return PermitReview(PermitQuestion.parse(request))


class TestBusinessRules(TestCase):
    def test_reject_duplicate_references(self):
        # TRAP-14: same sheet has two competing updates for a single business key.
        updates = [ROWS[0], ROWS[0]]
        stored, denied = service.apply_patch([], updates, 1)
        self.assertEqual(stored, [])
        self.assertEqual([row['code'] for row in denied], ['duplicate_patch_key'] * 2)

    def test_all_supplied_rows_round_trip(self):
        stored, denied = service.apply_patch([], ROWS, 1)
        self.assertEqual(denied, [])
        self.assertEqual(len(stored), len(ROWS))
        actual = [type(row['ref']) for row in stored]
        self.assertEqual(actual, [str] * len(ROWS))

    def test_tombstone_writes_one_record(self):
        stored, _ = service.apply_patch([], ROWS, 1)
        after, denied = service.apply_patch(stored, [{'ref': ROWS[0]['ref'], 'delete': True}], 2)
        self.assertEqual(denied, [])
        self.assertEqual(len(after), len(stored) - 1)
        self.assertNotIn(ROWS[0]['ref'], {row['ref'] for row in after})


    def test_empty_decision(self):
        # TRAP-43: a result with no entries has an explicit empty business action.
        result = incoming()
        service.evaluate(result, ROWS)
        self.assertEqual(result.permit_citations, [])
        self.assertTrue(result.permit_trace['decision'].endswith('_no_action'))

    def test_output_rejects_below_minimum(self):
        result = incoming()
        result.visible_passages['weak'] = PermittedPassage('weak', 'evidence', 'one', {}).vote('match', -1.)
        service.evaluate(result, ROWS)
        self.assertEqual(result.restricted_hits['below_evidence_floor'], 1)
        self.assertEqual(result.permit_citations, [])

    def test_publication_respects_group_cap(self):
        result = incoming()
        result.visible_passages = {ref: PermittedPassage(ref, 'available', 'north', {}).vote('match', float(score))
                          for score, ref in enumerate(('key-a', 'key-b', 'key-c'), 1)}
        service.evaluate(result, [dict(ROWS[0], group_cap=1)])
        self.assertEqual([row['ref'] for row in result.permit_citations], ['key-c'])
        self.assertEqual(result.restricted_hits['publication_group_limit'], 2)
