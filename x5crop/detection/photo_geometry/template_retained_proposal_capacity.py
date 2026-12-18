"""Share the original retained output allowance without changing fit quotas."""

MAX_CANONICAL_RETAINED_PROPOSALS = 4
MAX_RETAINED_SOURCE_PROPOSALS = 35


def retained_source_proposal_count(proposal_ids, *, independent_review_count, has_common_output,
                                   has_common_phase=False):
    """Count existing positions, including failed attempts, before source sizing."""
    identities = tuple(identity for identity in proposal_ids if identity is not None)
    if (any(not isinstance(identity, str) or not identity for identity in identities)
            or len(identities) != len(set(identities))
            or len(identities) > MAX_CANONICAL_RETAINED_PROPOSALS
            or type(independent_review_count) is not int
            or not 0 <= independent_review_count <= (
                MAX_RETAINED_SOURCE_PROPOSALS - MAX_CANONICAL_RETAINED_PROPOSALS - 1)
            or type(has_common_output) is not bool or type(has_common_phase) is not bool):
        raise ValueError('retained source proposals changed their original identities or quotas')
    total = len(identities) + independent_review_count + int(has_common_output) + int(has_common_phase)
    if total > MAX_RETAINED_SOURCE_PROPOSALS:
        raise ValueError("two common outputs exceed the retained source allowance")
    return total


def source_size_retention_visit_bound(prior_count):
    """Price the bounded identity scan, including a refused new position."""
    if type(prior_count) is not int or not 0 <= prior_count <= MAX_RETAINED_SOURCE_PROPOSALS:
        raise ValueError('source sizing lost its original retained proposal count')
    return 256 + 128 * (1 + prior_count)
