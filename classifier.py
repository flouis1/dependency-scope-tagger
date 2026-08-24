"""Package scope classification: upstream (public OSS) vs internal."""

from __future__ import annotations

import fnmatch
import re

PUBLIC_NPM_REGISTRY_HOSTS = ("registry.npmjs.org", "www.npmjs.com", "npmjs.org")

_SEMVER_RE = re.compile(r"(\d+\.\d+\.\d+[^\s/]*)")
_SCOPED_PATH_RE = re.compile(r"^(@[^/]+/[^/]+)/-/.*-(\d+\.\d+\.\d+[^/]*)\.tgz$")
_UNSCOPED_PATH_RE = re.compile(r"^([^/]+)/-/[^/]*-(\d+\.\d+\.\d+[^/]*)\.tgz$")
_METADATA_PREFIXES = frozenset({".npm", "npm"})


def _strip_metadata_prefixes(parts: list[str]) -> list[str]:
    """Drop Artifactory npm metadata folder prefixes (.npm/, npm/)."""
    while parts and parts[0] in _METADATA_PREFIXES:
        parts = parts[1:]
    return parts


def _find_scoped_segment(parts: list[str]) -> tuple[str, str] | None:
    """Locate @scope/pkg directory pair anywhere in a storage path."""
    for index in range(len(parts) - 1):
        scope = parts[index]
        pkg_short = parts[index + 1]
        if not scope.startswith("@"):
            continue
        if pkg_short.startswith("@") or "/" in pkg_short or pkg_short.endswith(".tgz"):
            continue
        return scope, pkg_short
    return None


def _looks_like_npm_version(version: str) -> bool:
    return bool(re.match(r"\d+\.\d+\.\d+", version))


def _extract_version_from_filename(
    base_name: str,
    full_name: str,
    pkg_short: str,
) -> str | None:
    for prefix in (f"{pkg_short}-", f"{full_name}-"):
        if base_name.startswith(prefix):
            version = base_name[len(prefix):]
            if version and _looks_like_npm_version(version):
                return version

    semver = _SEMVER_RE.search(base_name)
    if semver:
        return base_name[semver.start():]
    return None


def parse_npm_name_from_path(artifact_path: str) -> tuple[str, str] | None:
    """Standard Artifactory npm layout: @scope/pkg/-/pkg-version.tgz or pkg/-/pkg-version.tgz."""
    path = artifact_path.strip("/")
    if not path.endswith(".tgz"):
        return None

    scoped = _SCOPED_PATH_RE.match(path)
    if scoped:
        return scoped.group(1), scoped.group(2)

    unscoped = _UNSCOPED_PATH_RE.match(path)
    if unscoped:
        return unscoped.group(1), unscoped.group(2)

    return None


def parse_npm_name_from_custom_layout(artifact_path: str) -> tuple[str, str] | None:
    """Non-standard CI/snapshot layouts: @scope/pkg/@scope/pkg-1.0.0.tgz, pkg/pkg-1.0.0.tgz, etc."""
    path = artifact_path.strip("/")
    if not path.endswith(".tgz"):
        return None

    parts = _strip_metadata_prefixes(path.split("/"))
    if len(parts) < 2:
        return None

    filename = parts[-1]
    base_name = filename[:-4]

    scoped = _find_scoped_segment(parts)
    if scoped and len(parts) >= 3:
        scope, pkg_short = scoped
        full_name = f"{scope}/{pkg_short}"
        version = _extract_version_from_filename(base_name, full_name, pkg_short)
        if version:
            return full_name, version
        return None

    if len(parts) >= 2 and not parts[0].startswith("@"):
        pkg_short = parts[0]
        if pkg_short in _METADATA_PREFIXES:
            return None
        version = _extract_version_from_filename(base_name, pkg_short, pkg_short)
        if version:
            return pkg_short, version

    return None


def infer_npm_candidates_from_path(artifact_path: str) -> list[str]:
    candidates: list[str] = []
    seen: set[str] = set()

    def add(name: str | None) -> None:
        if not name or name in seen:
            return
        seen.add(name)
        candidates.append(name)

    for resolver in (parse_npm_name_from_path, parse_npm_name_from_custom_layout):
        parsed = resolver(artifact_path)
        if parsed:
            add(parsed[0])

    path = artifact_path.strip("/")
    parts = _strip_metadata_prefixes(path.split("/"))
    scoped = _find_scoped_segment(parts)
    if scoped:
        scope, pkg_short = scoped
        add(f"{scope}/{pkg_short}")

    return candidates


def match_version_from_npm_metadata(
    metadata: dict,
    *,
    rel_path: str,
    version_hint: str | None = None,
) -> str | None:
    versions = metadata.get("versions")
    if isinstance(versions, dict):
        if version_hint and version_hint in versions:
            return version_hint
        filename = rel_path.rsplit("/", 1)[-1][:-4]
        for version in versions:
            if filename.endswith(f"-{version}") or f"-{version}." in filename:
                return version
        if len(versions) == 1:
            return next(iter(versions))

    if metadata.get("name") and metadata.get("version"):
        return str(metadata["version"])
    return version_hint


def matches_internal_pattern(name: str, patterns: list[str]) -> bool:
    for pattern in patterns:
        p = pattern.strip()
        if not p:
            continue
        glob_pat = p.replace("**/", "").replace("/**", "").replace("**", "*")
        if fnmatch.fnmatch(name, glob_pat) or fnmatch.fnmatch(name, p):
            return True
        if p.endswith("/") and name.startswith(p):
            return True
    return False


def is_public_registry_origin(origin_path: str | None) -> bool:
    if not origin_path:
        return False
    lowered = origin_path.lower()
    return any(host in lowered for host in PUBLIC_NPM_REGISTRY_HOSTS)


def detect_upstream_signals(
    *,
    on_npmjs: bool = False,
    on_artifactory_remote: bool = False,
    origin_remote_path: str | None,
    public_repository_url: bool = False,
) -> list[str]:
    signals: list[str] = []
    if origin_remote_path and is_public_registry_origin(origin_remote_path):
        signals.append("jf.origin.remote.path")
    if on_artifactory_remote:
        signals.append("artifactory.npm.remote")
    if on_npmjs:
        signals.append("registry.npmjs.org")
    if public_repository_url:
        signals.append("npm.repository.url")
    return signals


def classify_local_package(
    name: str,
    *,
    on_npmjs: bool = False,
    on_artifactory_remote: bool = False,
    origin_remote_path: str | None,
    repository_url: str | None = None,
    public_repository_url: bool = False,
    internal_patterns: list[str],
) -> tuple[str, str, bool]:
    """
    upstream  – any upstream signal present
    internal  – pattern match with no public signals, or no signals at all
    homonym_risk flag – internal naming pattern matched but upstream signals also present
    """
    pattern_match = matches_internal_pattern(name, internal_patterns)
    upstream_signals = detect_upstream_signals(
        on_npmjs=on_npmjs,
        on_artifactory_remote=on_artifactory_remote,
        origin_remote_path=origin_remote_path,
        public_repository_url=public_repository_url,
    )

    if upstream_signals:
        return "upstream", f"public:{','.join(upstream_signals)}", pattern_match

    if pattern_match:
        return "internal", "matches_internal_naming_pattern", False

    return "internal", "internal_only", False


def name_to_exclude_pattern(package_name: str) -> str:
    name = package_name.strip()
    if name.startswith("@"):
        scope = name.split("/", 1)[0]
        return f"**/{scope}/**"
    return f"**/{name}/**"


def aggregate_scope_patterns(package_names: list[str]) -> list[str]:
    scopes: set[str] = set()
    for name in package_names:
        if name.startswith("@"):
            scopes.add(name.split("/", 1)[0])
    return sorted(f"**/{scope}/**" for scope in scopes)


def build_package_properties(
    name: str,
    version: str,
    scope: str,
    *,
    repository_url: str | None = None,
) -> dict[str, str]:
    props: dict[str, str] = {
        "package.scope": scope,
        "npm.name": name,
        "npm.version": version,
    }
    if repository_url:
        props["package.repository.url"] = repository_url
    return props
