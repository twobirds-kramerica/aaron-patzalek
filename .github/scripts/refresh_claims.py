#!/usr/bin/env python3
"""Refresh live GitHub-backed metrics in aaron-patzalek HTML pages.

Requires GH_STATS_TOKEN (read-only access to twobirds-kramerica repos,
including private repos such as two-birds-portfolio). Refuses to overwrite
counts with partial public-only data if the token is missing or fails.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path

API_BASE = "https://api.github.com"
PORTFOLIO_REPO = "twobirds-kramerica/two-birds-portfolio"


def gh_request(path: str, token: str) -> tuple[dict[str, str], object]:
    url = f"{API_BASE}/{path.lstrip('/')}"
    req = urllib.request.Request(
        url,
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "User-Agent": "aaron-patzalek-claims-refresh/1.0",
        },
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        headers = {k.lower(): v for k, v in resp.headers.items()}
        body = json.loads(resp.read().decode("utf-8"))
        return headers, body


def count_commits_since(full_name: str, branch: str, token: str) -> int:
    path = f"repos/{full_name}/commits?sha={branch}&since=2026-01-01T00:00:00Z&per_page=1"
    headers, body = gh_request(path, token)
    link = headers.get("link", "")
    m = re.search(r'page=(\d+)>;\s*rel="last"', link)
    if m:
        return int(m.group(1))
    return len(body) if isinstance(body, list) else 0


def collect_metrics(token: str) -> dict[str, int]:
    _, repos = gh_request("user/repos?per_page=100&affiliation=owner", token)
    if not isinstance(repos, list):
        raise RuntimeError("Unexpected GitHub /user/repos payload")

    repos_2026 = [r for r in repos if str(r.get("created_at", "")) >= "2026-01-01"]
    if len(repos_2026) < 12:
        raise RuntimeError(
            f"Refusing partial update: expected >=12 owned 2026 repos, got {len(repos_2026)}"
        )

    total_commits = sum(
        count_commits_since(r["full_name"], r["default_branch"], token)
        for r in repos_2026
    )

    _, tree_data = gh_request(f"repos/{PORTFOLIO_REPO}/git/trees/master?recursive=1", token)
    tree = tree_data.get("tree", []) if isinstance(tree_data, dict) else []
    skill_count = sum(1 for item in tree if item.get("path", "").endswith("/SKILL.md") or item.get("path") == "SKILL.md")
    adr_paths = [
        item.get("path", "")
        for item in tree
        if item.get("path", "").startswith("hal-stack/architecture/decisions/ADR-")
        and item.get("path", "").endswith(".md")
    ]
    adr_numbers = set()
    for p in adr_paths:
        m = re.search(r"ADR-(\d+)", p)
        if m:
            adr_numbers.add(int(m.group(1)))

    return {
        "repo_count_built": len(repos_2026),
        "commit_count": total_commits,
        "skill_count": skill_count,
        "adr_count": len(adr_numbers),
    }


def update_claim_spans(html: str, claim: str, value: str, today_iso: str) -> str:
    pattern = re.compile(
        rf'(<(?:span|div)\b[^>]*\bdata-claim="{re.escape(claim)}"[^>]*\bdata-verified=")[^"]*("[^>]*>)([^<]*)(</(?:span|div)>)'
    )
    return pattern.sub(rf"\g<1>{today_iso}\g<2>{value}\g<4>", html)


def apply_updates(repo_root: Path, metrics: dict[str, int], today: dt.date, dry_run: bool) -> list[str]:
    today_iso = today.isoformat()
    today_human = f"{today.day} {today.strftime('%B %Y')}"
    formatted_commits = f"{metrics['commit_count']:,}"
    changed: list[str] = []

    for filename in ("hal.html", "work.html", "architecture.html"):
        path = repo_root / filename
        if not path.exists():
            continue
        original = path.read_text(encoding="utf-8")
        updated = original
        updated = update_claim_spans(updated, "commit-count", formatted_commits, today_iso)
        updated = update_claim_spans(updated, "repo-count-built", str(metrics["repo_count_built"]), today_iso)
        if metrics["skill_count"] > 0:
            updated = update_claim_spans(updated, "skill-count", str(metrics["skill_count"]), today_iso)
        if metrics["adr_count"] > 0:
            updated = update_claim_spans(updated, "adr-count", str(metrics["adr_count"]), today_iso)

        updated = re.sub(
            r"<strong>Commits across \d+ repositories, counted [^.<]+\.</strong>",
            f"<strong>Commits across {metrics['repo_count_built']} repositories, counted {today_human}.</strong>",
            updated,
        )

        if updated != original:
            changed.append(filename)
            if not dry_run:
                path.write_text(updated, encoding="utf-8")

    return changed


def main() -> int:
    parser = argparse.ArgumentParser(description="Refresh HAL Stack claim metrics.")
    parser.add_argument("--repo-root", type=Path, default=Path(__file__).resolve().parents[2])
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    token = os.environ.get("GH_STATS_TOKEN", "").strip()
    if not token:
        print("GH_STATS_TOKEN is not set; skipping refresh to avoid partial public-only counts.", file=sys.stderr)
        return 0

    try:
        metrics = collect_metrics(token)
    except (urllib.error.URLError, RuntimeError, ValueError) as exc:
        print(f"Skipping refresh due to API/completeness check: {exc}", file=sys.stderr)
        return 1

    changed = apply_updates(args.repo_root, metrics, dt.date.today(), args.dry_run)
    print(f"Metrics: {metrics} | Changed: {changed} | dry_run={args.dry_run}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
