"""Human-readable summary formatting (text + markdown) with EN/FR executive summary."""

from __future__ import annotations

import io
import pathlib
from typing import Any, Callable


def upstream_reasons_map(report: dict[str, Any]) -> dict[str, str]:
    reasons: dict[str, str] = {}
    for pkg in report.get("upstream_in_local", []):
        name = pkg.get("name", "")
        reason = pkg.get("scope_reason", "")
        if name and name not in reasons:
            reasons[name] = reason
    return reasons


def _executive_summary(
    upstream_count: int,
    unparsed_count: int,
) -> tuple[str, str]:
    if upstream_count > 0:
        en = (
            f"ACTION REQUIRED – {upstream_count} upstream (public) "
            f"package(s) found in local repositories."
        )
        fr = (
            f"ACTION REQUISE – {upstream_count} paquet(s) upstream (publics) "
            f"trouvé(s) dans les dépôts locaux."
        )
    elif unparsed_count > 0:
        en = (
            f"INCOMPLETE – {unparsed_count} artifact(s) could not be parsed. "
            f"No upstream packages detected so far."
        )
        fr = (
            f"INCOMPLET – {unparsed_count} artefact(s) n'ont pas pu être analysés. "
            f"Aucun paquet upstream détecté pour le moment."
        )
    else:
        en = "OK – No upstream packages found in local repositories."
        fr = "OK – Aucun paquet upstream trouvé dans les dépôts locaux."
    return en, fr


def _fmt_upstream_row_text(
    name: str, reason: str, homonym: bool, width_name: int, width_reason: int,
) -> str:
    flag = " [HOMONYM]" if homonym else ""
    return f"  {name:<{width_name}}  {reason:<{width_reason}}{flag}"


def format_summary_text(
    report: dict[str, Any],
    *,
    virtual_keys: list[str],
    local_repos: list[str],
) -> str:
    buf = io.StringIO()
    summary = report.get("summary", {})
    upstream = report.get("upstream_in_local", [])
    internal = report.get("internal_only", [])
    homonyms = report.get("homonym_risk_packages", [])
    unparsed = report.get("unparsed_artifacts", [])
    exclude = report.get("suggested_exclude_patterns", [])

    buf.write("=" * 72 + "\n")
    buf.write("NPM Priority Upstream Check – Summary\n")
    buf.write("=" * 72 + "\n\n")

    buf.write(f"Virtual repos : {', '.join(virtual_keys) or '(none)'}\n")
    buf.write(f"Local repos   : {', '.join(local_repos) or '(none)'}\n")
    npm_remote = report.get("npm_remote_repo", "(none)")
    buf.write(f"NPM remote    : {npm_remote or '(none)'}\n\n")

    buf.write("--- Statistics ---\n")
    for key in (
        "tarball_count", "parsed_count", "unparsed_count",
        "unique_package_names", "artifact_count", "newly_checked",
        "skipped_already_verified",
        "upstream_in_local_count", "internal_only_count",
        "homonym_risk_count",
    ):
        label = key.replace("_", " ").title()
        buf.write(f"  {label}: {summary.get(key, 0)}\n")
    buf.write("\n")

    if upstream:
        buf.write("--- Upstream Packages ---\n")
        reasons = upstream_reasons_map(report)
        homonym_names = {p.get("name") for p in homonyms}
        names = sorted(reasons)
        w_name = max(len(n) for n in names) if names else 10
        w_reason = max(len(reasons[n]) for n in names) if names else 10
        for n in names:
            buf.write(
                _fmt_upstream_row_text(
                    n, reasons[n], n in homonym_names, w_name, w_reason,
                ) + "\n"
            )
        buf.write("\n")

    if internal:
        buf.write("--- Internal Packages ---\n")
        seen: set[str] = set()
        for pkg in internal:
            name = pkg.get("name", "")
            if name not in seen:
                seen.add(name)
                buf.write(f"  {name}\n")
        buf.write("\n")

    if homonyms:
        buf.write("--- Homonym Risk ---\n")
        seen_h: set[str] = set()
        for pkg in homonyms:
            name = pkg.get("name", "")
            if name not in seen_h:
                seen_h.add(name)
                buf.write(f"  {name}\n")
        buf.write("\n")

    if unparsed:
        buf.write("--- Unparsed Artifacts ---\n")
        display = unparsed[:50]
        for art in display:
            buf.write(f"  {art.get('repo', '')}:{art.get('path', '')} – {art.get('reason', '')}\n")
        if len(unparsed) > 50:
            buf.write(f"  ... and {len(unparsed) - 50} more\n")
        buf.write("\n")

    packages = report.get("packages", [])
    if packages:
        buf.write("--- Package Inventory (by repo) ---\n")
        by_repo: dict[str, list[dict[str, Any]]] = {}
        for pkg in packages:
            repo = pkg.get("repo", "?")
            key = f"{pkg.get('name', '?')}@{pkg.get('version', '?')}"
            if repo not in by_repo:
                by_repo[repo] = []
            if not any(e["key"] == key for e in by_repo[repo]):
                by_repo[repo].append({
                    "key": key,
                    "name": pkg.get("name", "?"),
                    "version": pkg.get("version", "?"),
                    "scope": pkg.get("scope", "?"),
                })

        for repo in sorted(by_repo):
            entries = sorted(by_repo[repo], key=lambda e: e["name"])
            buf.write(f"\n  [{repo}] ({len(entries)} package(s))\n")
            for e in entries:
                tag = "upstream" if e["scope"] == "upstream" else "INTERNAL"
                buf.write(f"    {e['name']}@{e['version']}  [{tag}]\n")
        buf.write("\n")

    if exclude:
        buf.write("--- Suggested Exclude Patterns ---\n")
        for pat in exclude:
            buf.write(f"  {pat}\n")
        buf.write("\n")

    en, fr = _executive_summary(
        summary.get("upstream_in_local_count", 0),
        summary.get("unparsed_count", 0),
    )
    buf.write("--- Executive Summary ---\n")
    buf.write(f"  EN: {en}\n")
    buf.write(f"  FR: {fr}\n")

    return buf.getvalue()


def format_summary_markdown(
    report: dict[str, Any],
    *,
    virtual_keys: list[str],
    local_repos: list[str],
) -> str:
    buf = io.StringIO()
    summary = report.get("summary", {})
    upstream = report.get("upstream_in_local", [])
    internal = report.get("internal_only", [])
    homonyms = report.get("homonym_risk_packages", [])
    unparsed = report.get("unparsed_artifacts", [])
    exclude = report.get("suggested_exclude_patterns", [])

    buf.write("# NPM Priority Upstream Check – Summary\n\n")

    buf.write(f"**Virtual repos**: {', '.join(virtual_keys) or '(none)'}  \n")
    buf.write(f"**Local repos**: {', '.join(local_repos) or '(none)'}  \n")
    npm_remote = report.get("npm_remote_repo", "(none)")
    buf.write(f"**NPM remote**: {npm_remote or '(none)'}  \n\n")

    buf.write("## Statistics\n\n")
    buf.write("| Metric | Value |\n")
    buf.write("|--------|------:|\n")
    for key in (
        "tarball_count", "parsed_count", "unparsed_count",
        "unique_package_names", "artifact_count", "newly_checked",
        "skipped_already_verified",
        "upstream_in_local_count", "internal_only_count",
        "homonym_risk_count",
    ):
        label = key.replace("_", " ").title()
        buf.write(f"| {label} | {summary.get(key, 0)} |\n")
    buf.write("\n")

    if upstream:
        buf.write("## Upstream Packages\n\n")
        reasons = upstream_reasons_map(report)
        homonym_names = {p.get("name") for p in homonyms}
        buf.write("| Package | Reason | Homonym |\n")
        buf.write("|---------|--------|---------|\n")
        for name in sorted(reasons):
            flag = "⚠️" if name in homonym_names else ""
            buf.write(f"| `{name}` | {reasons[name]} | {flag} |\n")
        buf.write("\n")

    if internal:
        buf.write("## Internal Packages\n\n")
        seen: set[str] = set()
        for pkg in internal:
            name = pkg.get("name", "")
            if name not in seen:
                seen.add(name)
                buf.write(f"- `{name}`\n")
        buf.write("\n")

    if homonyms:
        buf.write("## Homonym Risk\n\n")
        seen_h: set[str] = set()
        for pkg in homonyms:
            name = pkg.get("name", "")
            if name not in seen_h:
                seen_h.add(name)
                buf.write(f"- `{name}`\n")
        buf.write("\n")

    if unparsed:
        buf.write("## Unparsed Artifacts\n\n")
        display = unparsed[:50]
        buf.write("| Repo | Path | Reason |\n")
        buf.write("|------|------|--------|\n")
        for art in display:
            buf.write(f"| {art.get('repo', '')} | `{art.get('path', '')}` | {art.get('reason', '')} |\n")
        if len(unparsed) > 50:
            buf.write(f"\n*... and {len(unparsed) - 50} more*\n")
        buf.write("\n")

    packages = report.get("packages", [])
    if packages:
        buf.write("## Package Inventory (by repo)\n\n")
        by_repo: dict[str, list[dict[str, Any]]] = {}
        for pkg in packages:
            repo = pkg.get("repo", "?")
            key = f"{pkg.get('name', '?')}@{pkg.get('version', '?')}"
            if repo not in by_repo:
                by_repo[repo] = []
            if not any(e["key"] == key for e in by_repo[repo]):
                by_repo[repo].append({
                    "key": key,
                    "name": pkg.get("name", "?"),
                    "version": pkg.get("version", "?"),
                    "scope": pkg.get("scope", "?"),
                })

        for repo in sorted(by_repo):
            entries = sorted(by_repo[repo], key=lambda e: e["name"])
            buf.write(f"### `{repo}` ({len(entries)} package(s))\n\n")
            buf.write("| Package | Version | Scope |\n")
            buf.write("|---------|---------|-------|\n")
            for e in entries:
                scope_badge = "upstream" if e["scope"] == "upstream" else "**INTERNAL**"
                buf.write(f"| `{e['name']}` | {e['version']} | {scope_badge} |\n")
            buf.write("\n")

    if exclude:
        buf.write("## Suggested Exclude Patterns\n\n")
        for pat in exclude:
            buf.write(f"- `{pat}`\n")
        buf.write("\n")

    en, fr = _executive_summary(
        summary.get("upstream_in_local_count", 0),
        summary.get("unparsed_count", 0),
    )
    buf.write("## Executive Summary\n\n")
    buf.write(f"**EN**: {en}  \n")
    buf.write(f"**FR**: {fr}\n")

    return buf.getvalue()


def emit_summary(
    report: dict[str, Any],
    *,
    virtual_keys: list[str],
    local_repos: list[str],
    to_stdout: bool = False,
    summary_file: str | None = None,
    summary_md: str | None = None,
    log: Callable[..., Any] = print,
) -> None:
    if to_stdout or summary_file:
        text = format_summary_text(
            report, virtual_keys=virtual_keys, local_repos=local_repos,
        )
        if to_stdout:
            log(text)
        if summary_file:
            pathlib.Path(summary_file).write_text(text, encoding="utf-8")
            log(f"Summary written to {summary_file}")

    if summary_md:
        md = format_summary_markdown(
            report, virtual_keys=virtual_keys, local_repos=local_repos,
        )
        pathlib.Path(summary_md).write_text(md, encoding="utf-8")
        log(f"Markdown summary written to {summary_md}")
