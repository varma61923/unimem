"""Maintainer-only dated public adoption snapshot (zero hidden runtime telemetry).

Queries public APIs for GitHub repository metrics (plus clones/views when GITHUB_TOKEN
has repo push/admin access), PyPI download stats, and npm download stats, then prints a
dated JSON and Markdown snippet suitable for monthly updates. Unpublished packages or
unreachable endpoints are reported honestly as `not_published` or `unavailable`.

    python scripts/adoption_snapshot.py
    python scripts/adoption_snapshot.py --out-json snapshot.json --out-md snapshot.md
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable

DEFAULT_REPO = "varma61923/unimem"
DEFAULT_PYPI_PACKAGES = ("unimem", "unimem-client", "unimem-hermes")
DEFAULT_NPM_PACKAGES = ("@unimem/openclaw-memory", "n8n-nodes-unimem", "@unimem/sdk")
MAX_RESPONSE_BYTES = 1_048_576
_REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")

Fetcher = Callable[[str, dict[str, str]], tuple[int, Any]]


def _validate_repo(repo: str) -> str:
    clean = repo.strip()
    if not _REPO_RE.fullmatch(clean) or ".." in clean.split("/") or "." in clean.split("/"):
        raise ValueError(f"repo must be 'owner/name' without path traversal segments, got {repo!r}")
    return clean


class _StripAuthOnCrossOriginRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        redirected = super().redirect_request(req, fp, code, msg, headers, newurl)
        if redirected is None:
            return None
        old_p = urllib.parse.urlsplit(req.full_url)
        new_p = urllib.parse.urlsplit(newurl)
        if (old_p.scheme.lower(), (old_p.netloc or "").lower()) != (
            new_p.scheme.lower(),
            (new_p.netloc or "").lower(),
        ):
            sensitive = {"authorization", "cookie", "x-api-key", "api-key"}
            for target in (redirected.headers, redirected.unredirected_hdrs):
                for key in [k for k in target if k.lower() in sensitive]:
                    target.pop(key, None)
        return redirected


def _http_get_json(url: str, headers: dict[str, str]) -> tuple[int, Any]:
    req = urllib.request.Request(url, headers={"User-Agent": "unimem-adoption-snapshot/1.0", **headers})
    opener = urllib.request.build_opener(_StripAuthOnCrossOriginRedirect())
    try:
        with opener.open(req, timeout=15) as resp:  # noqa: S310 - fixed public HTTPS endpoints
            raw = resp.read(MAX_RESPONSE_BYTES + 1)
            if len(raw) > MAX_RESPONSE_BYTES:
                return 0, {"error": "response exceeded size limit"}
            return resp.status, json.loads(raw.decode("utf-8"))
    except urllib.error.HTTPError as exc:
        code, reason = exc.code, str(exc.reason)[:120]
        exc.close()
        return code, {"error": reason}
    except (urllib.error.URLError, TimeoutError, ValueError, OSError) as exc:
        return 0, {"error": type(exc).__name__}


def _collect_github(repo: str, token: str, fetch: Fetcher) -> dict[str, Any]:
    safe_repo = _validate_repo(repo)
    headers = {"Accept": "application/vnd.github+json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    status, data = fetch(f"https://api.github.com/repos/{safe_repo}", headers)
    if status != 200 or not isinstance(data, dict):
        return {"repo": safe_repo, "status": "unavailable", "http_status": status}
    out: dict[str, Any] = {
        "repo": safe_repo,
        "status": "ok",
        "stars": data.get("stargazers_count"),
        "forks": data.get("forks_count"),
        "watchers": data.get("subscribers_count"),
        "open_issues": data.get("open_issues_count"),
    }
    if token:
        c_status, c_data = fetch(f"https://api.github.com/repos/{safe_repo}/traffic/clones", headers)
        if c_status == 200 and isinstance(c_data, dict):
            out["clones_14d"] = c_data.get("count")
            out["unique_cloners_14d"] = c_data.get("uniques")
        else:
            out["clones_14d"] = None
            out["traffic_status"] = f"http_{c_status}"
        v_status, v_data = fetch(f"https://api.github.com/repos/{safe_repo}/traffic/views", headers)
        if v_status == 200 and isinstance(v_data, dict):
            out["views_14d"] = v_data.get("count")
            out["unique_visitors_14d"] = v_data.get("uniques")
    else:
        out["traffic_status"] = "skipped_no_github_token"
    return out


def _collect_pypi(package: str, fetch: Fetcher) -> dict[str, Any]:
    safe = urllib.parse.quote(package, safe="")
    meta_status, meta = fetch(f"https://pypi.org/pypi/{safe}/json", {})
    if meta_status == 404:
        return {"package": package, "status": "not_published"}
    if meta_status != 200 or not isinstance(meta, dict):
        return {"package": package, "status": "unavailable", "http_status": meta_status}
    version = ((meta.get("info") or {}).get("version")) if isinstance(meta.get("info"), dict) else None
    stat_status, stats = fetch(f"https://pypistats.org/api/packages/{safe}/recent", {})
    if stat_status == 200 and isinstance(stats, dict) and isinstance(stats.get("data"), dict):
        d = stats["data"]
        return {
            "package": package,
            "status": "ok",
            "latest_version": version,
            "downloads_last_day": d.get("last_day"),
            "downloads_last_week": d.get("last_week"),
            "downloads_last_month": d.get("last_month"),
        }
    return {"package": package, "status": "published_no_stats", "latest_version": version, "http_status": stat_status}


def _collect_npm(package: str, fetch: Fetcher) -> dict[str, Any]:
    encoded = urllib.parse.quote(package, safe="@/")
    status, data = fetch(f"https://api.npmjs.org/downloads/point/last-month/{encoded}", {})
    if status == 404:
        return {"package": package, "status": "not_published"}
    if status != 200 or not isinstance(data, dict):
        return {"package": package, "status": "unavailable", "http_status": status}
    if "downloads" not in data:
        return {"package": package, "status": "not_published"}
    return {
        "package": package,
        "status": "ok",
        "downloads_last_month": data.get("downloads"),
        "window_start": data.get("start"),
        "window_end": data.get("end"),
    }


def collect_snapshot(
    *,
    repo: str = DEFAULT_REPO,
    pypi_packages: tuple[str, ...] = DEFAULT_PYPI_PACKAGES,
    npm_packages: tuple[str, ...] = DEFAULT_NPM_PACKAGES,
    github_token: str = "",
    as_of: str | None = None,
    fetcher: Fetcher = _http_get_json,
) -> dict[str, Any]:
    """Gather a dated adoption snapshot from public APIs using an injectable fetcher."""
    date_str = as_of or dt.datetime.now(dt.timezone.utc).date().isoformat()
    return {
        "as_of": date_str,
        "source": "public_apis_only",
        "runtime_telemetry": False,
        "github": _collect_github(repo, github_token, fetcher),
        "pypi": [_collect_pypi(pkg, fetcher) for pkg in pypi_packages],
        "npm": [_collect_npm(pkg, fetcher) for pkg in npm_packages],
    }


def render_markdown(snapshot: dict[str, Any]) -> str:
    gh = snapshot["github"]
    lines = [f"### Public Adoption Snapshot (As of {snapshot['as_of']})", ""]
    if gh.get("status") == "ok":
        extra = ""
        if gh.get("clones_14d") is not None:
            extra = f", {gh['clones_14d']} clones / {gh.get('unique_cloners_14d')} unique (14d)"
        lines.append(f"- **GitHub ({gh['repo']}):** {gh['stars']} stars, {gh['forks']} forks{extra}")
    else:
        lines.append(f"- **GitHub ({gh['repo']}):** `{gh.get('status')}`")

    lines.append("- **PyPI (last 30d):**")
    for item in snapshot["pypi"]:
        if item["status"] == "ok":
            lines.append(f"  - `{item['package']}` v{item['latest_version']}: {item['downloads_last_month']} downloads")
        else:
            lines.append(f"  - `{item['package']}`: `{item['status']}`")

    lines.append("- **npm (last 30d):**")
    for item in snapshot["npm"]:
        if item["status"] == "ok":
            lines.append(f"  - `{item['package']}`: {item['downloads_last_month']} downloads")
        else:
            lines.append(f"  - `{item['package']}`: `{item['status']}`")

    lines += ["", "_Collected on demand from public APIs. UniMem ships zero runtime telemetry._"]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--repo", default=DEFAULT_REPO)
    parser.add_argument("--out-json", default=None)
    parser.add_argument("--out-md", default=None)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    import sys

    token = os.environ.get("GITHUB_TOKEN", "").strip()
    try:
        snapshot = collect_snapshot(repo=args.repo, github_token=token)
    except ValueError as exc:
        print(f"adoption_snapshot: {exc}", file=sys.stderr)
        return 2
    markdown = render_markdown(snapshot)
    if args.out_json:
        os.makedirs(os.path.dirname(os.path.abspath(args.out_json)), exist_ok=True)
        with open(args.out_json, "w", encoding="utf-8") as fh:
            json.dump(snapshot, fh, indent=2)
            fh.write("\n")
    if args.out_md:
        os.makedirs(os.path.dirname(os.path.abspath(args.out_md)), exist_ok=True)
        with open(args.out_md, "w", encoding="utf-8") as fh:
            fh.write(markdown)
    print(json.dumps(snapshot, indent=2) if args.json else markdown)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
