"""Native Cross projection work is reserved before local reconstruction."""

from dataclasses import replace
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from x5crop.domain import FiniteInterval, PositiveInterval, WorkspaceExtent
from x5crop.detection.photo_geometry import lane_preparation as owner
from x5crop.detection.photo_geometry.model import BoundaryAxis, BoundaryRole, QueryPurpose
from x5crop.detection.photo_geometry.template_phase_output import PhaseMemberOutputWork, _member_work_units


class ReachedLocalRegistration(Exception):
    pass


class CrossNativeProjectionBudgetContractTest(unittest.TestCase):
    @staticmethod
    def _binding(role, **overrides):
        fields = dict(role=role, role_authorized=True, conditional_family_ids=(),
                      canonical_direction_degrees=0.0,
                      full_direction_interval_degrees=FiniteInterval(-0.1, 0.1),
                      has_independent_spatial_support=True)
        fields.update(overrides)
        return SimpleNamespace(**fields)

    def test_only_eligible_seeds_reserve_projection_before_first_local_fit(self):
        top = self._binding(BoundaryRole.TOP)
        bottom = self._binding(BoundaryRole.BOTTOM)
        base = SimpleNamespace(
            top_bindings=(self._binding(BoundaryRole.TOP, role_authorized=False), top,
                          self._binding(BoundaryRole.TOP, has_independent_spatial_support=False)),
            bottom_bindings=(bottom, self._binding(BoundaryRole.BOTTOM, conditional_family_ids=("family",)),
                             self._binding(BoundaryRole.BOTTOM, full_direction_interval_degrees=None)),
        )
        measurements = tuple(SimpleNamespace(query=SimpleNamespace(purpose=purpose,
            trace_positions_px=tuple(range(count)))) for purpose,count in (
                (QueryPurpose.TOP_CORRIDOR,5),(QueryPurpose.BOTTOM_CORRIDOR,7)))
        lane = SimpleNamespace(native_continuity=None,measurement_sets=measurements,
            width_axis=BoundaryAxis.X,height_axis=BoundaryAxis.Y,
            width_authority_px=FiniteInterval(0.0,100.0),
            coarse_support=SimpleNamespace(shared_direction=None),
            lane=SimpleNamespace(scan_canvas=SimpleNamespace(axis_scales=SimpleNamespace(
                height_axis_px_per_mm=PositiveInterval.exact(1.0)))))
        source = SimpleNamespace(height_state=SimpleNamespace(
            extent_projection_px=lambda:FiniteInterval(230.0,250.0)))
        binding_count = 6
        bound = binding_count + (64 + 16 * (4 + 2 * 7)) + (64 + 16 * (4 + 2 * 5))
        kwargs = dict(template=object(),phase=object(),source_geometry=source,
            source_frame_width_authority=None,sequence_fits=(object(),))
        with patch.object(owner,'apply_native_continuity',return_value=base), \
                patch.object(owner,'resolved_cross_support_domains_px',return_value=(FiniteInterval(1.0,2.0),)), \
                patch.object(owner,'register_template_local_cross_refinements',
                             side_effect=ReachedLocalRegistration) as registration:
            meter = owner.CrossContextWork()
            with self.assertRaisesRegex(owner.CrossProjectionWorkBoundError, 'anchor preflight'):
                owner.prepare_template_cross_context(lane, base,
                    photo_support_maximum_work_units=binding_count-1, context_work=meter, **kwargs)
            self.assertEqual(meter.projection_preflight_binding_count, 0)
            with self.assertRaisesRegex(owner.CrossProjectionWorkBoundError, 'projection work'):
                owner.prepare_template_cross_context(lane,base,
                    photo_support_maximum_work_units=bound-1, context_work=meter, **kwargs)
            self.assertEqual(meter.projection_preflight_binding_count, binding_count)
            self.assertEqual(meter.work_units, 0)
            registration.assert_not_called()
            with self.assertRaises(ReachedLocalRegistration):
                owner.prepare_template_cross_context(lane,base,
                    photo_support_maximum_work_units=bound,**kwargs)
            registration.assert_called_once()
            self.assertEqual(registration.call_args.kwargs["seed_bindings"], (top, bottom))
            self.assertIsNone(registration.call_args.kwargs["source_direction"])

    def test_member_ledger_consumes_projection_work_without_recharging_shared_base(self):
        original = PhaseMemberOutputWork(cross_context_count=1)
        delta = replace(original,cross_native_position_work_bound=352,
                        cross_local_anchor_preflight_binding_count=7,
                        cross_photo_support_role_check_bound=15)
        self.assertEqual(_member_work_units(delta,3)-_member_work_units(original,3),374)
        with self.assertRaisesRegex(ValueError,'nonnegative integers'):
            PhaseMemberOutputWork(cross_native_position_work_bound=True)

    def test_historical_photo_support_reserves_role_check_before_planning(self):
        extent = WorkspaceExtent(200, 200)
        base = SimpleNamespace(
            top_bindings=(), bottom_bindings=(),
            native_position_projection_count=0, native_position_projection_vertex_count=0,
            work_receipt=SimpleNamespace(
                fit_attempt_count=0, constrained_fit_event_count=0, local_refinement_scope_count=0,
                local_refinement_scopes=(), native_position_projection_work_bound=0,
            ),
        )
        measurements = tuple(
            SimpleNamespace(query=SimpleNamespace(purpose=purpose, trace_positions_px=(10, 40, 70)))
            for purpose in (QueryPurpose.TOP_CORRIDOR, QueryPurpose.BOTTOM_CORRIDOR)
        )
        lane = SimpleNamespace(
            native_continuity=None, measurement_sets=measurements, sequence_edges=(),
            width_axis=BoundaryAxis.X, height_axis=BoundaryAxis.Y,
            width_authority_px=FiniteInterval(0.0, 100.0),
            coarse_support=SimpleNamespace(enclosing_support=None, shared_direction=None),
            measurement_plan=SimpleNamespace(cross_bounds=SimpleNamespace(max_compatible_pairs=64)),
            lane=SimpleNamespace(
                domain=SimpleNamespace(work_box=extent),
                scan_canvas=SimpleNamespace(axis_scales=SimpleNamespace(
                    height_axis_px_per_mm=PositiveInterval.exact(1.0),
                )),
            ),
        )
        source = SimpleNamespace(height_state=SimpleNamespace(
            extent_projection_px=lambda: FiniteInterval(100.0, 120.0),
        ))
        bindings = tuple(
            SimpleNamespace(observation_id=key, evidence_group_id=key) for key in ("start", "end")
        )
        complete_facts = tuple(
            SimpleNamespace(
                role_index=index, observation_id=binding.observation_id,
                evidence_group_id=binding.evidence_group_id,
                has_topology_independent_coordinate_authority=True,
            )
            for index, binding in enumerate(bindings)
        )
        partial = SimpleNamespace(**vars(complete_facts[1]))
        partial.has_topology_independent_coordinate_authority = False
        role_check_bound = 15
        for label, role_bindings, facts, budget, checked, plan in (
            ("unbound role", (None, bindings[1]), complete_facts, 100, role_check_bound, False),
            ("conditional fact", bindings, (complete_facts[0], partial), 100, role_check_bound, False),
            ("insufficient work", bindings, complete_facts, role_check_bound - 1, 0, False),
            ("complete roles", bindings, complete_facts, 100, role_check_bound, True),
        ):
            with (
                self.subTest(label=label),
                patch.object(owner, "apply_native_continuity", return_value=base),
                patch.object(owner, "resolved_cross_support_domains_px", return_value=()),
                patch.object(owner, "register_template_local_cross_refinements", return_value=base),
                patch.object(owner, "apply_native_photo_domain_support", return_value=base) as photo_support,
                patch.object(owner, "_enclosing_support_for_canonical_height", side_effect=ReachedLocalRegistration),
            ):
                fit = SimpleNamespace(role_bindings=role_bindings, adjacency_relations=())
                phase = SimpleNamespace(
                    best=fit, direct_role_binding_authority=SimpleNamespace(facts=facts),
                )
                meter = owner.CrossContextWork()
                with self.assertRaises(ReachedLocalRegistration):
                    owner.prepare_template_cross_context(
                        lane, base, template=object(), phase=phase, source_geometry=source,
                        source_frame_width_authority=None, sequence_fits=(fit,),
                        source_extent=extent, photo_support_maximum_work_units=budget,
                        context_work=meter,
                    )
                self.assertEqual(meter.photo_support_role_check_bound, checked)
                if plan:
                    photo_support.assert_called_once()
                    self.assertEqual(photo_support.call_args.kwargs["maximum_work_units"], budget - checked)
                else:
                    photo_support.assert_not_called()

    def test_later_context_failure_retains_completed_projection_cost(self):
        base = SimpleNamespace(top_bindings=(self._binding(BoundaryRole.TOP),),
            bottom_bindings=(self._binding(BoundaryRole.BOTTOM),),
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
            coarse_support=SimpleNamespace(enclosing_support=None, shared_direction=None),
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
        self.assertEqual(meter.projection_preflight_binding_count, 2)
