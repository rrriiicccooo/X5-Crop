from __future__ import annotations

import inspect
import itertools
import sys
import types
import unittest

from tools.tests.measurement_fixture_support import _broad_point
from tools.tests.broad_association_fixture_support import broad_material_tail_fixture
from x5crop.detection.photo_geometry import broad_material_association as association
from x5crop.detection.photo_geometry import physical_trace_association
from x5crop.detection.photo_geometry.cross_height_transition_measurement import spatial_region_trace_ordinals


_ASSOCIATION_ROOTS = {'associate_broad_material', 'associate_physical_trace_peaks'}


def _association_frame_matches(frame, module_name):
    actual = frame.f_globals.get('__name__')
    return actual == module_name or (
        module_name == association.__name__
        and actual == physical_trace_association.__name__
    )


def _numeric_mask_slots(value):
    digits = (value.bit_length() + sys.int_info.bits_per_digit - 1) // sys.int_info.bits_per_digit
    return (digits * sys.int_info.sizeof_digit + 7) // 8


def _storage_snapshot(frame, event, argument, module_name):
    """Count independent live owners, including aliases in suspended callers."""
    owners, seen, entries = [], {}, []
    receipt = None

    def owner(value, slots, kind, holder):
        identity = id(value)
        if identity in seen:
            seen[identity]['holders'].append(holder)
            return False
        record = {'id': identity, 'kind': kind, 'slots': slots, 'holders': [holder]}
        owners.append(record)
        seen[identity] = record
        return True

    def container(value, holder):
        if isinstance(value, (list, tuple, set, frozenset)):
            owner(value, len(value), 'index_container', holder)

    def mask(value, holder):
        if isinstance(value, int):
            owner(value, _numeric_mask_slots(value), 'mask', holder)

    def ranges(value, holder):
        if isinstance(value, dict) and owner(value, len(value), 'range_keys', holder):
            for rank, pair in enumerate(value.values()):
                container(pair, f'{holder}.values[{rank}]')

    def bounds(value, holder):
        if isinstance(value, tuple) and len(value) == 4 and owner(value, 2, 'bound_endpoints', holder):
            container(value[2], holder+'.lower_owners')
            container(value[3], holder+'.upper_owners')

    def updated(value, holder):
        if isinstance(value, tuple) and len(value) == 2 and owner(value, 0, 'updated_pair', holder):
            container(value[0], holder+'.required')
            bounds(value[1], holder+'.bounds')

    def quota_endpoints(value, holder):
        if isinstance(value, tuple) and owner(value, 0, 'quota_groups', holder):
            for rank, group in enumerate(value):
                container(group, f'{holder}[{rank}]')

    cursor, stack_rank = frame, 0
    while cursor:
        if _association_frame_matches(cursor, module_name):
            values, name = cursor.f_locals, cursor.f_code.co_name
            label = f'{stack_rank}:{name}'
            if name == 'visit':
                current_mask = values.get('mask')
                entry_count = values.get('entry_count')
                if isinstance(entry_count, int):
                    entries.append({
                        'frame_id': id(cursor), 'stack_rank': stack_rank,
                        'entry_count': entry_count,
                        'current_count': current_mask.bit_count() if isinstance(current_mask, int) else None,
                        'entry_required_count': values.get('entry_required_count'),
                        'entry_range_count': values.get('entry_range_count'),
                        'references': values.get('references'),
                        'scratch_references': values.get('scratch_references'),
                        'required_is_released': values.get('required') is None,
                        'ranges_is_released': values.get('ranges') is None,
                        'mask_slots': values.get('mask_references'),
                    })
                for key in ('required', 'pool', 'filtered', 'required_set', 'duplicates',
                            'forced', 'optional', 'conflict', 'indices', 'region_counts',
                            'remove', 'old_component', 'source_pool'):
                    container(values.get(key), label+'.'+key)
                for key in ('mask', 'new_mask', 'base', 'removed', 'difference', 'child_mask', 'old', '_'):
                    mask(values.get(key), label+'.'+key)
                ranges(values.get('ranges'), label+'.ranges')
                ranges(values.get('child_ranges'), label+'.child_ranges')
                ranges(values.get('pool'), label+'.pool')
                ranges(values.get('source_pool'), label+'.source_pool')
                updated(values.get('updated'), label+'.updated')
                groups = values.get('by_trace')
                if isinstance(groups, dict) and owner(groups, len(groups), 'trace_keys', label+'.by_trace'):
                    for rank, group in enumerate(groups.values()):
                        container(group, f'{label}.by_trace.values[{rank}]')
                bounds(values.get('bounds'), label+'.bounds')
                quota_endpoints(values.get('lowers'), label+'.lowers')
                quota_endpoints(values.get('uppers'), label+'.uppers')
                container(values.get('quota_bounds'), label+'.quota_bounds')
                for key in ('trace_lower', 'trace_upper', 'lo', 'hi'):
                    if isinstance(values.get(key), (int, float)):
                        owner(values[key], 1, 'quota_scalar', label+'.'+key)
            elif name == 'descend':
                mask(values.get('child_mask'), label+'.child_mask')
                container(values.get('child_required'), label+'.child_required')
                bounds(values.get('child_bounds'), label+'.child_bounds')
                ranges(values.get('child_ranges'), label+'.child_ranges')
            elif name == 'propagate':
                for key in ('pool', 'required', 'required_set', 'additions', 'old'):
                    container(values.get(key), label+'.'+key)
                for key in ('mask', 'result_mask'):
                    mask(values.get(key), label+'.'+key)
                ranges(values.get('ranges'), label+'.ranges')
                ranges(values.get('result'), label+'.result')
                ranges(values.get('pool'), label+'.pool')
                bounds(values.get('bounds'), label+'.bounds')
            elif name == 'quota_slope_bounds':
                quota_endpoints(values.get('lowers'), label+'.lowers')
                quota_endpoints(values.get('uppers'), label+'.uppers')
                bounds(values.get('bounds'), label+'.bounds')
                container(values.get('region_counts'), label+'.region_counts')
            elif name == 'insert_endpoint':
                container(values.get('values'), label+'.values')
            elif name == 'add_required':
                for key in ('required', 'changed', 'changed_set', 'additions', 'lower_owners', 'upper_owners', 'cached'):
                    container(values.get(key), label+'.'+key)
                ranges(values.get('ranges'), label+'.ranges')
                bounds(values.get('bounds'), label+'.bounds')
            elif name == 'members':
                mask(values.get('mask'), label+'.mask')
                container(values.get('result'), label+'.result')
                data = values.get('data')
                if isinstance(data, bytes):
                    owner(data, (len(data)+7)//8, 'mask_bytes', label+'.data')
            elif name == 'viability':
                for key in ('pool', 'forward', 'backward', 'result'):
                    container(values.get(key), label+'.'+key)
            elif name == 'physical_conflict':
                for key in ('pool', 'lo_owners', 'hi_owners', 'conflict'):
                    container(values.get(key), label+'.'+key)
            elif name == 'pair_bounds':
                container(values.get('bounds'), label+'.bounds')
            elif name == 'contained':
                mask(values.get('mask'), label+'.mask')
                mask(values.get('other'), label+'.other')
            elif name in _ASSOCIATION_ROOTS:
                completed = values.get('completed')
                if isinstance(completed, list) and owner(completed, len(completed), 'completed_entries', label+'.completed'):
                    for rank, item in enumerate(completed):
                        container(item[0], f'{label}.completed[{rank}].component')
                        mask(item[1], f'{label}.completed[{rank}].mask')
                ranges(values.get('physical_cache'), label+'.physical_cache')
                mask(values.get('initial_mask'), label+'.initial_mask')
                container(values.get('selected'), label+'.selected')
                receipt = (values.get('completed_references', 0)
                           + values.get('frame_references', 0)
                           + 3*len(values.get('physical_cache', ())))
        cursor, stack_rank = cursor.f_back, stack_rank+1
    temporary_slots = 0
    if event == 'return' and frame.f_code.co_name == 'bit':
        mask(argument, 'returned_bit')
        parent = frame
        while (parent.f_code.co_name not in _ASSOCIATION_ROOTS
               or not _association_frame_matches(parent, module_name)):
            parent = parent.f_back
        q = len(parent.f_locals['component'])
        temporary_slots = _numeric_mask_slots((1 << q)-1)
    elif event == 'return' and frame.f_code.co_name == 'add_required':
        updated(argument, 'returned_required')
    return {'slots': sum(item['slots'] for item in owners)+temporary_slots,
            'temporary_mask_slots': temporary_slots, 'receipt': receipt,
            'entries': entries, 'owners': owners}


class LiveStorageProbe:
    """Retain integer/JSON witnesses only, never objects from inspected frames."""
    def __init__(self, module, *, source_text=None):
        self.module = module
        self.event_count = self.peak_slots = 0
        self.suspended_parent_seen = self.tail_updated_entry_seen = False
        self.snapshots = []
        self.terminals = []
        source = (inspect.getsource(physical_trace_association)
                  if source_text is None else source_text)
        self.source_lines = source.splitlines()

    def trace(self, frame, event, argument):
        if not _association_frame_matches(frame, self.module.__name__) or event not in ('line', 'return'):
            return self.trace
        self.event_count += 1
        snapshot = _storage_snapshot(frame, event, argument, self.module.__name__)
        entries = snapshot['entries']
        self.suspended_parent_seen |= len(entries) > 1
        self.tail_updated_entry_seen |= any(item['current_count'] < item['entry_count'] for item in entries)
        terminal = (event == 'line' and frame.f_code.co_name == 'visit'
                    and 'completed.append((component, mask))' in self.source_lines[frame.f_lineno-1])
        if snapshot['slots'] > self.peak_slots or terminal:
            self.peak_slots = max(self.peak_slots, snapshot['slots'])
            witness = {'event': event, 'function': frame.f_code.co_name,
                       'line': frame.f_lineno, **snapshot}
            self.snapshots.append(witness)
            if terminal:
                witness['charged'] = frame.f_locals.get('charged')
                witness['mask_hex'] = hex(frame.f_locals['mask'])
                self.terminals.append(witness)
        return self.trace

    def run(self, parameters):
        prior = sys.gettrace()
        sys.settrace(self.trace)
        try:
            result = self.module.associate_broad_material(**parameters)
        finally:
            sys.settrace(prior)
        return result

    def summary(self):
        return {'event_count': self.event_count, 'peak_live_slots': self.peak_slots,
                'suspended_parent_seen': self.suspended_parent_seen,
                'tail_updated_entry_seen': self.tail_updated_entry_seen,
                'snapshots': self.snapshots, 'terminals': self.terminals}


def _oracle_maximal_sets(points, traces, *, connection_px, maximum_slope,
                         maximum_missing_lattice_steps):
    """Independent exhaustive one-or-none choices and interval-slope oracle."""
    by_trace = [[] for _ in traces]
    for point in points:
        by_trace[point.transition.trace_ordinal].append(point)
    regions = spatial_region_trace_ordinals(traces)
    feasible = []
    for choice in itertools.product(*((None, *items) for items in by_trace)):
        path = [item for item in choice if item is not None]
        if not path or any(sum(item.transition.trace_ordinal in region for item in path) <= len(region)//2
                           for region in regions):
            continue
        if len({(item.transition.polarity, item.transition.background_side) for item in path}) != 1:
            continue
        if any(b.transition.trace_ordinal-a.transition.trace_ordinal > maximum_missing_lattice_steps+1
               or abs(b.coordinate-a.coordinate) > abs(b.trace-a.trace)*maximum_slope+connection_px+1e-12
               for a, b in zip(path, path[1:])):
            continue
        lower, upper = -maximum_slope, maximum_slope
        for a, b in itertools.combinations(path, 2):
            delta = b.trace-a.trace
            left, right = a.transition.physical_position_interval_px, b.transition.physical_position_interval_px
            lower = max(lower, (right.minimum-left.maximum)/delta)
            upper = min(upper, (right.maximum-left.minimum)/delta)
        if lower <= upper+1e-10:
            feasible.append(frozenset(item.transition.transition_id for item in path))
    return {path for path in feasible if not any(path < other for other in feasible)}


def _legacy_storage_module():
    """Disable only the handoff; use the independent oracle for correctness."""
    source = inspect.getsource(physical_trace_association)
    start = source.index('                            # Complete-path handoff:')
    end = source.index('                            completed.append((component, mask))', start)
    module = types.ModuleType('_broad_terminal_handoff_legacy')
    module.__package__ = association.__package__
    module.__file__ = physical_trace_association.__file__
    sys.modules[module.__name__] = module
    module._legacy_source = source[:start]+source[end:]
    exec(compile(module._legacy_source, module.__file__, 'exec'), module.__dict__)
    module.associate_broad_material = module.associate_physical_trace_peaks
    return module


def _parameters(rows, trace_count, bounds, *, reverse=False, mirror=False):
    traces = tuple(range(trace_count))
    points = tuple(_broad_point(
        traces, trace_count-1-ordinal if reverse else ordinal,
        -coordinate if mirror else coordinate,
        identity=f'terminal-fixture:{index:02d}',
        physical=(-high, -low) if mirror else (low, high),
    ) for index, (ordinal, coordinate, low, high) in enumerate(rows))
    return dict(points=points, queried_traces=traces,
                reference_trace_px=(traces[0]+traces[-1])/2, **bounds)


TERMINAL_ROWS = (
    (0, 100.2, 96.2, 104.2), (1, 101.01, 100.81, 101.21),
    (1, 99.81, 99.71, 99.91), (2, 101.02, 100.97, 101.07),
    (3, 99.03, 98.53, 99.53), (3, 100.03, 98.03, 102.03),
    (4, 100.04, 98.04, 102.04), (4, 99.04, 98.04, 100.04),
    (5, 99.85, 95.85, 103.85),
)
TERMINAL_BOUNDS = dict(connection_px=1.0, maximum_slope=0.1, maximum_missing_lattice_steps=1)
PARENT_ROWS = (
    (1, 100.2, 99.2, 101.2), (4, 99.9, 95.9, 103.9),
    (5, 100.5, 99.5, 101.5), (10, 100.9, 92.9, 108.9),
    (8, 98.8, 94.8, 102.8), (9, 101.0, 100.8, 101.2),
    (2, 102.2, 102.15, 102.25), (3, 99.3, 91.3, 107.3),
    (0, 99.75, 99.25, 100.25), (0, 99.96, 91.96, 107.96),
    (7, 100.66, 100.61, 100.71), (7, 100.5, 96.5, 104.5),
    (2, 100.7, 98.7, 102.7), (8, 99.8, 91.8, 107.8),
    (6, 100.8, 99.8, 101.8),
)
PARENT_BOUNDS = dict(connection_px=2.0, maximum_slope=0.03, maximum_missing_lattice_steps=0)


class BroadTerminalHandoffContractTest(unittest.TestCase):
    def assert_live_contract(self, result, probe, parameters):
        p, t = len(parameters['points']), len(parameters['queried_traces'])
        self.assertGreater(probe.event_count, 0)
        self.assertLessEqual(probe.peak_slots, 2*p*t+2*t)
        self.assertLessEqual(probe.peak_slots, result.work.peak_point_reference_count)
        self.assertLessEqual(result.work.peak_point_reference_count, 2*p*t+2*t)
        self.assertLessEqual(result.work.charged_work, 5*p*p)
        self.assertLessEqual(result.work.peak_search_depth, min(p, t))
        self.assertLessEqual(result.work.peak_completed_path_count, p)

    def test_terminal_overlap_recovers_full_oracle_and_preserves_mirror_direction(self):
        parameters = _parameters(TERMINAL_ROWS, 6, TERMINAL_BOUNDS)
        legacy_module = _legacy_storage_module()
        failures = []

        def capture_failure(frame, event, _argument):
            if (event == 'exception' and frame.f_code.co_name == 'reference_peak'
                    and frame.f_globals.get('__name__') == legacy_module.__name__):
                caller = frame.f_back
                owner_frame = caller
                while owner_frame.f_code.co_name not in _ASSOCIATION_ROOTS:
                    owner_frame = owner_frame.f_back
                failures.append((frame.f_locals['value'], len(owner_frame.f_locals['completed']),
                                 caller.f_lineno))
            return capture_failure

        previous_trace = sys.gettrace()
        sys.settrace(capture_failure)
        try:
            legacy = legacy_module.associate_broad_material(**parameters)
        finally:
            sys.settrace(previous_trace)
        self.assertEqual(legacy.failure_reason, 'point_reference_bound')
        self.assertEqual(legacy.paths, ())
        self.assertEqual(legacy.work.peak_completed_path_count, 1)
        self.assertEqual(legacy.work.peak_point_reference_count, 120)
        self.assertEqual(len(failures), 1)
        attempted_slots, completed_count, line = failures[0]
        self.assertEqual((attempted_slots, completed_count), (121, 1))
        self.assertIn('completed.append((component, mask))',
                      '\n'.join(legacy_module._legacy_source.splitlines()[line-8:line]))
        for reverse, mirror in itertools.product((False, True), repeat=2):
            parameters = _parameters(TERMINAL_ROWS, 6, TERMINAL_BOUNDS, reverse=reverse, mirror=mirror)
            probe = LiveStorageProbe(association)
            result = probe.run(parameters)
            with self.subTest(reverse=reverse, mirror=mirror):
                self.assertEqual(result.state, association.BroadAssociationState.COMPLETE)
                self.assertEqual({frozenset(path) for path in result.paths}, _oracle_maximal_sets(
                    parameters['points'], parameters['queried_traces'], **TERMINAL_BOUNDS))
                self.assertTrue(probe.terminals)
                self.assert_live_contract(result, probe, parameters)

    def test_terminal_handoff_accounts_for_parent_aliases_after_tail_updates(self):
        points, traces, bounds = broad_material_tail_fixture()
        cases = (
            _parameters(PARENT_ROWS, 11, PARENT_BOUNDS),
            dict(points=points, queried_traces=traces,
                 reference_trace_px=(traces[0]+traces[-1])/2, **bounds),
        )
        retained_parent_ranges = False
        for parameters in cases:
            with self.subTest(point_count=len(parameters['points'])):
                probe = LiveStorageProbe(association)
                result = probe.run(parameters)
                points, traces = parameters['points'], parameters['queried_traces']
                bounds = {key: parameters[key] for key in (
                    'connection_px', 'maximum_slope', 'maximum_missing_lattice_steps')}
                classes = {(point.transition.polarity, point.transition.background_side) for point in points}
                # Only impossible polarity/background mixtures partition this
                # independent exhaustive oracle, never the production search.
                expected = set().union(*(
                    _oracle_maximal_sets(tuple(point for point in points
                                               if (point.transition.polarity, point.transition.background_side) == kind),
                                         traces, **bounds)
                    for kind in classes
                ))
                self.assertEqual(result.state, association.BroadAssociationState.COMPLETE)
                self.assertEqual({frozenset(path) for path in result.paths}, expected)
                self.assert_live_contract(result, probe, parameters)
                self.assertTrue(probe.suspended_parent_seen)
                self.assertTrue(probe.tail_updated_entry_seen)
                for terminal in probe.terminals:
                    current = terminal['entries'][0]
                    self.assertTrue(current['required_is_released'])
                    self.assertTrue(current['ranges_is_released'])
                    entry_ranges = current['entry_range_count']
                    range_slots = (3*entry_ranges if current['entry_required_count']
                                   else entry_ranges+(2 if entry_ranges else 0))
                    self.assertEqual(current['references'], current['entry_required_count']
                                     + range_slots+2*current['mask_slots']+6)
                    retained_parent_ranges |= bool(current['entry_range_count']) and any(
                        '.child_ranges' in holder and ':descend.' in holder
                        for owner in terminal['owners'] for holder in owner['holders'])
        # Tail scheduling can avoid this alias pattern in the original shape.
        # Keep an actual retained-parent witness across both complete cases.
        self.assertTrue(retained_parent_ranges)

    def test_true_capacity_failure_still_discards_every_path(self):
        traces = tuple(range(10))
        points = tuple(_broad_point(traces, ordinal, 100.0+0.01*choice,
            identity=f'true-capacity:{ordinal}:{choice}', physical=(95.0, 105.0))
            for ordinal in range(10) for choice in range(2))
        parameters = dict(points=points, queried_traces=traces, reference_trace_px=4.5,
                          connection_px=0.25, maximum_slope=1.0, maximum_missing_lattice_steps=1)
        probe = LiveStorageProbe(association)
        result = probe.run(parameters)
        self.assertEqual(result.state, association.BroadAssociationState.BOUND_EXCEEDED)
        self.assertEqual(result.failure_reason, 'point_reference_bound')
        self.assertEqual(result.paths, ())
        self.assert_live_contract(result, probe, parameters)


if __name__ == '__main__':
    unittest.main()
