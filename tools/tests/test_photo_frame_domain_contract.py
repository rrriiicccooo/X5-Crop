"""Contract tests for frame-scoped native photo geometry.

These tests exercise only typed synthetic ledgers.  They do not read pixels,
TIFFs, goldens, or release samples, and they do not grant Cross or Gate
authority.
"""

from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace
import unittest

from tools.tests.template_test_support import phase_edge
from x5crop.domain import EvidenceState, FiniteInterval, ObservationId, WorkspaceExtent
from x5crop.detection.photo_geometry.line_observations import PhysicalLineRegion
from x5crop.detection.photo_geometry.model import BoundaryAxis, BoundaryRole
from x5crop.detection.photo_geometry.observation_types import (
    BoundaryEdgeMeasurementBasis,
)
from x5crop.detection.photo_geometry.template_direct_role_authority import (
    DirectRoleAuthorityBasis,
    DirectRoleAuthorityFact,
    DirectRoleBindingAuthority,
)
from x5crop.detection.photo_geometry.template_frame_width import (
    SourceFrameWidthAuthority,
    SourceFrameWidthAuthorityFailureKind,
    SourceFrameWidthAuthorityPlacementScope,
)
from x5crop.detection.photo_geometry.template_model import (
    OverlapRelation,
    SequenceBindingUse,
    SequenceRoleBinding,
    SourceFrameWidthAuthorityBasis,
)
from x5crop.detection.photo_geometry.template_photo_frame_support import (
    native_photo_frame_domains,
)
from x5crop.detection.photo_geometry.template_photo_support import (
    native_photo_support_domains,
)


SOURCE_EXTENT = WorkspaceExtent(300, 280)
FULL_COORDINATES = (20.0, 80.0, 100.0, 160.0, 180.0, 240.0)


def _edge(name: str, coordinate: float, *, slope: float = 0.0):
    """Build a complete typed edge, including its original joint line family."""

    base = phase_edge(name, coordinate)
    position = FiniteInterval(coordinate - 1.0, coordinate + 1.0)
    direction = FiniteInterval(-0.1, 0.1)
    return replace(
        base,
        discovery_interval_px=position,
        reference_trace_px=10.0,
        canonical_position_px=coordinate,
        fit_position_interval_px=position,
        full_position_interval_px=position,
        canonical_direction_degrees=0.0,
        fit_direction_interval_degrees=direction,
        full_direction_interval_degrees=direction,
        measurement_basis=BoundaryEdgeMeasurementBasis.DIRECT_TRACE,
        physical_line_region=PhysicalLineRegion(
            10.0,
            ((coordinate - 1.0, slope), (coordinate + 1.0, slope)),
        ),
    )


def _fixture(
    *,
    count: int = 3,
    direction: int = 1,
    width_axis: BoundaryAxis = BoundaryAxis.X,
    coordinates: tuple[float, ...] = FULL_COORDINATES,
    missing: tuple[int, ...] = (),
    weak: tuple[int, ...] = (),
    coordinate_overrides: dict[int, float] | None = None,
    slope_overrides: dict[int, float] | None = None,
    adjacency_relations: tuple[object, ...] = (),
):
    """Create a fit with real role bindings and an unchanged edge ledger.

    The six default coordinates are intentionally explicit: count three means
    three Frames and six original native role edges, not a four-edge shortcut.
    """

    expected = 2 * count
    if len(coordinates) != expected:
        raise AssertionError(f"fixture requires {expected} coordinates")
    coordinate_overrides = coordinate_overrides or {}
    slope_overrides = slope_overrides or {}
    edges = tuple(
        _edge(
            f"frame-domain:edge:{index}",
            coordinate_overrides.get(index, coordinate),
            slope=slope_overrides.get(index, 0.0),
        )
        for index, coordinate in enumerate(coordinates)
    )

    bindings = []
    facts = []
    for index, edge in enumerate(edges):
        if index in missing:
            bindings.append(None)
            continue
        group = ObservationId(f"frame-domain:group:{index}")
        bindings.append(
            SequenceRoleBinding(
                use=SequenceBindingUse.PHASE_ANCHOR,
                observation_id=edge.observation_id,
                evidence_group_id=group,
                canonical_position_px=edge.canonical_position_px,
                fit_position_interval_px=edge.fit_position_interval_px,
                full_position_interval_px=edge.full_position_interval_px,
                line_evidence=None,
            )
        )
        if index in weak:
            basis = (DirectRoleAuthorityBasis.PARTIAL_HEIGHT_SEPARATOR_PAIR,)
            region_count = 2
            traces = (0, 10, 20)
        else:
            basis = (DirectRoleAuthorityBasis.SOURCE_WIDE_EDGE,)
            region_count = 3
            traces = ()
        facts.append(
            DirectRoleAuthorityFact(
                role_index=index,
                lane_ordinal=index // 2 + 1,
                role=BoundaryRole.START if index % 2 == 0 else BoundaryRole.END,
                observation_id=edge.observation_id,
                evidence_group_id=group,
                independent_support_region_count=region_count,
                bases=basis,
                blocking_material_conflict_ids=(),
                state=EvidenceState.SUPPORTED,
                trace_coordinates_px=traces,
            )
        )

    fit = SimpleNamespace(
        template=SimpleNamespace(count=count, direction=direction),
        phase_lattice_fit=SimpleNamespace(integer_slot_offset=0),
        role_bindings=tuple(bindings),
        adjacency_relations=adjacency_relations,
    )
    direct = DirectRoleBindingAuthority(
        EvidenceState.SUPPORTED,
        tuple(facts),
        (),
        None,
    )
    return fit, direct, edges


def _width_authority(
    fit,
    *,
    support_indices: tuple[int, ...] = (0, 1, 4, 5),
    basis: SourceFrameWidthAuthorityBasis = (
        SourceFrameWidthAuthorityBasis.INDEPENDENT_COMPLETE_FRAMES
    ),
) -> SourceFrameWidthAuthority:
    """Build a real typed W authority owned by the current fit matrix."""

    roles = fit.role_bindings
    support_ids = tuple(
        roles[index].observation_id
        for index in support_indices
        if roles[index] is not None
    )
    support_id_set = set(support_ids)
    anchors = tuple(
        binding.observation_id
        if binding is not None and binding.use == SequenceBindingUse.PHASE_ANCHOR
        else None
        for binding in roles
    )
    supporting_roles = tuple(
        binding.observation_id
        if binding is not None and binding.observation_id in support_id_set
        else None
        for binding in roles
    )
    constraints = ()
    supporting_frames = (1, 3)
    if basis == SourceFrameWidthAuthorityBasis.DIRECT_LATTICE_CLOSURE:
        constraints = ("frame-domain:constraint:1", "frame-domain:constraint:2", "frame-domain:constraint:3")
        supporting_frames = ()
    elif basis == SourceFrameWidthAuthorityBasis.RECONCILED_DIRECT_CONSTRAINTS:
        constraints = ("frame-domain:constraint:1", "frame-domain:constraint:2", "frame-domain:constraint:3")
    return SourceFrameWidthAuthority(
        authority_id=f"frame-domain-width:{basis.value}",
        state=EvidenceState.SUPPORTED,
        placement_scope=SourceFrameWidthAuthorityPlacementScope.RESOLVED_PLACEMENT,
        placement_integer_slot_offset=fit.phase_lattice_fit.integer_slot_offset,
        placement_phase_anchor_observation_ids=anchors,
        supporting_role_observation_ids=supporting_roles,
        basis=basis,
        supporting_frame_ordinals=supporting_frames,
        supporting_constraint_ids=constraints,
        width_px=FiniteInterval(59.0, 61.0),
        canonical_width_px=60.0,
        observation_ids=tuple(sorted(support_ids, key=str)),
        failure_kind=None,
        reason=None,
    )


def _failed_width_authority() -> SourceFrameWidthAuthority:
    return SourceFrameWidthAuthority(
        authority_id="frame-domain-width:failed",
        state=EvidenceState.UNAVAILABLE,
        placement_scope=None,
        placement_integer_slot_offset=None,
        placement_phase_anchor_observation_ids=(),
        supporting_role_observation_ids=(),
        basis=None,
        supporting_frame_ordinals=(),
        supporting_constraint_ids=(),
        width_px=None,
        canonical_width_px=None,
        observation_ids=(),
        failure_kind=SourceFrameWidthAuthorityFailureKind.SOURCE_WIDTH_CLOSURE_UNAVAILABLE,
        reason="synthetic W closure failure",
    )


class PhotoFrameDomainContractTest(unittest.TestCase):
    def test_dual_native_matches_legacy_domain_projection_for_all_three_frames(self):
        fit, direct, edges = _fixture(
            count=3,
            direction=1,
            width_axis=BoundaryAxis.X,
            coordinates=(20.0, 80.0, 100.0, 160.0, 180.0, 240.0),
        )
        old_domains = native_photo_support_domains(
            fit,
            direct,
            edges,
            source_extent=SOURCE_EXTENT,
            width_axis=BoundaryAxis.X,
        )
        new_domains = native_photo_frame_domains(
            fit,
            direct,
            edges,
            source_extent=SOURCE_EXTENT,
            width_axis=BoundaryAxis.X,
        )
        self.assertEqual(len(old_domains), 3)
        self.assertEqual(len(new_domains), 3)
        for old, new in zip(old_domains, new_domains, strict=True):
            self.assertEqual(old.projected_boundaries_px, new.projected_boundaries_px)
            self.assertEqual(old.common_interior_px, new.common_interior_px)

    def test_one_qualified_side_uses_same_scope_independent_w_for_both_directions_and_axes(self):
        for direction in (1, -1):
            coordinates = (
                FULL_COORDINATES
                if direction > 0
                else tuple(reversed(FULL_COORDINATES))
            )
            for width_axis in (BoundaryAxis.X, BoundaryAxis.Y):
                with self.subTest(direction=direction, width_axis=width_axis):
                    fit, direct, edges = _fixture(
                        count=3,
                        direction=direction,
                        width_axis=width_axis,
                        coordinates=coordinates,
                        missing=(3,),
                    )
                    width = _width_authority(fit)
                    domains = native_photo_frame_domains(
                        fit,
                        direct,
                        edges,
                        source_extent=SOURCE_EXTENT,
                        width_axis=width_axis,
                        source_width_authority=width,
                    )
                    self.assertEqual(len(domains), 3)
                    domain = domains[1]
                    self.assertIsNotNone(domain.start)
                    self.assertIsNone(domain.end)
                    self.assertIs(domain.source_width_authority, width)
                    self.assertTrue(domain.matches_sequence(fit))
                    left, right = domain.projected_boundaries_px
                    self.assertAlmostEqual(right.center - left.center, 60.0, places=6)
                    self.assertIsNotNone(domain.common_interior_px)

    def test_weak_bound_side_is_retained_only_as_a_shrinking_union(self):
        missing_fit, missing_direct, missing_edges = _fixture(
            count=3,
            coordinates=FULL_COORDINATES,
            missing=(3,),
        )
        missing_width = _width_authority(missing_fit)
        inferred = native_photo_frame_domains(
            missing_fit,
            missing_direct,
            missing_edges,
            source_extent=SOURCE_EXTENT,
            width_axis=BoundaryAxis.X,
            source_width_authority=missing_width,
        )[1]

        weak_fit, weak_direct, weak_edges = _fixture(
            count=3,
            coordinates=FULL_COORDINATES,
            weak=(3,),
            coordinate_overrides={3: 170.0},
        )
        weak_width = _width_authority(weak_fit)
        weak_domains = native_photo_frame_domains(
            weak_fit,
            weak_direct,
            weak_edges,
            source_extent=SOURCE_EXTENT,
            width_axis=BoundaryAxis.X,
            source_width_authority=weak_width,
        )
        weak = weak_domains[1]
        self.assertIsNotNone(weak.end)
        self.assertFalse(weak.end.coordinate_authorized)
        inferred_end = inferred.projected_boundaries_px[1]
        retained_end = weak.end.project_whole_source(SOURCE_EXTENT, BoundaryAxis.X)
        expected_end = FiniteInterval(
            min(inferred_end.minimum, retained_end.minimum),
            max(inferred_end.maximum, retained_end.maximum),
        )
        self.assertEqual(weak.projected_boundaries_px[1], expected_end)
        self.assertLessEqual(
            weak.common_interior_px.maximum,
            inferred.common_interior_px.maximum,
        )

    def test_any_frame_without_an_independent_native_side_rejects_the_whole_batch(self):
        fit, direct, edges = _fixture(
            count=3,
            coordinates=FULL_COORDINATES,
            weak=(2, 3),
        )
        self.assertEqual(
            native_photo_frame_domains(
                fit,
                direct,
                edges,
                source_extent=SOURCE_EXTENT,
                width_axis=BoundaryAxis.X,
            ),
            (),
        )

    def test_failed_or_foreign_w_basis_or_placement_never_authorizes_missing_side(self):
        fit, direct, edges = _fixture(
            count=3,
            coordinates=FULL_COORDINATES,
            missing=(3,),
        )
        common = dict(
            source_extent=SOURCE_EXTENT,
            width_axis=BoundaryAxis.X,
        )
        authorities = {
            "failed": _failed_width_authority(),
            "direct-lattice": _width_authority(
                fit,
                basis=SourceFrameWidthAuthorityBasis.DIRECT_LATTICE_CLOSURE,
            ),
            "reconciled": _width_authority(
                fit,
                basis=SourceFrameWidthAuthorityBasis.RECONCILED_DIRECT_CONSTRAINTS,
            ),
        }
        independent = _width_authority(fit)
        swapped_support = list(independent.supporting_role_observation_ids)
        swapped_support[0], swapped_support[1] = swapped_support[1], swapped_support[0]
        authorities["borrowed-support-role"] = replace(
            independent,
            supporting_role_observation_ids=tuple(swapped_support),
        )
        swapped_anchors = list(independent.placement_phase_anchor_observation_ids)
        swapped_anchors[0], swapped_anchors[1] = swapped_anchors[1], swapped_anchors[0]
        authorities["borrowed-anchor-matrix"] = replace(
            independent,
            placement_phase_anchor_observation_ids=tuple(swapped_anchors),
        )
        authorities["borrowed-offset"] = replace(
            independent,
            placement_integer_slot_offset=1,
        )
        for label, authority in authorities.items():
            with self.subTest(authority=label):
                self.assertEqual(
                    native_photo_frame_domains(
                        fit,
                        direct,
                        edges,
                        **common,
                        source_width_authority=authority,
                    ),
                    (),
                )

    def test_duplicate_native_identity_and_duplicate_spatial_frames_are_rejected(self):
        fit, direct, edges = _fixture(
            count=3,
            coordinates=FULL_COORDINATES,
        )
        with self.assertRaises(ValueError):
            native_photo_frame_domains(
                fit,
                direct,
                edges + (edges[0],),
                source_extent=SOURCE_EXTENT,
                width_axis=BoundaryAxis.X,
            )

        duplicate_fit, duplicate_direct, duplicate_edges = _fixture(
            count=3,
            coordinates=(20.0, 80.0, 20.0, 80.0, 180.0, 240.0),
        )
        self.assertEqual(
            native_photo_frame_domains(
                duplicate_fit,
                duplicate_direct,
                duplicate_edges,
                source_extent=SOURCE_EXTENT,
                width_axis=BoundaryAxis.X,
            ),
            (),
        )

    def test_any_overlap_relation_rejects_before_frame_domain_construction(self):
        fit, direct, edges = _fixture(
            count=3,
            coordinates=FULL_COORDINATES,
        )
        relation = OverlapRelation(
            relation_ordinal=1,
            overlap_observation_id=ObservationId("frame-domain:overlap"),
            end_edge_observation_id=edges[1].observation_id,
            next_start_edge_observation_id=edges[2].observation_id,
            signed_gap_interval_px=FiniteInterval(-5.0, -1.0),
            canonical_signed_gap_px=-2.0,
            delta_interval_px=FiniteInterval(0.0, 1.0),
            canonical_delta_px=0.5,
            supporting_observation_ids=(
                edges[1].observation_id,
                edges[2].observation_id,
            ),
        )
        fit.adjacency_relations = (relation,)
        self.assertEqual(
            native_photo_frame_domains(
                fit,
                direct,
                edges,
                source_extent=SOURCE_EXTENT,
                width_axis=BoundaryAxis.X,
            ),
            (),
        )

    def test_original_joint_exposed_angle_remains_inside_full_boundary_projection(self):
        fit, direct, edges = _fixture(
            count=1,
            coordinates=(100.0, 150.0),
            slope_overrides={0: 0.5},
        )
        domain = native_photo_frame_domains(
            fit,
            direct,
            edges,
            source_extent=SOURCE_EXTENT,
            width_axis=BoundaryAxis.X,
        )[0]
        projected_start = domain.projected_boundaries_px[0]
        exposed_joint_endpoint = edges[0].physical_line_region.project(199.0).maximum
        self.assertGreaterEqual(projected_start.maximum, exposed_joint_endpoint)
        self.assertIsNone(domain.common_interior_px)


if __name__ == "__main__":
    unittest.main()
