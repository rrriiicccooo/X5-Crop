"""Independent contracts for direct-lattice photo Frame domains.

The fixture is deliberately synthetic and typed.  It does not read TIFFs,
goldens, sample IDs, or a production qualification result.  The numerical
checks below use an independent endpoint oracle rather than reproducing the
domain implementation line-for-line.
"""

from __future__ import annotations

from dataclasses import replace
import math
import unittest

from tools.tests.template_test_support import (
    phase_template,
    placement_sequence,
    unavailable_nominal_grid_prior,
)
from tools.tests.test_photo_frame_domain_contract import _edge
from x5crop.domain import (
    EvidenceState,
    FiniteInterval,
    ObservationId,
    PositiveInterval,
    WorkspaceExtent,
)
from x5crop.detection.photo_geometry.line_observations import PhysicalLineRegion
from x5crop.detection.photo_geometry.model import BoundaryAxis, BoundaryRole
from x5crop.detection.photo_geometry.template_direct_role_authority import (
    DirectRoleAuthorityBasis,
    DirectRoleAuthorityFact,
    DirectRoleBindingAuthority,
)
from x5crop.detection.photo_geometry.template_lattice_authority import (
    assess_global_lattice_authority,
)
from x5crop.detection.photo_geometry.template_lattice_photo_domain import (
    LatticePhotoFrameDomain,
    QualifiedLatticePhotoFrameInput,
    lattice_photo_frame_domains,
)
from x5crop.detection.photo_geometry.template_model import (
    FrameWidthInferenceAssessment,
    OverlapRelation,
    SequenceBindingUse,
    SequenceRoleBinding,
    SourceFrameWidthAuthorityBasis,
)
from x5crop.detection.photo_geometry.template_phase_model import (
    GlobalLatticeAuthorityEvidence,
    GlobalLatticeAuthorityBasis,
    TemplatePhaseInput,
)
from x5crop.detection.photo_geometry.template_photo_frame_support import (
    PhotoFrameNativeInput,
)


SOURCE_EXTENT = WorkspaceExtent(500, 300)
WIDTH_AXIS = BoundaryAxis.X
COORDINATES = (40.0, 140.0, 160.0, 260.0, 280.0, 380.0)
FOUR_DEGREES = 4.0


def _fixture(
    *,
    bound_indices: tuple[int, ...] = (0, 1, 4),
    local_indices: tuple[int, ...] = (),
    weak_indices: tuple[int, ...] = (),
    overlap: bool = False,
    slope_overrides: dict[int, float] | None = None,
):
    """Return a complete typed rank-three direct-lattice fixture.

    The return mapping is intentionally stable for adjacent tests/workers:
    ``fit``, ``direct``, ``lattice``, ``phase_input``, ``edges``,
    ``source_extent`` and ``width_axis`` are all original typed inputs.
    ``bound_indices`` names the native role observations; all other roles are
    retained Grid/model roles.
    """

    template = phase_template(3)
    coordinates = COORDINATES
    slope_overrides = slope_overrides or {}
    if overlap:
        coordinates = (40.0, 140.0, 130.0, 230.0, 280.0, 380.0)
    slopes = (0.010, -0.008, 0.006, -0.005, 0.004, -0.003)
    edges = []
    for index, coordinate in enumerate(coordinates):
        edge = _edge(
            f"lattice-photo:edge:{index}",
            coordinate,
            slope=slope_overrides.get(index, slopes[index]),
        )
        position = (
            FiniteInterval(coordinate - 8.0, coordinate + 8.0)
            if index in weak_indices
            else FiniteInterval(coordinate - 1.0, coordinate + 1.0)
        )
        region_radius = 8.0 if index in weak_indices else 1.0
        edge = replace(
            edge,
            discovery_interval_px=position,
            fit_position_interval_px=position,
            full_position_interval_px=position,
            fit_direction_interval_degrees=FiniteInterval(-FOUR_DEGREES, FOUR_DEGREES),
            full_direction_interval_degrees=FiniteInterval(-FOUR_DEGREES, FOUR_DEGREES),
            physical_line_region=PhysicalLineRegion(
                10.0,
                (
                    (coordinate - region_radius, slope_overrides.get(index, slopes[index])),
                    (coordinate + region_radius, slope_overrides.get(index, slopes[index])),
                ),
            ),
        )
        edges.append(edge)
    edges = tuple(edges)

    original = placement_sequence(template)
    bindings: list[SequenceRoleBinding | None] = []
    facts: list[DirectRoleAuthorityFact] = []
    model_intervals: list[FiniteInterval] = []
    full_intervals: list[FiniteInterval] = []
    for index, edge in enumerate(edges):
        if index not in bound_indices:
            bindings.append(None)
            model_intervals.append(
                FiniteInterval(edge.canonical_position_px - 2.0,
                               edge.canonical_position_px + 2.0)
            )
            full_intervals.append(model_intervals[-1])
            continue

        use = (
            SequenceBindingUse.LOCAL_REFINEMENT
            if index in local_indices
            else SequenceBindingUse.PHASE_ANCHOR
        )
        group = ObservationId(f"lattice-photo:group:{index}")
        bindings.append(
            replace(
                original.role_bindings[index],
                use=use,
                observation_id=edge.observation_id,
                evidence_group_id=group,
                canonical_position_px=edge.canonical_position_px,
                fit_position_interval_px=edge.fit_position_interval_px,
                full_position_interval_px=edge.full_position_interval_px,
                line_evidence=None,
            )
        )
        basis = (
            DirectRoleAuthorityBasis.PARTIAL_HEIGHT_SEPARATOR_PAIR,
        ) if index in weak_indices else (
            DirectRoleAuthorityBasis.SOURCE_WIDE_EDGE,
        )
        facts.append(
            DirectRoleAuthorityFact(
                role_index=index,
                lane_ordinal=index // 2 + 1,
                role=(
                    BoundaryRole.START
                    if index % 2 == 0
                    else BoundaryRole.END
                ),
                observation_id=edge.observation_id,
                evidence_group_id=group,
                independent_support_region_count=(
                    2 if index in weak_indices else 3
                ),
                bases=basis,
                blocking_material_conflict_ids=(),
                state=EvidenceState.SUPPORTED,
                trace_coordinates_px=(0, 10, 20) if index in weak_indices else (),
            )
        )
        model_intervals.append(
            FiniteInterval(edge.canonical_position_px - 2.0,
                           edge.canonical_position_px + 2.0)
        )
        # Keep the model's all-state interval independent from an unqualified
        # retained edge.  The latter is deliberately wider in weak fixtures.
        full_intervals.append(model_intervals[-1])

    relation = ()
    if overlap:
        relation = (
            OverlapRelation(
                relation_ordinal=1,
                overlap_observation_id=ObservationId("lattice-photo:overlap:1"),
                end_edge_observation_id=edges[1].observation_id,
                next_start_edge_observation_id=edges[2].observation_id,
                signed_gap_interval_px=FiniteInterval(-10.2, -9.8),
                canonical_signed_gap_px=-10.0,
                delta_interval_px=FiniteInterval(-30.2, -29.8),
                canonical_delta_px=-30.0,
                supporting_observation_ids=(
                    edges[1].observation_id,
                    edges[2].observation_id,
                ),
            ),
        )

    fit = replace(
        original,
        phase_lattice_fit=replace(
            original.phase_lattice_fit,
            cycle_phase_interval_px=FiniteInterval.exact(40.0),
            canonical_cycle_phase_px=40.0,
            absolute_phase_interval_px=FiniteInterval.exact(40.0),
            canonical_absolute_phase_px=40.0,
        ),
        model_role_positions_px=coordinates,
        model_role_intervals_px=tuple(model_intervals),
        model_full_role_intervals_px=tuple(full_intervals),
        role_bindings=tuple(bindings),
        adjacency_relations=relation,
        phase_support_coverage=float(
            len({
                (index + 1) // 2
                for index in bound_indices
                if index not in local_indices
            })
        ),
    )
    direct = DirectRoleBindingAuthority(
        state=EvidenceState.SUPPORTED,
        facts=tuple(facts),
        unsupported_role_indices=(),
        reason=None,
    )
    phase_input = TemplatePhaseInput(
        observations=edges,
        separator_bands=(),
        template=template,
        scale_px_per_mm=None,
        holder_span_px=FiniteInterval(0.0, 500.0),
        phase_authority_px=None,
        calibrated_nominal_grid_prior=unavailable_nominal_grid_prior(template),
    )
    lattice = assess_global_lattice_authority(
        fit,
        phase_input,
        direct_role_authority=direct,
    )
    return {
        "fit": fit,
        "direct": direct,
        "lattice": lattice,
        "phase_input": phase_input,
        "edges": edges,
        "source_extent": SOURCE_EXTENT,
        "width_axis": WIDTH_AXIS,
    }


def _native_inputs(fixture):
    fit = fixture["fit"]
    edges = {edge.observation_id: edge for edge in fixture["edges"]}
    facts = {fact.role_index: fact for fact in fixture["direct"].facts}
    result = []
    for index, binding in enumerate(fit.role_bindings):
        if binding is None:
            continue
        result.append(
            PhotoFrameNativeInput(
                role_index=index,
                evidence_group_id=binding.evidence_group_id,
                observation=edges[binding.observation_id],
                fact=facts[index],
            )
        )
    return tuple(result)


def _domains(fixture):
    return lattice_photo_frame_domains(
        fixture["fit"],
        fixture["direct"],
        fixture["lattice"],
        fixture["edges"],
        source_extent=fixture["source_extent"],
        width_axis=fixture["width_axis"],
    )


def _line_vertex_oracle(edge, source_extent, width_axis):
    """Exact endpoint envelope for an edge's independent position/angle hull."""

    length = source_extent.height if width_axis == BoundaryAxis.X else source_extent.width
    traces = (0.0, float(length - 1))
    values = []
    direction = edge.full_direction_interval_degrees
    for trace in traces:
        for position in (
            edge.effective_full_position_interval_px.minimum,
            edge.effective_full_position_interval_px.maximum,
        ):
            for angle in (direction.minimum, direction.maximum):
                values.append(
                    position
                    - math.tan(math.radians(angle))
                    * (trace - edge.reference_trace_px)
                )
        if edge.physical_line_region is not None:
            projected = edge.physical_line_region.project(trace)
            values.extend((projected.minimum, projected.maximum))
    return min(values), max(values)


def _grid_vertex_oracle(interval, source_extent, width_axis, reference):
    length = source_extent.height if width_axis == BoundaryAxis.X else source_extent.width
    distance = max(abs(reference + 0.5), abs(length - 0.5 - reference))
    allowance = distance * math.tan(math.radians(FOUR_DEGREES))
    return interval.minimum - allowance, interval.maximum + allowance


def _lp_role_extrema(fixture, role_index):
    """Solve the typed phase/W/pitch box and slope envelope independently."""

    from scipy.optimize import linprog

    fit = fixture["fit"]
    role = fit.template.roles[role_index]
    direction = float(fit.template.direction)
    coefficients = (
        1.0,
        direction if role.role == BoundaryRole.END else 0.0,
        direction * float(role.slot_index),
    )

    phase = fit.phase_lattice_fit.absolute_phase_interval_px
    width = fit.pitch_fit.frame_width_px
    pitch = fit.pitch_fit.pitch_interval_px
    slope = math.tan(math.radians(FOUR_DEGREES))
    bounds = (
        (phase.minimum, phase.maximum),
        (width.minimum, width.maximum),
        (pitch.minimum, pitch.maximum),
        (-slope, slope),
    )
    A_ub = []
    b_ub = []

    def add_interval(interval, row):
        A_ub.append(tuple(row))
        b_ub.append(interval.maximum)
        A_ub.append(tuple(-value for value in row))
        b_ub.append(-interval.minimum)

    # Retain the original complete full-role marginal ledger.
    for index, interval in enumerate(fit.model_full_role_intervals_px):
        bound_role = fit.template.roles[index]
        row = (
            1.0,
            direction if bound_role.role == BoundaryRole.END else 0.0,
            direction * float(bound_role.slot_index),
            0.0,
        )
        add_interval(interval, row)

    # Retain every selected direct anchor's original full interval as a
    # separate constraint, rather than replacing it with a fitted marginal.
    for index, binding in enumerate(fit.role_bindings):
        if binding is None or binding.use != SequenceBindingUse.PHASE_ANCHOR:
            continue
        bound_role = fit.template.roles[index]
        row = (
            1.0,
            direction if bound_role.role == BoundaryRole.END else 0.0,
            direction * float(bound_role.slot_index),
            0.0,
        )
        add_interval(binding.full_position_interval_px, row)

    length = fixture["source_extent"].height
    reference = fixture["edges"][0].reference_trace_px
    extrema = {}
    for trace in (0.0, float(length - 1)):
        objective = (
            coefficients[0],
            coefficients[1],
            coefficients[2],
            -(trace - reference),
        )
        minimum = linprog(
            objective,
            A_ub=A_ub,
            b_ub=b_ub,
            bounds=bounds,
            method="highs",
        )
        maximum = linprog(
            tuple(-value for value in objective),
            A_ub=A_ub,
            b_ub=b_ub,
            bounds=bounds,
            method="highs",
        )
        if not minimum.success or not maximum.success:
            raise AssertionError(
                f"typed LP became infeasible for role {role_index}: "
                f"{minimum.message}; {maximum.message}"
            )
        values = (float(minimum.fun), float(-maximum.fun))
        extrema[trace] = values
    return min(value[0] for value in extrema.values()), max(
        value[1] for value in extrema.values()
    )


class LatticePhotoFrameDomainContractTest(unittest.TestCase):
    def test_rank_three_domains_match_independent_position_angle_oracle(self):
        fixture = _fixture()
        lattice = fixture["lattice"]
        self.assertEqual(lattice.direct_role_constraint_rank, 3)
        self.assertEqual(lattice.basis, GlobalLatticeAuthorityBasis.DIRECT_ROLE_SYSTEM)

        domains = _domains(fixture)
        self.assertEqual(len(domains), 3)
        self.assertEqual(tuple(domain.frame_ordinal for domain in domains), (1, 2, 3))
        self.assertIsNone(domains[1].start)
        self.assertIsNone(domains[1].end)

        fit = fixture["fit"]
        edge_by_id = {edge.observation_id: edge for edge in fixture["edges"]}
        native = {item.role_index: item for item in _native_inputs(fixture)}
        for domain in domains:
            start, end = domain.projected_boundaries_px
            for role_index, projected in zip(
                (2 * (domain.frame_ordinal - 1), 2 * domain.frame_ordinal - 1),
                (start, end),
                strict=True,
            ):
                item = native.get(role_index)
                if item is not None and item.coordinate_authorized:
                    expected = _line_vertex_oracle(
                        edge_by_id[item.observation.observation_id],
                        fixture["source_extent"],
                        fixture["width_axis"],
                    )
                else:
                    expected = _grid_vertex_oracle(
                        fit.model_full_role_intervals_px[role_index],
                        fixture["source_extent"],
                        fixture["width_axis"],
                        domains[0].lattice_input.reference_trace_px,
                    )
                self.assertAlmostEqual(projected.minimum, expected[0], places=9)
                self.assertAlmostEqual(projected.maximum, expected[1], places=9)
            self.assertIsNotNone(domain.common_interior_px)
            self.assertLess(domain.common_interior_px.minimum,
                            domain.common_interior_px.maximum)

    def test_statistical_marginals_do_not_change_grid_and_full_expansion_only_shrinks(self):
        fixture = _fixture()
        baseline = _domains(fixture)
        narrow_fit = replace(
            fixture["fit"],
            model_role_intervals_px=tuple(
                FiniteInterval(159.9, 160.1) if index == 2 else
                FiniteInterval(259.9, 260.1) if index == 3 else
                value
                for index, value in enumerate(fixture["fit"].model_role_intervals_px)
            ),
        )
        narrow_fixture = dict(fixture, fit=narrow_fit)
        self.assertEqual(
            baseline[1].projected_boundaries_px,
            _domains(narrow_fixture)[1].projected_boundaries_px,
        )

        wide_fit = replace(
            fixture["fit"],
            model_full_role_intervals_px=tuple(
                FiniteInterval(152.0, 168.0) if index == 2 else
                FiniteInterval(252.0, 268.0) if index == 3 else
                value
                for index, value in enumerate(fixture["fit"].model_full_role_intervals_px)
            ),
        )
        wide_fixture = dict(fixture, fit=wide_fit)
        wider = _domains(wide_fixture)
        self.assertGreaterEqual(
            wider[1].common_interior_px.minimum,
            baseline[1].common_interior_px.minimum,
        )
        self.assertLessEqual(
            wider[1].common_interior_px.maximum,
            baseline[1].common_interior_px.maximum,
        )
        self.assertNotEqual(wider[1].common_interior_px, baseline[1].common_interior_px)

    def test_supported_direct_lattice_w_preserves_parent_whole_source_family(self):
        fixture = _fixture(slope_overrides={4: 0.2})
        baseline = _domains(fixture)
        fit = fixture["fit"]
        anchor_ids = tuple(
            fit.role_bindings[index].observation_id
            for index in (0, 1, 4)
        )
        inference = FrameWidthInferenceAssessment(
            state=EvidenceState.SUPPORTED,
            inferred_role_indices=(5,),
            supporting_frame_ordinals=(1, 3),
            width_px=PositiveInterval.exact(100.0),
            canonical_width_px=100.0,
            observation_ids=anchor_ids,
            authority_id="lattice-photo:direct-lattice-w",
            authority_basis=SourceFrameWidthAuthorityBasis.DIRECT_LATTICE_CLOSURE,
            failure_kind=None,
        )
        narrow_model = FiniteInterval(379.9, 380.1)
        inferred_fit = replace(
            fit,
            model_role_intervals_px=tuple(
                narrow_model if index == 5 else value
                for index, value in enumerate(fit.model_role_intervals_px)
            ),
            model_full_role_intervals_px=tuple(
                narrow_model if index == 5 else value
                for index, value in enumerate(fit.model_full_role_intervals_px)
            ),
            frame_width_inference=inference,
        )
        inferred_fixture = dict(fixture, fit=inferred_fit)
        protected = _domains(inferred_fixture)

        parent_minimum, parent_maximum = _line_vertex_oracle(
            fixture["edges"][4],
            fixture["source_extent"],
            fixture["width_axis"],
        )
        expected_parent = FiniteInterval(
            parent_minimum + 100.0,
            parent_maximum + 100.0,
        )
        baseline_end = baseline[2].projected_boundaries_px[1]
        protected_end = protected[2].projected_boundaries_px[1]
        self.assertLess(baseline_end.maximum, expected_parent.maximum - 1.0)
        self.assertLessEqual(protected_end.minimum, expected_parent.minimum + 1.0e-9)
        self.assertGreaterEqual(protected_end.maximum, expected_parent.maximum - 1.0e-9)
        self.assertGreater(protected_end.maximum, baseline_end.maximum + 1.0)

    def test_grid_frame_common_interior_contains_independent_lp_state_hull(self):
        fixture = _fixture()
        domains = _domains(fixture)
        frame = domains[1]
        start_lp = _lp_role_extrema(fixture, 2)
        end_lp = _lp_role_extrema(fixture, 3)
        start, end = frame.projected_boundaries_px

        # The LP uses the original phase/W/P boxes, every full role interval,
        # every direct-anchor full interval, and a free q=tan(angle).  It does
        # not use the implementation's distance*tan(4deg) construction.
        self.assertLessEqual(start.minimum, start_lp[0] + 1.0e-9)
        self.assertGreaterEqual(start.maximum, start_lp[1] - 1.0e-9)
        self.assertLessEqual(end.minimum, end_lp[0] + 1.0e-9)
        self.assertGreaterEqual(end.maximum, end_lp[1] - 1.0e-9)

        interior = frame.common_interior_px
        self.assertIsNotNone(interior)
        self.assertGreaterEqual(
            interior.minimum,
            start_lp[1] + 1.0e-8,
        )
        self.assertLessEqual(
            interior.maximum,
            end_lp[0] - 1.0e-8,
        )
        midpoint = (interior.minimum + interior.maximum) / 2.0
        self.assertGreater(midpoint, start_lp[1])
        self.assertLess(midpoint, end_lp[0])

    def test_weak_retained_native_boundary_can_only_shrink_its_frame(self):
        baseline = _domains(_fixture())
        weak_fixture = _fixture(
            bound_indices=(0, 1, 4, 5),
            local_indices=(5,),
            weak_indices=(5,),
        )
        weak = _domains(weak_fixture)
        self.assertGreaterEqual(
            weak[2].common_interior_px.minimum,
            baseline[2].common_interior_px.minimum,
        )
        self.assertLessEqual(
            weak[2].common_interior_px.maximum,
            baseline[2].common_interior_px.maximum,
        )
        self.assertLess(
            weak[2].common_interior_px.maximum,
            baseline[2].common_interior_px.maximum,
        )

    def test_rank_and_complementary_basis_do_not_create_domains(self):
        fixture = _fixture()
        low_direct = replace(fixture["direct"], facts=fixture["direct"].facts[:2])
        low_lattice = assess_global_lattice_authority(
            fixture["fit"], fixture["phase_input"], direct_role_authority=low_direct
        )
        self.assertLess(low_lattice.direct_role_constraint_rank, 3)
        self.assertEqual(
            lattice_photo_frame_domains(
                fixture["fit"], low_direct, low_lattice, fixture["edges"],
                source_extent=SOURCE_EXTENT, width_axis=WIDTH_AXIS,
            ),
            (),
        )

        complementary_direct = replace(
            fixture["direct"],
            facts=(fixture["direct"].facts[1], fixture["direct"].facts[2]),
        )
        complementary_phase = replace(
            fixture["phase_input"],
            phase_authority_px=FiniteInterval.exact(40.0),
            global_lattice_evidence=GlobalLatticeAuthorityEvidence(
                phase_observation_ids=(fixture["edges"][0].observation_id,),
            ),
        )
        complementary = assess_global_lattice_authority(
            fixture["fit"], complementary_phase,
            direct_role_authority=complementary_direct,
        )
        self.assertEqual(complementary.direct_role_constraint_rank, 2)
        self.assertEqual(complementary.joint_constraint_rank, 3)
        self.assertEqual(
            complementary.basis,
            GlobalLatticeAuthorityBasis.COMPLEMENTARY_DIRECT_EVIDENCE,
        )
        self.assertEqual(
            lattice_photo_frame_domains(
                fixture["fit"], complementary_direct, complementary,
                fixture["edges"], source_extent=SOURCE_EXTENT,
                width_axis=WIDTH_AXIS,
            ),
            (),
        )

    def test_missing_fact_bad_anchor_and_overlap_are_rejected(self):
        fixture = _fixture()
        missing = replace(fixture["direct"], facts=fixture["direct"].facts[:2])
        self.assertEqual(
            lattice_photo_frame_domains(
                fixture["fit"], missing, fixture["lattice"], fixture["edges"],
                source_extent=SOURCE_EXTENT, width_axis=WIDTH_AXIS,
            ),
            (),
        )

        bad_binding = replace(
            fixture["fit"].role_bindings[4],
            use=SequenceBindingUse.LOCAL_REFINEMENT,
        )
        bad_fit = replace(
            fixture["fit"],
            role_bindings=fixture["fit"].role_bindings[:4]
            + (bad_binding,)
            + fixture["fit"].role_bindings[5:],
            phase_support_coverage=2.0,
        )
        self.assertEqual(
            lattice_photo_frame_domains(
                bad_fit, fixture["direct"], fixture["lattice"], fixture["edges"],
                source_extent=SOURCE_EXTENT, width_axis=WIDTH_AXIS,
            ),
            (),
        )

        overlap_fixture = _fixture(
            bound_indices=(0, 1, 2, 3, 4),
            overlap=True,
        )
        self.assertEqual(_domains(overlap_fixture), ())

    def test_duplicate_ledger_cross_reference_and_partial_native_are_handled(self):
        fixture = _fixture()
        with self.assertRaisesRegex(ValueError, "unique original native observations"):
            lattice_photo_frame_domains(
                fixture["fit"], fixture["direct"], fixture["lattice"],
                fixture["edges"] + (fixture["edges"][0],),
                source_extent=SOURCE_EXTENT, width_axis=WIDTH_AXIS,
            )

        foreign = replace(
            fixture["edges"][4],
            reference_trace_px=11.0,
            physical_line_region=PhysicalLineRegion(
                11.0,
                fixture["edges"][4].physical_line_region.vertices,
            ),
        )
        foreign_edges = tuple(
            foreign if index == 4 else edge
            for index, edge in enumerate(fixture["edges"])
        )
        self.assertEqual(
            lattice_photo_frame_domains(
                fixture["fit"], fixture["direct"], fixture["lattice"],
                foreign_edges, source_extent=SOURCE_EXTENT,
                width_axis=WIDTH_AXIS,
            ),
            (),
        )

        partial_native = _fixture(bound_indices=(0, 3, 4))
        partial_domains = _domains(partial_native)
        self.assertEqual(len(partial_domains), 3)
        self.assertIsNotNone(partial_domains[0].start)
        self.assertIsNone(partial_domains[0].end)
        self.assertIsNone(partial_domains[1].start)
        self.assertIsNotNone(partial_domains[1].end)
        self.assertIsNotNone(partial_domains[2].start)
        self.assertIsNone(partial_domains[2].end)

    def test_duplicate_native_role_index_cannot_materialize_a_scope(self):
        fixture = _fixture()
        native = _native_inputs(fixture)
        with self.assertRaisesRegex(ValueError, "complete original native bindings"):
            QualifiedLatticePhotoFrameInput(
                fixture["fit"], fixture["lattice"], fixture["direct"],
                native + (native[-1],),
            )


if __name__ == "__main__":
    unittest.main()
