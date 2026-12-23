"""Measure ordered photo compartments from two-sided original stock walls."""

from bisect import bisect_left, bisect_right
from dataclasses import dataclass, replace
from functools import cached_property
import math

import numpy as np

from ...domain import Box, FiniteInterval, ObservationId
from .measurement_model import PhotoBoundaryTransition
from .model import (
    BoundaryAxis, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC, SPATIAL_SUPPORT_REGION_COUNT,
    independent_spatial_support_count,
)
from .native_aperture_raster import RasterDividerPlan, _material_bands, stock_reference_sampling
from .native_clipped_optical_ordinals import (
    ClippedOpticalCompartmentRead, clipped_optical_terminal_plan, measure_clipped_optical_compartments,
)
from .native_compartment_work import NativeCompartmentStage
from .native_connected_partition_scenes import complete_scene_sides
from .native_contact_separator import (
    _both_rails_reach_exterior, _complete_stock_core, _observe_stock_color,
    reserve_spectral_contact_core,
)
from .native_contact_separator_model import NativeContactExteriorAnchor, NativeOpticalRailSide
from .native_film_material import paired_stock_color_planes
from .native_material_compartments import NativeMaterialPartition
from .native_paired_roles import paired_scanner_boundaries, paired_scene_parents
from .native_separated_partition import SeparatedPartitionRead, common_exterior, measure_separated_partition
from .native_material_direct_rails import GuardedRasterColorRead, _connected_raster_stock, reserve_guarded_color_raster
from .native_optical_compartments import OpticalStockCorePlan, optical_compartment_kernels, optical_stock_wall
from .native_ordinal_role_evidence import NativeOrdinalRoleEvidence
from .native_divider_leader import entrance_confirmed, entrance_contact, entrance_plan, registered_stock_pairs
from .native_divider_terminal_scene import DividerTerminalSceneRead, measure_divider_terminal_scenes
from .native_divider_stock_face import DividerStockFaceRead, measure_stock_faces
from .native_divider_scene_pair import DividerSceneRead, measure_divider_scene_pairs
from .native_partition_scene_inventory import NativePartitionSceneRead, measure_partition_scene_inventory
from .native_registered_strip import RegisteredStripRead, measure_registered_strip
from .native_photo_material_membership import _pack
from .native_raster_guarded_partition import (
    guarded_direct_positions, guarded_stock_donors, reserve_guarded_ordinal_membership,
)
from .native_connected_divider_ordinals import (
    ConnectedDividerOrdinalRead, GuardedDividerEvidenceWork, measure_connected_divider_ordinals,
)
from .native_overlap_partner import measure_overlap_exclusions
from .native_stock_color_index import reserve_wall_stock_index, stock_blue_limits
from .native_stock_partition import _stock_interval_registration, _stock_trace_sampling, stock_registration_bounds
from .native_strip_registration import (
    missing_stock_windows, register_strip_windows, shared_width_possible, unbound_stock_confirmed, unbound_stock_windows,
)
from .native_single_scene import SingleSceneRead, measure_single_scene
from .observation_types import BoundaryEdgeMeasurementBasis
from .template_photo_support import native_sequence_projection


@dataclass(frozen=True, slots=True)
class DividerStockReference:
    band_id: ObservationId
    sample_radius: int
    normal_windows: tuple[tuple[int, int, int], ...]
    original_rgb_hex: str
    planes: tuple[tuple[float, ...], ...]


@dataclass(frozen=True, slots=True)
class SourceDividerRead:
    original_face_pairs: tuple[tuple[ObservationId, ObservationId], ...]
    plan: OpticalStockCorePlan
    original_rgb_hex: str
    color: GuardedRasterColorRead
    barrier_mask_hex: str
    used_optical_rails: bool
    exterior_anchor: NativeContactExteriorAnchor | None
    full_stock_barrier: bool = False
    optical_sides: tuple[NativeOpticalRailSide, ...] = ()

    def __post_init__(self):
        if self.optical_sides and (not self.used_optical_rails or len(self.optical_sides) != 2):
            raise ValueError("registered stock lost its original optical contacts")
        if self.full_stock_barrier and (self.used_optical_rails or self.exterior_anchor is not None):
            raise ValueError("an unextended stock barrier does not establish scanner contacts")


@dataclass(frozen=True)
class DividerOrdinalMeasurement:
    source_id: str
    lane_id: str
    query_id: str
    width_axis: BoundaryAxis
    source_shape: tuple[int, int]
    stock: DividerStockReference | None
    stripe_medians_hex: str
    dividers: tuple[SourceDividerRead, ...]
    original_scene_colors: tuple[tuple[Box, ObservationId, tuple[float, float, float]], ...]
    partition: NativeMaterialPartition
    roles: NativeOrdinalRoleEvidence
    clipped_optical: ClippedOpticalCompartmentRead | None = None
    connected_optical: ConnectedDividerOrdinalRead | None = None
    paired_scenes: NativePartitionSceneRead | None = None
    terminal_scenes: tuple[DividerTerminalSceneRead, ...] = ()
    stock_faces: tuple[DividerStockFaceRead, ...] = ()
    single_scene: SingleSceneRead | None = None
    divider_scenes: tuple[DividerSceneRead, ...] = ()
    separated_scenes: SeparatedPartitionRead | None = None
    registered_strip: RegisteredStripRead | None = None

    @property
    def registered_texture(self):
        item = self.registered_strip
        return None if item is None or not item.regional_chains else item.texture

    @property
    def registered_scan(self):
        item = self.registered_strip
        if (item is None or item.ends is None or not item.wall_peaks or self.partition.unassigned
                or len(item.ends.photo_limits) != len(self.partition.compartments)
                or not item.ends.photo_limits or not self.roles.original_witnesses
                or any(not c.witness_indices for c in self.partition.compartments)):
            return None
        return item

    @property
    def direction(self):
        return self.roles.direction

    @cached_property
    def material_face_role_ids(self):
        if self.connected_optical is None:
            return {}
        optical = self.connected_optical
        departures = optical.strip_departures
        bound = () if departures is None else departures.bindings
        return {(face.role_index, face.edge_id): (face.observation_id,)
                for face in (*optical.stripe_faces, *(r.face for r in optical.regional_faces), *bound)}

    @cached_property
    def restorable_roles(self):
        return frozenset(self.material_face_role_ids)

    @property
    def bracketed_size(self):
        literal = None if self.connected_optical is None else self.connected_optical.literal_coverage
        if literal is None or literal.reserved is None or self.partition.unassigned:
            return None
        size = literal.measured_size
        if size is None or size.rim is None or size.rim.measured_height_px is None:
            return None
        return size

    @property
    def interior_size(self):
        optical = self.connected_optical
        pair = None if optical is None else optical.interior_pair
        if (pair is None or pair.evidence is None or self.partition.unassigned
                or pair.rim is None or pair.rim.measured_height_px is None):
            return None
        return pair

    @property
    def transverse_size(self):
        optical = self.connected_optical
        pair = None if optical is None else optical.interior_pair
        if (pair is None or pair.measured_transverse_rim is None or self.direction != 1
                or len(pair.scan.frame_extents) != len(self.partition.compartments)
                or any(not p.witness_indices for p in self.partition.compartments)):
            return None
        return pair

    @property
    def short_end_domain(self):
        optical = self.connected_optical
        short = None if optical is None else optical.short_end
        return None if short is None else short.domain

    @property
    def width_evidence(self):
        if self.registered_scan is not None:
            return self.registered_scan.fronts.evidence
        if self.transverse_size is not None:
            return self.transverse_size.evidence
        if self.interior_size is not None:
            return self.interior_size.evidence
        if self.short_end_domain is not None:
            return self.short_end_domain.width
        if self.bracketed_size is not None:
            return self.bracketed_size.width
        if self.separated_scenes is not None and self.separated_scenes.measured_width is not None:
            return self.separated_scenes.measured_width.evidence
        optical = self.connected_optical
        field = getattr(getattr(optical, 'tapered_stock', None), 'closing_field', None)
        if field is not None and field.protection is not None:
            return field.protection.measured
        projected = getattr(getattr(optical, 'projected_scan', None), 'protection', None)
        if projected is not None and projected.crossings and not self.partition.unassigned:
            return projected.measured
        profile = getattr(optical, "profile_stock", None)
        if profile is not None and profile.width is not None:
            return profile.width.evidence
        order = getattr(optical, "interior_order", None)
        if order is not None and order.size is not None and order.size.complete:
            return order.size.width.evidence
        if self.stripe_width_ready:
            return optical.stripe_width.evidence
        width = None if optical is None else optical.width or optical.terminal_width
        if width is None and self.partition_width_ready:
            return optical.partition_scenes.width_read.evidence
        return None if width is None else width.evidence

    @property
    def separated_size_ready(self):
        """A measured source size can start replay, never qualify a mapping on its own."""
        scenes = self.separated_scenes
        return (scenes is not None and scenes.measured_width is not None and scenes.rim is not None
                and scenes.rim.measured_height_px is not None and not self.partition.unassigned
                and bool(self.roles.original_witnesses) and bool(self.roles.paired_scene_parents)
                and len(self.partition.compartments) == len(scenes.chain))

    @property
    def separated_protection(self):
        scenes = self.separated_scenes
        if not self.separated_size_ready or scenes.scan is None:
            return None
        return scenes.scan.protection

    @property
    def stripe_width_ready(self):
        optical = self.connected_optical
        return (optical is not None and optical.stripe_width is not None and optical.stripe_width.evidence is not None
                and optical.paired_texture is not None and bool(optical.paired_texture.regional_chains)
                and len(optical.paired_texture.regional_chains[0]) == len(self.partition.compartments)
                and bool(self.roles.original_witnesses) and not self.partition.unassigned
                and optical.width is None and optical.terminal_width is None)

    @property
    def partition_width_ready(self):
        if self.stripe_width_ready:
            return True
        optical = self.connected_optical
        scenes = None if optical is None else optical.partition_scenes
        return (scenes is not None and scenes.width_read is not None and scenes.width_read.evidence is not None
                and optical.connected_rails is not None and bool(self.roles.connected_scene_sides)
                and self.roles.scan_end_faces is None and not self.partition.unassigned
                and optical.width is None and optical.terminal_width is None)

    @property
    def interleaved_scene_order(self):
        optical = self.connected_optical
        return (optical is not None and optical.interleaved is not None
                and optical.paired_texture is not None and bool(optical.paired_texture.strip_chain_sites))

    @property
    def strip_width_order(self):
        """Two verified scene sequences. This does not confer a signed edge pair."""
        if self.interleaved_scene_order:
            return self.connected_optical.paired_texture
        return self.signed_strip_order

    @property
    def signed_strip_order(self):
        optical = self.connected_optical
        if optical is not None and optical.paired_strip is not None:
            texture = optical.paired_texture
            if texture is not None and texture.strip_chains:
                return texture
        return None

    @cached_property
    def bound_scene_roles(self):
        """Extra texture is limited to the complete bound-role envelope, never a Grid or same-ray vote."""
        if self.roles.reserved_prefix:
            return replace(self.roles, original_scene_rays=self.connected_optical.literal_coverage.reserved.scene_rays)
        if self.registered_texture is not None:
            texture = self.registered_texture
            return replace(self.roles, original_scene_rays=texture.confirmed, paired_scene_parents=texture.scene_parents)
        separated = self.separated_scenes
        if separated is not None and separated.chain:
            count = len(separated.chain)
            interior = tuple(r for r in separated.confirmed if 1 < r.ordinal < count)
            chains = () if separated.regional is None else separated.regional.chains
            leading = () if not chains else tuple(r for r in separated.regional.leading if r.ordinal == 1)
            probes = tuple(r for link in separated.links for r in link.probes)
            runs = tuple(link.continuation.ray for link in separated.links if link.continuation)
            return replace(self.roles, original_scene_rays=(*interior, *leading, *(r for c in chains for r in c),
                                                          *probes, *runs))
        texture = None if self.connected_optical is None else self.connected_optical.paired_texture
        raster = None if self.connected_optical is None else self.connected_optical.raster_texture
        terminal = None if self.connected_optical is None else self.connected_optical.terminal_texture
        if terminal is not None and terminal.chain:
            if self.roles.original_scene_rays or self.roles.verified_terminal_scenes or self.roles.paired_scene_parents:
                raise ValueError('terminal strip mixed separate scene acquisitions')
            return replace(self.roles, original_scene_rays=terminal.confirmed, paired_scene_parents=terminal.scene_parents)
        if raster is not None and raster.scene_parents:
            from .native_raster_strip_texture import shared_photo_extents

            if self.roles.original_scene_rays or self.roles.verified_terminal_scenes or self.roles.paired_scene_parents:
                raise ValueError('raster stock partition mixed separate scene acquisitions')
            spans = shared_photo_extents(raster.ends)
            # A clipped contact cannot shorten either adjacent photo. Never
            # substitute a measured exterior for the two outermost limits.
            parts = tuple(replace(p, source_normal_extent_px=FiniteInterval(
                min(p.source_normal_extent_px.minimum, span.minimum),
                max(p.source_normal_extent_px.maximum, span.maximum)))
                for p, span in zip(self.roles.compartments, spans, strict=True))
            return replace(self.roles, compartments=parts, original_scene_rays=raster.confirmed,
                           paired_scene_parents=raster.scene_parents)
        if texture is None:
            return self.roles
        if self.roles.original_scene_rays or self.roles.verified_terminal_scenes:
            raise ValueError('paired stock partition mixed separate scene acquisitions')
        return replace(self.roles, original_scene_rays=texture.bound_rays)

    @property
    def interior_scene_sides(self):
        scenes = None if self.connected_optical is None else self.connected_optical.interior_scenes
        return () if scenes is None else scenes.supported_sides

    def terminal_grid_inputs(self, fit):
        from .native_guarded_divider_width import guarded_wall_key
        from .template_native_grid_association import compartment_grid_bounds

        optical = self.connected_optical
        parts = self.partition.compartments
        if (optical is None or self.partition.unassigned or not self.roles.verified_terminal_scenes
                or optical.terminal_width is None or optical.terminal_width.evidence is None
                or optical.bounded_scene_read is None or len(optical.exact_exterior_anchors) != len(parts) - 1
                or fit.template.direction != self.roles.direction or fit.template.count != len(parts)):
            return (), None
        width = optical.terminal_width.evidence
        walls = tuple(guarded_wall_key(self.query_id, i) for i in range(len(parts) - 1))
        if (len(walls) < 3 or len(width.pairs) != 2 or width != self.width_evidence
                or (width.source_id, width.lane_id) != (self.source_id, self.lane_id)
                or (width.pairs[0].end_evidence_group_id, width.pairs[1].start_evidence_group_id)
                != (walls[0], walls[-1])[::self.roles.direction]):
            return (), None
        for i, binding in enumerate(fit.role_bindings):
            if binding is None:
                continue
            extent = parts[i // 2 if self.roles.direction > 0 else -(1 + i // 2)].source_normal_extent_px
            if not (extent.contains(binding.full_position_interval_px.minimum)
                    and extent.contains(binding.full_position_interval_px.maximum)):
                return (), None
        return compartment_grid_bounds(parts, walls, self.roles.direction), width

    def confirms_terminal_grid(self, member):
        """Bind the actual foreign keys and signed limits, including in ordinary reports."""
        grid = member.native_grid_association
        if grid is None:
            return True
        bounds, width = self.terminal_grid_inputs(member.phase_assessment.best)
        if grid.terminal_width is not None and grid.terminal_width != width:
            return False
        return all(1 <= limit.role_index <= len(bounds) and bounds[limit.role_index - 1] == limit
                   for limit in grid.native_compartment_bounds)

    @property
    def terminal_aperture_ready(self):
        optical = self.connected_optical
        return (optical is not None and optical.terminal_coverage is not None and bool(optical.terminal_coverage.intervals)
                and self.width_evidence is not None and bool(self.roles.verified_terminal_scenes)
                and not self.partition.unassigned)

    def terminal_output_limits(self, variants, edges, ordinal):
        """Only the independently measured end photos can bound inferred extensions."""
        count = len(self.partition.compartments)
        if (not self.terminal_aperture_ready or ordinal not in (1, count)
                or len(self.width_evidence.pairs) != 2 or not variants):
            return None
        direction = self.roles.direction
        physical = ordinal if direction > 0 else count + 1 - ordinal
        interval, _ = self.connected_optical.terminal_coverage.intervals[physical - 1]
        pair = self.width_evidence.pairs[0 if ordinal == 1 else -1]
        start = 2 * (ordinal - 1)
        required = []
        for role, key in enumerate((pair.start_observation_id, pair.end_observation_id), start):
            edge = edges.get(key)
            if edge is None or not edge.transition_ids:
                return None
            positions = self.roles.raw_positions_for(edge)
            if len(positions) != len(edge.transition_ids):
                return None
            required.extend((edge.full_position_interval_px, edge.effective_full_position_interval_px, *positions.values()))
            for variant in variants:
                if variant.template.direction != direction or variant.template.count != count:
                    return None
                binding = variant.role_bindings[role]
                if binding is not None:
                    if binding.observation_id != key:
                        return None
                    required.append(binding.full_position_interval_px)
        if any(not (interval.contains(i.minimum) and interval.contains(i.maximum)) for i in required):
            return None
        return interval, tuple(required)

    @property
    def guarded_aperture_ready(self):
        optical = self.connected_optical
        return (optical is not None and optical.whole_photo_coverage is not None and self.width_evidence is not None
                and optical.aperture_rim_height is not None and optical.aperture_rim_height.measured_height_px is not None
                and optical.terminals is not None and optical.terminals.source_limits is not None
                and not self.partition.unassigned)

    def __post_init__(self) -> None:
        optical = self.clipped_optical if self.clipped_optical is not None else self.connected_optical
        literal = None if self.connected_optical is None else self.connected_optical.literal_coverage
        reserved = None if literal is None else literal.reserved
        tapered = None if self.connected_optical is None else self.connected_optical.tapered_stock
        interior_order = None if self.connected_optical is None else self.connected_optical.interior_order
        if interior_order is not None and interior_order.field is not None:
            scan = interior_order.field.protection
            if scan is not None and (scan.source_id, scan.lane_id, scan.source_shape, scan.width_axis) != (
                    self.source_id, self.lane_id, self.source_shape, self.width_axis):
                raise ValueError("interior field changed its measured source")
        if interior_order is not None and (limit := interior_order.local_limit) is not None:
            length, normal = self.source_shape
            stop = interior_order.transverse_end.stock_depth[1]
            if (limit.trace != (normal-1)*.5 or not stop < length
                    or limit.stock_limit != (length-stop if limit.high else stop)-.5):
                raise ValueError("terminal stock limit changed its original source coordinates")
        if interior_order is not None and interior_order.size is not None and (
                any(wall in (1, 2, 3) for _, wall in self.connected_optical.bounded_scene_read.shared_wall_cells)
                or any(i in (2, 3) for row in self.partition.unassigned for i in row.intersected_ordinals)):
            raise ValueError("the independent interior size overlaps unassigned content")
        if (self.roles.reserved_interior != (None if interior_order is None else interior_order.plan.ordinal)
                or interior_order is not None and self.roles != NativeOrdinalRoleEvidence(
                    1, self.partition.compartments, self.roles.original_witnesses,
                    self.roles.original_scene_parents, self.roles.raw_position_records,
                    allow_scene_role_refutation=False, reserved_interior=interior_order.plan.ordinal,
                    transverse_end_limit=interior_order.local_limit)):
            raise ValueError("unobserved interior acquired an unrelated role or edge permission")
        if (tapered is None and self.roles.clear_wall_traces
                or self.roles.tapered_face_order != (None if tapered is None else tapered.face_order)
                or self.roles.stock_end_faces != (() if tapered is None else tapered.end_faces)):
            raise ValueError("partial divider lost its original local face order")
        segment = getattr(getattr(self.connected_optical, "profile_stock", None), "segment", None)
        if self.roles.partial_stock_ordinal != (None if segment is None else segment.ordinal):
            raise ValueError("partial stock changed its registered ordinal")
        if segment is not None:
            n = segment.ordinal
            if (self.roles.direction != 1 or tapered is not None or reserved is not None
                    or segment.normal != self.source_shape[1] or len(segment.cores)+2 != len(self.partition.compartments)
                    or self.partition.compartments[n-1].source_normal_extent_px.maximum < segment.shared.maximum
                    or self.partition.compartments[n].source_normal_extent_px.minimum > segment.shared.minimum):
                raise ValueError("partial stock must preserve both photos and the original optical partition")
        if tapered is not None:
            from .native_partition_scene_inventory import clear_wall_traces

            i = tapered.gap.ordinal
            if len(self.partition.compartments) != len(tapered.gap.cores)+2:
                raise ValueError("partial gap lost its two measured photos")
            scan = None if tapered.scan is None else tapered.scan.protection
            if scan is not None and (
                    (scan.source_id, scan.lane_id, scan.source_shape, scan.width_axis)
                    != (self.source_id, self.lane_id, self.source_shape, self.width_axis)
                    or any(part.ordinal > 1 and span.minimum != part.source_normal_extent_px.minimum
                           or part.ordinal < len(scan.intervals) and span.maximum != part.source_normal_extent_px.maximum
                           for part, (span, _) in zip(self.partition.compartments, scan.intervals, strict=True))):
                raise ValueError("partial gap cannot change the measured interior partitions")
            a, b = self.partition.compartments[i-1:i+1]
            if (self.roles != NativeOrdinalRoleEvidence(1, self.partition.compartments,
                    self.roles.original_witnesses, self.roles.original_scene_parents, self.roles.raw_position_records,
                    allow_scene_role_refutation=False, tapered_face_order=tapered.face_order,
                    wide_stock_faces=tapered.continued_faces,
                    profile_scene_faces=tapered.scene_tips(self.partition, self.connected_optical.bounded_scene_read.shared_wall_cells),
                    stock_end_faces=tapered.end_faces,
                    clear_wall_traces=clear_wall_traces(self.connected_optical.bounded_scene_read, self.partition,
                        self.roles.original_witnesses, tapered.gap, tapered.kernels[0]//2))
                    or a.source_normal_extent_px.maximum < tapered.gap.shared.maximum
                    or b.source_normal_extent_px.minimum > tapered.gap.shared.minimum):
                raise ValueError("a partial measurement cannot remove either side of the shared area")
        if self.roles.reserved_prefix != (reserved is not None):
            raise ValueError('reserved prefix lost its original scan and signed terminal proof')
        scene = self.single_scene
        raster_faces = () if self.connected_optical is None else self.connected_optical.raster_local_faces
        terminal_spans = () if self.connected_optical is None else self.connected_optical.terminal_strip_spans
        texture = None if self.connected_optical is None else self.connected_optical.paired_texture
        reads = () if texture is None else texture.terminal_reads
        if self.connected_optical is not None and self.connected_optical.sustained_stock is not None:
            roles = self.roles
            pair = self.connected_optical.interior_pair
            if pair is not None and pair.evidence is not None:
                traces = tuple(t for t, _ in roles.compartments[0].original_trace_bounds)
                if ((pair.evidence.source_id, pair.evidence.lane_id) != (self.source_id, self.lane_id)
                        or any(len(f.cuts) != len(traces) or not set(f.three_channel_traces) <= set(traces)
                               for f in pair.fronts)):
                    raise ValueError("interior contact lost its original sensor traces")
            if roles != NativeOrdinalRoleEvidence(roles.direction, self.partition.compartments,
                    roles.original_witnesses, roles.original_scene_parents, roles.raw_position_records,
                    allow_scene_role_refutation=False):
                raise ValueError("sustained stock can only exclude roles outside the full photo domain")
        if self.connected_optical is not None and self.connected_optical.stripe_width is not None:
            width = self.connected_optical.stripe_width
            if (texture is None or not texture.regional_chains or self.partition.unassigned
                    or width.evidence is not None and (not self.stripe_width_ready
                        or (width.evidence.source_id, width.evidence.lane_id) != (self.source_id, self.lane_id)
                        or not any(f.edge_id == width.edge_ids[3] and f.stock_after and f.divider_ordinal == 2
                                   for f in self.connected_optical.stripe_faces))):
                raise ValueError("leading stripe widths lost their independent source positions")
        if self.short_end_domain is not None:
            end = self.short_end_domain
            if ((end.source_id, end.lane_id, end.axis, end.shape, end.direction, end.count) != (
                    self.source_id, self.lane_id, self.width_axis, self.source_shape, self.direction, len(self.partition.compartments))
                    or self.partition.unassigned or self.connected_optical.short_end.exterior.frame_ordinal != (end.count if end.high else 1)
                    or end.compartments != tuple(p.source_normal_extent_px for p in self.partition.compartments)
                    or end.walls != self.connected_optical.terminal_strip_spans or end.walls != self.roles.terminal_strip_spans
                    or any(not p.witness_indices for p in self.partition.compartments)):
                raise ValueError('short end lost its original physical compartment')
        if self.connected_optical is not None and self.connected_optical.regional_faces:
            parts = self.partition.compartments
            traces = tuple(t for t, _ in parts[0].original_trace_bounds)
            for record in self.connected_optical.regional_faces:
                f = record.face
                positions = tuple(t for t, _, _ in f.contacts)
                divider = f.divider_ordinal if self.direction > 0 else len(parts)-f.divider_ordinal
                if (not 2 <= f.role_index < 2*len(parts)-2 or self.partition.unassigned
                        or f.role_index != 2*divider-int(f.stock_after == (self.direction > 0))
                        or not set(positions) <= set(traces)
                        or independent_spatial_support_count(traces, positions) != SPATIAL_SUPPORT_REGION_COUNT):
                    raise ValueError("regional stock face lost its measured ordinal or support")
        if self.connected_optical is not None and self.connected_optical.stripe_faces:
            parts = self.partition.compartments
            for f in self.connected_optical.stripe_faces:
                divider = f.divider_ordinal if self.direction > 0 else len(parts)-f.divider_ordinal
                if (not 2 <= f.role_index < 2*len(parts)-2 or self.partition.unassigned
                        or f.role_index != 2*divider-int(f.stock_after == (self.direction > 0))
                        or tuple(t for t, _, _ in f.contacts) != tuple(t for t, _ in parts[0].original_trace_bounds)):
                    raise ValueError("signed stripe face changed its interior side or original traces")
        if self.roles.paired_scanner_boundaries != paired_scanner_boundaries(reads):
            raise ValueError("scanner boundary roles lost their original paired stock crossing")
        separated = self.separated_scenes
        if self.registered_strip is not None and (self.stock is None or self.stock.sample_radius != 0
                or self.paired_scenes is None or optical is not None or separated is not None
                or self.paired_scenes.shared_wall_cells or self.paired_scenes.geometry.unassigned
                or self.roles.original_scene_rays or self.roles.verified_terminal_scenes
                or len(self.terminal_scenes) != 2 or self.direction != 1
                or any(len(w.optical_sides) != 2 for w in self.dividers)
                or self.registered_texture is not None and len(self.registered_texture.chain) != len(self.dividers)+1):
            raise ValueError("registered strip lost its complete original partitions or scanner contacts")
        fronts = None if self.registered_strip is None else self.registered_strip.fronts
        if fronts is not None and fronts.evidence is not None and (
                (fronts.evidence.source_id, fronts.evidence.lane_id) != (self.source_id, self.lane_id)
                or any(len(face.sites) != len(self.terminal_scenes[0].plan.rays) for face in fronts.contacts)):
            raise ValueError("registered strip lost its original contact measurements")
        if separated is not None:
            if (self.stock is None or self.paired_scenes is None or optical is not None
                    or common_exterior(self.dividers) is None or self.paired_scenes.shared_wall_cells
                    or self.paired_scenes.geometry.unassigned or self.roles.original_scene_rays
                    or separated.regional is not None and any(
                        r.scene_parent_id in self.roles.paired_scene_parents
                        for c in (*separated.regional.chains, separated.regional.leading) for r in c)
                    or separated.chain and (
                        len(separated.chain) != len(self.partition.compartments) or not self.roles.paired_scene_parents)):
                raise ValueError("separated scenes lost their complete measured stock partition")
            texture = separated if separated.chain else None
        if self.roles.paired_scene_parents != paired_scene_parents(texture, self.partition.compartments):
            raise ValueError("interior width roles lost their original three-region photo witnesses")
        if (self.roles.terminal_strip_spans != terminal_spans or terminal_spans and (
                self.partition.unassigned or len(terminal_spans) + 1 != len(self.partition.compartments))):
            raise ValueError("terminal stock roles lost their original partition")
        if ((raster_faces and self.partition.unassigned)
                or self.roles.raster_local_roles != tuple((f.role_index, f.edge_id) for f in raster_faces if f.complete)):
            raise ValueError("local role lost its complete raster face")
        if (self.roles.single_scene_contact != (None if scene is None else (scene.edge_id, scene.scene_after))
                or scene is not None and (self.dividers or self.stripe_medians_hex or self.original_scene_colors
                    or self.partition.unassigned or self.roles.allow_scene_role_refutation != bool(scene.exterior_anchors)
                    or len(self.partition.compartments) != 1
                    or len(self.roles.verified_terminal_scenes) != SPATIAL_SUPPORT_REGION_COUNT)):
            raise ValueError("single exposure lost its original scene or edge")
        interior = () if self.connected_optical is None else self.connected_optical.interior_stock_faces
        scenes = None if self.connected_optical is None else self.connected_optical.partition_scenes
        end = None if self.connected_optical is None else self.connected_optical.scan_end
        if (self.roles.scan_end_faces != (None if end is None else end.faces)
                or end is not None and end.faces.source_shape != self.source_shape):
            raise ValueError("terminal sequence lost its original scan")
        if (self.roles.connected_scene_sides != complete_scene_sides(scenes, self.roles)
                or scenes is not None and self.partition.unassigned):
            raise ValueError("connected scene roles lost their original stock partition")
        if (tuple(item.pair for item in self.divider_scenes if item.pair is not None) != self.roles.divider_scene_pairs
                or self.divider_scenes and (self.paired_scenes is None or not all(r.used_optical_rails for r in self.dividers)
                    or any(not 1 <= item.divider <= len(self.dividers) or item.pair is not None and (
                        item.pair.divider != item.divider
                        or (item.pair.edge_ids,) != self.dividers[item.divider-1].original_face_pairs)
                        for item in self.divider_scenes))):
            raise ValueError("original divider scenes changed the measured stock pair")
        if (self.stock_faces and self.paired_scenes is None
                or interior and (self.partition.unassigned or not self.roles.verified_terminal_scenes)
                or tuple((face.role_index, face.edge_id, face.partner_id, face.face_id)
                         for face in (*self.stock_faces, *interior)
                         if face.common_cuts and not face.transverse_radius) != self.roles.paired_stock_faces
                or tuple((face.role_index, face.edge_id, face.partner_id, face.face_id)
                         for face in self.stock_faces
                         if len(face.common_cuts) == 1 and face.transverse_radius)
                   + (() if tapered is None else tapered.continued_faces) != self.roles.wide_stock_faces):
            raise ValueError("divider roles lost their independent original stock faces")
        if (not self.source_id or not self.lane_id or not self.query_id
                or not isinstance(self.width_axis, BoundaryAxis)
                or sum(item is not None for item in (self.stock, self.clipped_optical, self.connected_optical, scene)) != 1
                or (self.stock is not None) != (self.paired_scenes is not None)
                or self.paired_scenes is not None and (
                    self.original_scene_colors or self.partition.unassigned or self.roles.allow_scene_role_refutation
                    or any(not read.original_face_pairs for read in self.dividers))
                or self.terminal_scenes and (self.paired_scenes is None or len(self.terminal_scenes) > 2
                    or any(read.plan.source_id != self.source_id or read.plan.scope_id != self.lane_id
                           for read in self.terminal_scenes))
                or self.roles.require_all_terminal_regions != bool(
                    (self.paired_scenes or scene) and self.roles.verified_terminal_scenes)
                or self.roles.complete_optical_compartments != (self.clipped_optical is not None)
                or (len(self.dividers) if optical is None else
                    len(optical.divider_rgb_hex)+int(reserved is not None)+int(tapered is not None or segment is not None))
                    != len(self.partition.compartments) - 1
                or optical is not None and (self.dividers or self.stripe_medians_hex or self.roles.allow_scene_role_refutation)
                or self.connected_optical is not None and (self.roles.verified_terminal_scenes and (
                    self.connected_optical.terminal_width is None or self.width_evidence is None)
                    or self.connected_optical.bounded_scene_read is not None and self.original_scene_colors
                    or self.connected_optical.raw_guards
                    and len(self.connected_optical.raw_guards) != len(self.connected_optical.divider_rgb_hex))
                or self.clipped_optical is not None and (not self.roles.verified_terminal_scenes
                    or self.source_id != self.clipped_optical.exterior.plan.source_id
                    or self.lane_id != self.clipped_optical.exterior.plan.lane_id
                    or tuple(long for long, _ in self.clipped_optical.photo_intervals) != tuple(
                        part.source_normal_extent_px for part in self.partition.compartments))
                or self.roles.compartments != self.partition.compartments
                or any(read.plan.source_shape != self.source_shape for read in self.dividers)
                or any(a.plan.core_interval[1] >= b.plan.core_interval[0]
                       for a, b in zip(self.dividers, self.dividers[1:]))):
            raise ValueError("divider ordinals require complete ordered original source measurements")
        width = self.width_evidence
        if width is not None and (width.source_id, width.lane_id) != (self.source_id, self.lane_id):
            raise ValueError('source divider width lost its original source or lane')
        optical = self.connected_optical
        profile = getattr(optical, "profile_stock", None)
        if profile is not None and profile.width is not None:
            borders = profile.scan or profile.surround
            scan = None if borders is None else borders.protection
            if (self.partition.unassigned or optical.bounded_scene_read.shared_wall_cells or self.roles.direction != 1
                    or scan is not None and (scan.source_id, scan.lane_id, scan.source_shape, scan.width_axis)
                        != (self.source_id, self.lane_id, self.source_shape, self.width_axis)):
                raise ValueError("profile measurements lost their complete original scan")
        if optical is not None and optical.exterior_strip is not None and optical.exterior_strip.protection is not None:
            scan = optical.exterior_strip.protection
            from .native_registered_contacts import contact_extent
            if (not self.interleaved_scene_order or self.roles.direction != 1
                    or (scan.source_id, scan.lane_id, scan.source_shape, scan.width_axis)
                    != (self.source_id, self.lane_id, self.source_shape, self.width_axis)
                    or scan.height_ids != optical.strip_rim.observation_ids
                    or scan.height != optical.strip_rim.measured_height_px
                    or scan.entry != optical.strip_entry.barrier
                    or scan.exit != contact_extent(optical.strip_end.face.contact, self.source_shape[1])
                    or len(scan.intervals) != len(self.partition.compartments)
                    or scan.exterior_indices != tuple(sorted(i for i in self.partition.compartments[0].witness_indices
                        if self.roles.original_witnesses[i][0].bottom-.5 < scan.entry.minimum))):
                raise ValueError("scanner opening changed its measured source or exterior cells")
        if self.connected_optical is not None and self.connected_optical.connected_rails is not None:
            rails = self.connected_optical.connected_rails.plan
            if ((rails.source_id, rails.lane_id, rails.width_axis) != (self.source_id, self.lane_id, self.width_axis)
                    or (rails.source_trace_length, rails.source_normal_length) != self.source_shape
                    or rails.contact_id != self.connected_optical.stock.observation_id or rails.protected_trace_windows):
                raise ValueError('source divider rails lost their original source or stock wall')
            optical = self.connected_optical
            if optical.strip_scan is not None and optical.strip_scan.protection is not None:
                scan = optical.strip_scan.protection
                if (self.signed_strip_order is None or self.roles.direction != 1
                        or (scan.source_id, scan.lane_id, scan.source_shape, scan.width_axis)
                        != (self.source_id, self.lane_id, self.source_shape, self.width_axis)
                        or scan.bands != optical.paired_strip.band_ids
                        or scan.terminals[0] != optical.paired_strip.leader_ids[1]
                        or len(scan.intervals) != len(self.partition.compartments)
                        or scan.height_ids != optical.strip_rim.observation_ids
                        or scan.height != optical.strip_rim.measured_height_px):
                    raise ValueError("ordered scan changed its physical source, measurements or ordinals")
            if ((self.connected_optical.width is not None or self.connected_optical.interior_scenes is not None
                    or self.connected_optical.terminals is not None or self.connected_optical.aperture_rim_height is not None
                    or self.connected_optical.qualified_stock_band is not None or self.connected_optical.whole_photo_coverage is not None)
                    and not self.connected_optical.raw_guards
                    or self.connected_optical.scene_apertures and not self.guarded_aperture_ready):
                raise ValueError('source divider evidence lost its original stock walls or lane')


def _signed_stock_pair(band, edges, raw, query):
    """Both flanks must be present on every registered ray of the same query."""
    # The lattice owner can be a different anchor window. Require a single
    # actual acquisition for both flanks, independent of window order.
    source_query = None
    for key, sign in ((band.left_edge_observation_id, -1), (band.right_edge_observation_id, 1)):
        edge = edges.get(key)
        if (edge is None or edge.measurement_basis not in (BoundaryEdgeMeasurementBasis.DIRECT_TRACE,
                BoundaryEdgeMeasurementBasis.DIRECT_WITH_AGGREGATE) or edge.polarity != sign
                or edge.trace_coordinates_px != query.trace_positions_px
                or len(edge.transition_ids) != len(query.trace_positions_px)):
            return False
        for identity, trace in zip(edge.transition_ids, query.trace_positions_px, strict=True):
            point = raw.get(identity)
            if (not isinstance(point, PhotoBoundaryTransition) or point.transition_id != identity
                    or not point.query_id or point.trace_coordinate_px != trace
                    or point.polarity != sign or point.peak_source is None):
                return False
            if source_query is None:
                source_query = point.query_id
            elif point.query_id != source_query:
                return False
    return True


def divider_reference_bands(plans, registered, raw_bands, maximum_gap, count):
    """Choose a measurement before sampling. A free pair alone supplies no stock color."""
    if len(plans) < count - 1:
        return None
    candidates = tuple(band for _, band in registered) if registered else raw_bands
    donors = tuple(band for band in guarded_stock_donors(_material_bands(candidates))
                   if 0 < band.gap_interval_px.minimum <= band.gap_interval_px.maximum <= maximum_gap)
    # A registered pair retains its obligation even when its donor is invalid.
    # Only an unregistered roster without a color source needs a connected read.
    return donors if registered or donors else None


def plan_divider_stock(shape, query, edges, raw, donors, work, *, minimum_width, intervals,
                       registered=()):
    # A 3-D hull needs at least four planes. The exact constant-color
    # representation uses six. The actual registration is still charged in full.
    minimum = stock_registration_bounds(shape, query, 4, intervals)
    if minimum is None:
        return None
    signed = {band.observation_id for band in donors if not registered and _signed_stock_pair(band, edges, raw, query)}
    scale = query.trace_axis_scale_px_per_mm.maximum
    regular = 0 if registered else (SPEC.local_window_px(scale) - 1) // 2
    width = SPEC.broad_material_window_px(query.boundary_axis_scale_px_per_mm.maximum)
    for band in sorted(donors, key=lambda item: item.observation_id not in signed):
        radius = SPEC.transition_gap_px(scale) if band.observation_id in signed else regular
        planned = stock_reference_sampling(shape, band, edges, raw, query.trace_positions_px, radius)
        if planned is None:
            continue
        windows = []
        for _, _, trace, first, past in planned[0]:
            length = min(width, past - first)
            center = first + (past - first - length) // 2
            windows.append((trace, center, center + length))
        # A free donor must leave room on both sides for a complete photo.
        # This restricts color sampling only. End fragments remain in the scan.
        if not registered and any(first < minimum_width or shape[0] - past < minimum_width
                                  for _, first, past in windows):
            continue
        colors = sum((past - first) * (2 * radius + 1) for _, first, past in windows)
        retained = 8192 + 32 * colors
        visits = 128 * colors + 64 * colors**2 + 8192
        temporary = retained + 65536 * colors
        if (visits + minimum[0] > work.remaining_visits
                or max(temporary, retained + minimum[1]) > work.remaining_bytes):
            continue
        if not work.reserve(NativeCompartmentStage.BARRIER_REFERENCE, visits, temporary, retain=retained):
            return None
        return band.observation_id, radius, tuple(windows)
    return None


def divider_stock_rgb(source, radius, windows):
    return np.concatenate(tuple(source[first:past, trace - radius:trace + radius + 1].reshape(-1, 3)
                                for trace, first, past in windows))


def source_divider_plans(query, shape, edges, raw, maximum_gap, *, raw_bands=(), resolutions=()):
    registered = registered_stock_pairs(raw_bands, resolutions, maximum_gap)
    supplemental = set()
    traces = query.trace_positions_px
    trace_domain = FiniteInterval(traces[0] - .5, traces[-1] + .5)
    scale = query.boundary_axis_scale_px_per_mm.maximum
    short = SPEC.transition_gap_px(scale)
    kernels = optical_compartment_kernels(query)
    by_query = {}
    for edge in edges:
        if (edge.measurement_basis not in (BoundaryEdgeMeasurementBasis.DIRECT_TRACE,
                                          BoundaryEdgeMeasurementBasis.DIRECT_WITH_AGGREGATE)
                or edge.physical_line_region is None or edge.full_direction_interval_degrees is None
                or edge.polarity not in (-1, 1)):
            continue
        regions = independent_spatial_support_count(traces, edge.trace_coordinates_px)
        if regions == SPATIAL_SUPPORT_REGION_COUNT - 1:
            supplemental.add(edge.observation_id)
        elif regions != SPATIAL_SUPPORT_REGION_COUNT:
            continue
        rays = tuple(raw.get(identity) for identity in edge.transition_ids)
        if not rays or any(ray is None for ray in rays) or len({ray.query_id for ray in rays}) != 1:
            continue
        positions = edge.full_position_interval_px
        guard = edge.position_protection_interval_px
        if guard is not None:
            positions = FiniteInterval(min(positions.minimum, guard.minimum), max(positions.maximum, guard.maximum))
        projected = native_sequence_projection(
            positions, edge.full_direction_interval_degrees, edge.reference_trace_px,
            edge.physical_line_region, trace_domain)
        by_query.setdefault((rays[0].query_id, edge.polarity), []).append((edge, projected))
    plans = []
    donors = []
    for (query_id, sign), starts in by_query.items():
        if sign != -1:
            continue
        for left, before in starts:
            for right, after in by_query.get((query_id, 1), ()):
                if not 0 < after.minimum - before.maximum <= maximum_gap:
                    continue
                first = math.ceil(before.maximum) + short
                past = math.floor(after.minimum) - short + 1
                if 0 <= first < past <= shape[0] and past - first >= 2 * short:
                    pair = left.observation_id, right.observation_id
                    if left.observation_id in supplemental or right.observation_id in supplemental:
                        if pair not in registered:
                            continue
                        donors.append((pair, registered[pair]))
                    plans.append((pair, OpticalStockCorePlan(shape, (first, past), traces, short, kernels)))
    return tuple(sorted(plans, key=lambda item: item[1].core_interval)), tuple(donors)


def match_divider_stock_runs(plans, runs, maximum_gap, local):
    """Register reads, never photo roles, in the intersection of all distinct face pairs."""
    if not plans:
        return ()
    minimum = 2 * plans[0][1].short_kernel
    bounded = tuple((a, b) for a, b in runs if minimum <= b - a <= maximum_gap)
    starts = tuple(a for a, _ in bounded)
    stops = tuple(b for _, b in bounded)
    groups = {}
    for identities, plan in plans:
        first, past = plan.core_interval
        # The measured runs are disjoint and ordered. A face pair reaching
        # two separate stock interiors cannot identify either of them.
        low = bisect_left(stops, first + minimum)
        high = bisect_right(starts, past - minimum)
        if high > low + 1:
            return ()
        if high == low + 1:
            groups.setdefault(low, []).append((identities, plan))

    # A fully contained single plan can keep its entire original read. If
    # registration is partial, measure the same local width on every wall.
    partial = any(len(group) != 1 or not (
        starts[i] <= group[0][1].core_interval[0] < group[0][1].core_interval[1] <= stops[i])
        for i, group in groups.items())
    result = []
    for i in sorted(groups):
        group = groups[i]
        plan = group[0][1]
        if partial:
            first = max(starts[i], max(item.core_interval[0] for _, item in group))
            past = min(stops[i], min(item.core_interval[1] for _, item in group))
            # Keep a full transition guard at both measured endpoints.
            if past - first < local + minimum:
                return ()
            center = first + (past - first - local) // 2
            plan = replace(plan, core_interval=(center, center + local))
        result.append((tuple(pair for pair, _ in group), plan))
    return tuple(result)


def registered_stock_attached(registered, plans, runs, stock):
    """Each supplemental pair must land on a wall. Its donor must sample that same run."""
    if not registered:
        if not stock.normal_windows:
            return False
        first = min(a for _, a, _ in stock.normal_windows)
        past = max(b for _, _, b in stock.normal_windows)
        containing = next(((a, b) for a, b in runs if a <= first < past <= b), None)
        return containing is not None and any(
            containing[0] <= plan.core_interval[0] < plan.core_interval[1] <= containing[1]
            for _, plan in plans)
    locations = {pair: plan.core_interval for pairs, plan in plans for pair in pairs}
    for pair, band in registered:
        if pair not in locations:
            return False
        if band.observation_id == stock.band_id:
            first, past = locations[pair]
            if not any(a <= first < past <= b and all(a <= low < high <= b
                       for _, low, high in stock.normal_windows) for a, b in runs):
                return False
    return any(band.observation_id == stock.band_id for _, band in registered)


def divider_stock_limits(work, plans, transverse, samples, planes):
    intervals = tuple(plan.core_interval for _, plan in plans)
    box = reserve_wall_stock_index(work, intervals, transverse, samples, planes)
    return None if box is None else stock_blue_limits(planes, box)


def divider_stock_trace_intervals(query, shape, plans, maximum_gap, *, entrance=None):
    sampling = _stock_trace_sampling(query, shape)
    if sampling is None:
        return ()
    _, step, rows = sampling
    guard = math.ceil(maximum_gap / step) + 1
    intervals = []
    for _, plan in plans:
        first, past = plan.core_interval
        low = max(0, first // step - guard)
        high = min(rows, (past + step - 1) // step + guard)
        if intervals and low <= intervals[-1][1]:
            intervals[-1] = intervals[-1][0], max(intervals[-1][1], high)
        else:
            intervals.append((low, high))
    if entrance is not None:
        intervals[0] = 0, intervals[0][1]
    return tuple(intervals)


def measure_divider_barrier(original, plan, face_pairs, planes, query, work, limits, *, verify_stock_mask=None):
    # Each stage reserves before reading. The residual full-facet work is
    # known only after screening the indexed interior of this very wall.
    held = reserve_spectral_contact_core(plan, work)
    if held is None:
        return None
    first, past = plan.core_interval
    classified, color = _observe_stock_color(original, planes, work, held, stock_limits=limits)
    if classified is None:
        return None
    if verify_stock_mask is not None:
        verify_stock_mask(original, planes, classified)
    full_stock = []
    # A registered pair needs both real exterior contacts. It may share
    # the signed bridge recheck, never the clipped raster-edge substitute.
    wall = optical_stock_wall(plan, original, classified, work, include_exact_rails=True,
                              full_stock_out=full_stock, recheck_optical_contacts=True)
    full = False
    if wall is not None:
        mask = wall.material
        anchor = wall.exact_anchor
    elif full_stock:
        mask, = full_stock
        anchor = None
        full = True
    else:
        transverse = original.shape[1]
        bounds = RasterDividerPlan(first, past, (first,) * transverse, (past,) * transverse, (), None)
        short_axis_scale = query.trace_axis_scale_px_per_mm.maximum
        short = SPEC.transition_gap_px(short_axis_scale)
        long = SPEC.local_window_px(short_axis_scale) // 2
        traces = plan.original_trace_positions
        # Same full crop, same planes, no per-ray guards. The complete
        # classification above already owns every pixel. Only the raster
        # joins and their independent connected-component pass remain.
        if (not 0 < short <= long or len(original) != past - first or len(original) <= 2 * long
                or not traces or not 0 <= traces[0] < traces[-1] < transverse
                or reserve_guarded_color_raster(work, len(original), transverse, 0, long, ()) is None):
            return None
        read = _connected_raster_stock(original, bounds, classified, traces, short, long)
        if read is None:
            return None
        mask = read.mask
        anchor = None
        sites = classified.size
        if work.reserve(NativeCompartmentStage.STOCK_OPTICAL_BRIDGE, 4096 + 320 * sites, 8192 + 72 * sites):
            connected = _complete_stock_core(plan, classified)
            rails = None if connected is None else _both_rails_reach_exterior(plan, original, connected)
            anchor = None if rails is None else rails[1]
    record = SourceDividerRead(face_pairs, plan, np.asarray(original, dtype="<u2").tobytes().hex(),
                               color, _pack(mask), wall is not None, anchor, full, () if wall is None else wall.sides)
    return record, mask


def reserve_divider_ordinal_plan(query, sequence_edges, raw, raw_bands, work, *, resolutions=()):
    pair_count = len(sequence_edges)**2
    metadata = 8192 + 128 * len(raw) + 256 * len(raw_bands) + 96 * pair_count * len(query.trace_positions_px)
    registration = 1024 * (len(raw_bands) + len(resolutions) + len(sequence_edges)) + 64 * pair_count
    registration += 32 * len(raw_bands) * len(query.trace_positions_px)
    return work.reserve(NativeCompartmentStage.STOCK_OPTICAL_PLAN, metadata + registration,
                        8192 + 256 * len(sequence_edges) + 48 * pair_count + registration)


def complete_registered_sequence(plans, registered, count):
    return (len(plans) == count - 1 and bool(registered)
            and all(left.core_interval[1] < right.core_interval[0]
                    for (_, left), (_, right) in zip(plans, plans[1:])))


def measure_divider_ordinals(field, query, occupancy, sequence_edges, all_edges, raw, raw_bands,
                            measurements, template, work, *, resolutions=(), scope_work=(0, 0), terminal_stock=None,
                            cross_traces=(), overlap_pairs=()):
    if (occupancy is None or field.source_rgb.dtype != np.uint16
            or not reserve_divider_ordinal_plan(query, sequence_edges, raw, raw_bands, work, resolutions=resolutions)):
        return None
    source = field.source_rgb if query.boundary_axis == BoundaryAxis.Y else field.source_rgb.transpose(1, 0, 2)
    if template.count == 1:
        result = measure_single_scene(source, source.shape[:2], query, occupancy, sequence_edges, raw, template,
                                      GuardedDividerEvidenceWork(work, *scope_work))
        if result is None:
            return None
        scene, partition, roles = result
        return DividerOrdinalMeasurement(field.source_id, query.lane_id, query.query_id, query.boundary_axis,
                                        source.shape[:2], None, "", (), (), partition, roles, single_scene=scene)
    traces = np.asarray(query.trace_positions_px)
    source_end_rgb = source[np.array([0, len(source) - 1])[:, None], traces]
    clipped_plan = clipped_optical_terminal_plan(source_end_rgb, source.shape[:2], query, occupancy,
                                                sequence_edges, raw, template)
    maximum_gap = template.gap_prior_px.maximum
    plans, registered = source_divider_plans(query, source.shape[:2], sequence_edges, raw, maximum_gap,
                                             raw_bands=raw_bands, resolutions=resolutions)
    if clipped_plan is not None and not complete_registered_sequence(plans, registered, template.count):
        result = measure_clipped_optical_compartments(source, source_end_rgb, clipped_plan, source.shape[:2], query,
            occupancy, sequence_edges, all_edges, raw, raw_bands, measurements, template, work)
        if result is None:
            return None
        clipped, colors, partition, roles = result
        return DividerOrdinalMeasurement(field.source_id, query.lane_id, query.query_id, query.boundary_axis,
                                        source.shape[:2], None, "", (), colors, partition, roles, clipped)
    donors = divider_reference_bands(plans, registered, raw_bands, maximum_gap, template.count)
    if donors is None:
        result = measure_connected_divider_ordinals(source, source.shape[:2], query, occupancy,
            sequence_edges, raw, measurements, template, work, all_edges=all_edges, bands=raw_bands,
            resolutions=resolutions, scope_work=scope_work, terminal_stock=terminal_stock, cross_traces=cross_traces)
        if result is None:
            return None
        optical, colors, partition, roles = result
        return DividerOrdinalMeasurement(field.source_id, query.lane_id, query.query_id, query.boundary_axis,
            source.shape[:2], None, "", (), colors, partition, roles, connected_optical=optical)
    requests = missing_stock_windows(query, source.shape[:2], sequence_edges, raw, raw_bands, resolutions,
                                     plans, maximum_gap)
    extra = () if registered else unbound_stock_windows(query, source.shape[:2], all_edges, raw, raw_bands,
        resolutions, plans + requests, maximum_gap, work)
    requests += tuple((item.pair, item.plan) for item in extra)
    entrance = entrance_plan(plans, raw_bands, resolutions, all_edges, maximum_gap)
    intervals = divider_stock_trace_intervals(query, source.shape[:2], plans, maximum_gap, entrance=entrance)
    if not intervals:
        return None
    if requests:
        intervals = ((0, _stock_trace_sampling(query, source.shape[:2])[2]),)
    stock = plan_divider_stock(source.shape[:2], query, all_edges, raw, donors, work,
                               minimum_width=template.frame_width_px.minimum, intervals=intervals, registered=registered)
    if stock is None:
        return None
    donor, radius, windows = stock
    rgb = divider_stock_rgb(source, radius, windows)
    hull = paired_stock_color_planes(rgb.astype(float))
    if not hull:
        return None
    reference = DividerStockReference(donor, radius, windows, np.asarray(rgb, dtype="<u2").tobytes().hex(), hull)
    short = SPEC.transition_gap_px(query.boundary_axis_scale_px_per_mm.maximum)
    registration = _stock_interval_registration(source, query, reference, work, minimum_length=2 * short,
                                                row_intervals=intervals)
    if registration is None:
        return None
    runs, medians = registration
    plans = register_strip_windows(query, source.shape[:2], template, medians, plans, requests, work)
    local = SPEC.local_window_px(query.boundary_axis_scale_px_per_mm.maximum)
    plans = match_divider_stock_runs(plans, runs, maximum_gap, local)
    contact = entrance_contact(entrance, query, runs, medians, intervals, plans, template, work)
    if contact is not None:
        plans = plans[1:]
    if (len(plans) != template.count - 1
            or requests and not shared_width_possible(plans, template)
            or not registered_stock_attached(registered, plans, runs, reference)
            or any(a[1].core_interval[1] >= b[1].core_interval[0] for a, b in zip(plans, plans[1:]))):
        return None
    planes = np.asarray(reference.planes)
    limits = divider_stock_limits(work, plans, source.shape[1], rgb, planes)
    masks, records = [], []
    for identities, plan in plans:
        first, past = plan.core_interval
        read = measure_divider_barrier(source[first:past], plan, identities, planes, query, work, limits)
        if read is None:
            return None
        record, mask = read
        records.append(record)
        masks.append((first, mask))
    if not unbound_stock_confirmed(extra, records):
        return None
    scene_read = measure_partition_scene_inventory(
        source, source.shape[:2], tuple(masks), occupancy, query, planes, template, work)
    if scene_read is None:
        return None
    scenes, cells, partition = scene_read
    if not entrance_confirmed(contact, records, cells, partition):
        return None
    witnesses = tuple((box, region) for box, region, _ in cells)
    positions = guarded_direct_positions(sequence_edges, measurements)
    if not reserve_guarded_ordinal_membership(work, cells, positions):
        return None
    roles = NativeOrdinalRoleEvidence(template.direction, partition.compartments, witnesses,
        tuple(identity for _, _, identity in cells), positions, allow_scene_role_refutation=False)
    terminal_reads, witnesses = measure_divider_terminal_scenes(source, source.shape[:2], query, sequence_edges,
        raw, roles, occupancy, scenes.geometry, maximum_gap, rgb, GuardedDividerEvidenceWork(work, *scope_work),
        terminal_stock=terminal_stock)
    roles = replace(roles, verified_terminal_scenes=witnesses, require_all_terminal_regions=bool(witnesses))
    exclusions = measure_overlap_exclusions(overlap_pairs, sequence_edges, records, roles, query, source.shape[1],
                                            GuardedDividerEvidenceWork(work, *scope_work))
    roles = replace(roles, overlap_partner_exclusions=exclusions)
    faces, roles = measure_stock_faces(source, records, registered, all_edges, raw, roles, query,
                                       GuardedDividerEvidenceWork(work, *scope_work), unbound=extra)
    divider_scenes, roles = measure_divider_scene_pairs(source, query, occupancy, scenes, records, masks,
        raw_bands, all_edges, raw, planes, maximum_gap, roles, GuardedDividerEvidenceWork(work, *scope_work))
    separated, roles = measure_separated_partition(source, source.shape[:2], query, occupancy, scenes,
        records, reference, template, sequence_edges, raw, roles, GuardedDividerEvidenceWork(work, *scope_work),
        stripe_medians=medians, masks=masks, measurements=measurements, cross_traces=cross_traces, limits=limits)
    strip = measure_registered_strip(source, source.shape[:2], query, occupancy, scenes, records, reference,
        template, roles, terminal_reads, cross_traces, GuardedDividerEvidenceWork(work, *scope_work),
        intervals=intervals, medians=medians, edges=sequence_edges)
    return DividerOrdinalMeasurement(field.source_id, query.lane_id, query.query_id, query.boundary_axis,
                                    source.shape[:2], reference, medians, tuple(records), (), partition, roles,
                                    paired_scenes=scenes, terminal_scenes=terminal_reads, stock_faces=faces,
                                    divider_scenes=divider_scenes, separated_scenes=separated, registered_strip=strip)
