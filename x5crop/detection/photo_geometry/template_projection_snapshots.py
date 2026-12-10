"""Numeric-only snapshots for rejected phase projection candidates.

This module deliberately stops at frozen ``SequenceFit`` and projection
records.  It does not retain output geometry, physical evidence, or any
selection authority.  The producer owns the original phase scope; the
collector only prices and retains the already-computed numeric state until
that scope can bind it back to its failed member.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace

from .template_member_numeric_work import (
    MemberNumericWork,
    MemberNumericWorkBoundExceeded,
    frozen_equality_work_bound,
)
from .template_model import MAX_TEMPLATE_FIT_PASSES, SequenceFit
from .template_phase_model import PhaseCandidateAuthorityProjection


_SNAPSHOT_HEADER_BYTES = 4096
_SNAPSHOT_NODE_BYTES = 64
_SNAPSHOT_HEADER_VISITS = 4096
_SNAPSHOT_NODE_VISITS = 17


def _strict_nonnegative_int(value: object, name: str) -> None:
    if type(value) is not int:
        raise TypeError(f"{name} must be an integer")
    if value < 0:
        raise ValueError(f"{name} must be non-negative")


@dataclass(frozen=True)
class ProjectionSnapshotPlan:
    """Explicit net source budget supplied by the phase producer owner."""

    maximum_value_visits: int
    maximum_retained_bytes: int
    maximum_snapshot_count: int
    planning_value_visits: int
    prior_source_peak_bytes: int
    original_phase_memory_bound: int

    def __post_init__(self) -> None:
        for value, name in (
            (self.maximum_value_visits, "maximum value visits"),
            (self.maximum_retained_bytes, "maximum retained bytes"),
            (self.maximum_snapshot_count, "maximum snapshot count"),
            (self.planning_value_visits, "planning value visits"),
            (self.prior_source_peak_bytes, "prior source peak bytes"),
            (self.original_phase_memory_bound, "original phase memory bound"),
        ):
            _strict_nonnegative_int(value, name)

    @property
    def admitted(self) -> bool:
        return (
            self.maximum_value_visits >= self.planning_value_visits
            and self.maximum_retained_bytes >= _SNAPSHOT_HEADER_BYTES
            and self.maximum_snapshot_count > 0
        )


def _validate_snapshot_state(
    input_fit: SequenceFit,
    checked_fit: SequenceFit,
    projection: PhaseCandidateAuthorityProjection,
    shape_node_count: int,
    *,
    verify_shape: bool = True,
) -> None:
    if not isinstance(input_fit, SequenceFit):
        raise TypeError("projection snapshot input fit must be typed")
    if not isinstance(checked_fit, SequenceFit):
        raise TypeError("projection snapshot checked fit must be typed")
    if not isinstance(projection, PhaseCandidateAuthorityProjection):
        raise TypeError("projection snapshot projection must be typed")
    if not projection.eligible:
        raise ValueError("projection snapshot requires an eligible projection")

    # Keep the complete input authority attached to the checked fit.  This is
    # a numeric identity check only; it does not establish physical evidence.
    from .template_phase_membership import _validate_projection_for_fit

    _validate_projection_for_fit(input_fit, checked_fit, projection)
    _strict_nonnegative_int(shape_node_count, "projection snapshot shape node count")
    if verify_shape:
        try:
            work = MemberNumericWork(shape_node_count)
            computed = frozen_equality_work_bound(
                (input_fit, checked_fit, projection),
                work,
            )
        except (MemberNumericWorkBoundExceeded, TypeError) as error:
            raise ValueError(
                "projection snapshot shape node count is not an exact frozen bound"
            ) from error
        if computed != shape_node_count or work.charged_work_units != shape_node_count:
            raise ValueError(
                "projection snapshot shape node count is not an exact frozen bound"
            )


@dataclass(frozen=True)
class PhaseProjectionSnapshot:
    """One eligible checked numeric state with no output authority."""

    scope_id: str
    record_ordinal: int
    input_fit: SequenceFit
    checked_fit: SequenceFit
    projection: PhaseCandidateAuthorityProjection
    shape_node_count: int
    scope: str = field(default="numeric_snapshot_only", init=False)

    def __post_init__(self) -> None:
        if type(self.scope_id) is not str or not self.scope_id:
            raise ValueError("projection snapshot scope identity must be non-empty")
        if type(self.record_ordinal) is not int or self.record_ordinal < 0:
            raise ValueError("projection snapshot record ordinal is invalid")
        _validate_snapshot_state(
            self.input_fit,
            self.checked_fit,
            self.projection,
            self.shape_node_count,
        )

    @property
    def retained_byte_bound(self) -> int:
        return _SNAPSHOT_HEADER_BYTES + _SNAPSHOT_NODE_BYTES * self.shape_node_count

    @property
    def value_visit_bound(self) -> int:
        return _SNAPSHOT_HEADER_VISITS + _SNAPSHOT_NODE_VISITS * self.shape_node_count

    def validate_member(self, member) -> None:
        """Bind this positive snapshot to its original failed member.

        The failed projection is compared by replacing only its outcome,
        basis, and reason.  In particular, declared role-removal provenance
        remains owned by the original projection record and is never inferred
        from the reason text.
        """

        from .template_phase_membership import PhaseCompetitionMember

        if not isinstance(member, PhaseCompetitionMember):
            raise TypeError("projection snapshot member must be typed")
        if member.input_fit != self.input_fit:
            raise ValueError("projection snapshot changed its input fit")
        if member.projected_fit is not None:
            raise ValueError("projection snapshot member unexpectedly retains a projected fit")
        if member.projection is None or member.projection.eligible:
            raise ValueError("projection snapshot member must retain the original failed projection")
        expected = replace(
            self.projection,
            outcome=member.projection.outcome,
            basis=None,
            reason=member.projection.reason,
        )
        if expected != member.projection:
            raise ValueError("projection snapshot lost the original failed projection binding")


@dataclass(frozen=True)
class ProjectionSnapshotWork:
    """Logical collector work and retained-state accounting."""

    plan: ProjectionSnapshotPlan
    charged_value_visit_bound: int
    peak_retained_byte_bound: int
    retained_byte_bound: int
    capture_attempt_count: int
    capture_record_count: int
    retained_snapshot_count: int
    scope_commit_count: int
    bound_exceeded: bool

    def __post_init__(self) -> None:
        if not isinstance(self.plan, ProjectionSnapshotPlan):
            raise TypeError("projection snapshot work requires its plan")
        for value, name in (
            (self.charged_value_visit_bound, "charged value visit bound"),
            (self.peak_retained_byte_bound, "peak retained byte bound"),
            (self.retained_byte_bound, "retained byte bound"),
            (self.capture_attempt_count, "capture attempt count"),
            (self.capture_record_count, "capture record count"),
            (self.retained_snapshot_count, "retained snapshot count"),
            (self.scope_commit_count, "scope commit count"),
        ):
            _strict_nonnegative_int(value, name)
        if type(self.bound_exceeded) is not bool:
            raise TypeError("projection snapshot bound status must be a bool")
        if self.charged_value_visit_bound > self.plan.maximum_value_visits:
            raise ValueError("projection snapshot visits exceed the supplied plan")
        if not (
            self.retained_byte_bound
            <= self.peak_retained_byte_bound
            <= self.plan.maximum_retained_bytes
        ):
            raise ValueError("projection snapshot retained bytes exceed the supplied plan")
        if not (
            self.retained_snapshot_count
            <= self.capture_record_count
            <= self.capture_attempt_count
            <= self.plan.maximum_snapshot_count
        ):
            raise ValueError("projection snapshot capture counts are inconsistent")
        if self.scope_commit_count > MAX_TEMPLATE_FIT_PASSES:
            raise ValueError("projection snapshot scope commits exceed the fixed pass bound")
        if not self.plan.admitted:
            if (
                self.charged_value_visit_bound
                or self.peak_retained_byte_bound
                or self.retained_byte_bound
                or self.capture_attempt_count
                or self.capture_record_count
                or self.retained_snapshot_count
                or not self.bound_exceeded
            ):
                raise ValueError("an unadmitted projection snapshot plan performed work")


@dataclass(frozen=True)
class PhaseProjectionSnapshotPortfolio:
    """Prepared-lane numeric snapshots, never a placement or output result."""

    plan: ProjectionSnapshotPlan
    snapshots: tuple[PhaseProjectionSnapshot, ...]
    work: ProjectionSnapshotWork

    def __post_init__(self) -> None:
        if not isinstance(self.plan, ProjectionSnapshotPlan):
            raise TypeError("projection snapshot portfolio requires its plan")
        if not isinstance(self.work, ProjectionSnapshotWork):
            raise TypeError("projection snapshot portfolio requires its work")
        if self.plan != self.work.plan:
            raise ValueError("projection snapshot portfolio changed its plan")
        if not isinstance(self.snapshots, tuple):
            raise TypeError("projection snapshot portfolio requires a tuple")
        if any(not isinstance(item, PhaseProjectionSnapshot) for item in self.snapshots):
            raise TypeError("projection snapshot portfolio contains an untyped snapshot")
        if len(self.snapshots) != self.work.retained_snapshot_count:
            raise ValueError("projection snapshot portfolio count disagrees with work")
        retained = sum(item.retained_byte_bound for item in self.snapshots)
        if retained != self.work.retained_byte_bound:
            raise ValueError("projection snapshot portfolio bytes disagree with work")
        if self.work.bound_exceeded and self.snapshots:
            raise ValueError("bound-exceeded projection snapshot portfolio retains a prefix")
        if not self.work.bound_exceeded and self.work.capture_record_count != len(self.snapshots):
            raise ValueError("projection snapshot portfolio dropped a successful record")
        self._validate_duplicate_values()

    def _validate_duplicate_values(self) -> None:
        values: dict[tuple[str, int], PhaseProjectionSnapshot] = {}
        for snapshot in self.snapshots:
            key = (snapshot.scope_id, snapshot.record_ordinal)
            previous = values.get(key)
            if previous is not None and previous != snapshot:
                raise ValueError("duplicate projection snapshot key changed numeric state")
            values[key] = snapshot

    def lookup(self, scope_id: str, record_ordinal: int) -> PhaseProjectionSnapshot | None:
        if type(scope_id) is not str or not scope_id:
            raise ValueError("projection snapshot lookup scope identity is invalid")
        if type(record_ordinal) is not int or record_ordinal < 0:
            raise ValueError("projection snapshot lookup record ordinal is invalid")
        matches = tuple(
            item
            for item in self.snapshots
            if item.scope_id == scope_id and item.record_ordinal == record_ordinal
        )
        return None if not matches else matches[0]


@dataclass(frozen=True)
class _PendingProjectionSnapshot:
    record_ordinal: int
    input_fit: SequenceFit
    checked_fit: SequenceFit
    projection: PhaseCandidateAuthorityProjection
    shape_node_count: int


class ProjectionSnapshotCapture:
    """Mutable, source-local collector for already-computed numeric states."""

    def __init__(self, plan: ProjectionSnapshotPlan):
        if not isinstance(plan, ProjectionSnapshotPlan):
            raise TypeError("projection snapshot capture requires a plan")
        self.plan = plan
        self._charged = plan.planning_value_visits if plan.admitted else 0
        self._peak = 0
        self._retained = 0
        self._attempts = 0
        self._records = 0
        self._retained_count = 0
        self._scope_commits = 0
        self._bound = not plan.admitted
        self._pending: list[_PendingProjectionSnapshot] = []
        self._snapshots: list[PhaseProjectionSnapshot] = []
        self._finished = False

    @property
    def work(self) -> ProjectionSnapshotWork:
        return ProjectionSnapshotWork(
            plan=self.plan,
            charged_value_visit_bound=self._charged,
            peak_retained_byte_bound=self._peak,
            retained_byte_bound=self._retained,
            capture_attempt_count=self._attempts,
            capture_record_count=self._records,
            retained_snapshot_count=self._retained_count,
            scope_commit_count=self._scope_commits,
            bound_exceeded=self._bound,
        )

    def reserve_source_measurement(self, plan: ProjectionSnapshotPlan) -> None:
        """Keep numeric work already captured before sharing its remaining source pool."""
        self._ensure_open()
        old = self.plan
        if (not isinstance(plan, ProjectionSnapshotPlan) or plan.admitted != old.admitted
                or plan.maximum_snapshot_count != old.maximum_snapshot_count
                or plan.planning_value_visits != old.planning_value_visits
                or plan.original_phase_memory_bound != old.original_phase_memory_bound
                or not self._charged <= plan.maximum_value_visits <= old.maximum_value_visits
                or not self._peak <= plan.maximum_retained_bytes <= old.maximum_retained_bytes):
            raise ValueError("source measurement displaced previously captured phase work")
        self.plan = plan

    def _ensure_open(self) -> None:
        if self._finished:
            raise RuntimeError("projection snapshot capture is already finished")

    def _clear_retained(self) -> None:
        self._pending.clear()
        self._snapshots.clear()
        self._retained = 0
        self._retained_count = 0

    def _mark_bound(self) -> None:
        self._bound = True
        self._clear_retained()

    def _charge(self, value: int) -> None:
        if value < 0 or self._charged + value > self.plan.maximum_value_visits:
            raise RuntimeError("projection snapshot charge exceeded the supplied plan")
        self._charged += value

    def capture(
        self,
        record_ordinal: int,
        input_fit: SequenceFit,
        checked_fit: SequenceFit,
        projection: PhaseCandidateAuthorityProjection,
    ) -> None:
        self._ensure_open()
        if self._bound:
            return
        if self._attempts >= self.plan.maximum_snapshot_count:
            self._mark_bound()
            return
        remaining = self.plan.maximum_value_visits - self._charged
        self._attempts += 1
        if remaining < _SNAPSHOT_HEADER_VISITS:
            self._mark_bound()
            return

        if type(record_ordinal) is not int or record_ordinal < 0:
            raise ValueError("projection snapshot record ordinal is invalid")
        if not isinstance(input_fit, SequenceFit):
            raise TypeError("projection snapshot input fit must be typed")
        if not isinstance(checked_fit, SequenceFit):
            raise TypeError("projection snapshot checked fit must be typed")
        if not isinstance(projection, PhaseCandidateAuthorityProjection):
            raise TypeError("projection snapshot projection must be typed")
        if not projection.eligible:
            raise ValueError("projection snapshot capture requires an eligible projection")

        # Reserve the fixed metadata header before any frozen triple scan.  A
        # failed forecast still leaves this conservative peak in the receipt.
        if self._retained + _SNAPSHOT_HEADER_BYTES > self.plan.maximum_retained_bytes:
            self._mark_bound()
            return
        self._peak = max(self._peak, self._retained + _SNAPSHOT_HEADER_BYTES)

        forecast = MemberNumericWork(
            (remaining - _SNAPSHOT_HEADER_VISITS) // _SNAPSHOT_NODE_VISITS
        )
        try:
            shape_node_count = frozen_equality_work_bound(
                (input_fit, checked_fit, projection),
                forecast,
            )
        except MemberNumericWorkBoundExceeded:
            self._charge(
                _SNAPSHOT_HEADER_VISITS
                + _SNAPSHOT_NODE_VISITS * forecast.charged_work_units
            )
            self._mark_bound()
            return
        except TypeError:
            self._charge(
                _SNAPSHOT_HEADER_VISITS
                + _SNAPSHOT_NODE_VISITS * forecast.charged_work_units
            )
            self._mark_bound()
            raise

        charge = _SNAPSHOT_HEADER_VISITS + _SNAPSHOT_NODE_VISITS * shape_node_count
        self._charge(charge)
        retained = _SNAPSHOT_HEADER_BYTES + _SNAPSHOT_NODE_BYTES * shape_node_count
        if self._retained + retained > self.plan.maximum_retained_bytes:
            self._mark_bound()
            return
        self._peak = max(self._peak, self._retained + retained)

        self._pending.append(
            _PendingProjectionSnapshot(
                record_ordinal=record_ordinal,
                input_fit=input_fit,
                checked_fit=checked_fit,
                projection=projection,
                shape_node_count=shape_node_count,
            )
        )
        self._retained += retained
        self._records += 1
        self._retained_count += 1

    def commit_scope(self, scope) -> None:
        self._ensure_open()
        from .template_phase_membership import PhaseCompetitionScope

        if not isinstance(scope, PhaseCompetitionScope):
            raise TypeError("projection snapshot scope must be typed")
        if self._scope_commits >= MAX_TEMPLATE_FIT_PASSES:
            raise ValueError("projection snapshot scope commits exceed the fixed pass bound")
        self._scope_commits += 1
        if self._bound or not self._pending:
            return

        committed: list[PhaseProjectionSnapshot] = []
        for pending in self._pending:
            if pending.record_ordinal >= len(scope.members):
                raise ValueError("projection snapshot record leaves its phase scope")
            member = scope.members[pending.record_ordinal]
            snapshot = PhaseProjectionSnapshot(
                scope_id=scope.scope_id,
                record_ordinal=pending.record_ordinal,
                input_fit=pending.input_fit,
                checked_fit=pending.checked_fit,
                projection=pending.projection,
                shape_node_count=pending.shape_node_count,
            )
            snapshot.validate_member(member)
            committed.append(snapshot)

        self._snapshots.extend(committed)
        self._pending.clear()

    def finish(self) -> PhaseProjectionSnapshotPortfolio:
        self._ensure_open()
        if self._pending:
            raise ValueError("projection snapshot capture has uncommitted states")
        self._finished = True
        return PhaseProjectionSnapshotPortfolio(
            plan=self.plan,
            snapshots=tuple(self._snapshots),
            work=self.work,
        )


__all__ = [
    "ProjectionSnapshotPlan",
    "PhaseProjectionSnapshot",
    "ProjectionSnapshotWork",
    "PhaseProjectionSnapshotPortfolio",
    "ProjectionSnapshotCapture",
]
