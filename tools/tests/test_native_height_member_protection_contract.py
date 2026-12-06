"""Retained native H members keep complete physical protection at one trace.

Only typed synthetic ledgers are used. Every Cross joint relevant to the new
positive is compiled from its complete original raw intervals and the 4° cap.
"""

from contextlib import ExitStack
from copy import deepcopy
from dataclasses import replace
import math
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from tools.regression.report_validation import _read_common_proof
from tools.tests.source_scale_fixture_support import shared_source_geometry
from tools.tests.test_native_photo_frame_height_contract import _binding, _direct_fit, _frame_fixture, _single_side_fit, _source
from tools.tests.test_physical_line_region_contract import _points
from tools.tests.test_photo_frame_output_replay_contract import _changed, _fixture, _produce, _validate
from x5crop.domain import FiniteInterval, ObservationId, PositiveInterval
from x5crop.detection.gate_checks import GateGap
from x5crop.detection.photo_geometry import template_photo_frame_height as height_owner
from x5crop.detection.photo_geometry import template_photo_frame_output as output_owner
from x5crop.detection.photo_geometry.model import BoundaryRole, PHOTO_BOUNDARY_MEASUREMENT_SPEC
from x5crop.detection.photo_geometry.native_trace_continuity import NativeTraceContinuityConstraint
from x5crop.detection.photo_geometry.robust_line_fit import physical_line_region
from x5crop.detection.photo_geometry.source_geometry import SourceScanGeometry
from x5crop.detection.photo_geometry.template_common_output import CommonHOutput
from x5crop.detection.photo_geometry.template_photo_frame_height import (
    NativePhotoFrameHeightCalibration, frame_pair_height_interval,
    native_frame_height_members, native_frame_member_height_protection_intervals,
    native_photo_frame_height_calibration, native_photo_frame_height_measurement_bounds,
)
from x5crop.report.read_models import typed_read_model


def _overlap(left,right):
    return max(left.minimum,right.minimum) <= min(left.maximum,right.maximum)


def _legacy_height(top,bottom):
    return FiniteInterval(bottom.full_interval_px.minimum-top.full_interval_px.maximum,
                          bottom.full_interval_px.maximum-top.full_interval_px.minimum)


def _raw_binding(scope,role,coordinate,*,name,reference,joint_reference=None,qualified=False,
                 traces=None,halfwidth=.5,physical=None,slope=0.0):
    traces = tuple(scope.registered_trace_coordinates_px if traces is None else traces)
    intervals = tuple((physical(trace) if callable(physical) else physical)
        if physical is not None else FiniteInterval(coordinate+slope*(trace-reference)-halfwidth,
                                                   coordinate+slope*(trace-reference)+halfwidth) for trace in traces)
    query = scope.original_top_query if role == BoundaryRole.TOP else scope.original_bottom_query
    raw = tuple(replace(point.transition,
        transition_id=ObservationId(f'member-protection:{name}:{role.value}:{trace}'),query_id=query.query_id,
        canonical_coordinate_px=coordinate+slope*(trace-reference),
        localization_interval_px=FiniteInterval(coordinate+slope*(trace-reference)-.1,
                                                coordinate+slope*(trace-reference)+.1))
        for trace,point in zip(traces,_points(traces,tuple((value.minimum,value.maximum) for value in intervals)),strict=True))
    joint_reference = reference if joint_reference is None else joint_reference
    cap = math.tan(math.radians(PHOTO_BOUNDARY_MEASUREMENT_SPEC.maximum_measurable_line_angle_degrees))
    joint = physical_line_region(tuple((point.trace_coordinate_px,point.physical_position_interval_px) for point in raw),
                                 cap,joint_reference)
    if joint is None:
        raise AssertionError('complete original raw did not close its native joint')
    angles = tuple(math.degrees(math.atan(vertex[1])) for vertex in joint.vertices)
    base = _binding(scope,role,coordinate,qualified=qualified,name=name)
    marginal = FiniteInterval(coordinate-halfwidth,coordinate+halfwidth)
    binding = replace(base,coordinate_interval_px=marginal,fit_interval_px=marginal,full_interval_px=marginal,
        canonical_direction_degrees=math.degrees(math.atan(slope)),
        fit_direction_interval_degrees=FiniteInterval.exact(math.degrees(math.atan(slope))),
        observed_direction_interval_degrees=FiniteInterval(min(angles),max(angles)),
        full_direction_interval_degrees=FiniteInterval(min(angles),max(angles)),
        trace_coordinates_px=traces,trace_position_intervals_px=intervals,physical_line_region=joint)
    return binding,raw


def _fit(scope,top,bottom,source,reference,*,name):
    base = _direct_fit(scope,top.coordinate_interval_px.center,top.coordinate_interval_px.center+60.0,
                       qualified=False,name=name)
    return replace(base,lane_reference_trace_px=reference,fixed_height_px=source.height_state.extent_projection_px(),
        top_canonical_px=top.coordinate_interval_px.center,bottom_canonical_px=bottom.coordinate_interval_px.center,
        top_fit_interval_px=top.fit_interval_px,bottom_fit_interval_px=bottom.fit_interval_px,
        top_full_interval_px=top.full_interval_px,bottom_full_interval_px=bottom.full_interval_px,
        direct_bindings=(top,bottom),height_compatibility_px=_legacy_height(top,bottom))


def _case(*,target_bottom=154.0,target_physical=None,alternatives=True,whole_span_only=False):
    _,_,_,scopes = _frame_fixture()
    base_source = _source()
    source = shared_source_geometry(base_source.frame_spec,width_scale_px_per_mm=PositiveInterval.exact(10.0),
        height_scale_px_per_mm=PositiveInterval(5.0,11.5))
    members = []
    raw = {}
    raw_by_binding = {}
    for ordinal,scope in enumerate(scopes,1):
        if ordinal != 2:
            reference = (min(scope.registered_trace_coordinates_px)+max(scope.registered_trace_coordinates_px))/2.0
            top_coordinate = 20.0 if ordinal==1 else 180.0
            top,traw = _raw_binding(scope,BoundaryRole.TOP,top_coordinate,name=f'donor-{ordinal}',reference=reference,
                                    qualified=True,halfwidth=.25)
            bottom,braw = _raw_binding(scope,BoundaryRole.BOTTOM,top_coordinate+60.0,name=f'donor-{ordinal}',
                                       reference=reference,qualified=True,halfwidth=.25)
            local = (_fit(scope,top,bottom,source,reference,name=f'donor-{ordinal}'),)
            raw.update((point.transition_id,point) for point in (*traw,*braw))
            raw_by_binding.update(((top.observation_id,traw),(bottom.observation_id,braw)))
        else:
            traces = tuple(scope.registered_trace_coordinates_px[:-1])
            reference = 120.0 if whole_span_only else 127.5
            locals_ = []
            for index,coordinate in enumerate((target_bottom,156.0) if alternatives else (target_bottom,)):
                if whole_span_only:
                    top_physical = lambda trace:FiniteInterval(99.75,100.25) if trace==120 else FiniteInterval(98.0,102.0)
                    bottom_physical = lambda trace,c=coordinate:FiniteInterval(c-.25,c+.25) if trace==120 else FiniteInterval(c-2.0,c+2.0)
                else:
                    top_physical = None
                    bottom_physical = (target_physical if index==0 and target_physical is not None
                                       else FiniteInterval(coordinate-.5,162.0+index))
                top,traw = _raw_binding(scope,BoundaryRole.TOP,100.0,name=f'target-{index}',reference=reference,
                    joint_reference=105.0,traces=traces,physical=top_physical)
                bottom,braw = _raw_binding(scope,BoundaryRole.BOTTOM,coordinate,name=f'target-{index}',reference=reference,
                    joint_reference=150.0,traces=traces,physical=bottom_physical)
                locals_.append(_fit(scope,top,bottom,source,reference,name=f'target-{index}'))
                raw.update((point.transition_id,point) for point in (*traw,*braw))
                raw_by_binding.update(((top.observation_id,traw),(bottom.observation_id,braw)))
            local = tuple(locals_)
        members.append(local)
    members = tuple(members)
    records = native_frame_height_members(scopes,members)
    independent = FiniteInterval(min(record[2].minimum for record in records),max(record[2].maximum for record in records))
    return SimpleNamespace(source=source,scopes=scopes,members=members,raw=raw,raw_by_binding=raw_by_binding,
                           records=records,independent=independent)


def _reference_oracle(fit):
    """Enumerate saved affine vertices and raw events at exactly one trace."""
    reference = fit.lane_reference_trace_px
    sides = []
    for binding in fit.direct_bindings:
        values = [binding.full_interval_px.minimum,binding.full_interval_px.maximum]
        regions = []
        for region in (binding.physical_line_region,binding.effective_physical_line_region):
            if region is not None and region not in regions:
                regions.append(region)
        for region in regions:
            values.extend(math.fsum((position,slope*(reference-region.reference_trace_px)))
                          for position,slope in region.vertices)
        for trace,bounds in zip(binding.effective_trace_coordinates_px,binding.effective_trace_position_intervals_px,strict=True):
            if trace==reference:values.extend((bounds.minimum,bounds.maximum))
        sides.append((min(values),max(values)))
    return FiniteInterval(sides[1][0]-sides[0][1],sides[1][1]-sides[0][0])


class NativeHeightMemberProtectionContractTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.case = _case()
        cls.calibration = native_photo_frame_height_calibration(cls.case.source,cls.case.scopes,cls.case.members)
        if cls.calibration is None:
            raise AssertionError('two other complete Frames did not preserve their original H donors')

    def test_raw_joint_restores_necessary_compatibility_without_making_target_a_donor(self):
        case,calibration = self.case,self.calibration
        self.assertEqual(tuple(record[0] for record in case.records),(1,3))
        self.assertEqual(calibration.donor_frame_ordinals,(1,3))
        self.assertEqual(calibration.frozen_member_fits,case.members)
        self.assertEqual(tuple(map(len,calibration.frozen_member_fits)),(1,2,1))
        for fit in case.members[1]:
            self.assertTrue(_overlap(fit.height_compatibility_px,case.source.height_state.extent_projection_px()))
            self.assertFalse(_overlap(fit.height_compatibility_px,calibration.height_px))
            protection = _reference_oracle(fit)
            self.assertTrue(_overlap(protection,calibration.height_px))
            for binding in fit.direct_bindings:
                self.assertFalse(binding.effective_source_spanning_continuous)
                self.assertEqual(binding.independent_support_region_count,2)
                self.assertNotIn(binding.observation_id,{identity for pair in calibration.member_observation_pairs for identity in pair})
                self.assertNotIn(fit.lane_reference_trace_px,binding.effective_trace_coordinates_px)
                region = binding.physical_line_region
                for position,slope in region.vertices:
                    self.assertLessEqual(abs(slope),math.tan(math.radians(4.0))+1.0e-12)
                    for point in case.raw_by_binding[binding.observation_id]:
                        value = math.fsum((position,slope*(point.trace_coordinate_px-region.reference_trace_px)))
                        self.assertGreaterEqual(value,point.physical_position_interval_px.minimum-1.0e-9)
                        self.assertLessEqual(value,point.physical_position_interval_px.maximum+1.0e-9)
        self.assertEqual(calibration.member_height_protection_intervals_px,
                         tuple(tuple(_reference_oracle(fit) for fit in local) for local in case.members))
        self.assertEqual(calibration.initial_source_geometry,case.source)
        self.assertEqual(calibration.source_geometry.width_state,case.source.width_state)

    def test_all_real_legacy_compatibility_ranges_are_preserved_as_subsets(self):
        for local,protections in zip(self.case.members,self.calibration.member_height_protection_intervals_px,strict=True):
            for fit,protection in zip(local,protections,strict=True):
                self.assertEqual(fit.height_compatibility_px,_legacy_height(*fit.direct_bindings))
                self.assertLessEqual(protection.minimum,fit.height_compatibility_px.minimum)
                self.assertGreaterEqual(protection.maximum,fit.height_compatibility_px.maximum)

    def test_genuinely_incompatible_complete_reference_protection_still_rejects(self):
        case = _case(target_physical=FiniteInterval(153.5,154.5))
        protection = native_frame_member_height_protection_intervals(case.scopes,case.members)[1][0]
        self.assertFalse(_overlap(protection,case.independent))
        self.assertEqual(tuple(record[0] for record in case.records),(1,3))
        with self.assertRaisesRegex(ValueError,'retained complete interpretation'):
            native_photo_frame_height_calibration(case.source,case.scopes,case.members)

    def test_whole_photo_span_cannot_substitute_for_the_member_reference(self):
        case = _case(target_bottom=156.0,alternatives=False,whole_span_only=True)
        fit = case.members[1][0]
        reference = native_frame_member_height_protection_intervals(case.scopes,case.members)[1][0]
        left,right = case.scopes[1].domain.projected_boundaries_px
        whole = frame_pair_height_interval(*fit.direct_bindings,fit.lane_reference_trace_px,
                                          FiniteInterval(left.minimum,right.maximum))
        self.assertFalse(_overlap(reference,case.independent))
        self.assertTrue(_overlap(whole,case.independent))
        with self.assertRaisesRegex(ValueError,'retained complete interpretation'):
            native_photo_frame_height_calibration(case.source,case.scopes,case.members)

    def test_different_joint_references_are_transformed_without_erasing_original_states(self):
        fit = self.case.members[1][0]
        actual = native_frame_member_height_protection_intervals(self.case.scopes,self.case.members)[1][0]
        self.assertNotEqual(fit.direct_bindings[0].physical_line_region.reference_trace_px,fit.lane_reference_trace_px)
        self.assertNotEqual(fit.direct_bindings[1].physical_line_region.reference_trace_px,fit.lane_reference_trace_px)
        self.assertEqual(actual,_reference_oracle(fit))
        top,bottom = fit.direct_bindings
        no_joint = replace(bottom,physical_line_region=None)
        without_original = replace(fit,direct_bindings=(top,no_joint))
        self.assertLess(_reference_oracle(without_original).maximum,actual.maximum)

    def test_original_effective_raw_and_marginal_extrema_are_all_protected(self):
        dense = tuple(range(25,71))+tuple(range(105,151))+tuple(range(185,231))
        _,_,_,scopes = _frame_fixture(trace_lattice=dense)
        source = self.case.source
        target = scopes[1]
        sparse = (105,120,135,150)
        top,_ = _raw_binding(target,BoundaryRole.TOP,100.0,name='effective-top',reference=127.5,
            joint_reference=105.0,traces=sparse,qualified=True)
        bottom,_ = _raw_binding(target,BoundaryRole.BOTTOM,140.0,name='effective-bottom',reference=127.5,
            joint_reference=150.0,traces=sparse,qualified=True,physical=FiniteInterval(139.5,162.0))
        original = dict(zip(bottom.trace_coordinates_px,bottom.trace_position_intervals_px,strict=True))
        traces = tuple(target.registered_trace_coordinates_px)
        constraint = NativeTraceContinuityConstraint('member-protection:continuity',bottom.observation_id,bottom.role,
            target.original_bottom_query.query_id,traces,bottom.physical_line_region,traces,
            tuple(original.get(trace,FiniteInterval(140.0,141.0)) for trace in traces),
            tuple(sorted((ObservationId(f'member-protection:dense:{trace}') for trace in traces),key=str)))
        connected = replace(bottom,native_continuity_constraint=constraint)
        self.assertLess(connected.effective_physical_line_region.project(127.5).maximum,
                        connected.physical_line_region.project(127.5).maximum)
        local = _fit(target,top,connected,source,127.5,name='effective')
        # Construct the other complete raw pairs on these actual dense scopes.
        donors = []
        for scope,coordinate in ((scopes[0],20.0),(scopes[2],180.0)):
            reference = (min(scope.registered_trace_coordinates_px)+max(scope.registered_trace_coordinates_px))/2.0
            a,_ = _raw_binding(scope,BoundaryRole.TOP,coordinate,name=f'dense-donor-{coordinate}',reference=reference,qualified=True)
            b,_ = _raw_binding(scope,BoundaryRole.BOTTOM,coordinate+60.0,name=f'dense-donor-{coordinate}',reference=reference,qualified=True)
            donors.append(_fit(scope,a,b,source,reference,name='dense-donor'))
        members = ((donors[0],),(local,),(donors[1],))
        intervals = native_frame_member_height_protection_intervals(scopes,members)
        self.assertEqual(intervals[1][0],_reference_oracle(local))
        self.assertGreater(intervals[1][0].maximum,_legacy_height(top,connected).maximum)
        spike = replace(bottom,trace_position_intervals_px=tuple(FiniteInterval(130.0,180.0) if trace==120 else bounds
            for trace,bounds in zip(bottom.trace_coordinates_px,bottom.trace_position_intervals_px,strict=True)),native_continuity_constraint=None)
        spike = replace(spike,physical_line_region=physical_line_region(tuple(zip(spike.trace_coordinates_px,
            spike.trace_position_intervals_px,strict=True)),math.tan(math.radians(4.0)),150.0))
        at_raw = _fit(target,top,spike,source,120.0,name='raw-event')
        raw_members = (members[0],(at_raw,),members[2])
        raw_interval = native_frame_member_height_protection_intervals(scopes,raw_members)[1][0]
        self.assertEqual(raw_interval,_reference_oracle(at_raw))
        self.assertLessEqual(raw_interval.minimum,130.0-top.full_interval_px.maximum)
        self.assertGreaterEqual(raw_interval.maximum,180.0-top.full_interval_px.minimum)
        wider_top = replace(top,full_interval_px=FiniteInterval(90.0,110.0))
        wider = replace(at_raw,top_full_interval_px=wider_top.full_interval_px,direct_bindings=(wider_top,spike),
                        height_compatibility_px=_legacy_height(wider_top,spike))
        expanded = native_frame_member_height_protection_intervals(scopes,(members[0],(wider,),members[2]))[1][0]
        self.assertLessEqual(expanded.minimum,raw_interval.minimum)
        self.assertGreaterEqual(expanded.maximum,raw_interval.maximum)

    def test_single_side_inference_retains_old_range_and_never_becomes_a_donor(self):
        fit = replace(_single_side_fit(self.case.scopes[1],100.0),height_compatibility_px=FiniteInterval(55.0,65.0))
        members = (self.case.members[0],(fit,),self.case.members[2])
        calibration = native_photo_frame_height_calibration(self.case.source,self.case.scopes,members)
        self.assertEqual(calibration.member_height_protection_intervals_px[1],(fit.height_compatibility_px,))
        self.assertEqual(calibration.donor_frame_ordinals,(1,3))
        self.assertEqual(calibration.frozen_member_fits[1],(fit,))
        self.assertEqual(len(fit.direct_bindings),1)
        self.assertEqual(len(fit.inferred_bindings),1)
        incompatible = replace(fit,height_compatibility_px=FiniteInterval(40.0,45.0))
        with self.assertRaisesRegex(ValueError,'retained complete interpretation'):
            native_photo_frame_height_calibration(self.case.source,self.case.scopes,
                (self.case.members[0],(incompatible,),self.case.members[2]))

    def test_typed_readback_replays_new_ranges_members_and_order(self):
        calibration = self.calibration
        self.assertEqual(replace(calibration),calibration)
        protection = calibration.member_height_protection_intervals_px
        mutations = (
            {'member_height_protection_intervals_px':(protection[0],(FiniteInterval(protection[1][0].minimum,
                protection[1][0].maximum-.25),protection[1][1]),protection[2])},
            {'member_height_protection_intervals_px':(protection[0],protection[1][:-1],protection[2])},
            {'member_height_protection_intervals_px':protection[:-1]},
            {'member_height_protection_intervals_px':(protection[0],tuple(reversed(protection[1])),protection[2])},
            {'frozen_member_fits':(self.case.members[0],self.case.members[1][:-1],self.case.members[2])},
            {'frozen_member_fits':(self.case.members[0],tuple(reversed(self.case.members[1])),self.case.members[2])},
            {'member_height_protection_intervals_px':tuple(tuple(fit.height_compatibility_px for fit in local)
                                                          for local in self.case.members)},
        )
        for index,changes in enumerate(mutations):
            with self.subTest(mutation=index),self.assertRaises(ValueError):
                replace(calibration,**changes)
        # Production admits H as a nested proof of the complete Common root;
        # do not enlarge the standalone proof-root allowlist for this test.
        # Separated raw families exercise output replay; unresolved touching
        # families have their own producer-bound regression test.
        _,attempt = _produce(_fixture(alternate_top=4.0))
        raw = typed_read_model(attempt.common_output)
        self.assertEqual(_read_common_proof(raw,CommonHOutput),attempt.common_output)
        changed = deepcopy(raw)
        changed['native_photo_height_calibration']['member_height_protection_intervals_px'][0][0]['maximum']-=.25
        missing = deepcopy(raw)
        del missing['native_photo_height_calibration']['member_height_protection_intervals_px']
        for value in (changed,missing):
            with self.assertRaises(ValueError):
                _read_common_proof(value,CommonHOutput)

    def test_internally_valid_subset_or_reorder_cannot_replace_the_actual_complete_batch(self):
        case = _fixture(alternate_top=4.0)
        batch,attempt = _produce(case)
        self.assertTrue(batch.complete)
        self.assertGreater(len(batch.frozen_member_fits[0]),1)
        _validate(case,batch,attempt)
        common = attempt.common_output
        for first in (batch.frozen_member_fits[0][:-1],tuple(reversed(batch.frozen_member_fits[0]))):
            changed_members = (first,*batch.frozen_member_fits[1:])
            calibration = native_photo_frame_height_calibration(case.source,batch.frame_scopes,changed_members)
            self.assertIsNotNone(calibration)
            self.assertEqual(replace(calibration),calibration)
            with self.assertRaises(ValueError):
                replace(common,native_photo_height_calibration=calibration)
            with self.assertRaises(ValueError):
                _read_common_proof(typed_read_model(_changed(common,native_photo_height_calibration=calibration)),CommonHOutput)
            forged = _changed(attempt,common_output=_changed(common,native_photo_height_calibration=calibration))
            with self.assertRaises(ValueError):
                _validate(case,batch,forged)

    def test_reference_event_and_second_member_index_are_in_the_forecast(self):
        scopes,members = self.case.scopes,self.case.members
        count = sum(map(len,members))
        traces_vertices = old_projection = extra_reference = 0
        for local in members:
            for fit in local:
                traces = sum(len(binding.effective_trace_coordinates_px) for binding in fit.direct_bindings)
                regions = [tuple(dict.fromkeys(region for region in (binding.physical_line_region,
                    binding.effective_physical_line_region) if region is not None)) for binding in fit.direct_bindings]
                vertices = sum(len(region.vertices) for values in regions for region in values)
                traces_vertices += traces+vertices
                old_projection += (2+traces)*(8+vertices)
                extra_reference += 8+vertices
        old_visits = 4096+256*len(scopes)+512*count+128*(traces_vertices+old_projection)
        old_retained = 16384+2048*len(scopes)+4096*count+256*(count+traces_vertices)
        actual = native_photo_frame_height_measurement_bounds(scopes,members)
        self.assertEqual(actual,(old_visits+128*extra_reference,old_retained+256*count))

    def test_new_member_index_storage_is_admitted_before_any_height_body(self):
        baseline = _fixture()
        batch,attempt = _produce(baseline)
        count = sum(map(len,batch.frozen_member_fits))
        cap = attempt.plan.peak_temporary_byte_bound-256*count
        case = _fixture(maximum_bytes=cap)
        with (patch.object(output_owner,'native_photo_frame_height_calibration',side_effect=AssertionError('H body before admission')) as body,
              patch.object(height_owner,'native_frame_member_height_protection_intervals',side_effect=AssertionError('member body before admission')) as protection):
            limited,refused = _produce(case)
            body.assert_not_called();protection.assert_not_called()
        self.assertTrue(limited.complete)
        self.assertFalse(refused.plan.admitted)
        self.assertEqual(refused.failure.gap,GateGap.PRODUCER_BOUND_EXCEEDED)
        self.assertIsNone(refused.common_output)
        self.assertEqual(refused.plan.peak_temporary_byte_bound-cap,256*count)
        _validate(case,limited,refused)

    def test_member_protection_helper_requests_only_same_reference_arithmetic(self):
        blocked = ('x5crop.detection.photo_geometry.registered_measurement.measure_registered_queries',
            'x5crop.detection.photo_geometry.robust_line_fit.fit_transition_line',
            'x5crop.detection.photo_geometry.template_phase_competition.fit_template_phase',
            'x5crop.detection.photo_geometry.template_feasible_geometry.linprog',
            'x5crop.detection.photo_geometry.template_nominal_grid_authority.linprog')
        with ExitStack() as stack:
            spies = [stack.enter_context(patch(name,side_effect=AssertionError('new member protection measured or solved')))
                     for name in blocked]
            with patch.object(height_owner,'frame_pair_height_interval',wraps=frame_pair_height_interval) as projection:
                actual = native_frame_member_height_protection_intervals(self.case.scopes,self.case.members)
                self.assertEqual(actual,self.calibration.member_height_protection_intervals_px)
                self.assertEqual(projection.call_count,sum(map(len,self.case.members)))
                for call in projection.call_args_list:
                    reference,domain = call.args[2:]
                    self.assertEqual(domain,FiniteInterval.exact(reference))
            for spy in spies:spy.assert_not_called()


if __name__ == '__main__':
    unittest.main()
