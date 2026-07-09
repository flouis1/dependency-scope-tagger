"""Scan priority-local npm packages and classify upstream vs internal."""

from __future__ import annotations

from typing import Callable

from artifactory_client import ArtifactoryClient
from classifier import build_package_properties, classify_local_package
from constants import DEFAULT_LOOKUP_WORKERS
from models import ArtifactResult, PackageClassification, PackageGroup, ParsedArtifact
from npm_utils import (
    build_artifactory_public_registry_set,
    build_public_registry_set,
    extract_repository_url_from_npm_metadata,
    is_public_repository_url,
    parse_internal_git_hosts,
)

LogFn = Callable[..., None]


class RepositoryUrlResolver:
    """Cached npm metadata lookups for repository.url extraction."""

    def __init__(self, client: ArtifactoryClient) -> None:
        self._client = client
        self._cache: dict[tuple[str, str, str], str | None] = {}

    def resolve(self, repo: str, pkg_name: str, pkg_version: str) -> str | None:
        if pkg_version == "unknown":
            return None
        key = (repo, pkg_name, pkg_version)
        if key not in self._cache:
            self._cache[key] = self._fetch(repo, pkg_name, pkg_version)
        return self._cache[key]

    def _fetch(self, repo: str, pkg_name: str, pkg_version: str) -> str | None:
        version_doc = self._client.fetch_npm_version_metadata(repo, pkg_name, pkg_version)
        if version_doc is not None:
            url = extract_repository_url_from_npm_metadata(version_doc, pkg_version)
            if url:
                return url
        metadata = self._client.fetch_npm_metadata(repo, pkg_name)
        if metadata is not None:
            return extract_repository_url_from_npm_metadata(metadata, pkg_version)
        return None


def _resolve_repository_signals(
    resolver: RepositoryUrlResolver,
    artifacts: list[ParsedArtifact],
    *,
    internal_git_hosts: frozenset[str],
) -> tuple[str | None, bool]:
    repository_url: str | None = None
    public_repo = False
    for artifact in artifacts:
        url = resolver.resolve(artifact.repo, artifact.name, artifact.version)
        if not url:
            continue
        repository_url = url
        if is_public_repository_url(url, internal_git_hosts=internal_git_hosts):
            public_repo = True
            break
    return repository_url, public_repo


def _classify_group(
    group: PackageGroup,
    *,
    artifactory_known: set[str],
    npmjs_known: set[str],
    check_npmjs: bool,
    internal_patterns: list[str],
    internal_git_hosts: frozenset[str],
    resolver: RepositoryUrlResolver,
) -> PackageClassification:
    artifactory_hit = group.name in artifactory_known
    npmjs_hit = group.name in npmjs_known
    repository_url, public_repo = _resolve_repository_signals(
        resolver,
        group.artifacts,
        internal_git_hosts=internal_git_hosts,
    )
    scope, reason, homonym = classify_local_package(
        group.name,
        on_npmjs=npmjs_hit,
        on_artifactory_remote=artifactory_hit,
        origin_remote_path=group.origin_remote_path,
        repository_url=repository_url,
        public_repository_url=public_repo,
        internal_patterns=internal_patterns,
    )
    return PackageClassification(
        scope=scope,  # type: ignore[arg-type]
        scope_reason=reason,
        homonym_risk=homonym,
        on_artifactory_remote=artifactory_hit,
        on_npmjs=npmjs_hit if check_npmjs else None,
        repository_url=repository_url,
        public_repository_url=public_repo,
    )


def scan_packages(
    client: ArtifactoryClient,
    groups: dict[str, PackageGroup],
    *,
    npm_remote_repo: str | None,
    internal_patterns: list[str],
    skip_remote: bool,
    check_npmjs: bool = False,
    max_workers: int = DEFAULT_LOOKUP_WORKERS,
    log: LogFn,
) -> tuple[list[str], list[str], list[str], list[ArtifactResult]]:
    package_names = sorted(groups)
    internal_git_hosts = parse_internal_git_hosts()
    resolver = RepositoryUrlResolver(client)

    artifactory_known: set[str] = set()
    if not skip_remote and npm_remote_repo:
        log(f"Artifactory npm remote lookup ({npm_remote_repo}): {len(package_names)} package(s)")
        artifactory_known = build_artifactory_public_registry_set(
            client, package_names, npm_remote_repo, max_workers=max_workers
        )
        log(f"  → {len(artifactory_known)} resolvable on remote")

    npmjs_known: set[str] = set()
    if check_npmjs and package_names:
        log(f"registry.npmjs.org lookup: {len(package_names)} package(s)")
        npmjs_known = build_public_registry_set(
            package_names, check_npmjs=True, max_workers=max_workers
        )
        log(f"  → {len(npmjs_known)} known on registry.npmjs.org")

    upstream_in_local: list[str] = []
    internal_only: list[str] = []
    homonym_risk: list[str] = []
    packages_out: list[ArtifactResult] = []

    for name in package_names:
        group = groups[name]
        classification = _classify_group(
            group,
            artifactory_known=artifactory_known,
            npmjs_known=npmjs_known,
            check_npmjs=check_npmjs,
            internal_patterns=internal_patterns,
            internal_git_hosts=internal_git_hosts,
            resolver=resolver,
        )

        if classification.scope == "upstream":
            upstream_in_local.append(name)
        else:
            internal_only.append(name)
        if classification.homonym_risk:
            homonym_risk.append(name)

        for artifact in group.artifacts:
            packages_out.append(
                ArtifactResult(
                    repo=artifact.repo,
                    path=artifact.rel_path,
                    name=name,
                    version=artifact.version,
                    scope=classification.scope,
                    scope_reason=classification.scope_reason,
                    homonym_risk=classification.homonym_risk,
                    on_artifactory_remote=classification.on_artifactory_remote,
                    on_npmjs=classification.on_npmjs,
                    origin_remote_path=group.origin_remote_path,
                    repository_url=classification.repository_url,
                    public_repository_url=classification.public_repository_url,
                    properties=build_package_properties(
                        name,
                        artifact.version,
                        classification.scope,
                        repository_url=classification.repository_url,
                    ),
                )
            )

    return upstream_in_local, internal_only, homonym_risk, packages_out
