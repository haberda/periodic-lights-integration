"""When each setup's periodic update runs.

Setups that share an interval would otherwise update at the same moment and send a
burst of commands to every light at once. Each setup gets a fixed offset within its
interval, derived from its entry ID, and updates at that offset on a clock-aligned
grid. The times stay the same across restarts and reloads.
"""

from __future__ import annotations

import hashlib
import math
from datetime import datetime, timezone

_HASH_SPACE = float(1 << 64)


def update_offset(entry_id: str, interval: float) -> float:
    """Seconds into each interval at which this setup updates, in [0, interval).

    A stable hash of the entry ID picks a fraction of the interval, so the offset does
    not depend on Python's per-process hash salt and scales with the interval.
    """
    digest = hashlib.sha256(entry_id.encode("utf-8")).digest()
    fraction = int.from_bytes(digest[:8], "big") / _HASH_SPACE
    return fraction * interval


def next_update_time(after: datetime, entry_id: str, interval: float) -> datetime:
    """The first update time strictly after `after`: offset + k * interval since the epoch."""
    offset = update_offset(entry_id, interval)
    elapsed = after.timestamp() - offset
    slot = math.floor(elapsed / interval) + 1
    return datetime.fromtimestamp(offset + slot * interval, tz=timezone.utc)
