"""One remaining historical-member budget for exact frozen numeric reuse."""

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import fields, is_dataclass
from enum import Enum
from math import copysign


class MemberNumericWorkBoundExceeded(RuntimeError):
    pass


class MemberNumericMemoryBoundExceeded(RuntimeError):
    pass


class MemberNumericWork:
    def __init__(self, maximum_work_units, *, maximum_temporary_bytes=None):
        if type(maximum_work_units) is not int or maximum_work_units < 0:
            raise ValueError('member numeric work requires its actual remaining allowance')
        if (maximum_temporary_bytes is not None
                and (type(maximum_temporary_bytes) is not int or maximum_temporary_bytes < 0)):
            raise ValueError('member numeric memory requires its actual remaining allowance')
        self.maximum_work_units = maximum_work_units
        self.maximum_temporary_bytes = maximum_temporary_bytes
        self.comparison_units = self.direction_units = self.materialization_units = 0
        self.direction_verification_count = 0
        self.composition_count = self.projection_count = self.projection_extreme_count = 0
        self.output_count = self.common_output_count = self.budget_count = 0
        self.rebound_output_count = 0
        self.peak_temporary_bytes = 0

    @property
    def charged_work_units(self):
        return self.comparison_units + self.direction_units + self.materialization_units

    def charge(self, units, kind='comparison'):
        if type(units) is not int or units < 0 or kind not in ('comparison', 'direction', 'materialization'):
            raise ValueError('member numeric charge lost its bounded operation')
        if self.charged_work_units + units > self.maximum_work_units:
            raise MemberNumericWorkBoundExceeded('conditional native numeric work bound exceeded')
        field = kind + '_units'
        setattr(self, field, getattr(self, field) + units)

    def reserve_temporary_bytes(self, bound):
        if type(bound) is not int or bound < 0:
            raise ValueError('member numeric memory lost its typed bound')
        if self.maximum_temporary_bytes is not None and bound > self.maximum_temporary_bytes:
            raise MemberNumericMemoryBoundExceeded('conditional native numeric memory bound exceeded')
        self.peak_temporary_bytes = max(self.peak_temporary_bytes, bound)


_ACTIVE_MEMBER_NUMERIC_WORK = ContextVar('x5crop_member_numeric_work', default=None)


@contextmanager
def member_numeric_work_scope(work):
    if not isinstance(work, MemberNumericWork):
        raise TypeError('conditional numeric scope lost its remaining work ledger')
    active = _ACTIVE_MEMBER_NUMERIC_WORK.get()
    if active is work:
        yield
        return
    if active is not None:
        raise ValueError('conditional numeric work cannot reset an active member allowance')
    token = _ACTIVE_MEMBER_NUMERIC_WORK.set(work)
    try:
        yield
    finally:
        _ACTIVE_MEMBER_NUMERIC_WORK.reset(token)


def charge_native_direction_verification(top, bottom):
    work = _ACTIVE_MEMBER_NUMERIC_WORK.get()
    if work is not None:
        from .template_native_cross_directions import independent_native_cross_direction_bounds
        bound = independent_native_cross_direction_bounds(top, bottom)
        work.reserve_temporary_bytes(bound.peak_temporary_byte_bound)
        work.charge(bound.value_visit_bound, 'direction')
        work.direction_verification_count += 1


def exact_frozen_value_equal(first, second, work, *, signed_zero=False):
    """Charge stable field/tuple/scalar comparison events before executing them.

    There is no float tolerance, ID normalization, hash-only acceptance or
    pointer-dependent receipt. Frozen containers are traversed even when they
    share a Python object, so JSON replay has the same logical work. IDs are
    scalar comparisons; their already bounded source metadata is not hashed.
    A caller must name any provenance exception outside this function and
    independently bind both of its real parents.
    """
    work.charge(1)
    if type(first) is not type(second):
        return False
    if is_dataclass(first):
        members = tuple(field for field in fields(first) if field.init)
        work.charge(len(members))
        return all(exact_frozen_value_equal(getattr(first, field.name), getattr(second, field.name), work,
                                            signed_zero=signed_zero)
                   for field in members)
    if isinstance(first, tuple):
        if len(first) != len(second):
            return False
        return all(exact_frozen_value_equal(a, b, work, signed_zero=signed_zero)
                   for a, b in zip(first, second, strict=True))
    if signed_zero and isinstance(first, float) and first == second == 0.:
        return copysign(1., first) == copysign(1., second)
    if isinstance(first, str):
        return first == second
    if isinstance(first, (float, bool, type(None))):
        return first == second
    if isinstance(first, int):
        return first == second
    # All admitted numeric inputs use frozen dataclasses, tuples and scalar
    # values. Unknown mutable/container types cannot acquire a reuse proof.
    return isinstance(first, Enum) and first is second


def frozen_equality_work_bound(value, work):
    """Count the complete frozen ``==`` shape, paying before each forecast visit.

    Dataclass equality includes derived compare fields as well as input fields.
    The returned scalar can reserve a later full comparison; no object cache or
    successful-prefix proof is produced by this traversal.
    """
    work.charge(1)
    if is_dataclass(value):
        members = tuple(field for field in fields(value) if field.compare)
        work.charge(len(members))
        return 1 + len(members) + sum(frozen_equality_work_bound(getattr(value, field.name), work)
                                     for field in members)
    if isinstance(value, tuple):
        return 1 + sum(frozen_equality_work_bound(item, work) for item in value)
    if isinstance(value, (str, float, bool, int, type(None), Enum)):
        return 1
    raise TypeError('conditional comparison bound requires a frozen numeric value')
