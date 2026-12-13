"""Checks for independent optical adjacency and complete current windows."""

from dataclasses import replace
from types import SimpleNamespace as Record
import unittest

import numpy as np

from x5crop.domain import Box, EvidenceState, FiniteInterval, ObservationId
from x5crop.detection.photo_geometry.native_optical_topology import _component
from x5crop.detection.photo_geometry.output_model import OutputBoundaryUse
from x5crop.detection.photo_geometry.template_cross_model import CrossFailureKind, CrossFitStatus
from x5crop.detection.photo_geometry.template_family_membership import MembershipState
from x5crop.detection.photo_geometry.template_output_qualification import signed_stock_cross_supported
from x5crop.detection.photo_geometry.template_phase_model import (
    SourceFrameWidthTopologyAssessment, SourceFrameWidthTopologyFact, SourceStockAdjacencySupport,
)


class SignedOpticalTopologyTest(unittest.TestCase):
    def setUp(self):
        self.width = Record(state=EvidenceState.SUPPORTED, authority_id="width")
        self.fact = SourceFrameWidthTopologyFact(2, (3, 4), FiniteInterval(0., 9.), 2., EvidenceState.SUPPORTED,
            SourceStockAdjacencySupport("source", "query", (20, 30),
                (ObservationId("start"), ObservationId("end")), FiniteInterval(-1., 9.)))
        self.topology = SourceFrameWidthTopologyAssessment("width", EvidenceState.SUPPORTED, (self.fact,), None, None)
        member = Record(boundary_use=OutputBoundaryUse.APERTURE_PAIR)
        self.cross = Record(status=CrossFitStatus.UNRESOLVED, failure_kind=CrossFailureKind.NON_EQUIVALENT_FITS,
            aperture_aspect_ratio_authority=Record(blocks_cross_resolution=False), best=member, runner_up=member)
        self.context = Record(competition=self.cross, membership_projection_complete=True,
            local_refinements_closed=True, membership_state=MembershipState.COMPLETE,
            membership_scope_states=(MembershipState.COMPLETE,) * 2)

    def test_missing_scope_or_local_competition_withholds_windows(self):
        self.assertTrue(signed_stock_cross_supported(self.topology, self.width, self.context))
        for key, value in (
            ("membership_projection_complete", False), ("local_refinements_closed", False),
            ("membership_state", MembershipState.NO_INDEPENDENT_ANCHOR),
            ("membership_scope_states", (MembershipState.COMPLETE, MembershipState.SEARCH_BOUND_EXCEEDED)),
        ):
            context = Record(**{**vars(self.context), key: value})
            self.assertFalse(signed_stock_cross_supported(self.topology, self.width, context))

    def test_wrong_width_missing_stock_or_support_runner_cannot_replace_the_competition(self):
        for topology in (None, replace(self.topology, source_frame_width_authority_id="different"),
                replace(self.topology, facts=(replace(self.fact, stock_adjacency_support=None),))):
            self.assertFalse(signed_stock_cross_supported(topology, self.width, self.context))
        for other in (None, Record(boundary_use=OutputBoundaryUse.ENCLOSING_SUPPORT_PAIR)):
            self.cross.runner_up = other
            self.assertFalse(signed_stock_cross_supported(self.topology, self.width, self.context))

    def test_partial_edge_requires_one_scene_with_whole_cells_in_three_regions(self):
        box = Box(0, 0, 15, 12)
        pixels = np.zeros((12, 15, 3), dtype=np.uint16)
        witnesses = tuple((Box(x, 2, x + 2, 5), i, i) for i, x in enumerate((1, 6, 11)))
        def measure(cells):
            return _component(pixels, box, cells, 100, 500)

        pixels[1:6] = 300
        self.assertIsNotNone(measure(witnesses))
        self.assertIsNone(measure(witnesses[:-1]))
        pixels[3, 1] = 0
        self.assertIsNone(measure(witnesses))
        pixels[3, 1] = 300
        pixels[1:6, 4] = 0
        self.assertIsNone(measure(witnesses))
        pixels[1:6, 4] = pixels[7:12] = 300
        second = tuple((Box(x, 8, x + 2, 11), i, i + 3) for i, x in enumerate((1, 6, 11)))
        self.assertIsNone(measure((*witnesses, *second)))
