"""Primary keys: UUID v7, generated in the application (docs/03 §2).

Time-ordered ids keep the natural order of both databases close to insertion order.
"""

import sys
import uuid

if sys.version_info >= (3, 14):
    from uuid import uuid7 as _uuid7
else:  # pragma: no cover - exercised on the CI interpreter
    from uuid6 import uuid7 as _uuid7


def new_id() -> uuid.UUID:
    # uuid6 returns its own UUID subclass; normalise so equality and hashing never surprise anyone.
    return uuid.UUID(int=_uuid7().int)
