"""npm metadata helpers for upstream detection (no tarball download)."""

from __future__ import annotations

import os
import re
import ssl
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any, Callable

from constants import DEFAULT_LOOKUP_WORKERS
from log_util import log_warning

PUBLIC_GIT_HOSTS = ("github.com", "gitlab.com", "bitbucket.org")


def parse_internal_git_hosts() -> frozenset[str]:
    raw = os.environ.get("INTERNAL_GIT_HOSTS", "")
    return frozenset(part.strip().lower() for part in raw.split(",") if part.strip())


def normalize_repository_field(repository: Any) -> str | None:
    if repository is None:
        return None
    if isinstance(repository, str):
        url = repository.strip()
        return url or None
    if isinstance(repository, dict):
        url = repository.get("url")
        if url is None:
            return None
        return str(url).strip() or None
    return None


def normalize_git_host(url: str) -> str | None:
    cleaned = url.strip()
    if not cleaned:
        return None

    ssh_match = re.match(r"^git@([^:/]+)[:/]", cleaned)
    if ssh_match:
        return ssh_match.group(1).lower()

    for prefix in ("git+https://", "git+http://", "git://", "git+ssh://", "ssh://"):
        if cleaned.startswith(prefix):
            cleaned = cleaned[len(prefix):]
            break

    if cleaned.startswith("git@"):
        cleaned = cleaned[4:]

    if "://" in cleaned:
        parsed = urllib.parse.urlparse(cleaned)
        host = (parsed.hostname or "").lower().rstrip(".")
        return host or None

    if cleaned.startswith("//"):
        parsed = urllib.parse.urlparse(f"https:{cleaned}")
        host = (parsed.hostname or "").lower().rstrip(".")
        return host or None

    host_part = cleaned.split("/", 1)[0].split(":", 1)[0]
    if host_part and "." in host_part:
        return host_part.lower().rstrip(".")

    return None


def is_public_repository_url(
    url: str | None,
    *,
    internal_git_hosts: frozenset[str] | None = None,
) -> bool:
    if not url:
        return False
    host = normalize_git_host(url)
    if not host:
        return False

    private_hosts = internal_git_hosts if internal_git_hosts is not None else parse_internal_git_hosts()
    if host in private_hosts:
        return False
    for private in private_hosts:
        if host.endswith(f".{private}"):
            return False

    for public_host in PUBLIC_GIT_HOSTS:
        if host == public_host or host.endswith(f".{public_host}"):
            return True
    return False


def extract_repository_url_from_npm_metadata(
    metadata: dict[str, Any],
    version: str,
) -> str | None:
    if metadata.get("version") == version or (
        metadata.get("version") and "versions" not in metadata
    ):
        return normalize_repository_field(metadata.get("repository"))

    versions = metadata.get("versions")
    if isinstance(versions, dict):
        version_doc = versions.get(version)
        if isinstance(version_doc, dict):
            repo = normalize_repository_field(version_doc.get("repository"))
            if repo:
                return repo

    return normalize_repository_field(metadata.get("repository"))


def npm_registry_package_url(package_name: str) -> str:
    encoded = urllib.parse.quote(package_name, safe="")
    return f"https://registry.npmjs.org/{encoded}"


_NPMJS_INSECURE_SSL = os.environ.get("NPMJS_INSECURE_SSL", "").lower() in ("1", "true", "yes")


def _npmjs_ssl_context(*, insecure: bool = False, use_certifi: bool = False) -> ssl.SSLContext | None:
    if insecure or _NPMJS_INSECURE_SSL:
        return ssl._create_unverified_context()  # noqa: SLF001
    if use_certifi:
        try:
            import certifi
            return ssl.create_default_context(cafile=certifi.where())
        except ImportError:
            return None
    return None


def package_exists_on_npmjs(package_name: str, timeout: float = 5.0) -> bool:
    url = npm_registry_package_url(package_name)
    req = urllib.request.Request(url, method="GET")
    req.add_header("Accept", "application/json")

    def _open(context: ssl.SSLContext | None) -> bool:
        with urllib.request.urlopen(req, timeout=timeout, context=context) as resp:
            return resp.status == 200

    try:
        return _open(_npmjs_ssl_context())
    except urllib.error.HTTPError as err:
        if err.code == 404:
            return False
        raise
    except urllib.error.URLError as err:
        if isinstance(err.reason, ssl.SSLError) and not _NPMJS_INSECURE_SSL:
            cert_ctx = _npmjs_ssl_context(use_certifi=True)
            if cert_ctx is not None:
                try:
                    return _open(cert_ctx)
                except urllib.error.URLError:
                    pass
            log_warning(
                "registry.npmjs.org TLS verification failed; "
                "set NPMJS_INSECURE_SSL=1 to skip verification"
            )
        raise


def build_public_registry_set(
    package_names: list[str],
    *,
    check_npmjs: bool,
    max_workers: int = DEFAULT_LOOKUP_WORKERS,
) -> set[str]:
    if not check_npmjs:
        return set()
    return _parallel_name_lookup(
        package_names,
        package_exists_on_npmjs,
        max_workers=max_workers,
        on_lookup_error=lambda: log_warning("registry.npmjs.org lookup failed"),
    )


def build_artifactory_public_registry_set(
    client: Any,
    package_names: list[str],
    remote_repo: str,
    *,
    max_workers: int = DEFAULT_LOOKUP_WORKERS,
) -> set[str]:
    def lookup(name: str) -> bool:
        return client.package_exists_on_npm_remote(remote_repo, name)

    return _parallel_name_lookup(
        package_names,
        lookup,
        max_workers=max_workers,
        on_lookup_error=lambda: log_warning("Artifactory npm remote lookup failed"),
    )


def _parallel_name_lookup(
    package_names: list[str],
    lookup: Callable[[str], bool],
    *,
    max_workers: int,
    on_lookup_error: Callable[[], None],
) -> set[str]:
    names = [name for name in package_names if name and not name.startswith("file:")]
    if not names:
        return set()

    found: set[str] = set()
    workers = max(1, min(max_workers, len(names)))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(lookup, name): name for name in names}
        for future in as_completed(futures):
            try:
                if future.result():
                    found.add(futures[future])
            except Exception:
                on_lookup_error()
    return found
