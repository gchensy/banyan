"""Channel adapters (docs/02 §5). Importing the package registers the built-in ones."""

from .base import get_publisher, register
from .manual import ManualPublisher

register(ManualPublisher())

__all__ = ["get_publisher", "register"]
