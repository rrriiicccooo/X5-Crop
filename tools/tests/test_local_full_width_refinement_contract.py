from __future__ import annotations

from dataclasses import replace
import unittest

from tools.tests.phase_test_support import _local_line
from tools.tests.template_test_support import (
    phase_separator as separator,
    phase_template as template,
    placement_sequence,
)
from x5crop.detection.photo_geometry.model import BoundaryRole
from x5crop.detection.photo_geometry.native_material_compartments import NativeMaterialCompartment
from x5crop.detection.photo_geometry.native_ordinal_role_evidence import NativeOrdinalRoleEvidence
from x5crop.detection.photo_geometry.template_model import (
    SequenceBindingUse,
    adjacency_prefix_positions,
    phase_lattice_fit_from_absolute,
    template_role_position,
)
from x5crop.detection.photo_geometry.template_phase_observations import (
    _refine_local_role_bindings,
)
from x5crop.domain import FiniteInterval, PositiveInterval


def _fit(
    *,
    count: int = 2,
    missing: tuple[int, ...] = (0, 1),
    width: tuple[float, float] = (99.0, 101.0),
    pitch: tuple[float, float] | None = None,
    nominal_gap: tuple[float, float] | None = None,
    direction: int = 1,
):
    """Build a typed fixed-grid fit, including the reverse direction."""

    base_template = template(count)
    pitch_interval = (
        base_template.pitch_px
        if pitch is None
        else PositiveInterval(*pitch)
    )
    nominal_gap_interval = (
        base_template.nominal_gap_px
        if nominal_gap is None
        else FiniteInterval(*nominal_gap)
    )
    spec = replace(
        base_template,
        frame_width_px=PositiveInterval(*width),
        pitch_px=pitch_interval,
        phase_lattice_authority=replace(
            base_template.phase_lattice_authority,
            period_px=pitch_interval,
        ),
        nominal_gap_px=nominal_gap_interval,
        direction=direction,
    )
    if direction == 1:
        return placement_sequence(spec, missing=missing)

    # The shared fixture intentionally constructs only the forward direction;
    # mirror its complete typed ledger instead of bypassing SequenceFit checks.
    placement_template = replace(spec, direction=1)
    original = placement_sequence(placement_template, missing=missing)
    frame_width = (
        placement_template.frame_width_px.minimum
        + placement_template.frame_width_px.maximum
    ) / 2.0
    pitch = (
        placement_template.pitch_px.minimum
        + placement_template.pitch_px.maximum
    ) / 2.0
    positions = tuple(
        value
        for ordinal in range(spec.count)
        for value in (
            100.0 - ordinal * pitch,
            100.0 - ordinal * pitch - frame_width,
        )
    )
    intervals = tuple(FiniteInterval.exact(value) for value in positions)
    bindings = tuple(
        None
        if binding is None
        else replace(
            binding,
            canonical_position_px=positions[index],
            fit_position_interval_px=intervals[index],
            full_position_interval_px=intervals[index],
        )
        for index, binding in enumerate(original.role_bindings)
    )
    lattice = phase_lattice_fit_from_absolute(
        spec,
        absolute_phase_px=100.0,
        period_px=pitch,
        uncertainty_px=0.0,
    )
    if lattice is None:
        raise AssertionError("reverse fixture phase did not project")
    prefixes = adjacency_prefix_positions((), spec.count)
    expected_positions = tuple(
        template_role_position(
            role,
            phase=lattice.canonical_absolute_phase_px,
            width=frame_width,
            pitch=pitch,
            direction=spec.direction,
            prefixes=prefixes,
        )
        for role in spec.roles
    )
    if any(
        abs(actual - expected) > 1.0e-9
        for actual, expected in zip(positions, expected_positions, strict=True)
    ):
        raise AssertionError(
            "reverse fixture model positions disagree with its phase lattice"
        )
    fit = replace(
        original,
        template=spec,
        phase_lattice_fit=lattice,
        model_role_positions_px=positions,
        model_role_intervals_px=intervals,
        model_full_role_intervals_px=intervals,
        role_bindings=bindings,
    )
    if fit.model_role_positions_px != expected_positions:
        raise AssertionError(
            "reverse fixture did not retain phase-derived model positions"
        )
    return fit


def _line(
    name: str,
    canonical: float,
    role: BoundaryRole,
    *,
    full: FiniteInterval | None = None,
):
    observation = _local_line(name, canonical, role)
    if full is None:
        return observation
    return replace(
        observation,
        fit_position_interval_px=FiniteInterval.exact(canonical),
        full_position_interval_px=full,
    )


def _widen_binding_full(fit, role_index: int, full: FiniteInterval):
    binding = fit.role_bindings[role_index]
    assert binding is not None
    bindings = list(fit.role_bindings)
    bindings[role_index] = replace(
        binding,
        full_position_interval_px=full,
    )
    return replace(fit, role_bindings=tuple(bindings))


class LocalFullWidthRefinementContractTest(unittest.TestCase):
    def test_raster_face_only_adds_a_local_candidate_on_the_original_unassigned_side(self):
        fit = _fit(missing=(2,))
        x = fit.model_role_positions_px[2]
        line = replace(_line('photo', x, BoundaryRole.START), qualified_anchor_roles=())
        parts = (NativeMaterialCompartment(1, FiniteInterval(0., x-1), (), ()),
                 NativeMaterialCompartment(2, FiniteInterval(x-1, x+120), (), ()))
        roles = NativeOrdinalRoleEvidence(1, parts, (), (), (), allow_scene_role_refutation=False,
                                         raster_local_roles=((2, line.observation_id),))

        def bind(*edges, evidence=roles):
            return _refine_local_role_bindings(fit, edges, (), ordinal_roles=evidence, transition_guard_px=2).fit

        recovered = bind(line)
        self.assertEqual(recovered.role_bindings[2].observation_id, line.observation_id)
        self.assertEqual(recovered.role_bindings[2].use, SequenceBindingUse.LOCAL_REFINEMENT)
        self.assertEqual(recovered.phase_lattice_fit, fit.phase_lattice_fit)
        self.assertEqual(bind(line, evidence=replace(roles, direction=-1)), fit)
        self.assertEqual(bind(line, evidence=replace(roles, raster_local_roles=())), fit)
        self.assertEqual(bind(replace(line, qualified_anchor_roles=(BoundaryRole.END,))), fit)
        self.assertEqual(bind(line, _line('other', x+.1, BoundaryRole.START)), fit)

    def test_local_separator_protection_cannot_supply_the_missing_width(self):
        for direction in (1, -1):
            for missing in (0, 1):
                with self.subTest(direction=direction, missing=missing):
                    fit = _fit(missing=(missing,), direction=direction)
                    fixed = 1 - missing
                    positions = fit.model_role_positions_px
                    delta = direction * (4 if missing == 0 else -4)
                    original = positions[fixed]
                    protected = FiniteInterval(min(original, original + delta), max(original, original + delta))
                    fit = _widen_binding_full(fit, fixed, protected)
                    roles = (BoundaryRole.START, BoundaryRole.END)
                    anchor = _line(f"sequence:{fixed}", original, roles[fixed])
                    short = _line("short", positions[missing] + delta, roles[missing])
                    actual = _line("measured", positions[missing], roles[missing])
                    # The protection span admits both. Do not use the veto
                    # to promote the other line from an ambiguous set.
                    for candidates in ((anchor, short), (anchor, actual, short)):
                        result = _refine_local_role_bindings(fit, candidates, ())
                        self.assertEqual(result.fit, fit)
                        self.assertEqual(result.binding_count, 0)
                    accepted = _refine_local_role_bindings(fit, (anchor, actual), ())
                    self.assertEqual(accepted.binding_count, 1)
                    self.assertEqual(accepted.fit.role_bindings[fixed].full_position_interval_px, protected)
                    # A genuine full native interval may independently reach
                    # the same position. Preserve that uncertainty too.
                    wide = replace(anchor, full_position_interval_px=FiniteInterval(
                        protected.minimum - 1., protected.maximum + 1.))
                    self.assertEqual(_refine_local_role_bindings(fit, (wide, short), ()).binding_count, 1)

    def test_unique_missing_end_uses_full_native_width_for_both_directions(self):
        for direction in (1, -1):
            with self.subTest(direction=direction):
                fit = _fit(
                    missing=(1,),
                    direction=direction,
                )
                start = _widen_binding_full(
                    fit,
                    0,
                    FiniteInterval(98.0, 104.0)
                    if direction == 1
                    else FiniteInterval(96.0, 102.0),
                )
                expected_end = start.model_role_positions_px[1]
                canonical_end = expected_end + direction * 2.0
                full_end = (
                    FiniteInterval(201.0, 203.0)
                    if direction == 1
                    else FiniteInterval(-3.0, 1.0)
                )
                candidate = _line(
                    f"full-width:end:{direction}",
                    canonical_end,
                    BoundaryRole.END,
                    full=full_end,
                )

                refined = _refine_local_role_bindings(start, (candidate,), ())

                self.assertEqual(
                    refined.fit.binding_observation_ids[:2],
                    (
                        start.role_bindings[0].observation_id,
                        candidate.observation_id,
                    ),
                )
                binding = refined.fit.role_bindings[1]
                assert binding is not None
                self.assertEqual(binding.use, SequenceBindingUse.LOCAL_REFINEMENT)
                self.assertEqual(binding.canonical_position_px, canonical_end)
                self.assertEqual(binding.full_position_interval_px, full_end)

    def test_unique_missing_start_uses_full_native_width_for_both_directions(self):
        for direction in (1, -1):
            with self.subTest(direction=direction):
                fit = _fit(
                    missing=(0,),
                    direction=direction,
                )
                end = _widen_binding_full(
                    fit,
                    1,
                    FiniteInterval(196.0, 202.0)
                    if direction == 1
                    else FiniteInterval(-4.0, 2.0),
                )
                expected_start = end.model_role_positions_px[0]
                canonical_start = expected_start + direction * 2.0
                full_start = FiniteInterval(97.0, 103.0)
                candidate = _line(
                    f"full-width:start:{direction}",
                    canonical_start,
                    BoundaryRole.START,
                    full=full_start,
                )

                refined = _refine_local_role_bindings(end, (candidate,), ())

                self.assertEqual(
                    refined.fit.binding_observation_ids[:2],
                    (
                        candidate.observation_id,
                        end.role_bindings[1].observation_id,
                    ),
                )
                binding = refined.fit.role_bindings[0]
                assert binding is not None
                self.assertEqual(binding.use, SequenceBindingUse.LOCAL_REFINEMENT)
                self.assertEqual(binding.canonical_position_px, canonical_start)
                self.assertEqual(binding.full_position_interval_px, full_start)

    def test_full_native_width_without_w_intersection_is_rejected(self):
        for direction in (1, -1):
            with self.subTest(direction=direction):
                fit = _fit(missing=(1,), direction=direction)
                expected_end = fit.model_role_positions_px[1]
                canonical_end = expected_end + direction * 2.0
                full_end = (
                    FiniteInterval(202.0, 206.0)
                    if direction == 1
                    else FiniteInterval(-6.0, -2.0)
                )
                candidate = _line(
                    f"full-width:reject:{direction}",
                    canonical_end,
                    BoundaryRole.END,
                    full=full_end,
                )

                refined = _refine_local_role_bindings(fit, (candidate,), ())

                self.assertEqual(refined.fit, fit)
                self.assertEqual(refined.binding_count, 0)

    def test_two_full_candidates_remain_ambiguous_when_only_one_canonical_width_is_legal(self):
        fit = _fit(missing=(1,))
        candidates = (
            _line(
                "full-width:canonical-legal",
                200.0,
                BoundaryRole.END,
                full=FiniteInterval(198.0, 202.0),
            ),
            _line(
                "full-width:canonical-outside",
                198.0,
                BoundaryRole.END,
                full=FiniteInterval(198.0, 202.0),
            ),
        )

        refined = _refine_local_role_bindings(fit, candidates, ())

        self.assertEqual(refined.fit, fit)
        self.assertEqual(refined.binding_count, 0)

    def test_local_pair_cannot_reattach_a_start_across_a_proven_wall(self):
        fit = _fit(count=2, missing=(0, 1))
        start = _local_line("local:start", 100., BoundaryRole.START)
        end = _local_line("local:end", 200., BoundaryRole.END)
        raw = ((start.transition_ids[0], 10, start.full_position_interval_px),)

        def complete(first, points=raw):
            extent = FiniteInterval(first, 210.)
            parts = (NativeMaterialCompartment(1, extent, ((10, extent),), ()),
                     NativeMaterialCompartment(2, FiniteInterval(215., 340.), (), ()))
            roles = NativeOrdinalRoleEvidence(1, parts, (), (), points, allow_scene_role_refutation=False)
            return _refine_local_role_bindings(fit, (start, end), (), ordinal_roles=roles, transition_guard_px=2)

        blocked = complete(115.)
        self.assertEqual(blocked.fit, fit)
        self.assertEqual(blocked.partition_attempt_count, 1)
        accepted = complete(102.)
        self.assertEqual(accepted.binding_count, 2)
        self.assertEqual(accepted.partition_attempt_count, 2)
        self.assertEqual(complete(115., ()).binding_count, 2)
        self.assertEqual(_refine_local_role_bindings(fit, (start, end), ()).partition_attempt_count, 0)

    def test_unique_both_missing_pair_uses_full_native_width(self):
        fit = _fit(count=2, missing=(0, 1))
        start = _line(
            "full-width:pair:start",
            100.0,
            BoundaryRole.START,
            full=FiniteInterval(100.0, 100.0),
        )
        end = _line(
            "full-width:pair:end",
            198.0,
            BoundaryRole.END,
            full=FiniteInterval(198.0, 202.0),
        )

        refined = _refine_local_role_bindings(fit, (start, end), ())

        self.assertEqual(
            refined.fit.binding_observation_ids[:2],
            (start.observation_id, end.observation_id),
        )
        self.assertEqual(refined.binding_count, 2)
        self.assertEqual(
            tuple(binding.use for binding in refined.fit.role_bindings[:2]),
            (
                SequenceBindingUse.LOCAL_REFINEMENT,
                SequenceBindingUse.LOCAL_REFINEMENT,
            ),
        )

    def test_two_single_side_completions_cannot_reverse_one_partial_separator(self):
        for direction in (1, -1):
            fit = _fit(missing=(1, 2), width=(90., 110.), pitch=(104., 104.),
                       nominal_gap=(4., 4.), direction=direction)
            end = _line("end", 100. + 103. * direction, BoundaryRole.END)
            start = _line("start", 100. + 101. * direction, BoundaryRole.START)
            ordered = (start, end)[::direction]
            band = separator("partial", *ordered, FiniteInterval(1.8, 2.2), region_count=2)
            for observations in (ordered, ordered[::-1]):
                self.assertEqual(_refine_local_role_bindings(fit, observations, ()).binding_count, 2)
                result = _refine_local_role_bindings(fit, observations, (band,))
                self.assertEqual(result.fit, fit)
                self.assertEqual(result.binding_count, 0)
                # An independent edge must go to the regular contradiction
                # check, even when its proposed neighbour has no authority.
                for edge in observations:
                    retained = _refine_local_role_bindings(fit, observations, (band,),
                        intrinsic_coordinate_authority_ids=frozenset((edge.observation_id,)))
                    self.assertEqual(retained.binding_count, 2)
            normal = (_line("a", 100. + 101. * direction, BoundaryRole.END),
                      _line("b", 100. + 103. * direction, BoundaryRole.START))
            material = separator("normal", *normal[::direction], FiniteInterval(1.8, 2.2), region_count=2)
            self.assertEqual(_refine_local_role_bindings(fit, normal, (material,)).binding_count, 2)

    def test_reverse_guard_preserves_measured_overlap_and_its_original_bindings(self):
        from tools.tests.output_fixture_support import _overlap_placement

        fit = _overlap_placement().sequence_fit
        end = _line("sequence:1", 200., BoundaryRole.END)
        start = _line("sequence:2", 195., BoundaryRole.START)
        band = separator("partial", start, end, FiniteInterval(4.8, 5.2), region_count=2)
        actual = _refine_local_role_bindings(fit, (end, start), (band,))
        self.assertEqual(actual.fit, fit)
        self.assertEqual(actual.binding_count, 0)

    def test_two_unqualified_lines_need_extent_on_actual_shared_rays(self):
        for direction in (1, -1):
            fit = _fit(count=2, missing=(0, 1), direction=direction)
            a = replace(_line("disjoint-start", 100., BoundaryRole.START), trace_coordinates_px=(42, 35, 38))
            b = replace(_line("disjoint-end", 100. + direction * 100., BoundaryRole.END),
                        trace_coordinates_px=(4, 31, 12))
            result = _refine_local_role_bindings(fit, (a, b), ())
            self.assertEqual(result.fit, fit)
            self.assertEqual(result.binding_count, 0)
            self.assertGreater(result.width_interval_index_work_bound, 0)
            for endpoints in ((5, 35, 21), (37, 24, 16), (35, 35, 35), (41, 36, 39)):
                with self.subTest(direction=direction, endpoints=endpoints):
                    other = replace(b, trace_coordinates_px=endpoints)
                    paired = _refine_local_role_bindings(fit, (a, other), ())
                    self.assertEqual(paired.fit, fit)
                    self.assertEqual(paired.binding_count, 0)
            for endpoints in ((38, 6, 42), (42, 38), (35, 35, 2, 38)):
                with self.subTest(direction=direction, endpoints=endpoints):
                    other = replace(b, trace_coordinates_px=endpoints)
                    paired = _refine_local_role_bindings(fit, (a, other), ())
                    self.assertEqual(paired.binding_count, 2)
            # Independent coordinate evidence remains available; it must
            # still pass width compatibility and the subsequent projection.
            independent = _refine_local_role_bindings(fit, (a, b), (),
                intrinsic_coordinate_authority_ids=frozenset((a.observation_id,)))
            self.assertEqual(independent.binding_count, 2)

    def test_joint_trace_check_does_not_truncate_inputs_to_fit_its_reservation(self):
        fit = _fit(count=2, missing=(0, 1))
        a = replace(_line("left", 100., BoundaryRole.START), trace_coordinates_px=tuple(range(63)))
        b = replace(_line("right", 200., BoundaryRole.END), trace_coordinates_px=tuple(range(63)))
        self.assertEqual(_refine_local_role_bindings(fit, (a, b), ()).binding_count, 2)
        extra = replace(b, trace_coordinates_px=tuple(range(64)))
        self.assertEqual(_refine_local_role_bindings(fit, (a, extra), ()).fit, fit)

    def test_nonoverlap_cannot_make_a_different_width_pair_unique(self):
        fit = _fit(count=2, missing=(0, 1))
        a = _line("left", 100., BoundaryRole.START)
        b = _line("right", 200., BoundaryRole.END)
        c = replace(_line("far-strip", 200., BoundaryRole.END), trace_coordinates_px=(50, 60, 70))
        self.assertEqual(_refine_local_role_bindings(fit, (a, b, c), ()).binding_count, 0)

    def test_multiple_full_pairs_remain_ambiguous(self):
        fit = _fit(count=2, missing=(0, 1))
        starts = (
            _line(
                "full-width:multi:start:canonical-legal",
                100.0,
                BoundaryRole.START,
                full=FiniteInterval(98.0, 102.0),
            ),
            _line(
                "full-width:multi:start:canonical-outside",
                98.0,
                BoundaryRole.START,
                full=FiniteInterval(98.0, 102.0),
            ),
        )
        end = _line(
            "full-width:multi:end",
            198.0,
            BoundaryRole.END,
            full=FiniteInterval(198.0, 202.0),
        )

        refined = _refine_local_role_bindings(fit, (*starts, end), ())

        self.assertEqual(refined.fit, fit)
        self.assertEqual(refined.binding_count, 0)

    def test_independent_source_width_uses_its_own_full_domain(self):
        fit = _fit(
            missing=(1,),
            width=(90.0, 110.0),
        )
        source_width = FiniteInterval(99.0, 101.0)
        source_candidate = _line(
            "full-width:source:possible",
            198.0,
            BoundaryRole.END,
            full=FiniteInterval(198.0, 202.0),
        )
        template_only_candidate = _line(
            "full-width:source:template-only",
            194.0,
            BoundaryRole.END,
            full=FiniteInterval(189.0, 198.0),
        )

        refined = _refine_local_role_bindings(
            fit,
            (source_candidate, template_only_candidate),
            (),
            frame_width_authority_px=source_width,
        )

        self.assertEqual(
            refined.fit.binding_observation_ids[:2],
            (fit.role_bindings[0].observation_id, source_candidate.observation_id),
        )
        self.assertEqual(refined.binding_count, 1)

    def test_same_evidence_group_cannot_self_authorize_a_pair(self):
        fit = _fit(
            count=2,
            missing=(0, 1),
            width=(97.0, 99.0),
            pitch=(195.0, 197.0),
            nominal_gap=(98.0, 100.0),
        )
        start = _line(
            "full-width:group:start",
            100.0,
            BoundaryRole.START,
        )
        end = _line(
            "full-width:group:end",
            198.0,
            BoundaryRole.END,
            full=FiniteInterval.exact(198.0),
        )
        correlated_band = separator(
            "full-width:group:band",
            start,
            end,
            FiniteInterval.exact(98.0),
            region_count=2,
        )

        correlated = _refine_local_role_bindings(
            fit,
            (start, end),
            (correlated_band,),
        )
        independent = _refine_local_role_bindings(fit, (start, end), ())

        self.assertEqual(correlated.fit, fit)
        self.assertEqual(correlated.binding_count, 0)
        self.assertEqual(
            independent.fit.binding_observation_ids[:2],
            (start.observation_id, end.observation_id),
        )
        self.assertEqual(independent.binding_count, 2)

    def test_local_refinement_preserves_native_phase_and_pitch_authority(self):
        fit = _fit(count=2, missing=(2, 3))
        start = _line(
            "full-width:preserve:start",
            220.0,
            BoundaryRole.START,
        )
        end = _line(
            "full-width:preserve:end",
            318.0,
            BoundaryRole.END,
            full=FiniteInterval(318.0, 322.0),
        )

        refined = _refine_local_role_bindings(fit, (start, end), ())

        self.assertEqual(refined.fit.model_role_positions_px, fit.model_role_positions_px)
        self.assertEqual(refined.fit.phase_lattice_fit, fit.phase_lattice_fit)
        self.assertEqual(refined.fit.pitch_fit, fit.pitch_fit)
        self.assertEqual(refined.fit.role_bindings[:2], fit.role_bindings[:2])
        self.assertEqual(
            tuple(binding.use for binding in refined.fit.role_bindings[:2]),
            (
                SequenceBindingUse.PHASE_ANCHOR,
                SequenceBindingUse.PHASE_ANCHOR,
            ),
        )
        self.assertEqual(
            refined.fit.binding_observation_ids[2:],
            (start.observation_id, end.observation_id),
        )
        self.assertEqual(
            refined.fit.role_bindings[3].full_position_interval_px,
            end.full_position_interval_px,
        )

    def test_empty_and_already_bound_edges_are_not_rewritten(self):
        empty_fit = _fit(count=2, missing=(0, 1))
        empty = _refine_local_role_bindings(empty_fit, (), ())
        self.assertIs(empty.fit, empty_fit)
        self.assertEqual(empty.binding_count, 0)

        bound_fit = _fit(missing=(1,))
        already_bound = _line(
            "sequence:0",
            200.0,
            BoundaryRole.END,
        )
        unchanged = _refine_local_role_bindings(
            bound_fit,
            (already_bound,),
            (),
        )
        self.assertIs(unchanged.fit, bound_fit)
        self.assertEqual(
            unchanged.fit.binding_observation_ids,
            bound_fit.binding_observation_ids,
        )
        self.assertEqual(unchanged.binding_count, 0)


if __name__ == "__main__":
    unittest.main()
