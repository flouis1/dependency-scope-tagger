"""Tests for ArtifactoryClient platform URL normalization."""

from __future__ import annotations

from unittest.mock import patch

from artifactory_client import ArtifactoryClient, normalize_platform_url


def test_normalize_platform_url_appends_artifactory_when_root_fails():
    with patch(
        "artifactory_client._ping_platform_url",
        side_effect=lambda url, **_: url.endswith("/artifactory"),
    ):
        assert normalize_platform_url("https://example.jfrog.io") == (
            "https://example.jfrog.io/artifactory"
        )


def test_normalize_platform_url_keeps_existing_artifactory_suffix():
    with patch(
        "artifactory_client._ping_platform_url",
        side_effect=lambda url, **_: url.endswith("/artifactory"),
    ):
        assert normalize_platform_url("https://example.jfrog.io/artifactory") == (
            "https://example.jfrog.io/artifactory"
        )


def test_normalize_platform_url_keeps_root_when_it_works():
    with patch(
        "artifactory_client._ping_platform_url",
        side_effect=lambda url, **_: not url.endswith("/artifactory"),
    ):
        assert normalize_platform_url("https://custom.example.com") == (
            "https://custom.example.com"
        )


def test_client_init_normalizes_platform_url():
    with patch(
        "artifactory_client.normalize_platform_url",
        return_value="https://example.jfrog.io/artifactory",
    ) as normalize:
        client = ArtifactoryClient("https://example.jfrog.io")
        normalize.assert_called_once()
        assert client._platform_url == "https://example.jfrog.io/artifactory"
