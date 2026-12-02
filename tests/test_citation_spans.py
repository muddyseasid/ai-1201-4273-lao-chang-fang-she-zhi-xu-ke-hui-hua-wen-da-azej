import json
from pathlib import Path
from unittest import TestCase

from locationclause.schema import PermitQuestion, PermittedPassage, PermitReview
from locationclause.citation_spans import service
from locationclause.citation_spans import decisions as engine


DATA = json.loads((Path(__file__).resolve().parents[1] / 'sample_data' / 'warehouse_location_permits.json').read_text(encoding='utf-8'))
ROWS = DATA['seed']['operations']['citation_spans']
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


    def test_source_character_offsets(self):
        # TRAP-45: character offsets use original text, including full width and astral characters.
        original = '  📋 ＫＯＺＯ 重量。第二条与旧政策无关。'
        permit_citations = engine.quotes(original, {'kozo'}, ROWS[0])[0]
        hits, start, end, excerpt = permit_citations
        self.assertEqual(hits, 1)
        self.assertEqual((start, excerpt), (2, '📋 ＫＯＺＯ 重量。'))
        self.assertEqual(original[start:end], excerpt)

    def test_missing_relevant_content_removes_passage(self):
        absent = ready({'clause_version':'issue-41','field':'nothing close'})
        service.evaluate(absent, ROWS)
        self.assertEqual(absent.restricted_hits['permit_no_evidence'], 1)

    def test_output_span_is_tied_to_version(self):
        snippet = '。'.join([DATA['demand']['query'], 'current end'])
        found = ready({'clause_version':'issue-51','field':snippet})
        service.evaluate(found, ROWS)
        citation = found.visible_passages['option'].shoot_facts['citations'][0]
        self.assertEqual((citation['version'],citation['excerpt']), ('issue-51', DATA['demand']['query'] + '。'))
