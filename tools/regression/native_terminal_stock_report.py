"""Bind terminal and separator proofs to the current source report."""

from x5crop.detection.evidence.content_occupancy_model import ContentOccupancyObservationSet
from x5crop.detection.photo_geometry.aggregate_edge_support import placement_sequence_edges_with_material_support
from x5crop.detection.photo_geometry.native_contact_separator import NativeContactSeparatorRead
from x5crop.detection.photo_geometry.observation_types import SeparatorBandMeasurementBasis
from x5crop.detection.photo_geometry.outer_material import observe_outer_material_boundaries
from x5crop.detection.photo_geometry.template_contact import ContactEdgeObservation, observe_contact_edges
from x5crop.detection.photo_geometry.template_direct_role_authority import intrinsic_direct_role_authority_bases
from x5crop.run_local_identity import source_identity_scope

from .native_compartment_validation import _RasterWorkReplay, _registered_raster_inputs
from .native_contact_separator_validation import replay_native_contact_separators
from .native_terminal_stock_faces_validation import TerminalStockReplayInputs, replay_terminal_stock_faces


def validate_terminal_stock_report(stage, lane, measurement, plan, work, *, read_proof):
    original_contacts = lane.get("contact_edge_observations", ())
    if stage is None:
        if "native_contact_separator_reads" in lane or any(
                item.get("separator_refutation") is not None for item in original_contacts):
            raise ValueError("contact separator evidence requires its original measured stock")
        return (), ()
    contacts = tuple(read_proof(item, ContactEdgeObservation) for item in original_contacts)

    source_id, lane_id = measurement["source_id"], lane["lane_id"]
    registered = _registered_raster_inputs(stage, lane, read_proof)
    source_measurements = registered.polarity_source.measurements
    query, edges, raw_bands = registered.query, registered.sequence_edges, registered.raw_bands
    original = plan.template_spec
    extent = measurement["source_extent"]
    shape = ((extent["width"], extent["height"]) if query.boundary_axis.value == "x"
             else (extent["height"], extent["width"]))
    (content,) = tuple(read_proof(item, ContentOccupancyObservationSet)
                       for item in lane["native_raster_content"] if item["lane_id"] == lane_id)
    with source_identity_scope():
        outer = observe_outer_material_boundaries(raw_bands, (*registered.cross_resolutions, *registered.broad_resolutions),
            edges, direction=original.direction, maximum_material_width_px=registered.maximum_gap,
            intrinsic_authority_edge_ids=frozenset(intrinsic_direct_role_authority_bases(edges, source_measurements)))
    terminal = replay_terminal_stock_faces(stage,
        TerminalStockReplayInputs(source_id, lane_id, query, shape, edges, raw_bands, registered.points,
            outer, content, original.direction, registered.maximum_gap, work,
            (*registered.cross_edges, *registered.broad_edges), (*registered.cross_resolutions, *registered.broad_resolutions),
            source_measurements))
    reference = next(read.reference for attempt in stage.attempts for read in attempt.stock_reads
                     if read.evidence is not None)
    steps = _RasterWorkReplay(work)
    for step in terminal.consumed_work:
        steps.reserve(step.stage, step.value_visit_bound, step.live_byte_bound - steps.budget.retained_bytes,
                      retain=step.new_retained_byte_bound)
    aggregate_bases = (SeparatorBandMeasurementBasis.CROSS_HEIGHT_AGGREGATE,
                       SeparatorBandMeasurementBasis.BROAD_MATERIAL_TRACE)
    topology = placement_sequence_edges_with_material_support(
        edges, tuple(band for band in registered.bands if band.measurement_basis in aggregate_bases), ())
    contact_keys = tuple(("contact-edge", (contact.physical_edge_id,
                         tuple(basis.value for basis in contact.authority_bases)), contact.observation_id)
                         for contact in contacts)
    with source_identity_scope(registered_keys=contact_keys):
        original_contacts = observe_contact_edges(topology, registered.bands, source_measurements)
    reads = tuple(read_proof(item, NativeContactSeparatorRead) for item in lane["native_contact_separator_reads"])
    refutations = replay_native_contact_separators(shape, query, original_contacts, topology, registered.broad_edges,
        source_measurements, content, reference, original.gap_prior_px.maximum, reads, steps,
        minimum_photo_width=registered.physical_width.minimum,
        measured_bands=tuple(item for item in raw_bands if item.measurement_basis == SeparatorBandMeasurementBasis.DIRECT_TRACE))
    if any(contact.separator_refutation != refutations.get(contact.observation_id) for contact in contacts):
        raise ValueError("phase contacts changed their independently replayed separator evidence")
    return terminal.protections, reads
