"""Domain errors for Tectonic MCP.

All errors that are safe and useful to show to an MCP client derive from
:class:`TectonicMCPError`. Tool wrappers translate them into ``ToolError``
messages with actionable next steps.
"""

from __future__ import annotations


class TectonicMCPError(Exception):
    """Base class for expected, user-actionable failures."""


class ConfigurationError(TectonicMCPError):
    """Invalid server configuration or environment."""


class InvalidInputError(TectonicMCPError):
    """A tool argument is syntactically or semantically invalid."""


class PathSecurityError(TectonicMCPError):
    """A path would escape the configured workspace/project."""


class ProjectNotFoundError(TectonicMCPError):
    """No LaTeX project could be resolved."""


class ProjectConfigError(TectonicMCPError):
    """A project's ``.tectonic-mcp.toml`` is invalid."""


class FileTooLargeError(TectonicMCPError):
    """A file exceeds the configured size limit."""


class TectonicNotFoundError(TectonicMCPError):
    """The Tectonic binary is unavailable or unusable."""


class TectonicExecutionError(TectonicMCPError):
    """Tectonic could not be launched at all."""


class BuildArtifactError(TectonicMCPError):
    """A requested build artifact (PDF, log, manifest) is unavailable."""


class CitationError(TectonicMCPError):
    """Metadata lookup or citation import failed."""


class PdfError(TectonicMCPError):
    """PDF inspection failed."""


class SyncTeXError(TectonicMCPError):
    """SyncTeX data is missing or malformed."""


class BibTeXError(TectonicMCPError):
    """BibTeX data is missing or invalid."""
