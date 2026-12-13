"""A withheld hypothesis can agree with an independently closed broad fit."""

from copy import deepcopy
from types import SimpleNamespace as Row
import unittest

from x5crop.domain import EvidenceState, FiniteInterval
from x5crop.detection.photo_geometry.model import BoundaryRole
from x5crop.detection.photo_geometry.template_model import SequenceBindingUse
from x5crop.detection.photo_geometry.template_partition_order import partition_order_agrees
from x5crop.detection.photo_geometry.template_phase_model import PhaseCandidateProjectionOutcome as Outcome


class PartitionOrderTest(unittest.TestCase):
    def setUp(self):
        identities = ('outer', 'a', 'b', 'c', 'd', None)
        self.bindings = tuple(None if not key else Row(observation_id=key, evidence_group_id=key,
            correlated_binding_group_ids=(), binding_support_id=key, use=SequenceBindingUse.PHASE_ANCHOR)
            for key in identities)
        authority = Row(state=EvidenceState.SUPPORTED, facts=tuple(Row(role_index=i, observation_id=key,
            state=EvidenceState.SUPPORTED, has_width_independent_coordinate_authority=True)
            for i, key in enumerate(identities) if key))
        projection = Row(eligible=True, input_direct_role_authority=authority)
        template = Row(count=3, direction=1, pitch_px=FiniteInterval(98, 102))
        fit = Row(template=template, role_bindings=self.bindings, binding_observation_ids=identities,
            phase_lattice_fit=Row(integer_slot_offset=0, canonical_period_px=100, canonical_absolute_phase_px=15,
                absolute_phase_interval_px=FiniteInterval(14, 16)), pitch_fit=Row(pitch_interval_px=template.pitch_px,
                frame_width_px=FiniteInterval(84, 88), canonical_frame_width_px=86))
        member = Row(projected_fit=fit, input_fit=fit, holder_admitted=True, projection=projection,
            source_domain_admitted=True, input_residual_compatible=True, projected_residual_compatible=True,
            phase_anchor_ceiling_satisfied=True)
        roles = Row(verified_terminal_scenes=((1, 'x', 'first'), (1, 'y', 'second'), (1, 'z', 'third')))
        self.divider = Row(roles=roles, partition=Row(unassigned=(), compartments=[Row(ordinal=i+1) for i in range(3)]),
            terminal_scenes=(Row(confirmed=True, plan=Row(observation_id='outer', role=BoundaryRole.START)),),
            dividers=(Row(original_face_pairs=(('a', 'b'),)), Row(original_face_pairs=(('c', 'd'),))))
        self.current = Row(template=template, bound_exceeded=False, projection_evaluated=True, members=(member,),
            phase_authority_px=None, source_domain=Row(native_ordinal_roles=roles),
            adjacency_relations=(Row(separator_band_observation_id='one', end_edge_observation_id='a',
                next_start_edge_observation_id='b'), Row(separator_band_observation_id='two',
                end_edge_observation_id='c', next_start_edge_observation_id='d')))
        self.old = Row(template=template, bound_exceeded=False, projection_evaluated=True,
            input_context=Row(separator_phase_support_ids=('one', 'two')), members=(deepcopy(member),),
            phase_authority_px=FiniteInterval(13, 17))

    def confirms(self):
        return partition_order_agrees(self.old, self.current, self.divider, ())

    def test_all_original_members_must_be_supported_or_physically_excluded(self):
        self.assertTrue(self.confirms())
        conflict = Row(projection=Row(eligible=False, outcome=Outcome.CALIBRATED_NOMINAL_GRID_CONFLICT),
                       projected_fit=None)
        self.old.members += (conflict,)
        self.assertTrue(self.confirms())
        conflict.projection.outcome = Outcome.CALIBRATED_NOMINAL_GRID_UNAVAILABLE
        self.assertFalse(self.confirms())
        conflict.projection = None
        self.assertFalse(self.confirms())

    def test_a_shifted_slot_or_different_direct_role_blocks_the_entire_history(self):
        other = deepcopy(self.old.members[0])
        self.old.members += (other,)
        other.projected_fit.phase_lattice_fit.integer_slot_offset = 1
        self.assertFalse(self.confirms())
        other.projected_fit.phase_lattice_fit.integer_slot_offset = 0
        other.projected_fit.role_bindings[3].observation_id = 'elsewhere'
        self.assertFalse(self.confirms())

    def test_no_self_confirmation_or_reassignment_of_one_wall(self):
        self.bindings[0].correlated_binding_group_ids = ('one',)
        self.assertFalse(self.confirms())
        self.bindings[0].correlated_binding_group_ids = ()
        self.divider.dividers = self.divider.dividers[::-1]
        self.assertFalse(self.confirms())
        self.divider.dividers = self.divider.dividers[::-1]
        self.current.members += self.current.members
        self.assertFalse(self.confirms())
