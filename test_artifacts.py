"""Tests for multi-tier npm name resolution and unparsed reporting."""

from __future__ import annotations

import io
import json
import tarfile
from unittest.mock import MagicMock, patch

from artifacts import index_packages, resolve_artifact
from classifier import (
    infer_npm_candidates_from_path,
    parse_npm_name_from_custom_layout,
)
from constants import (
    RESOLUTION_API_NPM,
    RESOLUTION_API_STORAGE,
    RESOLUTION_HEURISTIC,
    RESOLUTION_PROPERTY,
    RESOLUTION_TGZ,
)


def _custom_layout_item(path_suffix: str) -> dict:
    return {
        "repo": "npm-local-snapshots",
        "path": "/".join(path_suffix.split("/")[:-1]),
        "name": path_suffix.split("/")[-1],
        "property": [],
    }


def test_parse_ci_snapshot_scoped_custom_layout():
    path = (
        "@acme/feature-ui/@acme/"
        "feature-ui-21.0.0-feature-branch-21.202603061144.tgz"
    )
    parsed = parse_npm_name_from_custom_layout(path)
    assert parsed == (
        "@acme/feature-ui",
        "21.0.0-feature-branch-21.202603061144",
    )


def test_parse_ci_snapshot_scoped_custom_layout_release():
    path = "@acme/cli-ui/@acme/cli-ui-0.1.0.tgz"
    parsed = parse_npm_name_from_custom_layout(path)
    assert parsed == ("@acme/cli-ui", "0.1.0")


def test_infer_npm_candidates_from_ci_snapshot_path():
    path = "@acme/docs-ui/@acme/docs-ui-2.0.0.tgz"
    candidates = infer_npm_candidates_from_path(path)
    assert "@acme/docs-ui" in candidates


def test_resolve_artifact_via_property():
    item = {
        "repo": "local",
        "path": "weird/path",
        "name": "artifact.tgz",
        "property": [
            {"key": "npm.name", "value": "@org/pkg"},
            {"key": "npm.version", "value": "1.2.3"},
        ],
    }
    artifact, unparsed = resolve_artifact(item)
    assert unparsed is None
    assert artifact is not None
    assert artifact.name == "@org/pkg"
    assert artifact.version == "1.2.3"
    assert artifact.resolution_method == RESOLUTION_PROPERTY


def test_resolve_artifact_via_custom_layout_heuristic():
    item = _custom_layout_item("@acme/cli-ui/@acme/cli-ui-0.1.0.tgz")
    artifact, unparsed = resolve_artifact(item)
    assert unparsed is None
    assert artifact is not None
    assert artifact.name == "@acme/cli-ui"
    assert artifact.resolution_method == RESOLUTION_HEURISTIC


def test_resolve_artifact_via_storage_api_fallback():
    item = {
        "repo": "local",
        "path": "custom",
        "name": "pkg-unknown-layout.tgz",
        "property": [],
    }
    client = MagicMock()
    client.resolve_npm_from_storage_api.return_value = ("@org/hidden", "9.9.9")

    artifact, unparsed = resolve_artifact(item, client)
    assert unparsed is None
    assert artifact is not None
    assert artifact.name == "@org/hidden"
    assert artifact.resolution_method == RESOLUTION_API_STORAGE


def test_resolve_artifact_via_npm_api_fallback():
    item = {
        "repo": "local",
        "path": "@org/pkg",
        "name": "opaque.tgz",
        "property": [],
    }
    client = MagicMock()
    client.resolve_npm_from_storage_api.return_value = None
    client.resolve_npm_from_npm_api.return_value = ("@org/from-api", "1.0.0")
    client.read_package_json_from_tgz.return_value = None

    artifact, unparsed = resolve_artifact(item, client)
    assert unparsed is None
    assert artifact is not None
    assert artifact.name == "@org/from-api"
    assert artifact.resolution_method == RESOLUTION_API_NPM


def test_resolve_artifact_via_tgz_last_resort():
    item = {
        "repo": "local",
        "path": "custom",
        "name": "opaque.tgz",
        "property": [],
    }
    client = MagicMock()
    client.resolve_npm_from_storage_api.return_value = None
    client.resolve_npm_from_npm_api.return_value = None
    client.read_package_json_from_tgz.return_value = {
        "name": "@org/tgz",
        "version": "3.2.1",
    }

    artifact, unparsed = resolve_artifact(item, client)
    assert unparsed is None
    assert artifact is not None
    assert artifact.name == "@org/tgz"
    assert artifact.resolution_method == RESOLUTION_TGZ
    client.read_package_json_from_tgz.assert_called_once()


def test_unparsed_artifact_reported_when_all_methods_fail():
    item = {
        "repo": "local",
        "path": "broken",
        "name": "not-a-valid-npm.tgz",
        "property": [],
    }
    client = MagicMock()
    client.resolve_npm_from_storage_api.return_value = None
    client.resolve_npm_from_npm_api.return_value = None
    client.read_package_json_from_tgz.return_value = None

    artifact, unparsed = resolve_artifact(item, client)
    assert artifact is None
    assert unparsed is not None
    assert unparsed.repo == "local"
    assert unparsed.path == "broken/not-a-valid-npm.tgz"


def test_index_packages_tracks_unparsed():
    items = [
        _custom_layout_item("@acme/cli-ui/@acme/cli-ui-0.1.0.tgz"),
        {
            "repo": "local",
            "path": "broken",
            "name": "x.tgz",
            "property": [],
        },
    ]
    client = MagicMock()
    client.resolve_npm_from_storage_api.return_value = None
    client.resolve_npm_from_npm_api.return_value = None
    client.read_package_json_from_tgz.return_value = None

    result = index_packages(items, client)
    assert len(result.unparsed) == 1
    assert "@acme/cli-ui" in result.groups
    assert len(result.groups["@acme/cli-ui"].artifacts) == 1


def test_read_package_json_from_tgz_extracts_member():
    from artifactory_client import ArtifactoryClient

    package_json = json.dumps({"name": "left-pad", "version": "1.0.0"}).encode()
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
        info = tarfile.TarInfo(name="package/package.json")
        info.size = len(package_json)
        archive.addfile(info, io.BytesIO(package_json))

    client = ArtifactoryClient("https://example.jfrog.io")
    with patch.object(client, "download_item_bytes", return_value=buffer.getvalue()):
        payload = client.read_package_json_from_tgz("local", "left-pad/-/left-pad-1.0.0.tgz")
    assert payload == {"name": "left-pad", "version": "1.0.0"}
