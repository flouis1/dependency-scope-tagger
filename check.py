#!/usr/bin/env python3
"""CLI entry point for the npm priority upstream check tool."""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timezone
from typing import Any

from log_util import configure_logging, log_info, log_warning
from report import build_scan_report
from summary import emit_summary


def load_config(path: str) -> dict[str, Any]:
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def resolve_client(args: argparse.Namespace, config: dict[str, Any]) -> Any:
    from artifactory_client import ArtifactoryClient

    server_id = getattr(args, "server_id", None) or config.get("server_id")
    platform_url = getattr(args, "platform_url", None) or config.get("platform_url")
    token = getattr(args, "token", None) or os.environ.get("JFROG_ACCESS_TOKEN")
    user = getattr(args, "user", None) or config.get("user")
    password = getattr(args, "password", None) or config.get("password")

    if server_id:
        return ArtifactoryClient(
            platform_url, server_id=server_id,
            token=token, user=user, password=password,
        )
    if platform_url:
        return ArtifactoryClient(
            platform_url, token=token, user=user, password=password,
        )
    raise SystemExit("Either --server-id or --platform-url is required.")


def collect_virtual_keys(args: argparse.Namespace) -> list[str]:
    keys: list[str] = []
    for v in getattr(args, "virtual", None) or []:
        keys.append(v)
    for v in (getattr(args, "virtuals", None) or "").split(","):
        v = v.strip()
        if v:
            keys.append(v)
    return keys


def resolve_local_repos(client: Any, args: argparse.Namespace) -> list[str]:
    explicit = getattr(args, "local_repos", None)
    if explicit:
        return [r.strip() for r in explicit.split(",") if r.strip()]
    virtual_keys = collect_virtual_keys(args)
    repos: list[str] = []
    all_locals = getattr(args, "all_locals", False)
    for vk in virtual_keys:
        discovered = client.resolve_local_members(vk, priority_only=not all_locals)
        repos.extend(r for r in discovered if r not in repos)
    return repos


def resolve_npm_remote_repo(
    client: Any, args: argparse.Namespace,
) -> str | None:
    explicit = getattr(args, "npm_remote_repo", None)
    if explicit:
        return explicit
    env_val = os.environ.get("NPM_REMOTE_REPO")
    if env_val:
        return env_val
    virtual_keys = collect_virtual_keys(args)
    for vk in virtual_keys:
        found = client.discover_npm_remote_repo(vk)
        if found:
            return found
    return None


def scope_checked_at_timestamp() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def cmd_check(args: argparse.Namespace) -> int:
    configure_logging()

    config: dict[str, Any] = {}
    config_path = getattr(args, "config", None)
    if config_path:
        config = load_config(config_path)
        log_info(f"Loaded config from {config_path}")

    client = resolve_client(args, config)
    internal_patterns: list[str] = list(config.get("internal_patterns", []))
    for pat in getattr(args, "internal_pattern", None) or []:
        if pat not in internal_patterns:
            internal_patterns.append(pat)

    no_artifactory_upstream = getattr(args, "no_artifactory_upstream", False)
    npm_remote_repo: str | None = None
    if not no_artifactory_upstream:
        npm_remote_repo = resolve_npm_remote_repo(client, args)
        if npm_remote_repo:
            log_info(f"Using npm remote repo: {npm_remote_repo}")
        else:
            log_warning("No npm remote repo found.")

    virtual_keys = collect_virtual_keys(args)
    local_repos = resolve_local_repos(client, args)
    log_info(f"Local repos: {local_repos}")

    force = getattr(args, "force", False) or getattr(args, "recheck_all", False)
    clean = getattr(args, "clean", False)
    clean_only = getattr(args, "clean_only", False)

    if clean or clean_only:
        from artifacts import clean_managed_properties
        clean_managed_properties(client, local_repos, dry_run=False, log=log_info)
        log_info("Cleaned managed properties.")
        if clean_only:
            return 0

    skipped_already_verified = 0
    incremental = not force
    if incremental:
        from artifacts import count_already_verified
        skipped_already_verified = count_already_verified(client, local_repos)
        log_info(f"Skipping {skipped_already_verified} already-verified artifacts.")

    from artifacts import fetch_tarballs, index_packages
    workers = getattr(args, "workers", 8)
    limit = getattr(args, "limit", 0)
    tarballs = fetch_tarballs(
        client, local_repos, limit=limit, incremental=incremental,
    )
    tarball_count = len(tarballs)
    log_info(f"Fetched {tarball_count} tarballs.")

    index_result = index_packages(tarballs, client, log=log_info)
    parsed_count = sum(len(g.artifacts) for g in index_result.groups.values())
    unparsed_count = len(index_result.unparsed)
    package_names = set(index_result.groups.keys())
    for unparsed in index_result.unparsed:
        log_warning(
            f"skip artifact in {unparsed.repo}: unparsable npm name "
            f"({unparsed.path} — {unparsed.reason})"
        )
    log_info(
        f"Indexed {parsed_count} parsed, {unparsed_count} unparsed, "
        f"{len(package_names)} unique packages."
    )

    from scanner import scan_packages
    check_npmjs = getattr(args, "check_npmjs", False)
    upstream_names, internal_names, homonym_names, scan_result = scan_packages(
        client,
        index_result.groups,
        npm_remote_repo=npm_remote_repo,
        internal_patterns=internal_patterns,
        skip_remote=no_artifactory_upstream,
        check_npmjs=check_npmjs,
        max_workers=workers,
        log=log_info,
    )
    newly_checked = len(scan_result)
    upstream_name_set = set(upstream_names)
    internal_name_set = set(internal_names)
    homonym_name_set = set(homonym_names)
    upstream_in_local = [p for p in scan_result if p.name in upstream_name_set]
    internal_only = [p for p in scan_result if p.name in internal_name_set]
    homonym_risk = [p for p in scan_result if p.name in homonym_name_set]

    report = build_scan_report(
        virtual_keys=virtual_keys,
        local_repos=local_repos,
        npm_remote_repo=npm_remote_repo,
        internal_patterns=internal_patterns,
        newly_checked=newly_checked,
        skipped_already_verified=skipped_already_verified,
        incremental=incremental,
        tarball_count=tarball_count,
        parsed_count=parsed_count,
        unparsed_count=unparsed_count,
        package_names=package_names,
        upstream_in_local=upstream_in_local,
        internal_only=internal_only,
        homonym_risk=homonym_risk,
        packages=scan_result,
        unparsed_artifacts=list(index_result.unparsed),
    )
    report_dict = report.to_dict()

    output_path = getattr(args, "output", None)
    if output_path:
        with open(output_path, "w", encoding="utf-8") as f:
            json.dump(report_dict, f, indent=2)
        log_info(f"Report written to {output_path}")

    summary_flag = getattr(args, "summary", False)
    summary_file = getattr(args, "summary_file", None)
    summary_md = getattr(args, "summary_md", None)
    if summary_flag or summary_file or summary_md:
        emit_summary(
            report_dict,
            virtual_keys=virtual_keys,
            local_repos=local_repos,
            to_stdout=summary_flag,
            summary_file=summary_file,
            summary_md=summary_md,
            log=log_info,
        )

    apply_flag = getattr(args, "apply", False)
    dry_run = getattr(args, "dry_run", False)
    if apply_flag:
        ts = scope_checked_at_timestamp()
        applied = 0
        for art in scan_result:
            props = dict(art.properties)
            props["scope.checked_at"] = ts
            if dry_run:
                log_info(f"  [dry-run] {art.repo}/{art.path} → {props}")
            else:
                client.set_item_properties(art.repo, art.path, props)
                applied += 1
        if dry_run:
            log_info(f"Dry-run: {len(scan_result)} artifact(s) would be updated.")
        else:
            log_info(f"Properties applied to {applied} artifact(s).")

    apply_excludes = getattr(args, "apply_excludes", False)
    if apply_excludes and report.suggested_exclude_patterns:
        exclude_patterns = report.suggested_exclude_patterns
        log_info(f"Exclude patterns to apply: {exclude_patterns}")
        for vk in virtual_keys:
            change = client.apply_external_dependencies_excludes(
                vk, exclude_patterns, remote_repo=npm_remote_repo,
            )
            if not change["added_negations"]:
                log_info(f"  {vk}: already up to date, no changes needed.")
                continue

            log_info(f"  {vk}: would add {change['added_negations']}")
            log_info(f"    before: {change['before']}")
            log_info(f"    after:  {change['after']}")

            if not dry_run:
                client.commit_external_dependencies_change(change)
                log_info(f"    → applied to {vk}")
            else:
                log_info(f"    → [dry-run] not applied")

    if getattr(args, "json", False):
        json.dump(report_dict, sys.stdout, indent=2)
        sys.stdout.write("\n")

    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="check",
        description="NPM Priority Upstream Check – classify npm packages "
                    "in local Artifactory repos as upstream or internal.",
    )

    conn = parser.add_argument_group("connection")
    conn.add_argument("--config", metavar="PATH", help="JSON config file")
    conn.add_argument("--server-id", metavar="ID", help="JFrog CLI server ID")
    conn.add_argument("--platform-url", metavar="URL", help="Artifactory platform URL")
    conn.add_argument("--token", metavar="TOKEN", help="Access token")
    conn.add_argument("--user", metavar="USER", help="Username")
    conn.add_argument("--password", metavar="PASS", help="Password")

    repos = parser.add_argument_group("repositories")
    repos.add_argument(
        "--virtual", action="append", default=[], metavar="KEY",
        help="Virtual repo key (repeatable)",
    )
    repos.add_argument(
        "--virtuals", metavar="KEYS", default="",
        help="Comma-separated virtual repo keys",
    )
    repos.add_argument(
        "--all-locals", action="store_true",
        help="Include non-priority local repos",
    )
    repos.add_argument(
        "--local-repos", metavar="REPOS",
        help="Explicit comma-separated local repos",
    )
    repos.add_argument(
        "--internal-pattern", action="append", default=[], metavar="PAT",
        help="Internal scope pattern (repeatable)",
    )

    upstream = parser.add_argument_group("upstream")
    upstream.add_argument("--npm-remote-repo", metavar="REPO")
    upstream.add_argument(
        "--no-artifactory-upstream", action="store_true",
        help="Skip Artifactory remote lookup",
    )
    upstream.add_argument(
        "--check-npmjs", action="store_true",
        help="Verify against public npmjs registry",
    )

    scan = parser.add_argument_group("scan")
    scan.add_argument("--workers", type=int, default=8, metavar="N")
    scan.add_argument(
        "--limit", type=int, default=0, metavar="N",
        help="Max tarballs to fetch (0 = all)",
    )
    scan.add_argument(
        "--force", "--recheck-all", action="store_true", dest="force",
        help="Recheck already-verified artifacts",
    )
    scan.add_argument(
        "--clean", action="store_true",
        help="Clean managed properties before scanning",
    )
    scan.add_argument(
        "--clean-only", action="store_true",
        help="Clean managed properties and exit",
    )

    output = parser.add_argument_group("output")
    output.add_argument("-o", "--output", metavar="PATH", help="JSON report output file")
    output.add_argument(
        "--summary", action="store_true",
        help="Print summary to stdout",
    )
    output.add_argument("--summary-file", metavar="PATH", help="Text summary file")
    output.add_argument("--summary-md", metavar="PATH", help="Markdown summary file")
    output.add_argument(
        "--json", action="store_true", dest="json",
        help="Print JSON report to stdout",
    )

    actions = parser.add_argument_group("actions")
    actions.add_argument(
        "--apply", action="store_true",
        help="Apply scope properties to artifacts",
    )
    actions.add_argument(
        "--apply-excludes", action="store_true",
        help="Apply exclude patterns to virtual repos (externalDependenciesPatterns)",
    )
    actions.add_argument(
        "--dry-run", action="store_true",
        help="Show what --apply/--apply-excludes would do without writing",
    )

    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    return cmd_check(args)


if __name__ == "__main__":
    raise SystemExit(main())
