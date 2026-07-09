"""Build JSON report and suggested virtual exclude patterns."""

from __future__ import annotations

from models import ArtifactResult, ScanReport, ScanSummary, UnparsedArtifact


def suggested_exclude_patterns(
    internal_only: list[ArtifactResult],
    package_names: set[str],
    internal_patterns: list[str],
) -> list[str]:
    seen: set[str] = set()
    patterns: list[str] = []

    for art in internal_only:
        name = art.name
        if name in seen:
            continue
        seen.add(name)
        if name.startswith("@"):
            scope = name.split("/", 1)[0]
            pat = f"{scope}/*"
            if pat not in seen:
                seen.add(pat)
                patterns.append(pat)
        else:
            patterns.append(name)

    for pat in internal_patterns:
        if pat not in seen:
            seen.add(pat)
            patterns.append(pat)

    return sorted(patterns)


def build_scan_report(
    *,
    virtual_keys: list[str],
    local_repos: list[str],
    npm_remote_repo: str | None,
    internal_patterns: list[str],
    newly_checked: int,
    skipped_already_verified: int,
    incremental: bool,
    tarball_count: int,
    parsed_count: int,
    unparsed_count: int,
    package_names: set[str],
    upstream_in_local: list[ArtifactResult],
    internal_only: list[ArtifactResult],
    homonym_risk: list[ArtifactResult],
    packages: list[ArtifactResult],
    unparsed_artifacts: list[UnparsedArtifact],
) -> ScanReport:
    summary = ScanSummary(
        artifact_count=len(packages),
        newly_checked=newly_checked,
        skipped_already_verified=skipped_already_verified,
        incremental=incremental,
        tarball_count=tarball_count,
        parsed_count=parsed_count,
        unparsed_count=unparsed_count,
        unique_package_names=len(package_names),
        upstream_in_local_count=len(upstream_in_local),
        internal_only_count=len(internal_only),
        homonym_risk_count=len(homonym_risk),
    )

    exclude = suggested_exclude_patterns(
        internal_only, package_names, internal_patterns
    )

    return ScanReport(
        virtual=virtual_keys[0] if len(virtual_keys) == 1 else None,
        virtuals=virtual_keys,
        local_repos=local_repos,
        npm_remote_repo=npm_remote_repo,
        internal_patterns=internal_patterns,
        summary=summary,
        upstream_in_local=upstream_in_local,
        internal_only=internal_only,
        homonym_risk_packages=homonym_risk,
        suggested_exclude_patterns=exclude,
        unparsed_artifacts=unparsed_artifacts,
        packages=packages,
    )
