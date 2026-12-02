import json
from pathlib import Path
from unittest import TestCase

from locationclause.schema import PermitQuestion, PermittedPassage, PermitReview
from locationclause.revision_embargo import service
from locationclause.revision_embargo import decisions as engine


DATA = json.loads((Path(__file__).resolve().parents[1] / 'sample_data' / 'warehouse_location_permits.json').read_text(encoding='utf-8'))
ROWS = DATA['seed']['operations']['revision_embargo']
BASE_FACTS = ('location_id', 'shoot_context', 'permit_at')
CLOCK = DATA['demand']['at']


def incoming(at=CLOCK, **shoot_facts):
    request = DATA['demand'] | {'at': at, 'facts': {name: value for name, value in DATA['demand']['facts'].items()
                                                    if name in BASE_FACTS} | shoot_facts}
    return PermitReview(PermitQuestion.parse(request))



def ready(values, **request):
    frame = incoming(**request)
    frame.visible_passages['option'] = PermittedPassage('option','candidate','north',values)
    return frame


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


    def test_blocks_future_edition(self):
        field = ROWS[0]['field']
        future = ready({'clause_family': 'series', field: CLOCK+1})
        service.evaluate(future, ROWS)
        self.assertEqual(future.restricted_hits['permit_superseded'], 1)

    def test_selects_newest_for_family(self):
        field = ROWS[0]['field']
        trial = ready({'clause_family': 'series', field: CLOCK-1})
        for ref in ('old', 'earlier'):
            trial.visible_passages[ref] = PermittedPassage(ref, 'old', 'north', {'clause_family':'series', field:CLOCK-30})
        service.evaluate(trial, ROWS)
        self.assertEqual(trial.visible_passages['option'].shoot_facts['edition_stamp'], CLOCK-1)
        self.assertEqual(len(trial.visible_passages), ROWS[0]['tenure'])

    def test_plain_query_cannot_read_ahead(self):
        field = ROWS[0]['field']
        too_soon = ready({'clause_family':'series', field:CLOCK+2}, **{'permit_at': CLOCK+300})
        service.evaluate(too_soon, ROWS)
        self.assertNotIn('option', too_soon.visible_passages)
