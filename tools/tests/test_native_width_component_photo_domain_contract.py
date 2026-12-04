"""Use independently replayable native W only to bound photo measurements."""

from dataclasses import replace
import unittest

from tools.tests import test_photo_frame_domain_contract as fixtures
from x5crop.domain import EvidenceState, FiniteInterval, ObservationId, PositiveInterval
from x5crop.detection.photo_geometry.joint_axis_geometry import JointAxisGeometry
from x5crop.detection.photo_geometry.model import BoundaryAxis
from x5crop.detection.photo_geometry.template_model import SourceFrameWidthAuthorityBasis
from x5crop.detection.photo_geometry.template_photo_frame_support import native_photo_frame_domains
from x5crop.detection.photo_geometry.template_width_components import NativeFrameWidthComponent, NativeFrameWidthPair


def _reconciled_fixture(*, weak=False, direction=1):
    coordinates = fixtures.FULL_COORDINATES if direction > 0 else (280., 220., 200., 140., 120., 60.)
    fit, direct, edges = fixtures._fixture(coordinates=coordinates, direction=direction,
        weak=(3,) if weak else (), missing=() if weak else (3,))
    facts = {fact.role_index: fact for fact in direct.facts}
    state = JointAxisGeometry.create(axis_name="width", design_extent_mm=60.,
        scale_interval_px_per_mm=PositiveInterval.exact(1.), factor_interval=PositiveInterval(.95, 1.05))
    component = NativeFrameWidthComponent(3, direction, state, tuple(
        NativeFrameWidthPair(ordinal, facts[2 * ordinal - 2], facts[2 * ordinal - 1],
            edges[2 * ordinal - 2].effective_full_position_interval_px,
            edges[2 * ordinal - 1].effective_full_position_interval_px) for ordinal in (1, 3)))
    width = replace(fixtures._width_authority(fit, basis=SourceFrameWidthAuthorityBasis.RECONCILED_DIRECT_CONSTRAINTS),
        native_complete_width_component=component)
    return fit, direct, edges, width


def _domains(fit, direct, edges, width, axis=BoundaryAxis.X):
    return native_photo_frame_domains(fit, direct, edges, source_extent=fixtures.SOURCE_EXTENT,
        width_axis=axis, source_width_authority=width)


class NativeWidthComponentPhotoDomainContractTest(unittest.TestCase):
    def test_sampling_uses_complete_native_hull_instead_of_reconciled_width(self):
        for direction in (-1, 1):
            for axis in (BoundaryAxis.X, BoundaryAxis.Y):
                with self.subTest(direction=direction, axis=axis):
                    fit, direct, edges, width = _reconciled_fixture(direction=direction)
                    domains = _domains(fit, direct, edges, width, axis)
                    self.assertEqual(len(domains), 3)
                    domain = domains[1]
                    start = domain.start.project_whole_source(fixtures.SOURCE_EXTENT, axis)
                    measured = width.native_complete_width_component.projection_px
                    expected = (FiniteInterval(start.minimum + measured.minimum, start.maximum + measured.maximum)
                        if direction > 0 else FiniteInterval(start.minimum - measured.maximum, start.maximum - measured.minimum))
                    inferred = domain.projected_boundaries_px[1 if direction > 0 else 0]
                    self.assertEqual(inferred, expected)
                    narrowed = replace(width, width_px=FiniteInterval(59.5, 60.5))
                    self.assertEqual(_domains(fit, direct, edges, narrowed, axis)[1].projected_boundaries_px,
                        domain.projected_boundaries_px)
                    self.assertIs(domain.source_width_authority, width)

    def test_retained_weak_family_only_shrinks_measurement_interior_and_keeps_its_failure(self):
        fit, direct, edges, width = _reconciled_fixture(weak=True)
        facts = tuple(replace(fact, state=EvidenceState.UNAVAILABLE, bases=())
            if fact.role_index == 3 else fact for fact in direct.facts)
        direct = replace(direct, facts=facts, state=EvidenceState.UNAVAILABLE,
            unsupported_role_indices=(3,), reason="original weak role remains unavailable")
        domain = _domains(fit, direct, edges, width)[1]
        original = domain.end.project_whole_source(fixtures.SOURCE_EXTENT, BoundaryAxis.X)
        start = domain.start.project_whole_source(fixtures.SOURCE_EXTENT, BoundaryAxis.X)
        measured = width.native_complete_width_component.projection_px
        expected = FiniteInterval(min(start.minimum + measured.minimum, original.minimum),
            max(start.maximum + measured.maximum, original.maximum))
        self.assertEqual(domain.projected_boundaries_px[1], expected)
        self.assertFalse(domain.end.coordinate_authorized)
        self.assertEqual(direct.unsupported_role_indices, (3,))
        self.assertEqual(fit.role_bindings[3].observation_id, domain.end.observation.observation_id)

    def test_missing_or_width_conditioned_components_cannot_supply_the_domain(self):
        fit, direct, edges, width = _reconciled_fixture()
        component = width.native_complete_width_component
        fact = replace(component.pairs[0].start_fact,
            width_excluded_material_conflict_ids=(ObservationId("conditional-material:1"),),
            conflict_exclusion_width_px=FiniteInterval(59., 61.))
        conditioned = replace(component, pairs=(replace(component.pairs[0], start_fact=fact), component.pairs[1]))
        observed = replace(component, input_width_state=component.input_width_state.intersect_observed_extent(
            FiniteInterval(58., 62.), observation_ids=(ObservationId("previous-width:1"),)))
        for parent in (None, conditioned, observed):
            with self.subTest(parent=parent is None):
                self.assertEqual(_domains(fit, direct, edges, replace(width, native_complete_width_component=parent)), ())

    def test_width_filtered_native_side_cannot_bootstrap_its_measurement_domain(self):
        fit, direct, edges, width = _reconciled_fixture()
        facts = tuple(replace(fact, width_excluded_material_conflict_ids=(ObservationId("side-alternative:1"),),
            conflict_exclusion_width_px=FiniteInterval(59., 61.)) if fact.role_index == 2 else fact
            for fact in direct.facts)
        self.assertEqual(_domains(fit, replace(direct, facts=facts), edges, width), ())

    def test_component_parent_cannot_be_borrowed_from_another_role_mapping(self):
        fit, direct, edges, width = _reconciled_fixture()
        self.assertEqual(_domains(fit, direct, edges, replace(width, placement_integer_slot_offset=1)), ())
        bindings = list(fit.role_bindings)
        bindings[0], bindings[1] = bindings[1], bindings[0]
        from types import SimpleNamespace
        changed = SimpleNamespace(**{**vars(fit), "role_bindings": tuple(bindings)})
        with self.assertRaises(ValueError):
            _domains(changed, direct, edges, width)

    def test_stale_native_bounds_cannot_be_hidden_by_matching_role_ids(self):
        fit, direct, edges, width = _reconciled_fixture()
        changed = (replace(edges[0], full_position_interval_px=FiniteInterval(18., 22.)), *edges[1:])
        self.assertTrue(width.matches_placement(fit))
        self.assertEqual(_domains(fit, direct, changed, width), ())
