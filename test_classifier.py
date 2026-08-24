"""Unit tests for package scope classification and npm path parsing."""

from __future__ import annotations

import os
from unittest.mock import MagicMock, patch

from classifier import (
    aggregate_scope_patterns,
    build_package_properties,
    classify_local_package,
    matches_internal_pattern,
    name_to_exclude_pattern,
    parse_npm_name_from_custom_layout,
    parse_npm_name_from_path,
)
from npm_utils import (
    build_artifactory_public_registry_set,
    extract_repository_url_from_npm_metadata,
    is_public_repository_url,
    normalize_git_host,
    normalize_repository_field,
    parse_internal_git_hosts,
)


def test_parse_unscoped_npm_path():
    assert parse_npm_name_from_path("left-pad/-/left-pad-1.0.0.tgz") == ("left-pad", "1.0.0")


def test_parse_scoped_npm_path():
    assert parse_npm_name_from_path("@org/utils/-/@org/utils-2.1.0.tgz") == (
        "@org/utils",
        "2.1.0",
    )


def test_parse_ci_snapshot_custom_layout_paths():
    assert parse_npm_name_from_custom_layout(
        "@acme/feature-ui/@acme/"
        "feature-ui-21.0.0-feature-branch-21.202603061144.tgz"
    ) == (
        "@acme/feature-ui",
        "21.0.0-feature-branch-21.202603061144",
    )
    assert parse_npm_name_from_custom_layout(
        "@acme/cli-ui/@acme/cli-ui-0.1.0.tgz"
    ) == ("@acme/cli-ui", "0.1.0")


def test_parse_ci_snapshot_custom_layout_with_npm_metadata_prefix():
    assert parse_npm_name_from_custom_layout(
        ".npm/@acme/docs-ui/@acme/docs-ui-2.0.0.tgz"
    ) == ("@acme/docs-ui", "2.0.0")


def test_classify_internal_from_pattern():
    scope, reason, homonym = classify_local_package(
        "@org/auth",
        on_npmjs=False,
        on_artifactory_remote=False,
        origin_remote_path=None,
        internal_patterns=["@org/*"],
    )
    assert scope == "internal"
    assert reason == "matches_internal_naming_pattern"
    assert homonym is False


def test_classify_upstream_via_artifactory_remote():
    scope, reason, homonym = classify_local_package(
        "lodash",
        on_npmjs=False,
        on_artifactory_remote=True,
        origin_remote_path=None,
        internal_patterns=["@org/*"],
    )
    assert scope == "upstream"
    assert "artifactory.npm.remote" in reason
    assert homonym is False


def test_homonym_risk():
    scope, reason, homonym = classify_local_package(
        "@org/auth",
        on_npmjs=False,
        on_artifactory_remote=True,
        origin_remote_path=None,
        internal_patterns=["@org/*"],
    )
    assert scope == "upstream"
    assert homonym is True


def test_build_artifactory_public_registry_set_resolves_packages():
    client = MagicMock()
    client.package_exists_on_npm_remote.side_effect = lambda repo, name: name == "lodash"
    known = build_artifactory_public_registry_set(
        client, ["lodash", "@org/internal"], "npm-remote", max_workers=1
    )
    assert known == {"lodash"}


def test_is_public_repository_url_internal_git_hosts_env():
    with patch.dict(os.environ, {"INTERNAL_GIT_HOSTS": "git.internal.example.com"}):
        hosts = parse_internal_git_hosts()
    assert is_public_repository_url("https://github.com/org/repo", internal_git_hosts=hosts)
    assert not is_public_repository_url(
        "https://git.internal.example.com/org/repo", internal_git_hosts=hosts
    )


def test_normalize_git_host_variants():
    assert normalize_git_host("HTTPS://GitHub.COM/") == "github.com"
    assert normalize_git_host("gitlab.example.com:8443") == "gitlab.example.com"


def test_name_to_exclude_pattern():
    assert name_to_exclude_pattern("@org/pkg") == "**/@org/**"
    assert name_to_exclude_pattern("left-pad") == "**/left-pad/**"


def test_aggregate_scope_patterns():
    patterns = aggregate_scope_patterns(["@org/a", "@org/b", "left-pad"])
    assert patterns == ["**/@org/**"]


def test_build_package_properties():
    props = build_package_properties("@org/core", "1.0.0", "internal")
    assert props == {
        "package.scope": "internal",
        "npm.name": "@org/core",
        "npm.version": "1.0.0",
    }


def test_extract_repository_url_from_version_doc():
    doc = {
        "name": "@bcoe/v8-coverage",
        "version": "1.0.1",
        "repository": {
            "type": "git",
            "url": "git+https://github.com/bcoe/v8-coverage.git",
        },
    }
    assert extract_repository_url_from_npm_metadata(doc, "1.0.1") == (
        "git+https://github.com/bcoe/v8-coverage.git"
    )


def test_normalize_repository_field_string():
    assert normalize_repository_field("git+https://github.com/bcoe/v8-coverage.git") == (
        "git+https://github.com/bcoe/v8-coverage.git"
    )
