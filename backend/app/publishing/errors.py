"""Publishing errors. Messages contain ids, codes and counts only, never cell values."""

from __future__ import annotations


class PublishingError(Exception):
    """Base class: the requested operation did not happen; nothing was changed."""


class SourceRejectedError(PublishingError):
    """The source path is outside the approved folder, unsafe, or not a workbook."""


class InvalidIdError(PublishingError):
    """A draft/version id has the wrong shape (also blocks path traversal via ids)."""


class NotFoundError(PublishingError):
    pass


class StateError(PublishingError):
    """E.g. publishing a draft that was rejected or already published."""


class IntegrityError(PublishingError):
    """A stored file no longer matches its recorded SHA-256."""


class MetadataError(PublishingError):
    """A metadata file is unreadable or not in the expected format."""


class PublicationBusyError(PublishingError):
    """Another publication or rollback is in progress."""


class NotAuthorizedError(PublishingError):
    pass


class InvalidReasonError(PublishingError):
    pass
