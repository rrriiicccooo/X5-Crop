from dataclasses import replace
import unittest

from tools.tests.template_test_support import phase_edge, phase_template
from x5crop.domain import ObservationId
from x5crop.detection.photo_geometry.sequence_raw_groups import (
    apply_sequence_raw_identity_groups, resolve_phase_raw_evidence_groups, sequence_raw_identity_groups,
    phase_raw_group_resolution_work_bound, phase_raw_group_resolution_temporary_bytes,
)
from x5crop.detection.photo_geometry.template_phase_observations import _facts
from x5crop.detection.photo_geometry.template_phase_fitting import _match_roles


def edge(name, ids, *, coordinate=100.0, support=1.0):
    return replace(phase_edge(name,coordinate,support_fraction=support),
        transition_ids=tuple(map(ObservationId,ids)))


class SequenceRawGroupsContract(unittest.TestCase):
    def test_correlated_distinct_edges_remain_legal_required_bindings(self):
        template = phase_template(2)
        observations = tuple(replace(phase_edge(f'edge-{index}',coordinate),
            raw_evidence_group_id=ObservationId('shared-raw-correlation'))
            for index,coordinate in enumerate((10.0,110.0,130.0,230.0)))
        facts = _facts(observations)
        matched = _match_roles(facts,template.roles,(),phase=10.0,width=100.0,pitch=120.0,
            direction=1,prefixes=(0.0,0.0),frame_width=template.frame_width_px,
            fit_residual_limit_px=None,
            required_bindings=tuple((index,observations[index].observation_id) for index in range(3)))
        self.assertEqual(tuple(role.role_index for role,_ in matched),(0,1,2,3))
        self.assertEqual(len({fact.evidence_group_id for _,fact in matched}),1)
        self.assertEqual(len({fact.binding_support_id for _,fact in matched}),4)

    def test_equal_positions_with_distinct_raw_are_independent(self):
        observations = (edge('edge-a',('raw-a',)),edge('edge-b',('raw-b',)))
        self.assertEqual(sequence_raw_identity_groups(observations),())

    def test_shared_raw_correlates_views_without_changing_geometry(self):
        observations = (edge('edge-a',('raw-a','raw-shared')),
                        edge('edge-b',('raw-shared','raw-b'),coordinate=101.0))
        groups = sequence_raw_identity_groups(observations)
        self.assertEqual(len(groups),1)
        self.assertEqual(set(groups[0].transition_ids),set(map(ObservationId,('raw-a','raw-b','raw-shared'))))
        annotated = apply_sequence_raw_identity_groups(observations,groups)
        self.assertEqual(tuple(replace(item,raw_evidence_group_id=None) for item in annotated),observations)
        self.assertEqual({item.raw_evidence_group_id for item in annotated},{groups[0].group_id})

    def test_material_and_raw_correlation_share_names_without_granting_material_roles(self):
        observations = (edge('edge-a',('raw-shared',)),edge('edge-b',('raw-shared',)),edge('edge-c',('raw-c',)))
        annotated = apply_sequence_raw_identity_groups(observations,sequence_raw_identity_groups(observations))
        original = {ObservationId('edge-a'):ObservationId('separator-a'),
                    ObservationId('edge-b'):ObservationId('separator-b'),
                    ObservationId('edge-c'):ObservationId('separator-a')}
        groups, work = resolve_phase_raw_evidence_groups(annotated,original)
        self.assertEqual(len(set(groups.values())),1)
        self.assertGreater(work,0)
        self.assertEqual(set(original.values()),{ObservationId('separator-a'),ObservationId('separator-b')})

    def test_raw_group_mapping_never_makes_a_weak_role_direct(self):
        observations = (edge('weak-a',('raw-shared',),support=0.2),
                        edge('weak-b',('raw-shared',),support=0.2))
        annotated = apply_sequence_raw_identity_groups(observations,sequence_raw_identity_groups(observations))
        work, peak = [], []
        facts = _facts(annotated,evidence_group_work=work,evidence_group_peak=peak)
        self.assertEqual({fact.evidence_group_id for fact in facts},{annotated[0].raw_evidence_group_id})
        self.assertTrue(all(not fact.direct for fact in facts))
        self.assertEqual(len(work),1)
        self.assertGreater(work[0],0)
        self.assertGreater(peak[0],0)

    def test_complete_physical_alias_members_do_not_union_unrelated_material(self):
        observations = (edge('edge-a',('shared',)),edge('edge-b',('shared',)),edge('edge-c',('other',)))
        annotated = apply_sequence_raw_identity_groups(observations,sequence_raw_identity_groups(observations))
        support = {item.observation_id:ObservationId(f'material-{index}') for index,item in enumerate(observations)}
        aliases = {ObservationId('band-b-alt'):support[observations[1].observation_id],
                   ObservationId('unregistered-band'):ObservationId('unregistered-component')}
        members = {}
        groups,work = resolve_phase_raw_evidence_groups(annotated,support,
            separator_group_aliases=aliases,group_members=members)
        shared = groups[observations[0].observation_id]
        self.assertEqual(groups[observations[1].observation_id],shared)
        self.assertNotEqual(groups[observations[2].observation_id],shared)
        self.assertEqual(set(members[shared]),{ObservationId('material-0'),ObservationId('material-1'),ObservationId('band-b-alt')})
        self.assertNotIn(ObservationId('unregistered-band'),{identity for values in members.values() for identity in values})
        self.assertEqual(members[shared],tuple(sorted(members[shared],key=str)))
        self.assertEqual(work,phase_raw_group_resolution_work_bound(len(observations)+len(aliases)))
        self.assertEqual(phase_raw_group_resolution_temporary_bytes(5),512+768*5)

    def test_without_raw_aliases_the_original_mapping_and_direct_rule_remain(self):
        observations = (edge('weak-a',('raw-a',),support=0.2),edge('weak-b',('raw-b',),support=0.2))
        original = {ObservationId('weak-a'):ObservationId('separator')}
        groups, work = resolve_phase_raw_evidence_groups(observations,original)
        self.assertIs(groups,original)
        self.assertEqual(work,0)
        members = {}
        same,zero = resolve_phase_raw_evidence_groups(observations,original,
            separator_group_aliases={ObservationId('separator'):ObservationId('separator')},group_members=members)
        self.assertIs(same,original)
        self.assertEqual((zero,members),(0,{}))
        facts = {fact.observation_id:fact for fact in _facts(observations,separator_support_ids=original)}
        self.assertTrue(facts[ObservationId('weak-a')].direct)
        self.assertFalse(facts[ObservationId('weak-b')].direct)


if __name__ == '__main__':
    unittest.main()
