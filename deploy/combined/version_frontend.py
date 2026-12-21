#!/usr/bin/env python3
"""Copy the static frontend and add one content-derived cache key to every asset.

Altare's edge caches CSS/JS by exact URL (24 hours without a query string,
4 hours with one).  Reusing /css/theme.css or /js/app.js across deploys can
therefore serve an old file beside new HTML.  During the image build we copy
frontend/ and append ``?v=<hash>`` to:

  * local ``href`` / ``src`` attributes in HTML, and
  * relative ES module imports in JavaScript (static, dynamic and bare).

The same 12-character SHA-256 prefix is used everywhere.  It is computed over
all source files, so changing any file changes every asset URL and refreshes
the whole module graph at once.  Source files in the repository stay readable
and unversioned for local development.

Usage: python version_frontend.py <source-dir> <target-dir>
"""

from __future__ import annotations

import argparse
import hashlib
import re
import shutil
import sys
from pathlib import Path

HTML_ASSET_RE = re.compile(
    r"""(?P<prefix>\b(?:href|src)\s*=\s*)(?P<quote>["'])"""
    r"""(?P<path>/(?!/)[^"'?#]+)(?:\?[^"'#]*)?(?:#(?P<fragment>[^"']*))?(?P=quote)"""
)

JS_IMPORT_RE = re.compile(
    r"""(?P<prefix>\bfrom\s*|\bimport\s*\(\s*|\bimport\s+)"""
    r"""(?P<quote>["'])(?P<spec>\.{1,2}/[^"'?#]+\.m?js)(?:\?[^"'#]*)?(?P=quote)"""
)

ASSET_SUFFIXES = (".js", ".mjs", ".css")


def compute_version(source: Path) -> str:
    """Return a stable 12-hex version over every source path and byte."""
    digest = hashlib.sha256()
    files = sorted(
        (path for path in source.rglob("*") if path.is_file()),
        key=lambda path: path.relative_to(source).as_posix(),
    )
    for path in files:
        digest.update(path.relative_to(source).as_posix().encode("utf-8"))
        digest.update(b"\0")
        digest.update(path.read_bytes())
    return digest.hexdigest()[:12]


def _rewrite_html(path: Path, target_root: Path, version: str) -> None:
    text = path.read_text(encoding="utf-8")

    def replace(match: re.Match[str]) -> str:
        url_path = match.group("path")
        asset = target_root / url_path.lstrip("/")
        if not asset.is_file():
            if url_path.lower().endswith(ASSET_SUFFIXES):
                raise FileNotFoundError(
                    f"{path}: local asset {url_path} does not exist in the frontend"
                )
            return match.group(0)
        fragment = match.group("fragment")
        suffix = f"#{fragment}" if fragment is not None else ""
        return (
            f"{match.group('prefix')}{match.group('quote')}"
            f"{url_path}?v={version}{suffix}{match.group('quote')}"
        )

    updated = HTML_ASSET_RE.sub(replace, text)
    path.write_text(updated, encoding="utf-8")


def _rewrite_js(path: Path, target_root: Path, version: str) -> None:
    text = path.read_text(encoding="utf-8")
    root = target_root.resolve()

    def replace(match: re.Match[str]) -> str:
        spec = match.group("spec")
        imported = (path.parent / spec).resolve()
        try:
            imported.relative_to(root)
        except ValueError as exc:
            raise FileNotFoundError(
                f"{path}: import {spec} escapes the frontend directory"
            ) from exc
        if not imported.is_file():
            raise FileNotFoundError(f"{path}: import {spec} does not exist in the frontend")
        return (
            f"{match.group('prefix')}{match.group('quote')}"
            f"{spec}?v={version}{match.group('quote')}"
        )

    updated = JS_IMPORT_RE.sub(replace, text)
    path.write_text(updated, encoding="utf-8")


def version_frontend(source: Path, target: Path) -> str:
    source = source.resolve()
    target = target.resolve()
    if not source.is_dir():
        raise NotADirectoryError(f"frontend source directory not found: {source}")
    if target == source or source in target.parents or target in source.parents:
        raise ValueError("source and target directories must not contain each other")

    version = compute_version(source)

    if target.exists():
        shutil.rmtree(target)
    shutil.copytree(source, target)

    for path in sorted(target.rglob("*.html")):
        _rewrite_html(path, target, version)
    for path in sorted(target.rglob("*.js")) + sorted(target.rglob("*.mjs")):
        _rewrite_js(path, target, version)
    return version


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("source", type=Path, help="frontend source directory")
    parser.add_argument("target", type=Path, help="output directory to create")
    args = parser.parse_args(argv)
    try:
        version = version_frontend(args.source, args.target)
    except (OSError, ValueError) as exc:
        print(f"version_frontend: {exc}", file=sys.stderr)
        return 1
    print(f"version_frontend: wrote {args.target} with asset version {version}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
