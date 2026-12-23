"""Small time-zone helpers shared by calendar integrations (no provider imports)."""

from datetime import timezone


def valid_offsets(naive, zone):
    """Return the UTC offsets a naive local time can have in ``zone``.

    An empty set means the time does not exist (spring-forward gap); two offsets
    mean it is ambiguous (fall-back overlap).
    """
    offsets = set()
    for fold in (0, 1):
        candidate = naive.replace(tzinfo=zone, fold=fold)
        back = candidate.astimezone(timezone.utc).astimezone(zone)
        if back.replace(tzinfo=None) == naive and back.utcoffset() == candidate.utcoffset():
            offsets.add(candidate.utcoffset())
    return offsets
