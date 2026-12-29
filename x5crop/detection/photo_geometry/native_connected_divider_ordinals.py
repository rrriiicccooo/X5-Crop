"""Verify divider order from original stock and connected scan rails."""

from dataclasses import dataclass, replace
import functools
import math

import numpy as np

from ...domain import ObservationId
from .model import (
    BoundaryEvidenceState, MINIMUM_INDEPENDENT_SUPPORT_REGIONS, NATIVE_CODE,
    PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC, SPATIAL_SUPPORT_REGION_COUNT,
)
from .native_aperture_raster import (
    _material_bands, _scene_candidate_cells, _scene_cells, reserve_scene_color_reads,
    reserve_scene_inventory, stock_reference_sampling,
)
from .native_aperture_rim import NativeRimHeightRead, measure_native_rim_height
from .native_clipped_optical_ordinals import _bounded_partition, _read_rgb, _rgb_bytes
from .native_scan_end import measure_scan_end, scan_end_cores
from .native_scan_end_model import ScanEndRead
from .native_compartment_work import NativeCompartmentStage
from .native_connected_optical_terminals import ConnectedOpticalTerminalRead, measure_connected_optical_terminals
from .native_connected_partition_scenes import (
    ConnectedPartitionSceneRead, complete_scene_sides, measure_connected_partition_scenes,
)
from .native_contact_separator import (
    _observe_stock_color, reserve_spectral_contact_core, spectral_contact_core_preflight,
)
from .native_contact_separator_model import NativeContactExteriorAnchor
from .native_cross_stock import measure_cross_stock
from .native_divider_review import DividerSceneBounds, divider_scene_bounds
from .native_divider_stock_face import DividerStockFaceRead, measure_interior_stock_faces
from .native_film_material import _strict_interior_windows, paired_stock_color_planes
from .native_guarded_divider_band import GuardedStockBandRead, measure_guarded_stock_band, plan_guarded_stock_band
from .native_guarded_divider_scenes import GuardedDividerSceneRead, measure_guarded_divider_scenes
from .native_guarded_divider_width import (
    GuardedDividerWidthRead, measure_guarded_divider_width, plan_guarded_divider_width,
)
from .native_guarded_raster_height import GuardedRasterHeightRead
from .native_guarded_optical_coverage import GuardedOpticalCoverage, measure_guarded_optical_coverage
from .native_guarded_scene_aperture import GuardedSceneApertureRead, measure_guarded_scene_apertures
from .native_literal_stock import LiteralStockCoverage, measure_literal_coverage, plan_literal_leader
from .native_material_compartments import observe_material_partition
from .native_optical_compartments import (
    OpticalStockCorePlan, optical_compartment_kernels, optical_compartment_rail_connections,
    optical_compartment_rail_plan, optical_stock_core_plans, optical_stock_wall, reserve_optical_compartment_rails,
)
from .native_optical_exterior import _signed_cuts, replay_optical_signed_cuts
from .native_ordinal_role_evidence import NativeOrdinalRoleEvidence
from .native_partition_width import measure_partition_width
from .native_stripe_face import StripeFace, measure_stripe_partition
from .native_strip_departure import StripDepartureRead, measure_strip_departures
from .native_exterior_strip import ExteriorStripRead, measure_exterior_strip
from .native_strip_rim import measure_strip_rim
from .native_strip_end import StripEndRead, StripEntryRead, measure_strip_end, measure_strip_entry
from .native_strip_scan import StripScanRead, measure_strip_scan
from .native_first_strip_scene import FirstStripScene, measure_first_strip_scene
from .template_strip_end import NestedStripEnd, register_nested_ends
from .native_stripe_width import StripeWidthRead
from .native_paired_partition_texture import PairedPartitionTexture, measure_paired_partition_texture
from .native_projected_head import measure_projected_head
from .native_projected_scan import ProjectedScanRead, measure_projected_scan
from .native_paired_roles import paired_scanner_boundaries, paired_scene_parents
from .native_interior_order import InteriorOrderRead, interior_probe_plan, measure_interior_order
from .native_neighboring_stock import NeighboringStockRead, measure_neighboring_stock, neighboring_stock_plan
from .native_profile_stock import ProfileStockRead, measure_profile_stock
from .native_tapered_stock import TaperedStockRead, measure_tapered_gap, measure_tapered_stock
from .native_closing_stock import paired_reference
from .native_paired_strip import (
    PairedStripRead, complete_paired_strip, measure_paired_interiors, measure_terminal_ribbons,
)
from .native_partition_scene_inventory import NativePartitionSceneRead, measure_partition_scene_inventory
from .native_raster_guarded_partition import (
    _ordered_guards, _original_pairs, _raw_aliases, guarded_direct_positions, guarded_planning_bounds,
    guarded_stock_donors, reserve_guarded_ordinal_membership,
)
from .native_raster_raw_guards import RawDividerGuard, plan_raw_divider_guards
from .native_raster_divider_contact import RasterDividerContact, RasterDividerWall, coherent_raster_contacts
from .native_raster_local_face import RasterLocalFaceRead, measure_raster_local_faces
from .native_raster_stock_extension import RegisteredStockPair, plan_stock_pairs
from .native_raster_strip_texture import RasterStripTexture, measure_raster_strip_texture
from .native_scoped_optical_coverage import ConnectedOpticalRails
from .native_separator_face_extension import _original_face
from .native_signed_stripe_plan import signed_stripe_plan
from .native_stock_partition import (
    _stock_interval_registration, _stock_trace_sampling, intersect_stock_stripes, reserve_stock_interval_registration,
    stock_candidate_runs, stock_divider_core_interval,
)
from .native_terminal_partition_coverage import TerminalPartitionCoverage, measure_terminal_coverage
from .native_terminal_strip_texture import TerminalStripTexture, measure_terminal_strip_texture
from .native_regional_stripe import RegionalStripeFace, regional_stripe_faces
from .native_short_end import ShortEndRead
from .native_interior_pair import InteriorPairRead, measure_interior_pair
from .native_transverse_strip import (
    InterleavedShoulderRead, TransverseShoulder, interleaved_shoulders, transverse_plan,
)
from .native_sustained_stock import (
    SustainedStockRead, measure_sustained_stock, stripe_workspace, sustained_stock_plan,
)
from .native_scan_rail_height import ScanRailHeightRead, measure_scan_rails
from .native_strip_registration import (
    paired_stock_cores, paired_stock_origins, transverse_stock_contrast, transverse_stock_origins,
)
from .observation_types import BoundaryEdgeMeasurementBasis, SeparatorBandMeasurementBasis, SeparatorMaterialPolarity


@dataclass(frozen=True, slots=True)
class DividerOpticalStockRead:
    observation_id: ObservationId
    normal_windows: tuple[tuple[int, int, int], ...]
    original_rgb_hex: str
    planes: tuple[tuple[float, ...], ...]


@dataclass(frozen=True, slots=True)
class ConnectedDividerOrdinalRead:
    stock: DividerOpticalStockRead
    stripe_medians_hex: str
    divider_rgb_hex: tuple[str, ...]
    optical_median_blocks: tuple[tuple[str, ...], tuple[str, ...]]
    connected_rails: ConnectedOpticalRails | None
    raw_guards: tuple[RawDividerGuard, ...] = ()
    width: GuardedDividerWidthRead | None = None
    interior_scenes: GuardedDividerSceneRead | None = None
    terminals: ConnectedOpticalTerminalRead | None = None
    aperture_rim_height: NativeRimHeightRead | None = None
    qualified_stock_band: GuardedStockBandRead | None = None
    whole_photo_coverage: GuardedOpticalCoverage | None = None
    scene_apertures: tuple[GuardedSceneApertureRead, ...] = ()
    bounded_scene_read: NativePartitionSceneRead | None = None
    ordered_literal_origins: tuple[ObservationId, ...] = ()
    exact_exterior_anchors: tuple[NativeContactExteriorAnchor, ...] = ()
    terminal_width: GuardedDividerWidthRead | None = None
    terminal_height: GuardedRasterHeightRead | None = None
    raster_contacts: tuple[RasterDividerContact, ...] = ()
    paired_origins: tuple[ObservationId, ...] = ()
    paired_strip: PairedStripRead | None = None
    raster_local_faces: tuple[RasterLocalFaceRead, ...] = ()
    raster_stock_pairs: tuple[RegisteredStockPair, ...] = ()
    interior_stock_faces: tuple[DividerStockFaceRead, ...] = ()
    terminal_coverage: TerminalPartitionCoverage | None = None
    paired_texture: PairedPartitionTexture | None = None
    scene_bounds: tuple[DividerSceneBounds, ...] = ()
    terminal_strip_spans: tuple[tuple[int, int], ...] = ()
    literal_coverage: LiteralStockCoverage | None = None
    partition_scenes: ConnectedPartitionSceneRead | None = None
    scan_end: ScanEndRead | None = None
    raster_texture: RasterStripTexture | None = None
    stripe_faces: tuple[StripeFace, ...] = ()
    stripe_width: StripeWidthRead | None = None
    terminal_texture: TerminalStripTexture | None = None
    regional_faces: tuple[RegionalStripeFace, ...] = ()
    short_end: ShortEndRead | None = None
    sustained_stock: SustainedStockRead | None = None
    interior_pair: InteriorPairRead | None = None
    transverse_shoulders: tuple[TransverseShoulder, ...] = ()
    interleaved: InterleavedShoulderRead | None = None
    strip_departures: StripDepartureRead | None = None
    strip_rim: NativeRimHeightRead | None = None
    first_strip_scene: FirstStripScene | None = None
    nested_ends: tuple[NestedStripEnd, ...] = ()
    strip_scan: StripScanRead | None = None
    strip_end: StripEndRead | None = None
    strip_entry: StripEntryRead | None = None
    exterior_strip: ExteriorStripRead | None = None
    neighboring_stock: NeighboringStockRead | None = None
    tapered_stock: TaperedStockRead | None = None
    profile_stock: ProfileStockRead | None = None
    projected_scan: ProjectedScanRead | None = None
    interior_order: InteriorOrderRead | None = None
    scan_rail_height: ScanRailHeightRead | None = None

    @property
    def interleaved_chains(self):
        texture = self.paired_texture
        if self.interleaved is None or texture is None:
            return ()
        return tuple(tuple(texture.confirmed[i] for i in row) for row in texture.strip_chain_sites)

    @property
    def projected_end_chains(self):
        texture = self.paired_texture
        return () if texture is None or texture.projected_ends is None else texture.projected_ends.chains

    def __post_init__(self):
        closing = None if self.tapered_stock is None else self.tapered_stock.gap.closing
        if self.interior_order is not None and (len(self.ordered_literal_origins) < 2 or not self.bounded_scene_read
                or self.paired_origins or self.raster_contacts or self.exact_exterior_anchors
                or self.paired_texture or self.projected_scan or self.width or self.interior_pair or self.terminal_coverage
                or len(self.divider_rgb_hex) != len(self.interior_order.plan.cores)
                or self.tapered_stock or self.literal_coverage or self.sustained_stock or self.terminal_width
                or self.terminal_height or self.profile_stock or self.neighboring_stock):
            raise ValueError("an unobserved interior slot cannot supply a terminal, height or width")
        if self.projected_scan is not None:
            texture = self.paired_texture
            scan = self.projected_scan.protection
            if (texture is None or texture.projected_band is None or texture.projected_band.head is None
                    or not texture.projected_band.head.cut_indices or texture.connected_scene is None
                    or not texture.connected_scene.sites or not texture.connected_scene.high
                    or texture.projected_width is None or texture.projected_width.evidence is None
                    or scan is not None and (scan.cut_indices != texture.projected_band.head.cut_indices
                        or scan.height != texture.projected_height.measured_height_px
                        or scan.height_ids != texture.projected_height.observation_ids
                        or scan.measured != texture.projected_width.evidence
                        or scan.scanner_edge != texture.projected_ends.exterior_id)):
                raise ValueError("terminal scan lost the original leading cut, end detail, or dimensions")
        if closing is not None and (len(self.paired_origins) < 2
                or len(set(self.paired_origins)) != len(self.paired_origins)
                or set(self.paired_origins) != {k for k in closing.reference.band_ids if k is not None}
                or self.stock.normal_windows != closing.reference.windows[
                    closing.reference.band_ids.index(self.paired_origins[0])]):
            raise ValueError("partial separation lost a paired stock sample")
        if self.tapered_stock is not None and (
                (closing is None and len(self.ordered_literal_origins) < 2) or self.bounded_scene_read is None
                or len(self.tapered_stock.gap.cores) != len(self.divider_rgb_hex)
                or self.neighboring_stock is not None or self.raster_contacts or self.exact_exterior_anchors
                or self.paired_strip is not None or self.literal_coverage is not None or self.sustained_stock is not None
                or self.terminal_width is not None or self.terminal_height is not None):
            raise ValueError("partial interfaces cannot replace a complete optical wall")
        if self.neighboring_stock is not None and (
                self.paired_origins != (self.stock.observation_id,) or self.bounded_scene_read is None
                or self.raster_contacts or self.interleaved is not None or self.sustained_stock is not None
                or self.paired_strip is not None or len(self.neighboring_stock.plan.selected) != len(self.divider_rgb_hex)):
            raise ValueError("neighboring stock requires a single donor and the complete optical partition")
        if self.exterior_strip is not None and (self.strip_entry is None or self.strip_entry.barrier is None
                or self.strip_end is None or self.strip_end.face is None or self.strip_scan is not None
                or self.interleaved is None or len(self.interleaved_chains) != 2):
            raise ValueError("scanner opening requires both original terminals and scene chains")
        if (self.strip_end is not None or self.strip_entry is not None) and (
                self.interleaved is None or self.strip_departures is None or self.paired_texture is None
                or not self.paired_texture.strip_chain_sites or self.strip_rim is None
                or self.strip_rim.measured_height_px is None or self.strip_end is not None and self.strip_end.face is not None
                and self.strip_end.face.role_index != 2*len(self.divider_rgb_hex)+1):
            raise ValueError("strip end requires its own scene order, measured height and last wall")
        if self.strip_scan is not None and (
                self.paired_strip is None or self.paired_texture is None or len(self.paired_texture.strip_chains) != 2
                or self.strip_rim is None or self.strip_rim.measured_height_px is None or self.interleaved is not None):
            raise ValueError("strip scan requires the original paired walls, ordered chains and measured height")
        if self.nested_ends and (self.paired_strip is None or self.paired_texture is None
                or len(self.paired_texture.strip_chains) != 2
                or tuple(a.ordinal for a in self.nested_ends) != tuple(sorted({a.ordinal for a in self.nested_ends}))
                or any(a.ordinal >= len(self.paired_strip.band_ids) or self.paired_strip.band_ids[a.ordinal-1] != a.band_id
                       for a in self.nested_ends)):
            raise ValueError("registered nested endings require the original strip and ordered walls")
        if self.first_strip_scene is not None and (
                self.paired_strip is None or self.paired_texture is None or len(self.paired_texture.strip_chains) != 2
                or self.paired_strip.band_ids[0] != self.first_strip_scene.band_id):
            raise ValueError("first scene requires its two original chains and first physical wall")
        if self.strip_rim is not None and (
                self.paired_strip is None and self.interleaved is None
                or self.paired_texture is None or not self.paired_texture.strip_chains
                or any(not 1 < item.physical_ordinal <= len(self.divider_rgb_hex) for item in self.strip_rim.attempts)
                or self.aperture_rim_height is not None or self.terminal_height is not None):
            raise ValueError("ordered strip height needs two separate chains and an enclosed photo")
        if self.strip_departures is not None and (
                self.paired_strip is None and self.interleaved is None
                or self.strip_departures.bindings and self.interleaved is None
                or self.paired_texture is None or not self.paired_texture.strip_chains
                or any(f.role_index > 2*len(self.divider_rgb_hex) for f in self.strip_departures.faces)):
            raise ValueError("strip departures need both complete photo chains and their original walls")
        if self.interleaved is not None and (
                self.paired_origins != (self.stock.observation_id,) or self.ordered_literal_origins
                or self.sustained_stock is not None or self.paired_strip is not None or self.raster_contacts
                or self.bounded_scene_read is None or len(self.divider_rgb_hex) < 2
                or self.paired_texture is not None and (self.paired_texture.ends or self.paired_texture.links
                    or self.paired_texture.terminal_reads or self.paired_texture.chain_length
                    or not self.paired_texture.strip_chains and any(
                        not 1 < ray.ordinal <= len(self.divider_rgb_hex) for ray in self.paired_texture.confirmed))):
            raise ValueError("midpoint shoulders need a single donor and every original optical wall")
        if self.paired_texture is not None and self.paired_texture.strip_samples:
            if self.paired_strip is None and self.interleaved is None:
                raise ValueError("ordered strip requires its signed divider read")
            excluded = set() if self.paired_strip is None else {link.parent for link in self.paired_strip.ribbons}
            if (bool(self.paired_texture.strip_chain_sites) != bool(self.interleaved and self.paired_texture.strip_chains)
                    or any(len(row) != len(self.divider_rgb_hex)+1 for row in self.paired_texture.strip_chains)
                    or any(r.scene_parent_id in excluded for r in self.paired_texture.confirmed)):
                raise ValueError("ordered strip cannot count ribbon continuations as texture")
        if self.paired_strip is not None and (self.raster_contacts or self.bounded_scene_read is None
                or self.paired_texture is not None and (self.paired_texture.ends or self.paired_texture.links
                    or not self.paired_texture.strip_chains and any(
                        not 1 < ray.ordinal <= len(self.divider_rgb_hex) for ray in self.paired_texture.confirmed))
                or self.terminal_width is not None or self.exact_exterior_anchors
                or self.literal_coverage is not None or self.terminal_strip_spans or self.transverse_shoulders
                or not self.paired_origins or self.stock.normal_windows != self.paired_strip.windows[
                    self.paired_strip.band_ids.index(self.stock.observation_id)]
                or len(self.divider_rgb_hex) != len(self.paired_strip.cores)
                or len(self.paired_origins) != sum(bool(w) for w in self.paired_strip.windows)
                or set(self.paired_origins) != {bid for bid, windows in
                    zip(self.paired_strip.band_ids, self.paired_strip.windows, strict=True) if windows}):
            raise ValueError("ordered pairs lost their original supply windows or optical contacts")
        if self.interior_pair is not None and (self.sustained_stock is None
                or self.interior_pair.first_ordinal >= len(self.divider_rgb_hex)):
            raise ValueError("interior pair lost its enclosing optical walls")
        if self.transverse_shoulders and (
                self.sustained_stock is None or self.ordered_literal_origins
                or self.paired_origins != (self.stock.observation_id,) or self.paired_texture is not None
                or len(self.transverse_shoulders) < 2*SPATIAL_SUPPORT_REGION_COUNT
                or len({s.trace for s in self.transverse_shoulders}) != len(self.transverse_shoulders)):
            raise ValueError("transverse strip requires a unique original donor and complete scene chains")
        if self.interior_pair is not None and (
                bool(self.transverse_shoulders) != (self.interior_pair.transverse is not None)):
            raise ValueError("interior contacts changed their original stock measurement")
        if self.sustained_stock is not None and (
                (not self.transverse_shoulders and len(self.ordered_literal_origins) != 1)
                or self.bounded_scene_read is None
                or len(self.divider_rgb_hex) != len(self.sustained_stock.cores)
                or self.raster_contacts or self.exact_exterior_anchors or self.connected_rails is not None
                or self.width is not None or self.terminal_width is not None or self.terminal_height is not None
                or self.literal_coverage is not None or self.interior_stock_faces or self.raw_guards
                or bool(self.paired_origins) != bool(self.transverse_shoulders)
                or self.terminal_strip_spans or self.raster_local_faces):
            raise ValueError("sustained stock requires one registered origin and independent optical walls")
        if self.terminal_texture is not None and (
                not self.terminal_strip_spans or self.paired_texture is not None
                or self.raster_texture is not None or self.bounded_scene_read is None
                or self.terminal_texture.chain and len(self.terminal_texture.chain) != len(self.divider_rgb_hex)+1):
            raise ValueError("short terminal scenes lost their complete optical strip")
        if (self.regional_faces or self.short_end is not None) and (self.terminal_texture is None or not self.terminal_texture.chain
                or self.stripe_faces or len({r.face.edge_id for r in self.regional_faces}) != len(self.regional_faces)
                or len({r.face.role_index for r in self.regional_faces}) != len(self.regional_faces)):
            raise ValueError('regional stripe lost the complete short-end partition')
        if self.stripe_faces and (self.paired_texture is None or not self.paired_texture.regional_chains
                or len({f.edge_id for f in self.stripe_faces}) != len(self.stripe_faces)
                or len({f.role_index for f in self.stripe_faces}) != len(self.stripe_faces)):
            raise ValueError('signed stripe faces lost the complete ordered texture partition')
        if self.stripe_width is not None:
            ends = [f.edge_id for f in self.stripe_faces if f.divider_ordinal == 2 and f.stock_after]
            if (len(ends) != 1 or self.stripe_width.evidence is not None and self.stripe_width.edge_ids[-1] != ends[0]
                    or self.paired_texture is None or not any(
                        r.ordinal == 1 and r.scene_parent_id == self.stripe_width.scene_parent and r.separate_from_stock
                        for r in self.paired_texture.confirmed)):
                raise ValueError('independent widths lost their original scene or registered interior face')
        if self.raster_texture is not None and (self.paired_texture is not None
                or len(self.raster_contacts) != len(self.divider_rgb_hex)
                or (self.raster_texture.signed_plan is None) != any(wall.clipped for wall in self.raster_contacts)
                or any(wall.narrow_exterior or wall.second_exterior_depths for wall in self.raster_contacts)):
            raise ValueError('strip texture needs the original one-sided raster contacts')
        if self.raster_texture is not None and self.raster_texture.signed_plan is not None:
            plan = self.raster_texture.signed_plan
            registered = {t for t, _, _ in self.stock.normal_windows}
            extra = {row.selected_id for row in self.raster_texture.neighborhoods if row.selected is not None}
            if (not self.raster_texture.scene_parents or len(self.ordered_literal_origins) < 2
                    or any(r.trace not in registered and r.scene_parent_id not in extra
                           for r in self.raster_texture.confirmed)
                    or len(plan.probes) != len(self.raster_contacts)
                    or not set(self.ordered_literal_origins) <= {k for row in plan.signed_parents for k in row}):
                raise ValueError('signed stock probes require all native donors and every verified scene')
        if self.scan_end is not None and (self.partition_scenes is None or not self.scan_end.leader_rgb_hex
                or len(self.scan_end.faces.stock_cores) != 1 + len(self.divider_rgb_hex)):
            raise ValueError('scan sequence needs the original leader and all stock walls')
        if self.partition_scenes is not None and (
                self.connected_rails is None or self.raw_guards or len(self.divider_rgb_hex) < 2):
            raise ValueError('partition scenes require the original unguarded optical wall sequence')
        if self.literal_coverage is not None and (
                len(self.ordered_literal_origins) != 1 or self.raster_contacts
                or len(self.literal_coverage.divider_intervals) != len(self.divider_rgb_hex)):
            raise ValueError('leader coverage requires one independent donor and the complete optical sequence')
        if self.terminal_strip_spans and (
                self.ordered_literal_origins or self.paired_origins or self.raster_contacts
                or len(self.terminal_strip_spans) < 2
                or any(a[1] >= b[0] for a, b in zip(self.terminal_strip_spans, self.terminal_strip_spans[1:]))
                or len(self.terminal_strip_spans) != len(self.divider_rgb_hex)
                or len(self.exact_exterior_anchors) != len(self.divider_rgb_hex)
                or len({a.exterior_rgb for a in self.exact_exterior_anchors}) != 1
                or any(not first <= anchor.trace_px < past for (first, past), anchor in
                       zip(self.terminal_strip_spans, self.exact_exterior_anchors, strict=True))):
            raise ValueError('terminal dividers need a common exact scan exterior and every original anchor')
        if self.scene_bounds and (self.connected_rails is None
                or len(self.scene_bounds) != len(self.divider_rgb_hex) + 1):
            raise ValueError('scene bounds lost their complete connected scan rails')
        if self.paired_texture is not None and (
                not self.paired_origins or self.bounded_scene_read is None or self.raster_contacts
                or self.paired_texture.chain_length and (
                    self.paired_texture.chain_length != len(self.divider_rgb_hex) + 1
                    or self.bounded_scene_read.geometry.unassigned or self.bounded_scene_read.shared_wall_cells)
                or any(not 1 <= ray.ordinal <= len(self.divider_rgb_hex)+1 for ray in self.paired_texture.confirmed)):
            raise ValueError('paired texture lost its measured optical stock partition')
        if self.terminal_coverage is not None and (
                self.terminal_height is None or self.terminal_height.measured_height_px is None
                or len(self.exact_exterior_anchors) != len(self.divider_rgb_hex)
                or len(self.terminal_coverage.masks) != len(self.divider_rgb_hex) + 1
                or self.terminal_coverage.intervals and len(self.terminal_coverage.intervals) != len(self.terminal_coverage.masks)):
            raise ValueError('terminal coverage requires the complete measured source partition')
        if self.interior_stock_faces and (len(self.exact_exterior_anchors) != len(self.divider_rgb_hex)
                or self.terminal_width is None or self.terminal_width.evidence is None):
            raise ValueError('interior stock faces require independent end frames and all physical walls')
        if self.raster_local_faces and len(self.raster_contacts) != len(self.divider_rgb_hex):
            raise ValueError('local faces need the complete raster wall sequence')
        if self.raster_stock_pairs and (len(self.raster_contacts) != len(self.divider_rgb_hex)
                or len(self.ordered_literal_origins) < 2
                or any(not 0 <= e.index < len(self.raster_contacts) or self.raster_contacts[e.index].clipped
                       or self.raster_contacts[e.index].narrow_exterior for e in self.raster_stock_pairs)):
            raise ValueError('extended walls need the original direct partition and unclipped contacts')
        if self.raster_contacts and (self.bounded_scene_read is None
                or not coherent_raster_contacts(self.raster_contacts)):
            raise ValueError('raster contacts need independent walls in the same measured partition')
        if self.terminal_height is not None and (self.terminal_width is None or self.terminal_width.evidence is None):
            raise ValueError('terminal height needs independent measured end photos')
        if self.terminal_width is not None and self.bounded_scene_read is None:
            raise ValueError('terminal width needs an independent bounded stock partition')
        if self.profile_stock is not None and (
                self.ordered_literal_origins or self.paired_origins or self.terminal_strip_spans or self.raster_contacts
                or len(self.profile_stock.bands) != len(self.divider_rgb_hex)
                or self.profile_stock.seed.edge_id != self.stock.observation_id):
            raise ValueError("the full profile must retain its own sample and every optical wall")
        origins = self.ordered_literal_origins or self.paired_origins or (
            (self.stock.observation_id,) if self.terminal_strip_spans or self.profile_stock is not None else ())
        if ((self.connected_rails is None) != (self.bounded_scene_read is not None)
                or self.ordered_literal_origins and self.paired_origins
                or bool(origins) != (self.bounded_scene_read is not None)
                or origins and origins[0] != self.stock.observation_id):
            raise ValueError('source stock walls lost their native scene or optical rail proof')
        if self.bounded_scene_read is not None and (any(self.optical_median_blocks) or self.raw_guards
                or self.width is not None or self.interior_scenes is not None or self.terminals is not None
                or self.aperture_rim_height is not None or self.qualified_stock_band is not None
                or self.whole_photo_coverage is not None or self.scene_apertures):
            raise ValueError('original stock-wall ordinals cannot confer optical protection')
        if self.exact_exterior_anchors and (self.bounded_scene_read is None
                or tuple(anchor.trace_px for anchor in self.exact_exterior_anchors)
                != tuple(sorted({anchor.trace_px for anchor in self.exact_exterior_anchors}))):
            raise ValueError('stock-wall exterior anchors lost their original wall order')


@dataclass(frozen=True, slots=True)
class GuardedDividerEvidenceWork:
    parent: object
    scope_visits: int
    scope_temporary_bytes: int

    @property
    def exhausted(self):
        return self.parent.exhausted

    @property
    def source_id(self):
        return self.parent.source_id

    @property
    def remaining_visits(self):
        return max(0, self.parent.remaining_visits - self.scope_visits)

    @property
    def remaining_bytes(self):
        return max(0, self.parent.remaining_bytes - self.scope_temporary_bytes)

    def reserve(self, stage, visits, temporary, *, retain=0):
        # Optional source evidence must leave the existing ordinal scan paid.
        return (visits <= self.remaining_visits and temporary <= self.remaining_bytes
                and self.parent.reserve(stage, visits, temporary, retain=retain))


def _stock_faces(shape, query, edges, raw, width, local):
    # Start from the signed original transitions. No candidate's ordinal or
    # proposed photo edge tells this measurement where the film material is.
    results = []
    for edge in edges:
        position = edge.effective_full_position_interval_px
        if (edge.measurement_basis not in (BoundaryEdgeMeasurementBasis.DIRECT_TRACE,
                                          BoundaryEdgeMeasurementBasis.DIRECT_WITH_AGGREGATE)
                or edge.physical_line_region is None or edge.polarity not in (-1, 1)
                or edge.trace_coordinates_px != query.trace_positions_px
                or position.minimum < width or position.maximum > shape[0] - width):
            continue
        face = _original_face(edge, raw)
        if face is None:
            continue
        windows = []
        for ray in face.rays:
            if face.polarity == 1:
                past = math.floor(ray.position_px.minimum) - 2 * local
                first = past - local
            else:
                first = math.ceil(ray.position_px.maximum) + 2 * local
                past = first + local
            if not 0 <= first < past <= shape[0] or not 0 <= ray.trace_px < shape[1]:
                break
            windows.append((ray.trace_px, first, past))
        results.append((face, tuple(windows) if len(windows) == len(face.rays) else ()))
    return tuple(results)


def _inside_registered_stock(shape, face, windows, bands, edges, raw):
    """A one-face reference cannot cross any of its measured opposite faces."""
    planned = {trace: (first, past) for trace, first, past in windows}
    sources = {ray.trace_px: ray.transition_id for ray in face.rays}
    if (not bands or len(planned) != len(windows) or len(sources) != len(face.rays)
            or planned.keys() != sources.keys()):
        return False
    for band in bands:
        left = band.left_edge_observation_id == face.observation_id
        if face.polarity != (-1 if left else 1) or not left and band.right_edge_observation_id != face.observation_id:
            return False
        # The opposite face may cover only part of the strip. Require every
        # registered pair, without promoting unpaired rays to measured gaps.
        cores = _strict_interior_windows(shape, band, edges, raw, 0)
        if (not cores or len(cores) * 2 != len(band.transition_ids)
                or {key for a, b, *_ in cores for key in (a, b)} != set(band.transition_ids)):
            return False
        for a, b, trace, low, high in cores:
            if sources.get(trace) != (a if left else b):
                return False
            start, end = planned[trace]
            before, after = raw[a], raw[b]
            # The signed donor was checked by _original_face. Even a
            # mixed-polarity peer limits where we can sample; it cannot
            # lend positive polarity or material authority to the seed.
            if (not before.query_id or before.query_id != after.query_id
                    or (before if left else after).polarity != face.polarity
                    or not low <= start < end <= high):
                return False
    return True


def _ordered_literal_stock_origins(origins, bands, edges, maximum_gap, shape, raw, work):
    """Plan one fixed native read from the registered inside of an observed stock band."""
    if len(origins) < 2:
        return ()
    registered = tuple(band for band in bands if (
        band.measurement_basis == SeparatorBandMeasurementBasis.DIRECT_TRACE
        and band.evidence_state == BoundaryEvidenceState.SUPPORT
        and band.material_polarity == SeparatorMaterialPolarity.DARK
        and band.material_support_region_count >= MINIMUM_INDEPENDENT_SUPPORT_REGIONS
        and 0 < band.gap_interval_px.minimum <= band.gap_interval_px.maximum <= maximum_gap))
    keys = {key for band in registered for key in (band.left_edge_observation_id, band.right_edge_observation_id)}
    options = tuple(sorted(((f, w) for f, w in origins if w and f.observation_id in keys),
                           key=lambda pair: (edges[pair[0].observation_id].canonical_position_px,
                                             str(pair[0].observation_id))))
    if not options:
        return ()
    face, windows = options[0]
    paired = tuple(b for b in registered if face.observation_id in (
        b.left_edge_observation_id, b.right_edge_observation_id))
    size = len(windows) + sum(len(b.transition_ids) + sum(len(edges[k].transition_ids)
        for k in (b.left_edge_observation_id, b.right_edge_observation_id) if k in edges) for b in paired)
    if not work.reserve(NativeCompartmentStage.STOCK_STRIP_PROFILE,
            4096 + 128 * size, 8192 + 512 * size):
        return None
    # Keep the complete roster, including the uniqueness check for the
    # leader. A conflict sends planning to the two-face owner before any RGB.
    return options if _inside_registered_stock(shape, face, windows, paired, edges, raw) else ()


def _seed_attached(face, windows, span, wall, classified, local):
    # The color reference must be inside this exact connected stock wall,
    # with the original signed face next to its measured darker side.
    adjoining = span[1] if face.polarity == 1 else span[0]
    return all(
        ray.position_px.minimum - local <= adjoining <= ray.position_px.maximum + local
        and 0 <= first - wall.first < past - wall.first <= len(wall.material)
        and np.all(classified[first - wall.first:past - wall.first, trace])
        and np.all(wall.material[first - wall.first:past - wall.first, trace])
        for ray, (trace, first, past) in zip(face.rays, windows, strict=True)
    )


def _interior_stripe_intervals(query, shape, width):
    sampling = _stock_trace_sampling(query, shape)
    if sampling is None:
        return ()
    _, step, row_count = sampling
    # Measure one full bin before and after the eligible span to distinguish
    # a closed run from the visible tail of an overlong run.
    first = max(0, math.floor(width / step) - 1)
    past = min(row_count, math.ceil((shape[0] - width) / step) + 1)
    return ((first, past),) if first < past else ()


def terminal_strip_spans(runs, template, measured_length):
    """Plan a whole strip when a true TIFF end can contain less than one photo."""
    if (any(not 0 <= a < b <= measured_length for a, b in runs)
            or any(prev[1] >= curr[0] for prev, curr in zip(runs, runs[1:]))):
        return ()
    width = template.frame_width_px.minimum
    gap = max(template.gap_prior_px.maximum, template.pitch_px.maximum - width)
    spans = tuple((a, b) for a, b in runs if b - a <= gap)
    if (len(spans) < 2 or len(spans) != template.count - 1
            or spans[0][0] <= 0 or spans[-1][1] >= measured_length
            or spans[0][0] >= width and measured_length - spans[-1][1] >= width
            or any(spans[0][0] < a < spans[-1][1] and b - a > gap for a, b in runs)):
        return ()
    # Each full intervening exposure must fit the same physical width.
    # The two stock runs locate material inside the gaps, never precise cuts.
    lower, upper = width, template.frame_width_px.maximum
    for (a, b), (c, d) in zip(spans, spans[1:]):
        lower = max(lower, c - b - 2 * gap)
        upper = min(upper, d - a)
    return spans if lower <= upper else ()


def _optical_core_intervals(query, spans, short, windows, *, protect_contacts=False):
    seed_first = min(first for _, first, _ in windows)
    seed_past = max(past for _, _, past in windows)
    has_origin = False
    cores = []
    for first, past in spans:
        low, high = first + short, past - short
        core_first, core_past = stock_divider_core_interval(query, (low, high))
        if low <= seed_first < seed_past <= high:
            has_origin = True
            size = max(core_past - core_first, seed_past - seed_first)
            core_first = max(low, seed_past - size, min(core_first, seed_first, high - size))
            core_past = core_first + size
        if protect_contacts:
            core_first, core_past = max(low, core_first - short), min(high, core_past + short)
        cores.append((core_first, core_past))
    return tuple(cores) if has_origin else ()


def _guarded_stock_origin(shape, query, edges, raw, measurements, bands, resolutions, template, work):
    bands = _material_bands(bands)
    full, local = _original_pairs(bands)
    sampling = _stock_trace_sampling(query, shape)
    if not full or sampling is None:
        return None
    _, step, row_count = sampling
    traces = query.trace_positions_px
    # Plan from the original literal faces and the original missing-trace
    # ledger. Their global line extrema need not contain a constant core.
    visits, memory = guarded_planning_bounds(tuple(edges.values()), (), (), bands, resolutions,
                                             measurements, len(traces))
    if not work.reserve(NativeCompartmentStage.GUARDED_PARTITION_PLAN, visits, memory):
        return None
    width = template.frame_width_px.minimum
    maximum_gap = template.gap_prior_px.maximum
    guards = plan_raw_divider_guards(tuple(edges.values()), full, raw, traces,
        source_limits=(width, shape[0] - width), direction=template.direction, maximum_gap=maximum_gap,
        local_pairs=local, aliases=_raw_aliases(resolutions))
    if (len(guards) != template.count - 1 or not _ordered_guards(guards)
            or any(tuple(trace for trace, _, _ in item.trace_guards) != traces for item in guards)):
        return None
    stripe_intervals = tuple((math.ceil(first / step), past // step)
                             for first, past in (guard.read_interval for guard in guards))
    if any(not 0 <= low < high <= row_count for low, high in stripe_intervals):
        return None
    for donor in guarded_stock_donors(bands):
        if (donor.measurement_basis != SeparatorBandMeasurementBasis.DIRECT_TRACE
                or not 0 < donor.gap_interval_px.minimum <= donor.gap_interval_px.maximum <= maximum_gap):
            continue
        planned = stock_reference_sampling(shape, donor, edges, raw, traces, 0)
        if planned is None or tuple(row[2] for row in planned[0]) != traces:
            continue
        windows = tuple((trace, first, past) for _, _, trace, first, past in planned[0])
        matching = tuple(index for index, guard in enumerate(guards)
                         if donor.left_edge_observation_id in guard.left_ids
                         and donor.right_edge_observation_id in guard.right_ids
                         and all(guard.read_interval[0] <= first < past <= guard.read_interval[1]
                                 for _, first, past in windows))
        if len(matching) == 1:
            return donor, windows, stripe_intervals, guards, matching[0]
    return None


def measure_connected_divider_ordinals(source, shape, query, occupancy, edges, raw, measurements,
                                       template, work, *, all_edges, bands, resolutions, scope_work=(0, 0), replay=None,
                                       replay_scene_colors=None, original_scene_colors=(), replay_width=None,
                                       terminal_stock=None, cross_traces=(), replay_band=None, replay_wall_faces=None,
                                       verify_stock_mask=None, replay_scene_rays=()):
    scale = query.boundary_axis_scale_px_per_mm.maximum
    local = SPEC.local_window_px(scale)
    short = SPEC.transition_gap_px(scale)
    width = template.frame_width_px.minimum
    stripe_intervals = _interior_stripe_intervals(query, shape, width)
    if not stripe_intervals:
        return None
    origins = _stock_faces(shape, query, edges, raw, width, local)
    origin = origins[0] if len(origins) == 1 and origins[0][1] else None
    guards = ()
    literal_origins = ()
    paired_origins = ()
    paired_donors = ()
    paired_strip = None
    transverse = False
    search_radius = 0
    maximum_gap = template.gap_prior_px.maximum

    def profile_read(earlier=None, earlier_rgb="", *, separated_runs=()):
        if terminal_stock is not None or replay is not None and replay.profile_stock is None:
            return None
        return measure_profile_stock(source, shape, query, occupancy, edges, all_edges, raw, measurements, template,
            GuardedDividerEvidenceWork(work, *scope_work), replay, replay_scene_colors, verify_stock_mask,
            earlier=earlier, earlier_rgb=earlier_rgb, cross_traces=cross_traces, separated_runs=separated_runs)

    if origin is not None:
        face, windows = origin
        identity = face.observation_id
        minimum_length = 2 * SPEC.broad_material_window_px(scale)
        stripe_intervals = ((0, shape[0] // short),)
    else:
        guarded = _guarded_stock_origin(shape, query, all_edges, raw, measurements, bands, resolutions, template, work)
        if guarded is None:
            if work.exhausted:
                return None
            # A nominal spacing is not a measured upper bound on the
            # stock between two pictures. Schedule the entire positive
            # pitch-minus-width range for this independent raster read.
            maximum_gap = max(maximum_gap, template.pitch_px.maximum - width)
            options = _ordered_literal_stock_origins(origins, bands, all_edges, maximum_gap, shape, raw, work)
            if options is None:
                return None
            if options:
                face, windows = options[0]
                literal_origins = tuple(seed.observation_id for seed, _ in options)
                identity = face.observation_id
            else:
                donors = paired_stock_origins(shape, query, template, bands, all_edges, raw, maximum_gap, work)
                if not donors and not work.exhausted:
                    donors = transverse_stock_origins(shape, query, template, bands, all_edges, raw, maximum_gap, work,
                                                       stripe_intervals=stripe_intervals)
                    transverse = True
                if not donors:
                    return profile_read() if not origins else None
                paired_origins = tuple(band.observation_id for band, _ in donors)
                donor_bytes = 256*len(donors)
                if not transverse and len(donors) > 1:
                    paired_donors = donors
                    donor_bytes += 256*sum(len(windows) for _, windows in donors)
                identity, windows = paired_origins[0], donors[0][1]
                del donors
                search_radius = local // short
                size = sum(past - first for first, past in stripe_intervals) * len(query.trace_positions_px)
                if not work.reserve(NativeCompartmentStage.STOCK_STRIP_PROFILE,
                        8192 + 64 * size, 16384 + 64 * size + donor_bytes, retain=donor_bytes):
                    return None
            # Keep two transition guards and two interior kernels.
            minimum_length = 4 * short
        else:
            donor, windows, stripe_intervals, guards, donor_index = guarded
            identity = donor.observation_id
            minimum_length = 2 * short
    leader = None
    if len(literal_origins) == 1:
        leader = plan_literal_leader(query, edges, raw, template, GuardedDividerEvidenceWork(work, *scope_work))
        if leader is not None:
            stripe_intervals = ((0, stripe_intervals[0][1]),)
    samples = sum(past - first for _, first, past in windows)
    # The planning tables have been released. Keep only the selected raw
    # guards, their original IDs/rays, and the same source color read.
    guard_bytes = (4096 + 512 * len(guards) + 128 * sum(
        len(guard.left_ids) + len(guard.right_ids) + len(guard.trace_guards) for guard in guards
    )) if guards else 0
    retain = 8192 + 32 * samples + guard_bytes
    if not work.reserve(NativeCompartmentStage.BARRIER_REFERENCE, 8192 + 128 * samples + 64 * samples**2,
                        retain + 65536 * samples, retain=retain):
        return None
    if replay is None:
        stock_colors = np.concatenate([source[first:past, trace] for trace, first, past in windows])
    elif replay.profile_stock is not None and origin is not None:
        stock_colors = _read_rgb(replay.profile_stock.earlier_rgb_hex, (samples,))
    else:
        if (identity, windows, guards) != (replay.stock.observation_id, replay.stock.normal_windows, replay.raw_guards):
            return None
        stock_colors = _read_rgb(replay.stock.original_rgb_hex, (samples,))
    planes = paired_stock_color_planes(stock_colors.astype(np.float64))
    if not planes:
        return None

    stock = DividerOpticalStockRead(identity, windows, _rgb_bytes(stock_colors), planes)
    profile = None
    if literal_origins:
        if len(literal_origins) == 1 and terminal_stock is None and template.count >= 3:
            profile = stripe_workspace(query, stripe_intervals, GuardedDividerEvidenceWork(work, *scope_work))
        registered = intersect_stock_stripes(source, shape, query, stock, work, minimum_length=minimum_length,
            row_intervals=stripe_intervals, replay=None if replay is None else replay.stripe_medians_hex,
            trace_medians=profile)
        if registered is None:
            return None
        runs, stripe_medians = registered
    elif replay is None:
        registered = _stock_interval_registration(source, query, stock, work, minimum_length=minimum_length,
            row_intervals=stripe_intervals, trace_search_radius=search_radius)
        if registered is None:
            return None
        runs, stripe_medians = registered
    else:
        stripe_medians = replay.stripe_medians_hex
        if not reserve_stock_interval_registration(shape, query, stock, work, row_intervals=stripe_intervals):
            return None
        runs = stock_candidate_runs(query, shape, stock, stripe_medians, minimum_length=minimum_length,
                                    row_intervals=stripe_intervals, trace_search_radius=search_radius)
    shoulders = ()
    interleaved = None
    sustained = ()
    if transverse and not transverse_stock_contrast(query, template.frame_width_px, windows, stock_colors,
                                                     stripe_intervals, stripe_medians, work):
        if (work.exhausted or len(paired_origins) != 1 or terminal_stock is not None or not edges
                or any(e.reference_trace_px != (shape[1]-1)*.5 for e in edges)):
            return None
        plan = transverse_plan(query, shape, template, stock, stock_colors, stripe_intervals, stripe_medians,
                               maximum_gap, GuardedDividerEvidenceWork(work, *scope_work))
        if plan is not None:
            runs, sustained, shoulders = plan
        else:
            # No new divider search. Only a complete sequence of narrow runs
            # may request the additional transverse comparison.
            narrow = tuple((a, b) for a, b in runs if b-a <= maximum_gap)
            if (template.count < 3 or len(narrow) != template.count-1
                    or narrow[0][0] < width or narrow[-1][1] > shape[0]-width
                    or any(narrow[0][0] < a < narrow[-1][1] and b-a > maximum_gap for a, b in runs)):
                return None
            interleaved = interleaved_shoulders(source, query, template, stock, stock_colors,
                stripe_intervals, stripe_medians, maximum_gap, GuardedDividerEvidenceWork(work, *scope_work),
                None if replay is None else replay.interleaved)
            if interleaved is None:
                return None
    spans = tuple((first, past) for first, past in runs
                  if width <= first < past <= shape[0] - width and past - first <= maximum_gap)
    if profile is not None and edges and all(e.reference_trace_px == (shape[1]-1)*.5 for e in edges):
        sustained = sustained_stock_plan(query, shape, template, spans, windows, short, stripe_intervals[0][0],
            profile, maximum_gap, GuardedDividerEvidenceWork(work, *scope_work))
    separate_leader = (leader is not None and profile is not None and not sustained
        and len(spans) >= 2 and len(spans)+2 == template.count and len(runs) == len(spans)+1
        and runs[1:] == spans and runs[0][0]-.5 <= leader[2] < leader[3] <= runs[0][1]-.5)
    if not separate_leader and not sustained:
        del profile
    if sustained:
        spans = sustained[0]
    signed = partial = paired_gap = interior_plan = None
    if (len(spans) == template.count-2 and spans == runs and (len(literal_origins) >= 2 or paired_donors)
            and not sustained and terminal_stock is None):
        if paired_donors:
            schedule = paired_reference(source, shape, query, paired_donors, runs, stock, stock_colors,
                stripe_intervals, stripe_medians, minimum_length, search_radius, maximum_gap, local, short,
                GuardedDividerEvidenceWork(work, *scope_work), None if replay is None else replay.tapered_stock)
            if schedule is None:
                return None
            paired_gap, stock_colors = schedule
            planes = paired_gap.planes
        partial = measure_tapered_gap(source, shape, query, template, runs, windows, stock, bands, all_edges,
            raw, local, short, maximum_gap, GuardedDividerEvidenceWork(work, *scope_work),
            None if replay is None else replay.tapered_stock, paired=paired_gap)
    if partial is None and len(spans) != template.count - 1 and len(literal_origins) >= 2 and terminal_stock is None:
        signed = signed_stripe_plan(runs, tuple(seed for seed, _ in options), edges, raw, template, shape,
                                    windows, maximum_gap, local, GuardedDividerEvidenceWork(work, *scope_work))
        if signed is None:
            interior_plan = interior_probe_plan(runs, windows, template, shape, short,
                                                GuardedDividerEvidenceWork(work, *scope_work))
            if interior_plan is None:
                return None
            spans = interior_plan.spans
        else:
            spans = signed.probes
    end_spans = ()
    if origin is not None and len(spans) < template.count - 1:
        if not work.reserve(NativeCompartmentStage.STOCK_STRIP_PROFILE,
                8192 + 64 * len(runs) + 256 * template.count,
                16384 + 256 * len(runs) + 512 * template.count, retain=256 * template.count):
            return None
        end_spans = terminal_strip_spans(runs, template, stripe_intervals[0][1] * short)
        spans = end_spans
        if not spans and len(runs) == template.count-2 and template.count >= 5:
            return profile_read(stripe_medians, stock.original_rgb_hex, separated_runs=runs)
    if (len(spans) != template.count - 1 and paired_donors and terminal_stock is None
            and len(runs) == len(spans) == template.count):
        schedule = complete_paired_strip(source, shape, query, template, bands, all_edges, edges, raw,
            measurements, paired_donors,
            runs, stripe_intervals, stripe_medians, stock, stock_colors, maximum_gap, GuardedDividerEvidenceWork(work, *scope_work),
            None if replay is None else replay.paired_strip)
        if schedule is None:
            return None
        paired_strip, stock_colors, planes = schedule
        spans = paired_strip.probes
    neighbors = None
    if (len(spans) >= template.count and runs == spans and len(paired_origins) == 1
            and not transverse and terminal_stock is None and paired_strip is None):
        neighbors = neighboring_stock_plan(spans, windows, template, shape, local, short, maximum_gap,
                                             GuardedDividerEvidenceWork(work, *scope_work))
    if neighbors is None and (len(spans) != template.count - 1 - int(separate_leader) - int(partial is not None)
            or replay is not None and len(replay.divider_rgb_hex) != len(spans)):
        return None
    kernels = optical_compartment_kernels(query)
    if partial is not None:
        cores = partial.cores
    elif interior_plan is not None:
        cores = interior_plan.cores
    elif neighbors is not None:
        cores = neighbors.cores
    elif sustained:
        cores = sustained[1]
    elif guards:
        if any(not guard.read_interval[0] < first < past < guard.read_interval[1]
               for (first, past), guard in zip(spans, guards, strict=True)):
            return None
        cores = tuple(optical_stock_core_plans(query, shape, span, kernels)[0].core_interval for span in spans)
    elif paired_strip is not None:
        cores = paired_strip.cores
    elif paired_origins:
        cores = paired_stock_cores(spans, windows, template, local, short, maximum_gap)
        if interleaved is not None and cores:
            cores = tuple((min(a, c), max(b, d)) for (a, b), (c, d) in zip(cores, spans, strict=True))
            if any(b >= c for (_, b), (c, _) in zip(cores, cores[1:])):
                return None
        if any(not 0 <= first < past <= shape[0] for first, past in cores):
            return None
    else:
        cores = _optical_core_intervals(query, spans, short, windows, protect_contacts=bool(literal_origins))
    if not cores:
        # A complete single edge can be inside a photo. Reuse the full
        # profile only if no detected gap contains its sampling windows.
        if origin is not None and not end_spans and not any(
                a <= min(x for _, x, _ in windows) and max(y for _, _, y in windows) <= b for a, b in spans):
            return profile_read(stripe_medians, stock.original_rgb_hex)
        return None
    if signed is not None:
        cores = signed.contact_cores(cores, local, short)

    scan_end = None
    if origin is not None and not end_spans and len(runs) == template.count >= 3:
        ordinary = _optical_core_intervals(query, runs, short, windows)
        planned = scan_end_cores(shape, template, runs, stripe_medians, query.trace_positions_px, windows,
                                 ordinary, kernels, work)
        if planned:
            scan_end = measure_scan_end(source, shape, query, template, runs, planned, edges, raw, kernels, work,
                                        None if replay is None else replay.scan_end)
            if scan_end is None:
                return None
            spans, cores = runs, planned
    saved_rgbs = () if replay is None else replay.divider_rgb_hex
    if replay is not None and neighbors is not None:
        if replay.neighboring_stock is None or replay.neighboring_stock.plan != neighbors:
            raise ValueError("neighboring stock lost the original probe plan")
        saved_rgbs = neighbors.assemble(saved_rgbs, replay.neighboring_stock.other_rgb_hex)
    if replay is not None and scan_end is not None:
        saved_rgbs = (scan_end.leader_rgb_hex, *saved_rgbs)
    hull = np.asarray(planes)
    walls, divider_rgbs = [], []
    # Keep the already verified RGB fields for independent width controls.
    # Charge the full decoded size even when production only holds source views.
    interior_fields = []
    share_fields = bool(cross_traces) and (interior_plan is not None and bool(interior_plan.width_controls)
        or partial is not None and partial.closing is not None and 5 <= partial.ordinal <= len(cores))
    if share_fields:
        keep = 8192+512*len(cores)+6*shape[1]*sum(b-a for a, b in cores)
        if not GuardedDividerEvidenceWork(work, *scope_work).reserve(
                NativeCompartmentStage.MATERIAL_FACE_PLAN, 4096+128*len(cores), keep, retain=keep):
            return None
    stock_limits = None
    bounded_scene = bool(literal_origins or paired_origins or end_spans)
    if bounded_scene:
        from .native_stock_color_index import reserve_wall_stock_index, stock_blue_limits
        box = reserve_wall_stock_index(work, cores, shape[1], stock_colors, hull)
        if box is not None:
            stock_limits = stock_blue_limits(hull, box)
    attached_origins = 0
    extra_start = samples
    paired_samples = paired_strip or paired_gap
    for index, ((first, past), (low, high)) in enumerate(zip(spans, cores, strict=True)):
        core = OpticalStockCorePlan(shape, (low, high), query.trace_positions_px, short, kernels)
        if not spectral_contact_core_preflight(core, hull, work):
            return None
        held = reserve_spectral_contact_core(core, work)
        rgb = source[low:high] if replay is None else _read_rgb(saved_rgbs[index], (high - low, shape[1]))
        classified, _ = _observe_stock_color(rgb, hull, work, held, stock_limits=stock_limits)
        if stock_limits is not None and classified is not None and verify_stock_mask is not None:
            verify_stock_mask(rgb, hull, classified)
        raw_windows = () if not guards else guards[index].trace_guards
        if guards and index == donor_index:
            raw_windows += windows
        if paired_samples is not None:
            raw_windows = paired_samples.windows[index]
            if raw_windows:
                found = np.concatenate([rgb[a-low:b-low, t] for t, a, b in raw_windows])
                offset = 0 if paired_samples.band_ids[index] == identity else extra_start
                if not np.array_equal(found, stock_colors[offset:offset+len(found)]):
                    raise ValueError("original band colors differ from their wall pixels")
                if offset:
                    extra_start += len(found)
        elif (paired_origins or partial is not None) and all(first <= start < end <= past for _, start, end in windows):
            raw_windows = windows
        wall = None if classified is None else optical_stock_wall(core, rgb, classified, work,
            include_exact_rails=True, retain_connected_contacts=not guards, original_ray_windows=raw_windows,
            ordinal_raster_contact=bounded_scene and not end_spans and not sustained and interleaved is None,
            require_complete_ray_windows=bool(paired_origins or partial is not None),
            recheck_optical_contacts=scan_end is not None or interleaved is not None,
            paired_ridge=paired_strip is not None, component_ridge=interleaved is not None)
        if wall is None or end_spans and (wall.exact_anchor is None or walls
                and wall.exact_anchor.exterior_rgb != walls[0].exact_anchor.exterior_rgb):
            return None
        if transverse:
            if isinstance(wall, RasterDividerWall):
                return None
            if raw_windows:
                # Do not let the added samples absorb an optical contact or
                # disagree with the same pixels read back as part of the wall.
                if (wall.sides[0].outer_depths[1] + kernels[2] >= windows[0][0]
                        or wall.sides[1].outer_depths[1] + kernels[2] >= shape[1] - 1 - windows[-1][0]
                        or not np.array_equal(stock_colors, np.concatenate(
                            [rgb[a-low:b-low, t] for t, a, b in windows]))):
                    return None
        walls.append(wall)
        if guards:
            attached_origins += int(index == donor_index)
        elif paired_origins or partial is not None:
            attached_origins += int(bool(raw_windows))
        else:
            attached_origins += int(_seed_attached(face, windows, (first, past), wall, classified, local))
        divider_rgbs.append(_rgb_bytes(rgb) if replay is None else saved_rgbs[index])
        if share_fields:
            interior_fields.append(rgb)
    if (attached_origins != (len(paired_origins) if paired_samples is not None else 1)
            or paired_samples is not None and extra_start != len(stock_colors)):
        return None

    if bounded_scene:
        if neighbors is not None:
            if any(isinstance(wall, RasterDividerWall) for wall in walls):
                return None
            all_walls, all_rgbs = walls, divider_rgbs
            walls = [all_walls[i] for i in neighbors.selected]
            divider_rgbs = [all_rgbs[i] for i in neighbors.selected]
            cores = tuple(neighbors.cores[i] for i in neighbors.selected)
            spans = tuple(neighbors.runs[i] for i in neighbors.selected)
        raster_contacts = tuple(wall.contact for wall in walls if isinstance(wall, RasterDividerWall))
        if (paired_strip is not None or partial is not None or interior_plan is not None) and raster_contacts:
            return None
        if raster_contacts and not coherent_raster_contacts(raster_contacts):
            return None
        if signed is not None and (len(raster_contacts) != len(walls)
                or any(c.clipped or c.narrow_exterior or c.second_exterior_depths for c in raster_contacts)):
            return None
        additional = GuardedDividerEvidenceWork(work, *scope_work)
        matched = None
        extensions = ()
        if paired_strip is not None:
            ribbons = measure_terminal_ribbons(source, shape, query, template, occupancy, cores, walls,
                stock_colors, hull, additional, None if replay is None else replay.paired_strip)
            if ribbons is None:
                return None
            paired_strip = replace(paired_strip, ribbons=ribbons)
            extensions = paired_strip.extensions
        if shoulders:
            ceiling = np.min([side.outward_rgb_minimum for wall in walls for side in wall.sides], axis=0)
            matched = (stock, cores, divider_rgbs, shape, ceiling.astype(np.int32))
        scene = measure_partition_scene_inventory(source, shape, tuple((wall.first, wall.material) for wall in walls),
            occupancy, query, hull, template, additional, replay=None if replay is None else replay.bounded_scene_read,
            replay_colors=replay_scene_colors, retain_wall_contacts=bool(paired_origins or partial is not None or interior_plan),
            reserved=None if interior_plan is None else interior_plan.ordinal,
            include_wall_midpoints=bool(end_spans), separate_leader=separate_leader, matched_stock=matched,
            extensions=extensions, partial=partial)
        if scene is None:
            return None
        scene_read, cells, partition = scene
        neighboring_stock = None
        if neighbors is not None:
            neighboring_stock = measure_neighboring_stock(source, shape, query, occupancy, template, stock,
                neighbors, all_walls, all_rgbs, scene_read, kernels, maximum_gap, additional,
                None if replay is None else replay.neighboring_stock)
            if neighboring_stock is None:
                return None
        if end_spans and partition.unassigned:
            return None
        positions = guarded_direct_positions(edges, measurements)
        if not reserve_guarded_ordinal_membership(additional, cells, positions):
            return None
        if interior_plan is not None:
            measured = measure_interior_order(source, shape, query, occupancy, template, stock, interior_plan,
                walls, divider_rgbs, scene_read, kernels, additional, None if replay is None else replay.interior_order,
                partition=partition, cross_traces=cross_traces, hull=hull, stripe_intervals=stripe_intervals,
                stripe_medians=stripe_medians, minimum_length=minimum_length, edges=all_edges, raw=raw,
                fields=tuple(interior_fields))
            if measured is None:
                return None
            roles = NativeOrdinalRoleEvidence(template.direction, partition.compartments,
                tuple((box, region) for box, region, _ in cells), tuple(parent for _, _, parent in cells), positions,
                allow_scene_role_refutation=False, reserved_interior=interior_plan.ordinal,
                transverse_end_limit=measured.local_limit)
            read = ConnectedDividerOrdinalRead(stock, stripe_medians, tuple(divider_rgbs), ((), ()), None,
                bounded_scene_read=scene_read, ordered_literal_origins=literal_origins, interior_order=measured)
            return read, (), partition, roles
        if partial is not None:
            measured = measure_tapered_stock(source, shape, query, occupancy, template, stock, partial, walls,
                divider_rgbs, scene_read, kernels, maximum_gap, additional, None if replay is None else replay.tapered_stock,
                bands=bands, edges=all_edges, raw=raw, measurements=measurements, cross_traces=cross_traces,
                partition=partition, all_colors=stock_colors, cells=cells, fields=interior_fields,
                stripe=(stripe_intervals, stripe_medians))
            if measured is None:
                return None
            from .native_partition_scene_inventory import clear_wall_traces

            witnesses = tuple((box, region) for box, region, _ in cells)
            contacts = len(scene_read.shared_wall_cells)
            if contacts:
                traces = sum(len(p.original_trace_bounds) for p in partition.compartments)
                keep = 4096+512*traces
                if not additional.reserve(NativeCompartmentStage.APERTURE_COMPONENTS,
                        8192+128*(1+contacts)*(1+traces), 2*keep+512*contacts, retain=keep):
                    return None
            local_limits = clear_wall_traces(scene_read, partition, witnesses, partial, kernels[0]//2)
            roles = NativeOrdinalRoleEvidence(template.direction, partition.compartments,
                witnesses, tuple(parent for _, _, parent in cells), positions,
                allow_scene_role_refutation=False, tapered_face_order=measured.face_order,
                wide_stock_faces=measured.continued_faces,
                profile_scene_faces=measured.scene_tips(partition, scene_read.shared_wall_cells),
                stock_end_faces=measured.end_faces, clear_wall_traces=local_limits)
            read = ConnectedDividerOrdinalRead(stock, stripe_medians, tuple(divider_rgbs), ((), ()), None,
                bounded_scene_read=scene_read, ordered_literal_origins=literal_origins, paired_origins=paired_origins,
                tapered_stock=measured)
            return read, (), partition, roles
        if paired_strip is not None or interleaved is not None:
            if paired_strip is not None and not paired_strip.valid_scene_cells(scene_read, cells):
                return None
            # No end edge, texture chain, stock width or crop is implied by this read.
            interiors = measure_paired_interiors(source, shape, query, template, occupancy, paired_strip, stock, stock_colors,
                hull, walls, divider_rgbs, scene_read, additional, None if replay is None else replay.paired_texture,
                transverse_cores=cores if interleaved is not None else ())
            texture, spectra = interiors if interiors is not None else (None, ())
            departures = None
            strip_rim = None
            strip_end = None
            strip_entry = None
            first_strip_scene = None
            if texture is not None and texture.strip_chains and template.direction == 1:
                departures = measure_strip_departures(source, shape, query, walls, stripe_intervals, stripe_medians,
                    hull, maximum_gap, additional, None if replay is None else replay.strip_departures,
                    spectra=spectra, edges=edges, raw=raw, measurements=measurements, bands=bands)
                strip_rim = measure_strip_rim(source, shape, query, template, cross_traces, partition, walls,
                    hull, additional, None if replay is None else replay.strip_rim, spectra=spectra)
                if (interleaved is not None and departures is not None and strip_rim is not None
                        and strip_rim.measured_height_px is not None):
                    strip_end = measure_strip_end(source, shape, query, template, walls, departures, spectra, hull,
                        additional, None if replay is None else replay.strip_end)
                    strip_entry = measure_strip_entry(source, shape, query, kernels, walls, texture, stripe_intervals,
                        stripe_medians, hull, additional, None if replay is None else replay.strip_entry)
                first_strip_scene = measure_first_strip_scene(source, shape, query, paired_strip, texture,
                    stock_colors, walls, edges, additional, None if replay is None else replay.first_strip_scene)
            roles = NativeOrdinalRoleEvidence(template.direction, partition.compartments,
                tuple((box, region) for box, region, _ in cells), tuple(parent for _, _, parent in cells), positions,
                allow_scene_role_refutation=False)
            nested = (register_nested_ends(paired_strip, edges, bands, measurements, roles, additional)
                      if texture is not None and texture.strip_chains and template.direction == 1 else ())
            scan = (measure_strip_scan(source, shape, query, template, paired_strip, texture, strip_rim, partition,
                    walls, edges, raw, kernels, additional, None if replay is None else replay.strip_scan)
                    if texture is not None else None)
            exterior = measure_exterior_strip(source, shape, query, template, stock, walls, scene_read,
                partition, roles, texture, strip_rim, strip_entry, strip_end, kernels, additional,
                None if replay is None else replay.exterior_strip)
            read = ConnectedDividerOrdinalRead(stock, stripe_medians, tuple(divider_rgbs), ((), ()), None,
                bounded_scene_read=scene_read, paired_origins=paired_origins, paired_strip=paired_strip,
                paired_texture=texture, interleaved=interleaved, strip_departures=departures, strip_rim=strip_rim,
                first_strip_scene=first_strip_scene, nested_ends=nested, strip_scan=scan, strip_end=strip_end,
                strip_entry=strip_entry, exterior_strip=exterior)
            return read, (), partition, roles
        if separate_leader:
            from .native_reserved_leader import prefix_compartments

            if raster_contacts or partition.unassigned:
                return None
            roles = NativeOrdinalRoleEvidence(template.direction, partition.compartments,
                tuple((box, region) for box, region, _ in cells), tuple(parent for _, _, parent in cells), positions,
                allow_scene_role_refutation=False)
            literal = measure_literal_coverage(source, shape, query, kernels, leader, runs, walls, cores, stock,
                hull, partition, roles, additional, replay=None if replay is None else replay.literal_coverage,
                prefix_inputs=(template, edges, raw, measurements, profile, occupancy, scene_read.geometry,
                               cross_traces, stock_colors))
            if literal is None or literal.reserved is None:
                return None
            partition = prefix_compartments(partition, literal)
            roles = replace(roles, compartments=partition.compartments, reserved_prefix=True)
            read = ConnectedDividerOrdinalRead(stock, stripe_medians, tuple(divider_rgbs), ((), ()), None,
                bounded_scene_read=scene_read, ordered_literal_origins=literal_origins, literal_coverage=literal)
            return read, (), partition, roles
        if sustained:
            result = measure_sustained_stock(source, shape, query, template, occupancy, scene_read,
                partition, walls, stock, runs, cores, divider_rgbs, additional,
                replay=None if replay is None else replay.sustained_stock, transverse=bool(shoulders))
            if result is None:
                return None
            measurement, expanded_partition = result
            if shoulders:
                from .native_transverse_contact import transverse_profile
                profile = transverse_profile(query, stripe_intervals, stripe_medians, additional)
            pair = measure_interior_pair(source, shape, query, template, stock, walls, measurement, profile,
                stripe_intervals[0][0], additional, cross_traces, scene=partition, transverse=bool(shoulders),
                replay=None if replay is None else replay.interior_pair)
            partition = expanded_partition
            roles = NativeOrdinalRoleEvidence(template.direction, partition.compartments,
                tuple((box, region) for box, region, _ in cells), tuple(parent for _, _, parent in cells), positions,
                allow_scene_role_refutation=False)
            read = ConnectedDividerOrdinalRead(stock, stripe_medians, tuple(divider_rgbs), ((), ()), None,
                bounded_scene_read=scene_read, ordered_literal_origins=literal_origins,
                sustained_stock=measurement, interior_pair=pair, paired_origins=paired_origins,
                transverse_shoulders=shoulders)
            return read, (), partition, roles
        from .native_terminal_partition_size import (
            measure_terminal_partition_width, measure_terminal_partition_height, terminal_photo_witnesses,
        )

        end_width = measure_terminal_partition_width(source, shape, query, template, occupancy, scene_read,
            terminal_stock, walls, cores, divider_rgbs, bands, all_edges, raw, resolutions, hull, additional,
            saved=None if replay is None else replay.terminal_width, replay_faces=replay_wall_faces)
        end_height = measure_terminal_partition_height(source, shape, query, template, cross_traces,
            terminal_stock, walls, end_width, all_edges, hull, additional,
            replay=None if replay is None else replay.terminal_height)
        from .native_guarded_scene_rays import measure_partition_scene_rays

        anchors = tuple(wall.exact_anchor for wall in walls if wall.exact_anchor is not None)
        rays = measure_partition_scene_rays(source, query, scene_read, occupancy, shape, stock, end_width,
                                            anchors, additional, replay_scene_rays)
        local_faces = ()
        registered_pairs = []
        if len(raster_contacts) == len(walls) and not partition.unassigned:
            local_faces = measure_raster_local_faces(source, shape, query, template, walls, cores, divider_rgbs,
                bands, all_edges, raw, kernels, additional, replay=None if replay is None else replay.raster_local_faces,
                registered_pairs=registered_pairs)
        roles = NativeOrdinalRoleEvidence(template.direction, partition.compartments,
            tuple((box, region) for box, region, _ in cells), tuple(parent for _, _, parent in cells), positions,
            allow_scene_role_refutation=False, original_scene_rays=rays, terminal_strip_spans=end_spans,
            raster_local_roles=tuple((face.role_index, face.edge_id) for face in local_faces if face.complete),
            verified_terminal_scenes=terminal_photo_witnesses(end_width, terminal_stock, template.count))
        interior = ()
        coverage = None
        if (roles.verified_terminal_scenes and not partition.unassigned and len(anchors) == len(walls)
                and end_height is not None and end_height.measured_height_px is not None):
            interior, roles = measure_interior_stock_faces(source, shape, walls, cores, divider_rgbs,
                template, kernels, bands, all_edges, raw, roles, query, additional,
                replay=None if replay is None else replay.interior_stock_faces)
            coverage = measure_terminal_coverage(source, shape, query, partition, terminal_stock, anchors, additional,
                replay=None if replay is None else replay.terminal_coverage)
        texture = None
        if paired_origins and not raster_contacts and not rays and not roles.verified_terminal_scenes:
            head = None if partition.unassigned else functools.partial(measure_projected_head, source, shape, query,
                template, walls, runs, maximum_gap, roles, kernels=kernels, hull=hull, stock_limits=stock_limits,
                verify_stock_mask=verify_stock_mask, work=additional)
            texture = measure_paired_partition_texture(source, shape, query, occupancy, scene_read, walls, cores,
                divider_rgbs, stock, additional, template=template, edges=edges, raw=raw, all_edges=all_edges, bands=bands,
                cross_traces=cross_traces, replay=None if replay is None else replay.paired_texture, head_reader=head)
            if texture is not None:
                roles = replace(roles, paired_scanner_boundaries=paired_scanner_boundaries(texture.terminal_reads),
                    paired_scene_parents=paired_scene_parents(texture, partition.compartments))
        raster_texture = None
        if (raster_contacts and not rays and not roles.verified_terminal_scenes and terminal_stock is None):
            raster_texture = measure_raster_strip_texture(source, shape, query, occupancy, scene_read,
                partition, raster_contacts, cores, divider_rgbs, stock, template, additional,
                cross_traces=cross_traces, kernels=kernels, signed_plan=signed,
                replay=None if replay is None else replay.raster_texture)
        if signed is not None and (raster_texture is None or not raster_texture.scene_parents):
            return None
        terminal_texture = None
        if end_spans and not rays and not roles.verified_terminal_scenes and terminal_stock is None:
            terminal_texture = measure_terminal_strip_texture(source, shape, query, occupancy, scene_read,
                partition, anchors, stock, cores, divider_rgbs, template, additional, edges=edges, measurements=measurements,
                cross_traces=cross_traces, replay=None if replay is None else replay.terminal_texture)
        regional = ()
        short_end = None
        if terminal_texture is not None and terminal_texture.chain:
            regional, short_end = regional_stripe_faces(query, shape, template, end_spans, stripe_intervals, stripe_medians,
                stock, edges, raw, measurements, additional, source=source, partition=partition, anchors=anchors,
                replay=None if replay is None else replay.short_end)
        literal = measure_literal_coverage(source, shape, query, kernels, leader, runs, walls, cores, stock,
            hull, partition, roles, additional, replay=None if replay is None else replay.literal_coverage)
        stripe_faces, stripe_width = measure_stripe_partition(query, shape, template, walls, stripe_intervals,
            stripe_medians, stock, texture, edges, raw, measurements, additional,
            source=source, replay=None if replay is None else replay.stripe_width)
        projected_scan = measure_projected_scan(source, shape, query, template, walls, roles, texture, kernels,
            additional, None if replay is None else replay.projected_scan, edges=edges, all_edges=all_edges,
            raw_positions=raw)
        stock_pairs = ()
        if registered_pairs and len(literal_origins) >= 2:
            stock_pairs = plan_stock_pairs(shape[1], query.trace_positions_px, registered_pairs,
                                           walls, spans, raw, kernels, additional)
        read = ConnectedDividerOrdinalRead(stock, stripe_medians, tuple(divider_rgbs), ((), ()), None,
            bounded_scene_read=scene_read, ordered_literal_origins=literal_origins, paired_origins=paired_origins,
            terminal_width=end_width, terminal_height=end_height, raster_contacts=raster_contacts,
            exact_exterior_anchors=anchors, raster_local_faces=local_faces, interior_stock_faces=interior,
            terminal_coverage=coverage, paired_texture=texture, terminal_strip_spans=end_spans, literal_coverage=literal,
            raster_texture=raster_texture, stripe_faces=stripe_faces, stripe_width=stripe_width,
            terminal_texture=terminal_texture, regional_faces=regional, short_end=short_end,
            neighboring_stock=neighboring_stock, projected_scan=projected_scan, raster_stock_pairs=stock_pairs)
        return read, (), partition, roles

    rail_plan = optical_compartment_rail_plan(shape, query.boundary_axis, work.source_id, query.lane_id,
                                             identity, walls, kernels)
    if not reserve_optical_compartment_rails(rail_plan, work):
        return None
    if replay is None:
        pixels = source.transpose(1, 0, 2)
        medians = ([], [])
        masks = tuple(_signed_cuts(side, rail_plan, rows, observed_medians=record)
                      for side, rows, record in zip((pixels, pixels[::-1]), rail_plan.row_counts, medians, strict=True))
    else:
        medians = replay.optical_median_blocks
        masks = tuple(replay_optical_signed_cuts(record, rail_plan, rows)
                      for rows, record in zip(rail_plan.row_counts, medians, strict=True))
    if scan_end is not None:
        # The empty leader is outside the photo sequence. Never extend a
        # rail through it or borrow cuts from a disconnected component.
        if any(min(side.outward_rgb_minimum) < 65535 - NATIVE_CODE for wall in walls for side in wall.sides):
            return None
        for mask in masks:
            mask[:, :cores[0][0] // rail_plan.cell_stride] = False
    connections = optical_compartment_rail_connections(rail_plan, walls, masks)
    if connections is None:
        return None
    contacts, connected_depths = connections
    rails = ConnectedOpticalRails(rail_plan, tuple(depth.tobytes().hex() for depth in connected_depths))

    # Both original source ends are retained. This observation answers the
    # order question and supplies no short-axis window or terminal authority.
    colors = []
    limits = (0, shape[0])
    if replay is None:
        cells = _scene_cells(source, occupancy, (), query, hull, work_budget=work, source_limits=limits,
                             record_colors=colors)
    else:
        colors = original_scene_colors
        if not reserve_scene_inventory(work, occupancy.occupied_cell_count):
            return None
        expected = _scene_candidate_cells(occupancy, (), query, source_limits=limits)
        if not reserve_scene_color_reads(work, expected, len(hull), record_colors=True):
            return None
        cells = replay_scene_colors(expected, colors, query, hull)
    witnesses = tuple((box, region) for box, region, _ in cells)
    internal = walls if scan_end is None else walls[1:]
    partition = observe_material_partition(shape, tuple((wall.first, wall.material) for wall in internal),
        query.trace_positions_px, witnesses, trace_guard_px=1, expected_photo_count=template.count, work_budget=work)
    if partition is None or partition.unassigned:
        return None
    if scan_end is not None:
        if (any(box.top < cores[0][0] for box, _ in witnesses)
                or any(box.top < runs[0][0] for box, _, _ in colors)):
            return None
        partition = _bounded_partition(partition, (cores[0][0], shape[0]))
        if partition is None:
            return None
    positions = guarded_direct_positions(edges, measurements)
    if not reserve_guarded_ordinal_membership(work, cells, positions):
        return None
    roles = NativeOrdinalRoleEvidence(template.direction, partition.compartments, witnesses,
        tuple(identity for _, _, identity in cells), positions, allow_scene_role_refutation=False)
    measured_width = None
    interior_scenes = None
    terminals = None
    rim_height = None
    stock_band = None
    whole_photo_coverage = None
    scene_apertures = ()
    if guards:
        additional = GuardedDividerEvidenceWork(work, *scope_work)
        plans = plan_guarded_divider_width(guards, walls, query, template, all_edges, resolutions, additional)
        if plans:
            if replay is None:
                measured_width = measure_guarded_divider_width(source, walls, donor, query, template, plans,
                    all_edges, raw, hull, additional)
            else:
                measured_width = replay_width(replay.width, shape, walls, donor, query, template,
                    plans, all_edges, raw, hull, additional)
        terminals = measure_connected_optical_terminals(source, rails, contacts, terminal_stock, query, additional,
            replay=None if replay is None else replay.terminals)
        interior_scenes = measure_guarded_divider_scenes(source, guards, roles, colors, stock_colors, hull,
            rails, connected_depths, additional, replay=None if replay is None else replay.interior_scenes,
            source_limits=None if terminals is None else terminals.source_limits)
        stock_plans = plan_guarded_stock_band(query, template, guards, walls, donor, all_edges, resolutions,
            measured_width, additional)
        if stock_plans:
            if replay is None:
                stock_band = measure_guarded_stock_band(source, walls, query, donor, stock_plans, measured_width,
                    raw, hull, additional)
            else:
                stock_band = replay_band(replay.qualified_stock_band, shape, walls, query, donor,
                    stock_plans, measured_width, all_edges, raw, hull, additional)
        rim_height = measure_native_rim_height(source, query, cross_traces, template, guards, interior_scenes,
            rails, connected_depths, measured_width, additional,
            replay=None if replay is None else replay.aperture_rim_height)
        whole_photo_coverage = measure_guarded_optical_coverage(source, rails, connected_depths, partition, terminals,
            interior_scenes, rim_height, additional, replay=None if replay is None else replay.whole_photo_coverage)
        scene_apertures = measure_guarded_scene_apertures(source, query, guards, roles, interior_scenes,
            whole_photo_coverage, stock_colors, rails, connected_depths, all_edges, bands, additional,
            replay=None if replay is None else replay.scene_apertures)
    bounds = divider_scene_bounds(partition, witnesses, GuardedDividerEvidenceWork(work, *scope_work))
    scenes = None
    if not guards:
        scenes = measure_connected_partition_scenes(source, walls, divider_rgbs, roles, colors, stock_colors,
            hull, rails, connected_depths, GuardedDividerEvidenceWork(work, *scope_work),
            replay=None if replay is None else replay.partition_scenes, leader=scan_end is not None,
            cross_traces=cross_traces, cell_size=(occupancy.long_step_px
                if occupancy.long_step_px == occupancy.cross_step_px else None))
        sides = complete_scene_sides(scenes, roles)
        if scan_end is not None:
            if not sides:
                return None
            roles = replace(roles, connected_scene_sides=sides, scan_end_faces=scan_end.faces)
            scan_end = replace(scan_end, leader_rgb_hex=divider_rgbs.pop(0))
        elif sides:
            stock_reads = measure_cross_stock(source, walls, divider_rgbs, bounds, query.trace_positions_px,
                cross_traces, shape, kernels, hull, GuardedDividerEvidenceWork(work, *scope_work),
                replay=None if replay is None else replay.partition_scenes)
            width_read = measure_partition_width(source, shape, query, template, walls, bounds, kernels,
                stock, hull, stripe_medians, stock_colors, GuardedDividerEvidenceWork(work, *scope_work),
                replay=None if replay is None or replay.partition_scenes is None else replay.partition_scenes.width_read)
            scenes = replace(scenes, stock_reads=stock_reads, width_read=width_read)
            roles = replace(roles, connected_scene_sides=sides)
        rail_height = measure_scan_rails(source, rails, connected_depths, bounds, cross_traces, hull,
            GuardedDividerEvidenceWork(work, *scope_work),
            replay=None if replay is None else replay.scan_rail_height)
    else:
        rail_height = None
    read = ConnectedDividerOrdinalRead(stock, stripe_medians, tuple(divider_rgbs),
        tuple(tuple(rows) for rows in medians), rails, guards, measured_width, interior_scenes, terminals,
        rim_height, stock_band, whole_photo_coverage, scene_apertures, scene_bounds=bounds, partition_scenes=scenes,
        scan_end=scan_end, scan_rail_height=rail_height)
    return read, tuple(colors), partition, roles
