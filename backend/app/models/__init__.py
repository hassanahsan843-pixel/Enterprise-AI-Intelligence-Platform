"""Import every model module so Base.metadata is complete."""

from app.models import conversations, documents, identity, platform, workflows  # noqa: F401
from app.models.base import Base

__all__ = ["Base", "conversations", "documents", "identity", "platform"]
