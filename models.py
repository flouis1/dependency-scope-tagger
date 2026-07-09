"""Typed domain models for the npm priority upstream check tool."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Literal

Scope = Literal["upstream", "internal"]

ResolutionMethod = Literal[
    "property", "path", "heuristic", "api_storage", "api_npm", "tgz"
]


@dataclass(frozen=True, slots=True)
class ParsedArtifact:
    repo: str
    rel_path: str
    name: str
    version: str
    origin_remote_path: str | None
    resolution_method: ResolutionMethod


@dataclass(frozen=True, slots=True)
class UnparsedArtifact:
    repo: str
    path: str
    reason: str

    def to_dict(self) -> dict[str, str]:
        return asdict(self)


@dataclass
class PackageGroup:
    name: str
    origin_remote_path: str | None
    artifacts: list[ParsedArtifact] = field(default_factory=list)


@dataclass
class IndexResult:
    groups: dict[str, PackageGroup] = field(default_factory=dict)
    unparsed: list[UnparsedArtifact] = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class PackageClassification:
    scope: Scope
    scope_reason: str
    homonym_risk: bool
    on_artifactory_remote: bool
    on_npmjs: bool | None
    repository_url: str | None
    public_repository_url: str


@dataclass(frozen=True, slots=True)
class ArtifactResult:
    repo: str
    path: str
    name: str
    version: str
    scope: Scope
    scope_reason: str
    homonym_risk: bool
    on_artifactory_remote: bool
    on_npmjs: bool | None
    origin_remote_path: str | None
    repository_url: str | None
    public_repository_url: str
    properties: dict[str, str]

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


@dataclass(frozen=True, slots=True)
class ScanSummary:
    artifact_count: int
    newly_checked: int
    skipped_already_verified: int
    incremental: bool
    tarball_count: int
    parsed_count: int
    unparsed_count: int
    unique_package_names: int
    upstream_in_local_count: int
    internal_only_count: int
    homonym_risk_count: int

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


@dataclass(frozen=True, slots=True)
class ScanReport:
    virtual: str | None
    virtuals: list[str]
    local_repos: list[str]
    npm_remote_repo: str | None
    internal_patterns: list[str]
    summary: ScanSummary
    upstream_in_local: list[ArtifactResult]
    internal_only: list[ArtifactResult]
    homonym_risk_packages: list[ArtifactResult]
    suggested_exclude_patterns: list[str]
    unparsed_artifacts: list[UnparsedArtifact]
    packages: list[ArtifactResult]

    def to_dict(self) -> dict[str, object]:
        return asdict(self)
