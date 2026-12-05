"""Contracts for shared coherent-background side support voting."""

import unittest
from types import SimpleNamespace

from x5crop.domain import EvidenceState, WorkspaceExtent
from x5crop.detection.photo_geometry.coherent_boundary_roles import (
    PreparedCoherentTraceLattice,
    coherent_background_supported_sides,
)
from x5crop.detection.photo_geometry.line_observations import PhysicalLineRegion
from x5crop.detection.photo_geometry.measurement_model import (
    NATIVE_COHERENT_TEXTURE_REVISION,
    NativeBackgroundTexture,
    NativeBackgroundTextureQuery,
)
from x5crop.detection.photo_geometry.model import BoundaryAxis


TRACE_LATTICE = tuple(range(100, 106))
PREPARED_TRACE_LATTICE = PreparedCoherentTraceLattice.from_traces(TRACE_LATTICE)


def _line() -> PhysicalLineRegion:
    return PhysicalLineRegion(
        100.0,
        ((100.0, 0.0), (101.0, 0.0)),
    )


def _point(
    trace: int,
    direction: int,
    *,
    coherent_supported: bool = True,
):
    query = NativeBackgroundTextureQuery(
        query_id=f"query:{trace}:{direction}:{coherent_supported}",
        boundary_axis=BoundaryAxis.X,
        trace_coordinate_px=trace,
        boundary_coordinate_px=200,
        source_extent=WorkspaceExtent(width=1000, height=1000),
        window_px=12,
        gap_px=2,
        trace_radius_px=3 if coherent_supported else 2,
    )
    if direction < 0:
        left, right = 10.0, 20.0
    elif direction > 0:
        left, right = 20.0, 10.0
    else:
        left = right = 10.0
    texture = NativeBackgroundTexture(
        query=query,
        state=EvidenceState.SUPPORTED,
        left_texture_mean=left,
        right_texture_mean=right,
        coherent_state=(
            EvidenceState.SUPPORTED
            if coherent_supported
            else EvidenceState.UNAVAILABLE
        ),
        coherent_left_texture_mean=left if coherent_supported else None,
        coherent_right_texture_mean=right if coherent_supported else None,
        coherent_basis=NATIVE_COHERENT_TEXTURE_REVISION,
    )
    return SimpleNamespace(
        trace_coordinate_px=trace,
        gradient_z=4.0,
        tone_z=4.0,
        texture_z=4.0,
        native_background_texture=texture,
    )


def _support(
    prepared_lattice,
    edge_traces,
    directions=None,
    *,
    points=None,
    excluded_sides=(),
    physical_line_region=_line(),
):
    if points is None:
        if directions is None:
            raise AssertionError("directions are required when points are omitted")
        points = tuple(
            _point(trace, direction)
            for trace, direction in zip(edge_traces, directions, strict=True)
        )
    return coherent_background_supported_sides(
        trace_lattice=prepared_lattice,
        edge_trace_coordinates=edge_traces,
        points=points,
        physical_line_region=physical_line_region,
        excluded_sides=excluded_sides,
    )


class CoherentBackgroundSideSupportContractTest(unittest.TestCase):
    def test_missing_rows_stay_in_global_and_region_denominators(self):
        lattice = tuple(range(100, 220, 10))
        edge_traces = tuple(lattice[index] for index in (0, 1, 2, 3, 4, 5, 7, 8, 9, 10, 11))
        directions = (-1, -1, -1, -1, -1, -1, 1, 1, 1, 1, 1)

        # The six-to-five observed majority is a six-to-six tie once the
        # missing registered row remains in the full denominator.  The same
        # missing row also leaves one spatial region tied.
        self.assertEqual(
            _support(
                PreparedCoherentTraceLattice.from_traces(lattice),
                edge_traces,
                directions,
            ),
            (),
        )

    def test_same_trace_alias_does_not_add_vote_and_conflict_rejects_edge(self):
        edge_traces = TRACE_LATTICE
        alias_traces = (100, 100, 101, 102, 103, 104, 105)
        alias_directions = (-1, -1, -1, 1, 1, -1, 1)
        self.assertEqual(
            _support(
                PREPARED_TRACE_LATTICE,
                edge_traces,
                points=tuple(
                    _point(trace, direction)
                    for trace, direction in zip(
                        alias_traces, alias_directions, strict=True
                    )
                ),
            ),
            (),
        )

        conflict_directions = (-1, 1, -1, 1, 1, -1, 1)
        self.assertEqual(
            _support(
                PREPARED_TRACE_LATTICE,
                edge_traces,
                points=tuple(
                    _point(trace, direction)
                    for trace, direction in zip(
                        alias_traces, conflict_directions, strict=True
                    )
                ),
            ),
            (),
        )

    def test_non_source_spanning_high_votes_are_rejected(self):
        lattice = tuple(range(100, 220, 10))
        edge_traces = lattice[3:]
        self.assertEqual(
            _support(
                PreparedCoherentTraceLattice.from_traces(lattice),
                edge_traces,
                (1,) * len(edge_traces),
            ),
            (),
        )

    def test_any_weak_missing_or_unavailable_parent_rejects_edge(self):
        lattice = TRACE_LATTICE
        edge_traces = TRACE_LATTICE
        directions = (-1,) * len(edge_traces)

        missing = tuple(_point(trace, -1) for trace in edge_traces[:-1]) + (None,)
        weak = tuple(_point(trace, -1) for trace in edge_traces)
        weak[0].gradient_z = 2.0
        unavailable = tuple(
            _point(trace, -1, coherent_supported=index != 0)
            for index, trace in enumerate(edge_traces)
        )

        for name, points in (
            ("missing", missing),
            ("weak", weak),
            ("unavailable", unavailable),
        ):
            with self.subTest(case=name):
                self.assertEqual(
                    _support(
                        PREPARED_TRACE_LATTICE,
                        edge_traces,
                        directions,
                        points=points,
                    ),
                    (),
                )

    def test_forged_region_mapping_cannot_construct_prepared_lattice(self):
        with self.assertRaises(ValueError):
            PreparedCoherentTraceLattice(
                traces=TRACE_LATTICE,
                region_indices=(0,) * len(TRACE_LATTICE),
            )

    def test_physical_line_region_and_registered_trace_guards_remain_required(self):
        self.assertEqual(
            _support(
                PREPARED_TRACE_LATTICE,
                TRACE_LATTICE,
                (-1,) * len(TRACE_LATTICE),
                physical_line_region=None,
            ),
            (),
        )
        self.assertEqual(
            _support(
                PREPARED_TRACE_LATTICE,
                TRACE_LATTICE + (106,),
                (-1,) * (len(TRACE_LATTICE) + 1),
            ),
            (),
        )

    def test_side_votes_are_symmetric(self):
        self.assertEqual(
            _support(
                PREPARED_TRACE_LATTICE,
                TRACE_LATTICE,
                (-1,) * len(TRACE_LATTICE),
            ),
            (-1,),
        )
        self.assertEqual(
            _support(
                PREPARED_TRACE_LATTICE,
                TRACE_LATTICE,
                (1,) * len(TRACE_LATTICE),
            ),
            (1,),
        )

    def test_excluded_side_is_not_added(self):
        self.assertEqual(
            _support(
                PREPARED_TRACE_LATTICE,
                TRACE_LATTICE,
                (-1,) * len(TRACE_LATTICE),
                excluded_sides=(-1,),
            ),
            (),
        )
        self.assertEqual(
            _support(
                PREPARED_TRACE_LATTICE,
                TRACE_LATTICE,
                (1,) * len(TRACE_LATTICE),
                excluded_sides=(1,),
            ),
            (),
        )


if __name__ == "__main__":
    unittest.main()
