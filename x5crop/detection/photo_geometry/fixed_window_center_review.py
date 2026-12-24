"""Review-only centered fixed-window proposals for an existing placement."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum

from ...domain import FiniteInterval, WorkspaceExtent
from .direct_composition import SourceComposition, WindowGuard, compose_source, inferred_cycle
from .model import BoundaryAxis
from ...run_local_identity import run_local_id
from ..gate_checks import DetectionFailureFact, GateGap, failure_fact
from .output_model import CommonOutputFootprint, OutputFootprint, visible_mandatory_footprint
from .template_output import (
    common_direct_use_budget_assessment,
    common_h_output_footprint,
)
from .template_placement import FormatPlacement
from .template_retained_proposal_capacity import MAX_RETAINED_SOURCE_PROPOSALS


class FixedWindowCenterFailure(str, Enum):
    """Why the centered fixed-window Review did not retain a proposal."""

    BOUND_EXCEEDED = "bound_exceeded"
    OUTPUT_UNAVAILABLE = "output_unavailable"


@dataclass(frozen=True)
class FixedWindowCenterPlan:
    """Bounded work metadata for one complete centered-window Review."""

    frame_count: int
    polygon_vertex_count: int
    identity_character_count: int
    prior_retained_proposal_count: int
    prior_source_value_visit_bound: int
    maximum_source_value_visits: int
    prior_peak_temporary_bytes: int
    maximum_temporary_bytes: int
    metadata_sized: bool = True
    preflight_visit_bound: int = field(init=False)
    preflight_peak_byte_bound: int = field(init=False)
    window_visit_bound: int = field(init=False)
    retained_byte_bound: int = field(init=False)
    own_peak_byte_bound: int = field(init=False)

    def __post_init__(self) -> None:
        scalar_values = (
            self.frame_count,
            self.polygon_vertex_count,
            self.identity_character_count,
            self.prior_retained_proposal_count,
            self.prior_source_value_visit_bound,
            self.maximum_source_value_visits,
            self.prior_peak_temporary_bytes,
            self.maximum_temporary_bytes,
        )
        if (
            any(type(value) is not int or value < 0 for value in scalar_values)
            or type(self.metadata_sized) is not bool
            or self.frame_count < 1
            or self.prior_retained_proposal_count > MAX_RETAINED_SOURCE_PROPOSALS
            or (
                not self.metadata_sized
                and (self.polygon_vertex_count or self.identity_character_count)
            )
        ):
            raise ValueError("fixed-window center Review lost bounded input sizes")

        n = self.frame_count
        v = self.polygon_vertex_count
        i = self.identity_character_count
        prior = self.prior_retained_proposal_count
        preflight = 4096 + 128 * (n + prior + 1)
        preflight_peak = 8192 + 256 * (n + prior + 1)
        window = 4 * (
            4096 * n
            + 256 * (v + n) * max(1, (v + 1).bit_length())
            + 128 * n * n
        ) + 16 * i
        retained = 16384 + 8192 * n + 256 * v + 8 * i
        own_peak = (
            retained
            + 16384
            + 512 * (n + prior)
            + 256 * v
            + 32 * n * n
        )
        for name, value in (
            ("preflight_visit_bound", preflight),
            ("preflight_peak_byte_bound", preflight_peak),
            ("window_visit_bound", window),
            ("retained_byte_bound", retained),
            ("own_peak_byte_bound", own_peak),
        ):
            object.__setattr__(self, name, value)
        if self.metadata_sized and not self.preflight_admitted:
            raise ValueError(
                "fixed-window center Review metadata exceeds the original source allowance"
            )

    @property
    def preflight_admitted(self) -> bool:
        return (
            self.prior_source_value_visit_bound + self.preflight_visit_bound
            <= self.maximum_source_value_visits
            and self.prior_peak_temporary_bytes + self.preflight_peak_byte_bound
            <= self.maximum_temporary_bytes
        )

    @property
    def retention_available(self) -> bool:
        return self.prior_retained_proposal_count < MAX_RETAINED_SOURCE_PROPOSALS

    @property
    def admitted(self) -> bool:
        return (
            self.metadata_sized
            and self.preflight_admitted
            and self.retention_available
            and (
                self.prior_source_value_visit_bound
                + self.preflight_visit_bound
                + self.window_visit_bound
                <= self.maximum_source_value_visits
            )
            and self.prior_peak_temporary_bytes + self.own_peak_byte_bound
            <= self.maximum_temporary_bytes
        )


@dataclass(frozen=True)
class FixedWindowCenterWork:
    """Actual charged work, including failed post-admission construction."""

    plan: FixedWindowCenterPlan
    construction_started: bool
    output_evaluation_count: int
    charged_value_visit_bound: int = field(init=False)
    peak_temporary_bytes: int = field(init=False)

    def __post_init__(self) -> None:
        if (
            not isinstance(self.plan, FixedWindowCenterPlan)
            or type(self.construction_started) is not bool
            or type(self.output_evaluation_count) is not int
            or self.output_evaluation_count < 0
            or self.output_evaluation_count > self.plan.frame_count
            or self.construction_started != self.plan.admitted
            or (
                not self.construction_started
                and self.output_evaluation_count != 0
            )
        ):
            raise ValueError("fixed-window center Review changed admitted work")
        charged = (
            self.plan.preflight_visit_bound
            if self.plan.metadata_sized
            else 0
        )
        if self.construction_started:
            charged += self.plan.window_visit_bound
        peak = self.plan.prior_peak_temporary_bytes + (
            self.plan.own_peak_byte_bound
            if self.construction_started
            else self.plan.preflight_peak_byte_bound
            if self.plan.metadata_sized
            else 0
        )
        object.__setattr__(self, "charged_value_visit_bound", charged)
        object.__setattr__(self, "peak_temporary_bytes", peak)


def _validate_original_outputs(
    parent: FormatPlacement,
    outputs: tuple[OutputFootprint, ...],
) -> tuple[int, int]:
    """Validate detailed parent/source identity after metadata admission."""

    frame_count = parent.output_slot_count
    fixed_size = parent.source_scan_geometry.fixed_output_size
    expected_ordinals = tuple(range(1, frame_count + 1))
    if any(not isinstance(output, OutputFootprint) for output in outputs):
        raise TypeError("fixed-window center Review requires typed original outputs")
    if tuple(output.lane_ordinal for output in outputs) != expected_ordinals:
        raise ValueError(
            "fixed-window center Review changed original output lane order"
        )
    first = outputs[0]
    vertices = 0
    characters = len(parent.placement_id) + len(parent.lane_id)
    geometry_ids: set[str] = set()
    for output in outputs:
        if (
            output.envelope.placement_id != parent.placement_id
            or output.lane_id != parent.lane_id
            or output.fixed_size != fixed_size
            or output.width_axis != parent.width_axis
            or output.sequence_direction != parent.sequence_fit.template.direction
            or output.source_extent != first.source_extent
            or output.sampling_authority_box != first.sampling_authority_box
            or output.authority_profile_id != first.authority_profile_id
            or output.envelope.lane_id != parent.lane_id
        ):
            raise ValueError(
                "fixed-window center Review changed its original parent/source binding"
            )
        if output.geometry_id in geometry_ids:
            raise ValueError(
                "fixed-window center Review repeated an original output identity"
            )
        geometry_ids.add(output.geometry_id)
        vertices += len(output.mandatory_source_footprint)
        vertices += len(output.requested_source_footprint)
        vertices += len(output.required_source_footprint)
        vertices += len(output.envelope.canonical_source_footprint)
        characters += len(output.geometry_id)
        characters += len(output.authority_profile_id)
        characters += len(output.fixed_size.source_geometry_id)
    return vertices, characters


def fixed_window_center_plan(
    parent: FormatPlacement,
    outputs: tuple[OutputFootprint, ...],
    *,
    prior_retained_proposal_count: int,
    prior_source_value_visit_bound: int,
    prior_peak_temporary_bytes: int,
) -> FixedWindowCenterPlan:
    """Price one complete source proposal without scanning before preflight."""

    if not isinstance(parent, FormatPlacement):
        raise TypeError("fixed-window center Review requires a FormatPlacement")
    if (
        not isinstance(outputs, tuple)
        or len(outputs) != parent.output_slot_count
        or not outputs
        or not isinstance(outputs[0], OutputFootprint)
    ):
        raise ValueError(
            "fixed-window center Review requires the complete original output tuple"
        )
    extent = outputs[0].source_extent
    if not isinstance(extent, WorkspaceExtent):
        raise ValueError("fixed-window center Review requires a typed source extent")
    pixels = extent.width * extent.height
    sizes = dict(
        frame_count=parent.output_slot_count,
        prior_retained_proposal_count=prior_retained_proposal_count,
        prior_source_value_visit_bound=prior_source_value_visit_bound,
        maximum_source_value_visits=128 * pixels,
        prior_peak_temporary_bytes=prior_peak_temporary_bytes,
        maximum_temporary_bytes=10 * pixels + 32 * 1024 * 1024,
    )
    preflight = FixedWindowCenterPlan(
        **sizes,
        polygon_vertex_count=0,
        identity_character_count=0,
        metadata_sized=False,
    )
    if not preflight.preflight_admitted or not preflight.retention_available:
        return preflight

    if any(not isinstance(output, OutputFootprint) for output in outputs):
        raise TypeError("fixed-window center Review requires typed original outputs")
    vertices, characters = _validate_original_outputs(parent, outputs)
    return FixedWindowCenterPlan(
        **sizes,
        polygon_vertex_count=vertices,
        identity_character_count=characters,
        metadata_sized=True,
    )


def _validate_plan_against_originals(
    parent: FormatPlacement,
    outputs: tuple[OutputFootprint, ...],
    plan: FixedWindowCenterPlan,
    *,
    inspect_metadata: bool,
) -> None:
    """Bind plan limits to the original source without a preflight full scan."""

    if (
        not isinstance(outputs, tuple)
        or len(outputs) != parent.output_slot_count
        or not outputs
        or not isinstance(outputs[0], OutputFootprint)
        or not isinstance(outputs[0].source_extent, WorkspaceExtent)
    ):
        raise ValueError(
            "fixed-window center Review requires the complete original output tuple"
        )
    extent = outputs[0].source_extent
    expected_max_visits = 128 * extent.width * extent.height
    expected_max_bytes = 10 * extent.width * extent.height + 32 * 1024 * 1024
    if (
        plan.frame_count != parent.output_slot_count
        or plan.maximum_source_value_visits != expected_max_visits
        or plan.maximum_temporary_bytes != expected_max_bytes
    ):
        raise ValueError(
            "fixed-window center Review plan changed the original source limits"
        )
    if not plan.metadata_sized:
        if (
            plan.polygon_vertex_count != 0
            or plan.identity_character_count != 0
            or plan.preflight_admitted and plan.retention_available
        ):
            raise ValueError(
                "metadata-unsized fixed-window center Review skipped an executable scan"
            )
        expected = FixedWindowCenterPlan(
            frame_count=plan.frame_count,
            polygon_vertex_count=0,
            identity_character_count=0,
            prior_retained_proposal_count=plan.prior_retained_proposal_count,
            prior_source_value_visit_bound=plan.prior_source_value_visit_bound,
            maximum_source_value_visits=expected_max_visits,
            prior_peak_temporary_bytes=plan.prior_peak_temporary_bytes,
            maximum_temporary_bytes=expected_max_bytes,
            metadata_sized=False,
        )
        if plan != expected:
            raise ValueError("fixed-window center Review plan metadata is invalid")
        return
    if not inspect_metadata:
        return
    vertices, characters = _validate_original_outputs(parent, outputs)
    expected = FixedWindowCenterPlan(
        frame_count=plan.frame_count,
        polygon_vertex_count=vertices,
        identity_character_count=characters,
        prior_retained_proposal_count=plan.prior_retained_proposal_count,
        prior_source_value_visit_bound=plan.prior_source_value_visit_bound,
        maximum_source_value_visits=expected_max_visits,
        prior_peak_temporary_bytes=plan.prior_peak_temporary_bytes,
        maximum_temporary_bytes=expected_max_bytes,
        metadata_sized=True,
    )
    if plan != expected:
        raise ValueError("fixed-window center Review metadata changed its source input")


def _interior_reference(output, pitch, left, right):
    """Show one possible transport step when neither photo edge was measured.

    Two measured neighbours bound the unassigned gap instead. This is
    local Review context only. Neither the pitch nor a gap locates a face.
    """
    if left is not None and right is not None:
        length = max(right.minimum-left.maximum, left.minimum-right.maximum)
    else:
        length = pitch.maximum
    extent = output.source_extent
    axis = int(output.width_axis == BoundaryAxis.Y)
    source_length = (extent.width, extent.height)[axis]
    length = min(length, output.fixed_size.maximum_width_px, source_length)
    visible = visible_mandatory_footprint(output.mandatory_source_footprint, extent)
    positions = [p[axis] for p in visible]
    low, high = min(positions), max(positions)
    if length <= high-low:
        return None
    start = max(-.5, min((low+high-length)/2, source_length-.5-length))
    return FiniteInterval(start, start+length)


@dataclass(frozen=True)
class FixedWindowCenterReview:
    """One complete centered-window proposal retained for Review only."""

    placement_id: str
    parent_placement: FormatPlacement
    original_output_footprints: tuple[OutputFootprint, ...]
    output_footprints: tuple[CommonOutputFootprint, ...]
    failure_kind: FixedWindowCenterFailure | None
    failure: DetectionFailureFact | None
    work: FixedWindowCenterWork
    cross_hints: tuple[FiniteInterval, ...] = ()
    composition: SourceComposition | None = field(default=None, init=False)
    scope: str = field(default="review_only", init=False)

    def __post_init__(self) -> None:
        plan = self.work.plan if isinstance(self.work, FixedWindowCenterWork) else None
        if (
            not self.placement_id
            or not isinstance(self.parent_placement, FormatPlacement)
            or self.placement_id == self.parent_placement.placement_id
            or not isinstance(self.original_output_footprints, tuple)
            or not isinstance(self.output_footprints, tuple)
            or not isinstance(self.work, FixedWindowCenterWork)
            or plan is None
            or plan.frame_count != self.parent_placement.output_slot_count
            or len(self.original_output_footprints) != plan.frame_count
            or (self.failure_kind is None) != (self.failure is None)
            or (
                self.failure_kind is not None
                and not isinstance(self.failure_kind, FixedWindowCenterFailure)
            )
            or (
                self.failure is not None
                and not isinstance(self.failure, DetectionFailureFact)
            )
            or (
                self.failure is not None
                and self.output_footprints
            )
            or (
                self.failure is None
                and (
                    not self.work.construction_started
                    or len(self.output_footprints) != plan.frame_count
                    or self.work.output_evaluation_count != plan.frame_count
                )
            )
            or (
                self.failure_kind == FixedWindowCenterFailure.BOUND_EXCEEDED
                and self.work.construction_started
            )
            or (
                self.failure_kind == FixedWindowCenterFailure.OUTPUT_UNAVAILABLE
                and not self.work.construction_started
            )
        ):
            raise ValueError(
                "fixed-window center Review changed its complete bounded result"
            )
        _validate_plan_against_originals(
            self.parent_placement,
            self.original_output_footprints,
            plan,
            inspect_metadata=plan.metadata_sized and self.work.construction_started,
        )
        if not plan.metadata_sized or not self.work.construction_started:
            return
        if self.failure is not None:
            return
        for original, output in zip(
            self.original_output_footprints,
            self.output_footprints,
            strict=True,
        ):
            if (
                not isinstance(output, CommonOutputFootprint)
                or len(output.members) != 1
                or output.members[0] != original
                or output.fixed_size != original.fixed_size
                or output.source_extent != original.source_extent
                or output.mandatory_source_footprint
                != original.mandatory_source_footprint
                or output.native_photo_output_size_proof is not None
                or output.source_size_proof is not None
            ):
                raise ValueError(
                    "fixed-window center Review changed original output protection"
                )
        parent = self.parent_placement
        if self.cross_hints and len(self.cross_hints) != plan.frame_count:
            raise ValueError("centered Review needs the complete alternative reference")
        from .template_model import SequenceBindingUse
        bindings = parent.sequence_fit.role_bindings
        def anchored(binding):
            return binding is not None and binding.use == SequenceBindingUse.PHASE_ANCHOR
        measured_pair = any(anchored(a) and anchored(b)
                            for a, b in zip(bindings[::2], bindings[1::2], strict=True))
        reserve = inferred_cycle(parent.sequence_fit)
        guards = []
        for i, frame in enumerate(parent.frames):
            length = None
            if not any(bindings[2*i:2*i+2]):
                if i in (0, plan.frame_count-1) and measured_pair:
                    # A measured whole photo constrains both terminal roles.
                    a, b = frame.start.full_position_interval_px, frame.end.full_position_interval_px
                    length = FiniteInterval(min(a.minimum, b.minimum), max(a.maximum, b.maximum))
                elif 0 < i < plan.frame_count-1:
                    left, right = bindings[2*i-1], bindings[2*i+2]
                    length = _interior_reference(
                        self.output_footprints[i], parent.sequence_fit.template.pitch_px,
                        left.full_position_interval_px if anchored(left) else None,
                        right.full_position_interval_px if anchored(right) else None)
            guards.append(WindowGuard(length, self.cross_hints[i] if self.cross_hints else None))
        object.__setattr__(self, "composition", compose_source(self.output_footprints,
            reserve, guards=guards))

    @property
    def lane_id(self) -> str:
        return self.parent_placement.lane_id

    @property
    def peak_temporary_bytes(self) -> int:
        return self.work.peak_temporary_bytes

    @property
    def own_retained_byte_bound(self) -> int:
        return (
            self.work.plan.retained_byte_bound
            if self.work.construction_started
            else 0
        )


def _cross_hints(parent, originals, alternative):
    """Only suggest a transverse position. The other proposal keeps its own risk and label."""
    if not alternative:
        return ()
    k = int(parent.width_axis == BoundaryAxis.X)
    hints = []
    for a, b in zip(originals, alternative, strict=True):
        if ((a.lane_id, a.lane_ordinal, a.source_extent, a.width_axis, a.fixed_size,
                a.sequence_direction, a.sampling_authority_box)
                != (b.lane_id, b.lane_ordinal, b.source_extent, b.width_axis, b.fixed_size,
                    b.sequence_direction, b.sampling_authority_box)):
            raise ValueError("Cross hint changed its source, direction, size or photo ordinal")
        positions = tuple(p[k] for p in b.envelope.canonical_source_footprint)
        hints.append(FiniteInterval(min(positions), max(positions)))
    return tuple(hints)


def evaluate_fixed_window_center_review(
    parent: FormatPlacement,
    original_outputs: tuple[OutputFootprint, ...],
    plan: FixedWindowCenterPlan,
    *, cross_alternative=(),
) -> FixedWindowCenterReview:
    """Build centered common windows only after the complete plan is admitted."""

    if not isinstance(parent, FormatPlacement):
        raise TypeError("fixed-window center Review requires a FormatPlacement")
    if not isinstance(plan, FixedWindowCenterPlan):
        raise TypeError("fixed-window center Review requires a bounded plan")
    _validate_plan_against_originals(
        parent,
        original_outputs,
        plan,
        inspect_metadata=plan.metadata_sized,
    )
    placement_id = run_local_id(
        "fixed-window-center-review",
        parent.placement_id,
    )
    if not plan.admitted:
        return FixedWindowCenterReview(
            placement_id,
            parent,
            original_outputs,
            (),
            FixedWindowCenterFailure.BOUND_EXCEEDED,
            failure_fact(
                GateGap.PRODUCER_BOUND_EXCEEDED,
                detail=(
                    "fixed-window center Review exceeds the original source or "
                    "retained-output allowance"
                ),
            ),
            FixedWindowCenterWork(plan, False, 0),
        )

    if (
        not isinstance(original_outputs, tuple)
        or len(original_outputs) != plan.frame_count
    ):
        raise ValueError(
            "fixed-window center Review requires the complete original output tuple"
        )
    outputs: list[CommonOutputFootprint] = []
    evaluations = 0
    failure_detail = None
    try:
        for original in original_outputs:
            evaluations += 1
            common = common_h_output_footprint((parent,), (original,))
            # A contradicted direct-use budget remains a generated diagnostic
            # fact.  The outer lane annotation decides how that fact affects
            # competition; it must not discard an otherwise valid window set.
            common_direct_use_budget_assessment(common)
            outputs.append(common)
    except ValueError as error:
        outputs = []
        failure_detail = str(error)
    if failure_detail is not None:
        return FixedWindowCenterReview(
            placement_id,
            parent,
            original_outputs,
            (),
            FixedWindowCenterFailure.OUTPUT_UNAVAILABLE,
            failure_fact(
                GateGap.OUTPUT_FOOTPRINT_UNAVAILABLE,
                detail=failure_detail,
            ),
            FixedWindowCenterWork(plan, True, evaluations),
        )
    return FixedWindowCenterReview(
        placement_id,
        parent,
        original_outputs,
        tuple(outputs),
        None,
        None,
        FixedWindowCenterWork(plan, True, evaluations),
        cross_hints=_cross_hints(parent, original_outputs, cross_alternative),
    )
