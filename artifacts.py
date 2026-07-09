"""AQL artifact fetch, parse, and property cleanup."""

from __future__ import annotations

from typing import Any, Callable

from artifactory_client import ArtifactoryClient
from classifier import (
    infer_npm_candidates_from_path,
    parse_npm_name_from_custom_layout,
    parse_npm_name_from_path,
)
from constants import (
    DEFAULT_AQL_PAGE_SIZE,
    MANAGED_PROPERTIES,
    RESOLUTION_API_NPM,
    RESOLUTION_API_STORAGE,
    RESOLUTION_HEURISTIC,
    RESOLUTION_PATH,
    RESOLUTION_PROPERTY,
    RESOLUTION_TGZ,
    VERIFICATION_MARKER_PROPS,
)
from models import IndexResult, PackageGroup, ParsedArtifact, UnparsedArtifact

LogFn = Callable[..., None]


def get_artifact_property(item: dict[str, Any], key: str) -> str | None:
    for prop in item.get("property") or []:
        if prop.get("key") == key:
            value = prop.get("value")
            return str(value) if value is not None else None
    return None


def artifact_rel_path(item: dict[str, Any]) -> str:
    path = (item.get("path") or "").strip()
    name = item.get("name") or ""
    if path in ("", "."):
        return name
    return f"{path}/{name}".strip("/")


def _build_parsed_artifact(
    item: dict[str, Any],
    *,
    name: str,
    version: str,
    resolution_method: str,
) -> ParsedArtifact:
    return ParsedArtifact(
        repo=item["repo"],
        rel_path=artifact_rel_path(item),
        name=name,
        version=version or "unknown",
        origin_remote_path=get_artifact_property(item, "jf.origin.remote.path"),
        resolution_method=resolution_method,
    )


def resolve_artifact(
    item: dict[str, Any],
    client: ArtifactoryClient | None = None,
    *,
    log: LogFn | None = None,
) -> tuple[ParsedArtifact | None, UnparsedArtifact | None]:
    """
    6-tier resolution chain:
      1. Properties (npm.name / npm.version)
      2. Storage API (if client available)
      3. npm metadata API with candidates from path
      4. Read package.json from .tgz
      5. Path heuristic (standard layout)
      6. Custom layout heuristic
    Returns (artifact, None) on success, (None, unparsed) on failure.
    """
    rel_path = artifact_rel_path(item)
    repo = item.get("repo") or ""

    # --- tier 1: AQL properties ---
    name = get_artifact_property(item, "npm.name")
    version = get_artifact_property(item, "npm.version")
    if name:
        artifact = _build_parsed_artifact(
            item, name=name, version=version or "unknown",
            resolution_method=RESOLUTION_PROPERTY,
        )
        if log:
            log(f"resolved {repo}/{rel_path} via {RESOLUTION_PROPERTY}: {artifact.name}@{artifact.version}")
        return artifact, None

    if client is None:
        parsed_path = parse_npm_name_from_path(rel_path)
        if parsed_path:
            return _build_parsed_artifact(
                item, name=parsed_path[0], version=parsed_path[1],
                resolution_method=RESOLUTION_PATH,
            ), None
        parsed_custom = parse_npm_name_from_custom_layout(rel_path)
        if parsed_custom:
            return _build_parsed_artifact(
                item, name=parsed_custom[0], version=parsed_custom[1],
                resolution_method=RESOLUTION_HEURISTIC,
            ), None
        return None, UnparsedArtifact(
            repo=repo, path=rel_path,
            reason="no client available for API/tgz fallback resolution",
        )

    # --- tier 2: storage API ---
    storage_resolved = client.resolve_npm_from_storage_api(repo, rel_path)
    if storage_resolved:
        artifact = _build_parsed_artifact(
            item, name=storage_resolved[0], version=storage_resolved[1],
            resolution_method=RESOLUTION_API_STORAGE,
        )
        if log:
            log(f"resolved {repo}/{rel_path} via {RESOLUTION_API_STORAGE}: {artifact.name}@{artifact.version}")
        return artifact, None

    # --- tier 3: npm metadata API ---
    version_hint: str | None = None
    parsed_custom = parse_npm_name_from_custom_layout(rel_path)
    if parsed_custom:
        version_hint = parsed_custom[1]

    for candidate in infer_npm_candidates_from_path(rel_path):
        api_resolved = client.resolve_npm_from_npm_api(
            repo, candidate, rel_path=rel_path, version_hint=version_hint,
        )
        if api_resolved:
            artifact = _build_parsed_artifact(
                item, name=api_resolved[0], version=api_resolved[1],
                resolution_method=RESOLUTION_API_NPM,
            )
            if log:
                log(f"resolved {repo}/{rel_path} via {RESOLUTION_API_NPM}: {artifact.name}@{artifact.version}")
            return artifact, None

    # --- tier 4: package.json inside .tgz ---
    package_json = client.read_package_json_from_tgz(repo, rel_path)
    if package_json and package_json.get("name"):
        artifact = _build_parsed_artifact(
            item, name=str(package_json["name"]),
            version=str(package_json.get("version") or "unknown"),
            resolution_method=RESOLUTION_TGZ,
        )
        if log:
            log(f"resolved {repo}/{rel_path} via {RESOLUTION_TGZ}: {artifact.name}@{artifact.version}")
        return artifact, None

    # --- tiers 5 & 6: path / custom-layout heuristics ---
    parsed = parse_npm_name_from_path(rel_path) or parsed_custom
    if parsed:
        method = RESOLUTION_HEURISTIC if parsed_custom else RESOLUTION_PATH
        artifact = _build_parsed_artifact(
            item, name=parsed[0], version=parsed[1], resolution_method=method,
        )
        if log:
            log(f"resolved {repo}/{rel_path} via {method}: {artifact.name}@{artifact.version}")
        return artifact, None

    unparsed = UnparsedArtifact(repo=repo, path=rel_path, reason="all resolution methods failed")
    if log:
        log(f"unparsed artifact in {repo}: {rel_path} ({unparsed.reason})")
    return None, unparsed


def parse_artifact(item: dict[str, Any]) -> ParsedArtifact:
    artifact, _ = resolve_artifact(item, client=None)
    if artifact is None:
        raise ValueError(f"cannot resolve npm name from path: {artifact_rel_path(item)}")
    return artifact


def index_packages(
    items: list[dict[str, Any]],
    client: ArtifactoryClient | None = None,
    *,
    log: LogFn | None = None,
) -> IndexResult:
    by_name: dict[str, PackageGroup] = {}
    unparsed: list[UnparsedArtifact] = []

    for item in items:
        artifact, failed = resolve_artifact(item, client, log=log)
        if failed is not None:
            unparsed.append(failed)
            continue
        if artifact is None:
            continue

        group = by_name.get(artifact.name)
        if group is None:
            group = PackageGroup(name=artifact.name, origin_remote_path=artifact.origin_remote_path)
            by_name[artifact.name] = group
        elif artifact.origin_remote_path and not group.origin_remote_path:
            group.origin_remote_path = artifact.origin_remote_path

        group.artifacts.append(artifact)

    return IndexResult(groups=by_name, unparsed=unparsed)


def _paginate_aql(
    fetch_page: Callable[[int, int], list[dict[str, Any]]],
    *,
    limit: int,
    page_size: int = DEFAULT_AQL_PAGE_SIZE,
) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    offset = 0
    page = min(limit, page_size) if limit else page_size
    while True:
        batch = fetch_page(offset, page)
        if not batch:
            break
        items.extend(batch)
        if limit and len(items) >= limit:
            return items[:limit]
        if len(batch) < page:
            break
        offset += page
    return items


def fetch_tarballs(
    client: ArtifactoryClient,
    local_repos: list[str],
    limit: int,
    *,
    incremental: bool,
) -> list[dict[str, Any]]:
    def fetch_page(offset: int, page: int) -> list[dict[str, Any]]:
        return client.aql_find_npm_tarballs(
            local_repos, limit=page, offset=offset,
            without_verification_markers=incremental,
        )

    return _paginate_aql(fetch_page, limit=limit)


def count_already_verified(client: ArtifactoryClient, local_repos: list[str]) -> int:
    return client.aql_count_npm_tarballs(
        local_repos, with_any_property=list(VERIFICATION_MARKER_PROPS),
    )


def clean_managed_properties(
    client: ArtifactoryClient,
    local_repos: list[str],
    *,
    dry_run: bool,
    log: LogFn,
) -> int:
    cleaned = 0

    def fetch_page(offset: int, page: int) -> list[dict[str, Any]]:
        return client.aql_find_npm_tarballs(
            local_repos, limit=page, offset=offset,
            with_any_property=list(VERIFICATION_MARKER_PROPS),
            include_properties=False,
        )

    for item in _paginate_aql(fetch_page, limit=0):
        repo = item["repo"]
        rel_path = artifact_rel_path(item)
        log(f"CLEAN {repo}/{rel_path} → remove {', '.join(MANAGED_PROPERTIES)}")
        if not dry_run:
            client.delete_item_properties(repo, rel_path, list(MANAGED_PROPERTIES))
        cleaned += 1
    return cleaned
