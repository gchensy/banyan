"""Everything that awaits a channel (docs/02 §3). Importing the package registers the job types."""

from . import publishing
from .runtime import configure

__all__ = ["configure", "publishing"]
