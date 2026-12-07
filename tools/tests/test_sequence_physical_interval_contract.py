"""Regression tests for physical sequence intervals after source-W consumption.

The model-role hull is a fit statistic.  A directly observed native role's
full interval is the physical fact that must constrain the shared sequence
state, even when source W causes the fit to be re-realized.
"""

from __future__ import annotations

from dataclasses import replace
import unittest

import numpy as np
from scipy.optimize import linprog

from tools.tests.template_test_support import (
    phase_edge, phase_template, placement_sequence, unavailable_nominal_grid_prior,
)
from tools.tests.test_native_grid_association_contract import _phase
from x5crop.detection.photo_geometry.template_feasible_geometry import (
    sequence_feasible_system,
)
from x5crop.detection.photo_geometry.template_frame_width import (
    SourceFrameWidthAuthority,
    SourceFrameWidthAuthorityPlacementScope,
    apply_placement_source_frame_width,
)
from x5crop.detection.photo_geometry.template_model import (
    SequenceBindingUse,
    SourceFrameWidthAuthorityBasis,
)
from x5crop.detection.photo_geometry.template_lattice_authority import assess_global_lattice_authority
from x5crop.detection.photo_geometry.template_native_grid_association import assess_native_grid_association
from x5crop.detection.photo_geometry.template_phase_model import (
    GlobalLatticeAuthorityEvidence, TemplatePhaseInput,
)
from x5crop.detection.photo_geometry.template_member_refutation import phase_member_physical_refutation
from x5crop.domain import EvidenceState, FiniteInterval, ObservationId


PHASE_INTERVAL = FiniteInterval(18.0, 22.0)


def _physical_fit(*, count: int, native_frame: int, wide_width: bool = False):
    """Build a typed fit with a broad native full interval and tight fit hull."""

    if native_frame <= 0 or native_frame > count:
        raise ValueError("native fixture frame is outside the template")
    template = phase_template(count)
    original = placement_sequence(template)
    positions = tuple(
        value
        for ordinal in range(count)
        for value in (20.0 + ordinal * 120.0, 120.0 + ordinal * 120.0)
    )
    lattice = replace(
        original.phase_lattice_fit,
        cycle_phase_interval_px=PHASE_INTERVAL,
        canonical_cycle_phase_px=20.0,
        absolute_phase_interval_px=PHASE_INTERVAL,
        canonical_absolute_phase_px=20.0,
    )
    bindings = list(original.role_bindings)
    model_intervals = []
    full_intervals = []
    for frame_ordinal in range(1, count + 1):
        start_index = 2 * (frame_ordinal - 1)
        start, end = positions[start_index : start_index + 2]
        broad = (FiniteInterval(start - 2.0, start + 2.0),
                 FiniteInterval(end - 2.0, end + 2.0))
        if frame_ordinal == native_frame:
            fit_intervals = (
                FiniteInterval(start - 0.1, start + 0.1),
                FiniteInterval(end - 0.1, end + 0.1),
            )
            for index, (coordinate, fit_interval, full_interval) in enumerate(
                zip((start, end), fit_intervals, broad, strict=True),
                start=start_index,
            ):
                binding = bindings[index]
                assert binding is not None
                bindings[index] = replace(
                    binding,
                    use=SequenceBindingUse.PHASE_ANCHOR,
                    canonical_position_px=coordinate,
                    fit_position_interval_px=fit_interval,
                    full_position_interval_px=full_interval,
                )
            model_intervals.extend(fit_intervals)
        else:
            bindings[start_index] = None
            bindings[start_index + 1] = None
            model_intervals.extend(broad)
        full_intervals.extend(broad)
    width = FiniteInterval(99.0, 101.0) if wide_width else template.frame_width_px
    pitch_fit = replace(
        original.pitch_fit,
        frame_width_px=width,
        canonical_frame_width_px=100.0,
        pitch_interval_px=FiniteInterval.exact(120.0),
        canonical_pitch_px=120.0,
        gap_interval_px=FiniteInterval.exact(20.0),
    )
    return replace(
        original,
        phase_lattice_fit=lattice,
        pitch_fit=pitch_fit,
        model_role_positions_px=positions,
        model_role_intervals_px=tuple(model_intervals),
        model_full_role_intervals_px=tuple(full_intervals),
        role_bindings=tuple(bindings),
        phase_support_coverage=1.0,
    )


def _single_frame_width_authority(fit) -> SourceFrameWidthAuthority:
    identities = tuple(
        binding.observation_id
        for binding in fit.role_bindings
        if binding is not None
    )
    return SourceFrameWidthAuthority(
        authority_id="sequence-physical-interval:test-width",
        state=EvidenceState.SUPPORTED,
        placement_scope=SourceFrameWidthAuthorityPlacementScope.RESOLVED_PLACEMENT,
        placement_integer_slot_offset=fit.phase_lattice_fit.integer_slot_offset,
        placement_phase_anchor_observation_ids=tuple(
            binding.observation_id
            if binding is not None and binding.use == SequenceBindingUse.PHASE_ANCHOR
            else None
            for binding in fit.role_bindings
        ),
        supporting_role_observation_ids=tuple(
            binding.observation_id if binding is not None else None
            for binding in fit.role_bindings
        ),
        basis=SourceFrameWidthAuthorityBasis.COMPLETE_SINGLE_FRAME,
        supporting_frame_ordinals=(1,),
        supporting_constraint_ids=(),
        width_px=FiniteInterval.exact(100.0),
        canonical_width_px=100.0,
        observation_ids=tuple(sorted(identities, key=str)),
        failure_kind=None,
        reason=None,
    )


def _phase_extrema(fit, authority=None) -> tuple[float, float]:
    system, _roles = sequence_feasible_system(fit, authority)
    extrema = []
    for sign in (1.0, -1.0):
        objective = np.zeros(len(system.bounds), dtype=np.float64)
        objective[0] = sign
        result = linprog(
            objective,
            A_ub=system.inequalities[0],
            b_ub=system.inequalities[1],
            bounds=system.bounds,
            method="highs",
        )
        if not result.success:
            raise AssertionError(result.message)
        extrema.append(result.fun if sign > 0 else -result.fun)
    return tuple(extrema)


def _uncompiled_global_fit(*, native_shift=0.0):
    """Three independent native anchors, deliberately tighter statistical boxes."""
    fit = _physical_fit(count=3, native_frame=1)
    original = placement_sequence(fit.template)
    bindings = list(fit.role_bindings)
    bindings[4] = original.role_bindings[4]
    full = list(fit.model_full_role_intervals_px)
    for role in (0, 1, 4):
        coordinate = fit.model_role_positions_px[role] + native_shift
        bindings[role] = replace(
            bindings[role], use=SequenceBindingUse.PHASE_ANCHOR,
            canonical_position_px=coordinate,
            fit_position_interval_px=FiniteInterval(coordinate - .1, coordinate + .1),
            full_position_interval_px=FiniteInterval(coordinate - 1., coordinate + 1.),
        )
        full[role] = FiniteInterval(min(coordinate - 1., fit.model_role_positions_px[role]),
                                   max(coordinate + 1., fit.model_role_positions_px[role]))
    for role in (2, 3, 5):
        coordinate = fit.model_role_positions_px[role]
        full[role] = FiniteInterval(coordinate - .1, coordinate + .1)
    fit = replace(fit, role_bindings=tuple(bindings), model_full_role_intervals_px=tuple(full),
        model_role_intervals_px=tuple(FiniteInterval.exact(p) for p in fit.model_role_positions_px),
        phase_lattice_fit=replace(fit.phase_lattice_fit,
            cycle_phase_interval_px=FiniteInterval(19.9, 20.1),
            absolute_phase_interval_px=FiniteInterval(19.9, 20.1)))
    authority = assess_global_lattice_authority(fit, TemplatePhaseInput(
        observations=(), separator_bands=(), template=fit.template,
        scale_px_per_mm=None, holder_span_px=None, phase_authority_px=None,
        calibrated_nominal_grid_prior=unavailable_nominal_grid_prior(fit.template)))
    if authority.state != EvidenceState.SUPPORTED:
        raise AssertionError('fixture must have independent rank-three native coordinates')
    return fit, authority


class SequencePhysicalIntervalContractTest(unittest.TestCase):
    def test_uncompiled_global_domain_does_not_consume_statistical_phase_or_role_boxes(self):
        fit, authority = _uncompiled_global_fit()
        self.assertIsNone(fit.calibrated_nominal_grid_fit_state)
        self.assertEqual(_phase_extrema(fit, authority), (19.0, 21.0))
        # The no-authority call remains a proposal, with no new permission.
        self.assertEqual(_phase_extrema(fit), (19.9, 20.1))

    def test_disjoint_fit_phase_cannot_falsely_refute_authorized_native_state(self):
        fit, authority = _uncompiled_global_fit(native_shift=2.)
        self.assertEqual(_phase_extrema(fit, authority), (21.0, 23.0))
        phase = replace(_phase(fit, direct_roles=(0, 1, 4)), global_lattice_authority=authority)
        proof = assess_native_grid_association(phase)
        self.assertIsNotNone(proof)
        self.assertTrue(all(f.joint_system_feasible for f in proof.facts))
        self.assertFalse(any(f.state == EvidenceState.CONTRADICTED for f in proof.facts))
        self.assertIsNone(phase_member_physical_refutation(None, proof))

    def test_registered_physical_phase_still_limits_uncompiled_global_domain(self):
        fit, _ = _uncompiled_global_fit(native_shift=2.)
        binding = fit.role_bindings[0]
        observed = replace(phase_edge(str(binding.observation_id), binding.canonical_position_px),
            fit_position_interval_px=binding.fit_position_interval_px,
            full_position_interval_px=binding.full_position_interval_px)
        authority = assess_global_lattice_authority(fit, TemplatePhaseInput(
            observations=(observed,), separator_bands=(), template=fit.template,
            scale_px_per_mm=None, holder_span_px=None,
            phase_authority_px=FiniteInterval(22., 22.5),
            global_lattice_evidence=GlobalLatticeAuthorityEvidence(
                phase_observation_ids=(fit.role_bindings[0].observation_id,)),
            calibrated_nominal_grid_prior=unavailable_nominal_grid_prior(fit.template)))
        self.assertEqual(_phase_extrema(fit, authority), (22., 22.5))

    def test_model_hull_change_cannot_shrink_native_full_phase_states(self):
        narrow_fit = _physical_fit(count=2, native_frame=2)
        wide_fit = replace(
            narrow_fit,
            model_role_intervals_px=narrow_fit.model_full_role_intervals_px,
        )

        self.assertEqual(narrow_fit.role_bindings[:2], (None, None))
        self.assertEqual(
            narrow_fit.model_full_role_intervals_px[2:],
            (FiniteInterval(138.0, 142.0), FiniteInterval(238.0, 242.0)),
        )
        self.assertEqual(
            (narrow_fit.pitch_fit.frame_width_px.minimum, narrow_fit.pitch_fit.frame_width_px.maximum),
            (100.0, 100.0),
        )
        self.assertEqual(
            (narrow_fit.pitch_fit.pitch_interval_px.minimum, narrow_fit.pitch_fit.pitch_interval_px.maximum),
            (120.0, 120.0),
        )
        self.assertEqual(narrow_fit.model_full_role_intervals_px, wide_fit.model_full_role_intervals_px)
        self.assertEqual(narrow_fit.phase_lattice_fit, wide_fit.phase_lattice_fit)
        self.assertEqual(narrow_fit.pitch_fit, wide_fit.pitch_fit)

        expected = (18.0, 22.0)
        self.assertEqual(_phase_extrema(wide_fit), expected)
        self.assertEqual(_phase_extrema(narrow_fit), expected)

    def test_source_w_rerealization_preserves_full_native_projection(self):
        fit = _physical_fit(count=1, native_frame=1, wide_width=True)
        phase = _phase(fit, direct_roles=(0, 1))
        authority = _single_frame_width_authority(fit)
        before_full = fit.model_full_role_intervals_px

        selected = apply_placement_source_frame_width(phase, authority)
        self.assertIsNotNone(selected.best)
        assert selected.best is not None
        self.assertEqual(selected.best.model_full_role_intervals_px, before_full)
        self.assertEqual(
            selected.best.model_full_role_intervals_px,
            (FiniteInterval(18.0, 22.0), FiniteInterval(118.0, 122.0)),
        )
        self.assertEqual(selected.best.model_role_positions_px, (20.0, 120.0))
        self.assertEqual(
            (selected.best.pitch_fit.frame_width_px.minimum, selected.best.pitch_fit.frame_width_px.maximum),
            (100.0, 100.0),
        )
        self.assertEqual(
            (selected.best.pitch_fit.pitch_interval_px.minimum, selected.best.pitch_fit.pitch_interval_px.maximum),
            (120.0, 120.0),
        )
        self.assertEqual(selected.best.pitch_fit.gap_interval_px, FiniteInterval.exact(20.0))
        self.assertEqual(_phase_extrema(selected.best), (18.0, 22.0))


if __name__ == "__main__":
    unittest.main()
