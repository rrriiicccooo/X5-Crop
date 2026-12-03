"""Native Cross projection work is reserved before local reconstruction."""

from dataclasses import replace
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from x5crop.domain import FiniteInterval, PositiveInterval
from x5crop.detection.photo_geometry import lane_preparation as owner
from x5crop.detection.photo_geometry.model import BoundaryAxis, QueryPurpose
from x5crop.detection.photo_geometry.template_phase_output import PhaseMemberOutputWork, _member_work_units


class ReachedLocalRegistration(Exception):
    pass


class CrossNativeProjectionBudgetContractTest(unittest.TestCase):
    def test_complete_opposite_trace_bound_precedes_first_local_fit(self):
        base = SimpleNamespace(top_bindings=(object(),)*2,bottom_bindings=(object(),)*3)
        measurements = tuple(SimpleNamespace(query=SimpleNamespace(purpose=purpose,
            trace_positions_px=tuple(range(count)))) for purpose,count in (
                (QueryPurpose.TOP_CORRIDOR,5),(QueryPurpose.BOTTOM_CORRIDOR,7)))
        lane = SimpleNamespace(native_continuity=None,measurement_sets=measurements,
            width_axis=BoundaryAxis.X,height_axis=BoundaryAxis.Y,
            width_authority_px=FiniteInterval(0.0,100.0),
            lane=SimpleNamespace(scan_canvas=SimpleNamespace(axis_scales=SimpleNamespace(
                height_axis_px_per_mm=PositiveInterval.exact(1.0)))))
        source = SimpleNamespace(height_state=SimpleNamespace(
            extent_projection_px=lambda:FiniteInterval(230.0,250.0)))
        bound = 2*(64+16*(4+2*7)) + 3*(64+16*(4+2*5))
        kwargs = dict(template=object(),phase=object(),source_geometry=source,
            source_frame_width_authority=None,sequence_fits=(object(),))
        with patch.object(owner,'apply_native_continuity',return_value=base), \
                patch.object(owner,'resolved_cross_support_domains_px',return_value=(FiniteInterval(1.0,2.0),)), \
                patch.object(owner,'register_template_local_cross_refinements',
                             side_effect=ReachedLocalRegistration) as registration:
            with self.assertRaises(owner.CrossProjectionWorkBoundError):
                owner.prepare_template_cross_context(lane,base,
                    photo_support_maximum_work_units=bound-1,**kwargs)
            registration.assert_not_called()
            with self.assertRaises(ReachedLocalRegistration):
                owner.prepare_template_cross_context(lane,base,
                    photo_support_maximum_work_units=bound,**kwargs)
            registration.assert_called_once()

    def test_member_ledger_consumes_projection_work_without_recharging_shared_base(self):
        original = PhaseMemberOutputWork(cross_context_count=1)
        delta = replace(original,cross_native_position_work_bound=352)
        self.assertEqual(_member_work_units(delta,3)-_member_work_units(original,3),352)
        with self.assertRaisesRegex(ValueError,'nonnegative integers'):
            PhaseMemberOutputWork(cross_native_position_work_bound=True)

    def test_later_context_failure_retains_completed_projection_cost(self):
        base = SimpleNamespace(top_bindings=(object(),),bottom_bindings=(object(),),
            native_position_projection_count=2,native_position_projection_vertex_count=8,
            work_receipt=SimpleNamespace(fit_attempt_count=2,constrained_fit_event_count=0,
                local_refinement_scope_count=0,local_refinement_scopes=()))
        after = SimpleNamespace(native_position_projection_count=3,native_position_projection_vertex_count=13,
            work_receipt=SimpleNamespace(fit_attempt_count=3,constrained_fit_event_count=0,
                local_refinement_scope_count=1,local_refinement_scopes=(SimpleNamespace(trace_selections=(1,2,3)),)))
        measurements = tuple(SimpleNamespace(query=SimpleNamespace(purpose=purpose,
            trace_positions_px=(10,50,90))) for purpose in (QueryPurpose.TOP_CORRIDOR,QueryPurpose.BOTTOM_CORRIDOR))
        lane = SimpleNamespace(native_continuity=None,measurement_sets=measurements,
            width_axis=BoundaryAxis.X,height_axis=BoundaryAxis.Y,width_authority_px=FiniteInterval(0.0,100.0),
            coarse_support=SimpleNamespace(enclosing_support=None),
            lane=SimpleNamespace(scan_canvas=SimpleNamespace(axis_scales=SimpleNamespace(
                height_axis_px_per_mm=PositiveInterval.exact(1.0)))))
        source = SimpleNamespace(height_state=SimpleNamespace(
            extent_projection_px=lambda:FiniteInterval(230.0,250.0)))
        meter = owner.CrossContextWork()
        with patch.object(owner,'apply_native_continuity',return_value=base), \
                patch.object(owner,'resolved_cross_support_domains_px',return_value=(FiniteInterval(1.0,2.0),)), \
                patch.object(owner,'register_template_local_cross_refinements',return_value=after), \
                patch.object(owner,'_enclosing_support_for_canonical_height',side_effect=ValueError('after local')):
            with self.assertRaisesRegex(ValueError,'after local'):
                owner.prepare_template_cross_context(lane,base,template=object(),
                    phase=SimpleNamespace(best=None),source_geometry=source,
                    source_frame_width_authority=None,sequence_fits=(object(),),
                    photo_support_maximum_work_units=10000,context_work=meter)
        self.assertTrue(meter.recorded)
        self.assertEqual((meter.call_count,meter.vertex_count,meter.work_units),(1,5,144))
        self.assertEqual((meter.fit_attempt_count,meter.scope_count,meter.trace_count),(1,1,3))
