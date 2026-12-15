"""Scene coverage can only choose between two already materialized Review proposals."""

from types import SimpleNamespace as NS
import unittest

from x5crop.domain import Box, EvidenceState, WorkspaceExtent
from x5crop.detection.photo_geometry.model import BoundaryAxis
from x5crop.detection.photo_geometry.native_compartment_work import NativeCompartmentBudget
from x5crop.detection.photo_geometry.native_divider_review import (
    DividerSceneBounds, divider_prefers_runner, divider_scene_bounds,
)
from x5crop.detection.photo_geometry.template_runtime_model import TemplateProposalState, source_lane_proposal


def partition():
    return NS(compartments=(NS(witness_indices=(0, 1, 2)), NS(witness_indices=(3, 4, 5))), unassigned=())


def measure(parts, visits=100_000):
    work = NativeCompartmentBudget("source", "lane", available_value_visits=visits,
                                   persistent_input_bytes=0, maximum_temporary_bytes=40_000)
    cells = tuple((Box(2 + j, i + j, 3 + j, i + j + 2), j) for i in (10, 30) for j in range(3))
    return divider_scene_bounds(parts, cells, work)


def comparison(axis=BoundaryAxis.Y, direction=1):
    def output(ordinal, start):
        rect = ((0., start), (7., start), (7., start + 9.), (0., start + 9.))
        size = WorkspaceExtent(8, 50) if axis == BoundaryAxis.Y else WorkspaceExtent(50, 8)
        return NS(required_source_footprint=rect if axis == BoundaryAxis.Y else tuple((y, x) for x, y in rect),
                  width_axis=axis, source_extent=size, lane_ordinal=ordinal, lane_id="lane", saturation_facts=(),
                  sampling_authority_box=Box(0, 0, size.width, size.height), fixed_size="same",
                  authority_profile_id="same", sequence_direction=direction)
    def pair(first):
        return tuple(output(i, y) for i, y in enumerate((first, 28.)[::direction], 1))
    parts = partition()
    optical = NS(connected_rails=object(), scene_bounds=measure(parts))
    divider = NS(connected_optical=optical, partition=parts, roles=NS(direction=direction),
                 width_axis=axis, source_shape=(50, 8), lane_id="lane")
    return divider, pair(14.), pair(8.)


class DividerReviewTests(unittest.TestCase):
    def test_all_regions_are_required_and_unassigned_cells_or_budget_exhaustion_block_review(self):
        parts = partition()
        self.assertEqual(measure(parts), (DividerSceneBounds(Box(2, 10, 5, 14), 14, 10),
                                         DividerSceneBounds(Box(2, 30, 5, 34), 34, 30)))
        self.assertFalse(measure(parts, 1))
        parts.unassigned = (object(),)
        self.assertFalse(measure(parts))
        parts.unassigned = ()
        parts.compartments[1].witness_indices = (3, 4)
        self.assertFalse(measure(parts))

    def test_use_the_visible_cell_boundaries_and_original_ordinal_in_both_directions(self):
        for axis in BoundaryAxis:
            for direction in (-1, 1):
                divider, old, new = comparison(axis, direction)
                self.assertTrue(divider_prefers_runner(divider, old, new))
                self.assertFalse(divider_prefers_runner(divider, old, new[::-1]))
                self.assertFalse(divider_prefers_runner(divider, new, new))
                self.assertFalse(divider_prefers_runner(divider, old, new[:1]))

    def test_one_full_cell_in_each_region_on_the_same_side_and_complete_runner_are_required(self):
        divider, old, new = comparison()
        old[0].required_source_footprint = ((0., 13.49), (7., 13.49), (7., 22.49), (0., 22.49))
        self.assertFalse(divider_prefers_runner(divider, old, new))
        old[0].required_source_footprint = ((0., 13.5), (7., 13.5), (7., 22.5), (0., 22.5))
        self.assertTrue(divider_prefers_runner(divider, old, new))
        new[1].required_source_footprint = ((2., 28.), (7., 28.), (7., 37.), (2., 37.))
        self.assertFalse(divider_prefers_runner(divider, old, new))
        divider, old, new = comparison()
        new[0].saturation_facts = (object(),)
        self.assertFalse(divider_prefers_runner(divider, old, new))
        new[0].saturation_facts = ()
        divider.connected_optical.connected_rails = None
        self.assertFalse(divider_prefers_runner(divider, old, new))

    def test_neither_conditional_nor_failed_budget_can_replace_the_original_source_proposal(self):
        divider, old, new = comparison()
        def proposal(identity, outputs):
            return NS(state=TemplateProposalState.GENERATED, placement_id=identity, output_footprints=outputs,
                      direct_use_budget_assessments=tuple(NS(state=EvidenceState.SUPPORTED) for _ in outputs))
        primary, runner = proposal("original", old), proposal("runner", new)
        conditional = proposal("conditional", new)
        def select(*alternatives):
            return source_lane_proposal(primary, alternatives, runner_id="runner", review_divider=divider)
        self.assertIs(select(conditional), primary)
        self.assertIs(select(conditional, runner), runner)
        for parent in (primary, runner):
            parent.direct_use_budget_assessments[0].state = EvidenceState.CONTRADICTED
            self.assertIs(select(runner, conditional), primary)
            parent.direct_use_budget_assessments[0].state = EvidenceState.SUPPORTED
        self.assertIs(primary.output_footprints, old)
        self.assertIs(runner.output_footprints, new)
