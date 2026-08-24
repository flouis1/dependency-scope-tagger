"""Minimal Artifactory REST client for npm priority upstream checks.

Python 3.10+ stdlib only.  Delegates credential management to `jf rt curl`
when a JFrog CLI server-id is configured; otherwise uses direct HTTP via urllib.
"""

from __future__ import annotations

import gzip
import io
import json
import logging
import os
import re
import subprocess
import tarfile
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from base64 import b64encode
from typing import Sequence

from constants import (
    DEFAULT_AQL_PAGE_SIZE,
    PACKAGE_SCOPE_PROP,
    SCOPE_CHECKED_AT_PROP,
)
from classifier import match_version_from_npm_metadata

_log = logging.getLogger("npm_priority_check")

_ALLOWED_METHODS = frozenset({"GET", "POST", "PUT", "DELETE", "PATCH", "HEAD"})
_SERVER_ID_RE = re.compile(r"^[A-Za-z0-9._-]+$")
_REPO_KEY_RE = re.compile(r"^[A-Za-z0-9._-]+$")


def _validate_server_id(server_id: str) -> None:
    if not _SERVER_ID_RE.fullmatch(server_id):
        raise ValueError(f"Invalid server_id: {server_id!r}")


def _validate_repo_key(repo_key: str) -> None:
    if not _REPO_KEY_RE.fullmatch(repo_key):
        raise ValueError(f"Invalid repo key: {repo_key!r}")


def _validate_api_path(path: str) -> None:
    if "\x00" in path:
        raise ValueError("Null bytes not allowed in API path")
    if ".." in path.split("/"):
        raise ValueError("Path traversal not allowed in API path")
    if not path.startswith("/api/") and not path.startswith("/"):
        raise ValueError(f"API path must start with /: {path!r}")


def _validate_method(method: str) -> None:
    if method not in _ALLOWED_METHODS:
        raise ValueError(f"HTTP method not allowed: {method!r}")


def _build_auth_header(
    token: str | None, user: str | None, password: str | None
) -> str | None:
    if token:
        return f"Bearer {token}"
    if user and password:
        cred = b64encode(f"{user}:{password}".encode()).decode()
        return f"Basic {cred}"
    return None


def _ping_platform_url(
    platform_url: str,
    *,
    token: str | None = None,
    user: str | None = None,
    password: str | None = None,
    timeout: float = 10,
) -> bool:
    """Return True when Artifactory responds OK to /api/system/ping."""
    url = f"{platform_url.rstrip('/')}/api/system/ping"
    req = urllib.request.Request(url, method="GET")
    auth = _build_auth_header(token, user, password)
    if auth:
        req.add_header("Authorization", auth)

    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status == 200
    except urllib.error.HTTPError as e:
        return e.code == 200
    except (urllib.error.URLError, OSError):
        return False


def normalize_platform_url(
    platform_url: str,
    *,
    token: str | None = None,
    user: str | None = None,
    password: str | None = None,
) -> str:
    """Ensure platform_url includes /artifactory when required by the instance."""
    base = platform_url.rstrip("/")
    if _ping_platform_url(base, token=token, user=user, password=password):
        return base

    if not base.endswith("/artifactory"):
        candidate = f"{base}/artifactory"
        if _ping_platform_url(candidate, token=token, user=user, password=password):
            _log.info("Normalized platform URL to %s", candidate)
            return candidate

    return base


class ArtifactoryClient:
    """REST client for Artifactory npm repository operations."""

    def __init__(
        self,
        platform_url: str | None = None,
        *,
        token: str | None = None,
        user: str | None = None,
        password: str | None = None,
        server_id: str | None = None,
    ) -> None:
        self._token = token
        self._user = user
        self._password = password
        self._server_id = server_id

        if server_id:
            _validate_server_id(server_id)
            self._platform_url = platform_url.rstrip("/") if platform_url else None
        elif not platform_url:
            raise ValueError("Either server_id or platform_url is required")
        else:
            self._platform_url = normalize_platform_url(
                platform_url, token=token, user=user, password=password
            )

    # ------------------------------------------------------------------
    # Core HTTP
    # ------------------------------------------------------------------

    def request(
        self,
        method: str,
        path: str,
        *,
        body: str | bytes | None = None,
        content_type: str = "application/json",
        expected: tuple[int, ...] = (200, 201, 204),
    ) -> tuple[int, str]:
        _validate_method(method)
        _validate_api_path(path)

        if self._server_id:
            return self._request_via_jf(
                method, path, body=body, content_type=content_type, expected=expected
            )
        return self._request_direct(
            method, path, body=body, content_type=content_type, expected=expected
        )

    def request_bytes(
        self,
        method: str,
        path: str,
        *,
        expected: tuple[int, ...] = (200,),
    ) -> tuple[int, bytes]:
        _validate_method(method)
        _validate_api_path(path)

        if self._server_id:
            return self._request_bytes_via_jf(method, path, expected=expected)
        return self._request_bytes_direct(method, path, expected=expected)

    # ------------------------------------------------------------------
    # JFrog CLI transport
    # ------------------------------------------------------------------

    def _request_via_jf(
        self,
        method: str,
        path: str,
        *,
        body: str | bytes | None = None,
        content_type: str = "application/json",
        expected: tuple[int, ...] = (200, 201, 204),
    ) -> tuple[int, str]:
        cmd = ["jf", "rt", "curl", "-s", "-X", method]
        cmd.extend(["-H", f"Content-Type: {content_type}"])
        cmd.extend(["--server-id", self._server_id])  # type: ignore[arg-type]

        tmp_body = None
        try:
            if body is not None:
                raw = body.encode("utf-8") if isinstance(body, str) else body
                tmp_body = tempfile.NamedTemporaryFile(
                    delete=False, suffix=".json"
                )
                tmp_body.write(raw)
                tmp_body.close()
                cmd.extend(["-d", f"@{tmp_body.name}"])

            cmd.append(path)
            result = subprocess.run(
                cmd, capture_output=True, text=True, timeout=120
            )
        finally:
            if tmp_body:
                os.unlink(tmp_body.name)

        status = self._extract_status_from_jf(result, expected)
        return status, result.stdout

    def _request_bytes_via_jf(
        self,
        method: str,
        path: str,
        *,
        expected: tuple[int, ...] = (200,),
    ) -> tuple[int, bytes]:
        tmp_out = tempfile.NamedTemporaryFile(delete=False, suffix=".bin")
        tmp_out.close()
        try:
            cmd = [
                "jf", "rt", "curl", "-s", "-X", method,
                "-o", tmp_out.name,
                "--server-id", self._server_id,  # type: ignore[list-item]
                path,
            ]
            result = subprocess.run(
                cmd, capture_output=True, text=True, timeout=120
            )
            status = self._extract_status_from_jf(result, expected)
            with open(tmp_out.name, "rb") as f:
                data = f.read()
        finally:
            os.unlink(tmp_out.name)

        return status, data

    @staticmethod
    def _extract_status_from_jf(
        result: subprocess.CompletedProcess[str],
        expected: tuple[int, ...],
    ) -> int:
        if result.returncode != 0:
            _log.warning("jf rt curl failed (rc=%d): %s", result.returncode, result.stderr[:200])
            return 500

        for line in result.stderr.splitlines():
            if line.strip().startswith("HTTP/") or line.strip().startswith("< HTTP/"):
                parts = line.split()
                for part in parts:
                    if part.isdigit() and len(part) == 3:
                        return int(part)
        return expected[0] if expected else 200

    # ------------------------------------------------------------------
    # Direct HTTP transport
    # ------------------------------------------------------------------

    def _build_auth_header(self) -> str | None:
        return _build_auth_header(self._token, self._user, self._password)

    def _request_direct(
        self,
        method: str,
        path: str,
        *,
        body: str | bytes | None = None,
        content_type: str = "application/json",
        expected: tuple[int, ...] = (200, 201, 204),
    ) -> tuple[int, str]:
        url = f"{self._platform_url}{path}"
        data = None
        if body is not None:
            data = body.encode("utf-8") if isinstance(body, str) else body

        req = urllib.request.Request(url, data=data, method=method)
        req.add_header("Content-Type", content_type)
        auth = self._build_auth_header()
        if auth:
            req.add_header("Authorization", auth)

        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                return resp.status, resp.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as e:
            text = e.read().decode("utf-8", errors="replace") if e.fp else ""
            if e.code not in expected:
                _log.warning("HTTP %d on %s %s: %s", e.code, method, path, text[:200])
            return e.code, text

    def _request_bytes_direct(
        self,
        method: str,
        path: str,
        *,
        expected: tuple[int, ...] = (200,),
    ) -> tuple[int, bytes]:
        url = f"{self._platform_url}{path}"
        req = urllib.request.Request(url, method=method)
        auth = self._build_auth_header()
        if auth:
            req.add_header("Authorization", auth)

        try:
            with urllib.request.urlopen(req, timeout=120) as resp:
                return resp.status, resp.read()
        except urllib.error.HTTPError as e:
            data = e.read() if e.fp else b""
            if e.code not in expected:
                _log.warning("HTTP %d on %s %s", e.code, method, path)
            return e.code, data

    # ------------------------------------------------------------------
    # Repository configuration
    # ------------------------------------------------------------------

    def get_repository(self, repo_key: str) -> dict:
        _validate_repo_key(repo_key)
        status, text = self.request("GET", f"/api/repositories/{repo_key}")
        if status != 200:
            raise RuntimeError(f"Failed to get repository {repo_key}: HTTP {status}")
        return json.loads(text)

    def list_repositories(self, repo_type: str | None = None) -> list[dict]:
        path = "/api/repositories"
        if repo_type:
            path += f"?type={urllib.parse.quote(repo_type)}"
        status, text = self.request("GET", path)
        if status != 200:
            raise RuntimeError(f"Failed to list repositories: HTTP {status}")
        return json.loads(text)

    @staticmethod
    def has_priority_resolution(repo_config: dict) -> bool:
        return bool(repo_config.get("priorityResolution", False))

    def resolve_local_members(
        self, virtual_key: str, *, priority_only: bool = True
    ) -> list[str]:
        _validate_repo_key(virtual_key)
        config = self.get_repository(virtual_key)
        members = config.get("repositories", [])
        results: list[str] = []

        for member_key in members:
            try:
                member_config = self.get_repository(member_key)
            except RuntimeError:
                continue

            rclass = member_config.get("rclass", "")
            if rclass == "virtual":
                results.extend(
                    self.resolve_local_members(member_key, priority_only=priority_only)
                )
            elif rclass in ("local", "federated"):
                if not priority_only or self.has_priority_resolution(member_config):
                    results.append(member_key)

        return results

    def resolve_remote_members(self, virtual_key: str) -> list[str]:
        _validate_repo_key(virtual_key)
        config = self.get_repository(virtual_key)
        members = config.get("repositories", [])
        results: list[str] = []

        for member_key in members:
            try:
                member_config = self.get_repository(member_key)
            except RuntimeError:
                continue

            rclass = member_config.get("rclass", "")
            pkg_type = member_config.get("packageType", "").lower()

            if rclass == "virtual":
                results.extend(self.resolve_remote_members(member_key))
            elif rclass == "remote" and pkg_type == "npm":
                results.append(member_key)

        return results

    @staticmethod
    def pick_npm_remote_repo(remote_keys: list[str]) -> str | None:
        if not remote_keys:
            return None
        for key in remote_keys:
            if key == "npmjs-remote":
                return key
        for key in remote_keys:
            if key.endswith("-npmjs-remote"):
                return key
        return remote_keys[0]

    def list_npm_remote_repos(self) -> list[str]:
        repos = self.list_repositories(repo_type="remote")
        return [
            r["key"]
            for r in repos
            if r.get("packageType", "").lower() == "npm"
        ]

    def discover_npm_remote_repo(
        self,
        virtual_key: str | None = None,
        *,
        env_override: str | None = None,
    ) -> str | None:
        if env_override:
            return env_override

        if virtual_key:
            remotes = self.resolve_remote_members(virtual_key)
            if remotes:
                return self.pick_npm_remote_repo(remotes)

        all_remotes = self.list_npm_remote_repos()
        return self.pick_npm_remote_repo(all_remotes)

    # ------------------------------------------------------------------
    # AQL queries
    # ------------------------------------------------------------------

    @staticmethod
    def _repo_or_criteria(repo_keys: Sequence[str]) -> str:
        if len(repo_keys) == 1:
            return f'"repo": "{repo_keys[0]}"'
        clauses = ", ".join(f'{{"repo": "{k}"}}' for k in repo_keys)
        return f'"$or": [{clauses}]'

    def _aql_npm_tarballs_query(
        self,
        repo_keys: Sequence[str],
        *,
        without_property: str | None = None,
        without_properties: list[str] | None = None,
        with_property: str | None = None,
        with_any_property: list[str] | None = None,
        without_verification_markers: bool = False,
        suffix: str = "",
    ) -> str:
        repo_criteria = self._repo_or_criteria(repo_keys)
        criteria_parts = [repo_criteria, '"name": {"$match": "*.tgz"}']

        if without_property:
            criteria_parts.append(
                f'"@{without_property}": {{"$ne": "*"}}'
            )
        if without_properties:
            for prop in without_properties:
                criteria_parts.append(f'"@{prop}": {{"$ne": "*"}}')

        if with_property:
            criteria_parts.append(f'"@{with_property}": {{"$match": "*"}}')

        if with_any_property:
            or_clauses = ", ".join(
                f'{{"@{p}": {{"$match": "*"}}}}' for p in with_any_property
            )
            criteria_parts.append(f'"$or": [{or_clauses}]')

        if without_verification_markers:
            criteria_parts.append(
                f'"@{PACKAGE_SCOPE_PROP}": {{"$ne": "internal"}}'
            )
            criteria_parts.append(
                f'"@{PACKAGE_SCOPE_PROP}": {{"$ne": "upstream"}}'
            )
            criteria_parts.append(
                f'"@{SCOPE_CHECKED_AT_PROP}": {{"$ne": "Z"}}'
            )

        criteria = ", ".join(criteria_parts)
        return f"items.find({{{criteria}}}){suffix}"

    def aql_find_npm_tarballs(
        self,
        repo_keys: Sequence[str],
        limit: int = DEFAULT_AQL_PAGE_SIZE,
        offset: int = 0,
        *,
        without_property: str | None = None,
        without_properties: list[str] | None = None,
        with_property: str | None = None,
        with_any_property: list[str] | None = None,
        without_verification_markers: bool = False,
        include_properties: bool = True,
    ) -> list[dict]:
        includes = '.include("repo", "path", "name", "size", "created")'
        if include_properties:
            includes = '.include("repo", "path", "name", "size", "created", "property")'
        suffix = f"{includes}.sort({{\"$asc\": [\"repo\", \"path\"]}})"
        suffix += f".offset({offset}).limit({limit})"

        query = self._aql_npm_tarballs_query(
            repo_keys,
            without_property=without_property,
            without_properties=without_properties,
            with_property=with_property,
            with_any_property=with_any_property,
            without_verification_markers=without_verification_markers,
            suffix=suffix,
        )

        status, text = self.request(
            "POST", "/api/search/aql", body=query, content_type="text/plain"
        )
        if status != 200:
            _log.warning("AQL query failed: HTTP %d", status)
            return []

        data = json.loads(text)
        return data.get("results", [])

    def aql_count_npm_tarballs(
        self,
        repo_keys: Sequence[str],
        *,
        without_property: str | None = None,
        without_properties: list[str] | None = None,
        with_property: str | None = None,
        with_any_property: list[str] | None = None,
        without_verification_markers: bool = False,
    ) -> int:
        total = 0
        page_size = DEFAULT_AQL_PAGE_SIZE
        offset = 0

        while True:
            results = self.aql_find_npm_tarballs(
                repo_keys,
                limit=page_size,
                offset=offset,
                without_property=without_property,
                without_properties=without_properties,
                with_property=with_property,
                with_any_property=with_any_property,
                without_verification_markers=without_verification_markers,
                include_properties=False,
            )
            total += len(results)
            if len(results) < page_size:
                break
            offset += page_size

        return total

    # ------------------------------------------------------------------
    # npm metadata
    # ------------------------------------------------------------------

    @staticmethod
    def npm_metadata_api_path(
        repo: str, package_name: str, version: str | None = None
    ) -> str:
        _validate_repo_key(repo)
        if package_name.startswith("@"):
            scope, name = package_name.split("/", 1)
            encoded = f"{urllib.parse.quote(scope, safe='@')}/{urllib.parse.quote(name, safe='')}"
        else:
            encoded = urllib.parse.quote(package_name, safe="")

        path = f"/api/npm/{repo}/{encoded}"
        if version:
            path += f"/{urllib.parse.quote(version, safe='')}"
        return path

    def fetch_npm_metadata(self, repo: str, package_name: str) -> dict | None:
        path = self.npm_metadata_api_path(repo, package_name)
        status, text = self.request("GET", path, expected=(200, 404))
        if status != 200:
            return None
        return json.loads(text)

    def fetch_npm_version_metadata(
        self, repo: str, package_name: str, version: str
    ) -> dict | None:
        path = self.npm_metadata_api_path(repo, package_name, version)
        status, text = self.request("GET", path, expected=(200, 404))
        if status != 200:
            return None
        return json.loads(text)

    def package_exists_on_npm_remote(
        self, remote_repo: str, package_name: str
    ) -> bool:
        metadata = self.fetch_npm_metadata(remote_repo, package_name)
        return metadata is not None and "name" in metadata

    # ------------------------------------------------------------------
    # Storage API
    # ------------------------------------------------------------------

    def fetch_storage_item(self, repo: str, item_path: str) -> dict | None:
        _validate_repo_key(repo)
        api_path = f"/api/storage/{repo}/{item_path}"
        _validate_api_path(api_path)
        status, text = self.request("GET", api_path, expected=(200, 404))
        if status != 200:
            return None
        return json.loads(text)

    @staticmethod
    def extract_npm_properties_from_storage(
        storage_item: dict,
    ) -> tuple[str | None, str | None]:
        props = storage_item.get("properties", {})
        name_vals = props.get("npm.name", [])
        version_vals = props.get("npm.version", [])
        name = name_vals[0] if name_vals else None
        version = version_vals[0] if version_vals else None
        return name, version

    def resolve_npm_from_storage_api(
        self, repo: str, item_path: str
    ) -> tuple[str, str] | None:
        item = self.fetch_storage_item(repo, item_path)
        if not item:
            return None
        name, version = self.extract_npm_properties_from_storage(item)
        if name and version:
            return name, version
        return None

    def resolve_npm_from_npm_api(
        self,
        repo: str,
        package_name: str,
        *,
        rel_path: str,
        version_hint: str | None = None,
    ) -> tuple[str, str] | None:
        metadata = self.fetch_npm_metadata(repo, package_name)
        if not metadata:
            return None

        version = match_version_from_npm_metadata(
            metadata, rel_path=rel_path, version_hint=version_hint
        )
        if version:
            return package_name, version
        return None

    # ------------------------------------------------------------------
    # Tarball reading
    # ------------------------------------------------------------------

    def download_item_bytes(self, repo: str, item_path: str) -> bytes | None:
        _validate_repo_key(repo)
        api_path = f"/{repo}/{item_path}"
        _validate_api_path(api_path)
        status, data = self.request_bytes("GET", api_path, expected=(200, 404))
        if status != 200:
            return None
        return data

    def read_package_json_from_tgz(
        self, repo: str, item_path: str
    ) -> dict | None:
        data = self.download_item_bytes(repo, item_path)
        if not data:
            return None

        try:
            buf = io.BytesIO(data)
            with tarfile.open(fileobj=buf, mode="r:gz") as tf:
                for member in tf.getmembers():
                    if member.name.endswith("/package.json") or member.name == "package/package.json":
                        fobj = tf.extractfile(member)
                        if fobj:
                            return json.loads(fobj.read())
        except (tarfile.TarError, gzip.BadGzipFile, json.JSONDecodeError, OSError) as exc:
            _log.warning("Failed to read package.json from %s/%s: %s", repo, item_path, exc)

        return None

    # ------------------------------------------------------------------
    # Properties
    # ------------------------------------------------------------------

    def set_item_properties(
        self, repo: str, item_path: str, properties: dict[str, str]
    ) -> None:
        _validate_repo_key(repo)
        encoded_props = ";".join(
            f"{urllib.parse.quote(k, safe='')}={urllib.parse.quote(v, safe='')}"
            for k, v in properties.items()
        )
        api_path = f"/api/storage/{repo}/{item_path}?properties={encoded_props}"
        _validate_api_path(api_path.split("?")[0])
        self.request("PUT", api_path, expected=(200, 204))

    def delete_item_properties(
        self, repo: str, item_path: str, property_keys: list[str]
    ) -> None:
        _validate_repo_key(repo)
        keys_param = ",".join(urllib.parse.quote(k, safe="") for k in property_keys)
        api_path = f"/api/storage/{repo}/{item_path}?properties={keys_param}"
        _validate_api_path(api_path.split("?")[0])
        self.request("DELETE", api_path, expected=(200, 204))

    # ------------------------------------------------------------------
    # Virtual repo external dependencies (npm exclude patterns)
    # ------------------------------------------------------------------

    def get_external_dependencies_config(
        self, virtual_key: str
    ) -> dict[str, Any]:
        _validate_repo_key(virtual_key)
        config = self.get_repository(virtual_key)
        return {
            "externalDependenciesEnabled": config.get("externalDependenciesEnabled", False),
            "externalDependenciesPatterns": config.get("externalDependenciesPatterns", ["**"]),
            "externalDependenciesRemoteRepo": config.get("externalDependenciesRemoteRepo", ""),
        }

    def update_virtual_repo(
        self, virtual_key: str, updates: dict[str, Any]
    ) -> None:
        _validate_repo_key(virtual_key)
        body = json.dumps(updates)
        self.request(
            "POST",
            f"/api/repositories/{virtual_key}",
            body=body,
            content_type="application/json",
            expected=(200, 201),
        )

    def apply_external_dependencies_excludes(
        self,
        virtual_key: str,
        exclude_patterns: list[str],
        remote_repo: str | None = None,
    ) -> dict[str, Any]:
        """Enable external dependencies and add negation patterns for internal packages.

        Returns a dict describing the change (before/after) without applying if dry_run.
        """
        _validate_repo_key(virtual_key)
        current = self.get_external_dependencies_config(virtual_key)
        current_patterns: list[str] = list(current["externalDependenciesPatterns"])

        negated = []
        for pat in exclude_patterns:
            neg = f"!{pat}" if not pat.startswith("!") else pat
            if neg not in current_patterns:
                negated.append(neg)

        if "**" not in current_patterns:
            current_patterns.insert(0, "**")

        new_patterns = current_patterns + negated

        change = {
            "virtual_key": virtual_key,
            "before": {
                "externalDependenciesEnabled": current["externalDependenciesEnabled"],
                "externalDependenciesPatterns": current["externalDependenciesPatterns"],
                "externalDependenciesRemoteRepo": current["externalDependenciesRemoteRepo"],
            },
            "after": {
                "externalDependenciesEnabled": True,
                "externalDependenciesPatterns": new_patterns,
                "externalDependenciesRemoteRepo": remote_repo or current["externalDependenciesRemoteRepo"],
            },
            "added_negations": negated,
        }
        return change

    def commit_external_dependencies_change(
        self, change: dict[str, Any]
    ) -> None:
        self.update_virtual_repo(change["virtual_key"], change["after"])
