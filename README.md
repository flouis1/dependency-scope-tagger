# dependency-scope-tagger

Classify npm packages stored in JFrog Artifactory local repositories as **upstream** (public/OSS) or **internal** (proprietary) — detecting dependency confusion risks in priority-resolution virtual repositories.

## What It Does

1. **Discovers** local npm repositories behind a virtual repository (optionally filtering to priority-resolution members only).
2. **Fetches** `.tgz` artifacts via AQL, then parses npm package names using a 6-tier resolution chain (properties → path heuristics → storage API → npm API → tarball inspection).
3. **Classifies** each package by checking against Artifactory remote caches and optionally `registry.npmjs.org`.
4. **Reports** findings as structured JSON + human-readable text/markdown summaries, including homonym risk detection and suggested virtual-repo exclude patterns.
5. **Optionally applies** `package.scope` properties back to artifacts for downstream automation.

## Requirements

- Python 3.10+
- JFrog CLI (`jf`) configured with at least one server ID, **or** a platform URL + access token
- Network access to your Artifactory instance

## Quick Start

```bash
# Using JFrog CLI server ID
python3 check.py \
  --server-id myserver \
  --virtual my-npm-virtual \
  --summary

# Using platform URL + token
python3 check.py \
  --platform-url https://myinstance.jfrog.io \
  --token $JFROG_ACCESS_TOKEN \
  --virtual my-npm-virtual \
  --summary --json
```

## CLI Options

### Connection

| Flag | Description |
|------|-------------|
| `--config PATH` | JSON config file with defaults |
| `--server-id ID` | JFrog CLI server ID |
| `--platform-url URL` | Artifactory platform URL |
| `--token TOKEN` | Access token (or `JFROG_ACCESS_TOKEN` env) |
| `--user USER` | Username for basic auth |
| `--password PASS` | Password for basic auth |

### Repositories

| Flag | Description |
|------|-------------|
| `--virtual KEY` | Virtual repo key (repeatable) |
| `--virtuals KEYS` | Comma-separated virtual repo keys |
| `--all-locals` | Include all local members, not just priority-resolution |
| `--local-repos REPOS` | Explicit comma-separated local repo list |
| `--internal-pattern PAT` | Internal scope pattern, e.g. `@myorg/*` (repeatable) |

### Upstream Detection

| Flag | Description |
|------|-------------|
| `--npm-remote-repo REPO` | Explicit npm remote repo for upstream lookup |
| `--no-artifactory-upstream` | Skip Artifactory remote lookup entirely |
| `--check-npmjs` | Also verify against `registry.npmjs.org` |

### Scan Control

| Flag | Description |
|------|-------------|
| `--workers N` | Parallel workers (default: 8) |
| `--limit N` | Max tarballs to fetch (0 = all) |
| `--force` | Recheck already-verified artifacts |
| `--clean` | Remove managed properties before scanning |
| `--clean-only` | Remove managed properties and exit |

### Output

| Flag | Description |
|------|-------------|
| `-o PATH` | Write JSON report to file |
| `--summary` | Print text summary to stdout |
| `--summary-file PATH` | Write text summary to file |
| `--summary-md PATH` | Write markdown summary to file |
| `--json` | Print JSON report to stdout |

### Actions

| Flag | Description |
|------|-------------|
| `--apply` | Write `package.scope` properties to artifacts |
| `--dry-run` | Show what `--apply` would do without writing |

## Config File

Create a `config.json` with reusable defaults:

```json
{
  "server_id": "myserver",
  "internal_patterns": ["@myorg/*", "@internal/*"]
}
```

Then: `python3 check.py --config config.json --virtual my-npm-virtual --summary`

## Classification Logic

A package is classified as **upstream** when any of the following signals are detected:

- Present in an Artifactory remote cache (via npm remote repo lookup)
- Resolvable on `registry.npmjs.org` (when `--check-npmjs` is used)
- Has `origin.remote.path` indicating it was cached from a remote

A package is classified as **internal** when:

- It matches an `--internal-pattern`
- It is not found on any public registry
- Its repository URL points to an internal git host

**Homonym risk** is flagged when a package classified as internal also exists on a public registry — a potential dependency confusion vector.

## Project Structure

```
check.py               CLI entry point
artifactory_client.py  Artifactory REST/JF CLI client
artifacts.py           AQL fetching, name parsing, property cleanup
classifier.py          upstream/internal classification engine
scanner.py             Orchestrates lookups + classification
npm_utils.py           npmjs.org / metadata utilities
report.py              JSON report builder
summary.py             Text & markdown summary formatter
models.py              Typed dataclasses
constants.py           Shared constants
log_util.py            Logging helpers
```

## License

Internal tool — not published.
