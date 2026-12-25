"""Domain errors for the ingestion pipeline.

Every error that should end in a *refused file-summary row* (instead of a
crash) derives from :class:`IngestError`.
"""

from __future__ import annotations


class IngestError(Exception):
    """Base class for errors that make a single file unrunnable."""


class UnsupportedFormat(IngestError):
    """The file extension/format is not recognised."""


class UnreadableFile(IngestError):
    """The file exists but cannot be decoded, parsed or OCR'd."""


class EmptyFile(IngestError):
    """The file contains nothing we can turn into facts."""


class FactValidationError(IngestError):
    """An extractor produced a fact that violates the output contract."""
