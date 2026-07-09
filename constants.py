"""Property keys and defaults for the npm priority upstream check tool."""

from __future__ import annotations

PACKAGE_SCOPE_PROP = "package.scope"
SCOPE_CHECKED_AT_PROP = "scope.checked.at"

VERIFICATION_MARKER_PROPS: tuple[str, ...] = (
    PACKAGE_SCOPE_PROP,
    SCOPE_CHECKED_AT_PROP,
)

MANAGED_PROPERTIES: tuple[str, ...] = (
    "package.scope",
    "scope.checked.at",
    "package.repository.url",
    "npm.name",
    "npm.version",
)

DEFAULT_AQL_PAGE_SIZE: int = 500
DEFAULT_LOOKUP_WORKERS: int = 8

RESOLUTION_PROPERTY = "property"
RESOLUTION_PATH = "path"
RESOLUTION_HEURISTIC = "heuristic"
RESOLUTION_API_STORAGE = "api_storage"
RESOLUTION_API_NPM = "api_npm"
RESOLUTION_TGZ = "tgz"
