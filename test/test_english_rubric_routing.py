"""Frozen routing must not change when requirement prose is translated."""
from unittest import TestCase

from pipeline.eval.whitebox.core import criteria


class EnglishRubricRoutingTests(TestCase):
    def test_feedback_fallback_accepts_translated_rows(self):
        for label in ('Required Row', 'Requirement row', '\u8981\u6c42\u884c'):
            for separator in ('|', '｜'):
                for trailing in ('', separator):
                    with self.subTest(label=label, separator=separator, trailing=trailing):
                        text = 'Table fields | Event | Visual | Sound | End |\n' + separator.join(
                            [label, 'Hit', 'Red flash', 'Impact sound', 'After 100 ms']) + trailing
                        result = criteria._route_visual(self.subcheck(text, None))
                        self.assertEqual(result[:3], (criteria.GAMENESS, 'visual', 'feedback'))
                        self.assertIn('[Hit]', result[3])
                        self.assertIn('[After 100 ms]', result[3])
                        self.assertNotIn('Impact sound', result[3])
                        self.assertTrue(result[4]['requires_temporal_evidence'])

    def test_feedback_fallback_rejects_missing_end_condition(self):
        with self.assertRaisesRegex(ValueError, 'malformed frozen feedback table'):
            criteria._route_visual(self.subcheck('Required Row | Hit | Red flash | Sound |', None))

    def subcheck(self, text, route):
        return dict(id='fixture.1', text=text, requirement_ids=['W01'],
                    topic='English topic', _column='G', evaluation_route=route)

    def test_reference_route_is_independent_of_translated_keywords(self):
        route = dict(metric=criteria.INPUT, mode='reference', group='fixture.1',
                     requirement_suffix=' Compare the supplied reference.', extra={})
        result = criteria._route_visual(self.subcheck('A recognizable harbor.', route))
        self.assertEqual(result[:3], (criteria.INPUT, 'reference', 'fixture.1'))
        self.assertEqual(result[3], 'A recognizable harbor. Compare the supplied reference.')

    def test_temporal_requirement_survives_english_prose(self):
        route = dict(metric=criteria.GAMENESS, mode='visual', group='feedback',
                     extra={'requires_temporal_evidence': True})
        self.assertTrue(criteria._route_visual(self.subcheck('The indicator pulses.', route))[4]
                        ['requires_temporal_evidence'])

    def test_exclusion_survives_english_prose(self):
        self.assertIsNone(criteria._route_visual(
            self.subcheck('Play a confirmation sound.', {'excluded': True})))

    def test_feedback_table_retains_event_and_end_condition(self):
        route = dict(metric=criteria.GAMENESS, mode='visual', group='feedback',
                     feedback_table=True, extra={'requires_temporal_evidence': True})
        result = criteria._route_visual(self.subcheck(
            'Requirement row | Hit | Red flash | Impact sound | After 100 ms', route))
        self.assertIn('[Hit]', result[3])
        self.assertIn('[Red flash]', result[3])
        self.assertIn('[After 100 ms]', result[3])
        self.assertNotIn('Impact sound', result[3])
        self.assertTrue(result[4]['requires_temporal_evidence'])

    def test_malformed_feedback_table_fails_instead_of_dropping_constraints(self):
        route = dict(metric=criteria.GAMENESS, mode='visual', group='feedback',
                     feedback_table=True, extra={})
        with self.assertRaisesRegex(ValueError, 'malformed frozen feedback table'):
            criteria._route_visual(self.subcheck('Requirement row | Hit | Red flash', route))

    def test_feedback_header_is_not_mistaken_for_event_evidence(self):
        route = dict(metric=criteria.GAMENESS, mode='visual', group='feedback',
                     feedback_table=True, feedback_row_index=1,
                     extra={'requires_temporal_evidence': True})
        text = ('Table fields | Event | Visual | Sound | End |\n'
                'Required row | Hit | Red flash | Impact sound | After 100 ms |')
        result = criteria._route_visual(self.subcheck(text, route))
        self.assertIn('[Hit]', result[3])
        self.assertIn('[After 100 ms]', result[3])
        self.assertNotIn('[Event]', result[3])
