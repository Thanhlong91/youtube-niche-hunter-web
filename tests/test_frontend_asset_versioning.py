"""Tests for build-time cache-busting of frontend asset URLs.

Altare's edge caches CSS/JS by exact URL for hours (24h plain, 4h with a query
string), so a deploy can leave an old stylesheet under the same URL.  The
Docker build therefore rewrites every local asset URL in index.html and every
relative ES module import to carry one content-derived version query.
"""

import hashlib
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "deploy" / "combined" / "version_frontend.py"
FRONTEND = ROOT / "frontend"

VERSION_RE = re.compile(r"\?v=([0-9a-f]{12})\b")
HTML_LOCAL_REF_RE = re.compile(r'(?:href|src)="/([^"?#]+)(?:[?#][^"]*)?"')
JS_RELATIVE_IMPORT_RE = re.compile(
    r"""(?:\bfrom\s*|\bimport\s*\(\s*)(["'])(\.{1,2}/[^"'?#]+\.js)(?:\?[^"']*)?\1"""
)


def expected_version(src: Path) -> str:
    digest = hashlib.sha256()
    for path in sorted(
        (p for p in src.rglob("*") if p.is_file()),
        key=lambda p: p.relative_to(src).as_posix(),
    ):
        digest.update(path.relative_to(src).as_posix().encode("utf-8"))
        digest.update(b"\0")
        digest.update(path.read_bytes())
    return digest.hexdigest()[:12]


class TestFrontendAssetVersioning(unittest.TestCase):
    def _run(self, src: Path, dst: Path):
        return subprocess.run(
            [sys.executable, str(SCRIPT), str(src), str(dst)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=30,
        )

    def _make_fixture(self, root: Path) -> Path:
        src = root / "src"
        (src / "css").mkdir(parents=True)
        (src / "js" / "lib").mkdir(parents=True)
        (src / "js" / "views").mkdir(parents=True)
        (src / "index.html").write_text(
            '<!doctype html>\n'
            '<link rel="stylesheet" href="/css/theme.css">\n'
            '<script src="https://cdn.example.test/ext.js"></script>\n'
            '<script type="module" src="/js/app.js"></script>\n',
            encoding="utf-8",
        )
        (src / "css" / "theme.css").write_text(".app { color: red; }\n", encoding="utf-8")
        (src / "js" / "app.js").write_text(
            'import { util } from "./lib/util.js";\n'
            "import { view } from './views/view.js';\n"
            'const lazy = () => import("./views/view.js");\n'
            'import "https://cdn.example.test/mod.js";\n'
            "export { util, view, lazy };\n",
            encoding="utf-8",
        )
        (src / "js" / "lib" / "util.js").write_text("export const util = 1;\n", encoding="utf-8")
        (src / "js" / "views" / "view.js").write_text(
            'import { util } from "../lib/util.js";\n'
            "export const view = util + 1;\n",
            encoding="utf-8",
        )
        return src

    def test_all_local_asset_urls_share_content_hash_version(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            src = self._make_fixture(root)
            dst = root / "out"

            result = self._run(src, dst)
            self.assertEqual(result.returncode, 0, result.stderr)

            version = expected_version(src)
            html = (dst / "index.html").read_text(encoding="utf-8")
            app_js = (dst / "js" / "app.js").read_text(encoding="utf-8")
            view_js = (dst / "js" / "views" / "view.js").read_text(encoding="utf-8")

            self.assertIn(f'href="/css/theme.css?v={version}"', html)
            self.assertIn(f'src="/js/app.js?v={version}"', html)
            # External assets are not rewritten.
            self.assertIn('src="https://cdn.example.test/ext.js"', html)
            self.assertIn(f'from "./lib/util.js?v={version}"', app_js)
            self.assertIn(f"from './views/view.js?v={version}'", app_js)
            self.assertIn(f'import("./views/view.js?v={version}")', app_js)
            self.assertIn('import "https://cdn.example.test/mod.js"', app_js)
            self.assertIn(f'from "../lib/util.js?v={version}"', view_js)

            found_versions = set(VERSION_RE.findall(html + app_js + view_js))
            self.assertEqual(found_versions, {version})

            # Every versioned URL resolves inside the built tree.
            self.assertTrue((dst / "css" / "theme.css").is_file())
            self.assertTrue((dst / "js" / "app.js").is_file())
            self.assertTrue((dst / "js" / "lib" / "util.js").is_file())
            self.assertTrue((dst / "js" / "views" / "view.js").is_file())

    def test_output_is_deterministic_and_changes_when_any_file_changes(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            src = self._make_fixture(root)
            out1 = root / "out1"
            out2 = root / "out2"
            self.assertEqual(self._run(src, out1).returncode, 0)
            self.assertEqual(self._run(src, out2).returncode, 0)
            first = (out1 / "index.html").read_text(encoding="utf-8")
            second = (out2 / "index.html").read_text(encoding="utf-8")
            self.assertEqual(first, second)

            old_version = VERSION_RE.search(first).group(1)
            (src / "css" / "theme.css").write_text(".app { color: blue; }\n", encoding="utf-8")
            out3 = root / "out3"
            result = self._run(src, out3)
            self.assertEqual(result.returncode, 0, result.stderr)
            new_html = (out3 / "index.html").read_text(encoding="utf-8")
            new_version = VERSION_RE.search(new_html).group(1)
            self.assertNotEqual(old_version, new_version)
            self.assertEqual(new_version, expected_version(src))
            # The global version changes app.js imports too, so nested modules refresh.
            app_js = (out3 / "js" / "app.js").read_text(encoding="utf-8")
            self.assertIn(f"./lib/util.js?v={new_version}", app_js)

    def test_missing_local_import_fails_the_build(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            src = root / "src"
            (src / "js").mkdir(parents=True)
            (src / "index.html").write_text(
                '<script type="module" src="/js/app.js"></script>\n', encoding="utf-8"
            )
            (src / "js" / "app.js").write_text('import "./missing.js";\n', encoding="utf-8")
            result = self._run(src, root / "out")
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("missing.js", result.stderr)

    def test_repository_frontend_builds_with_every_import_versioned(self):
        with tempfile.TemporaryDirectory() as td:
            dst = Path(td) / "frontend"
            result = self._run(FRONTEND, dst)
            self.assertEqual(result.returncode, 0, result.stderr)

            version = expected_version(FRONTEND)
            self.assertRegex(version, r"^[0-9a-f]{12}$")
            html = (dst / "index.html").read_text(encoding="utf-8")
            local_refs = HTML_LOCAL_REF_RE.findall(html)
            self.assertTrue(local_refs, "index.html should reference local assets")
            for ref in local_refs:
                self.assertIn(f'"/{ref}?v={version}"', html)
                self.assertTrue((dst / ref).is_file(), ref)

            js_files = sorted((dst / "js").rglob("*.js"))
            self.assertTrue(js_files)
            imports = 0
            for path in js_files:
                text = path.read_text(encoding="utf-8")
                for match in JS_RELATIVE_IMPORT_RE.finditer(text):
                    imports += 1
                    spec = match.group(2)
                    self.assertIn(f"{spec}?v={version}", text, f"unversioned import in {path}: {spec}")
                    target = (path.parent / spec).resolve()
                    self.assertTrue(target.is_file(), f"broken import in {path}: {spec}")
            self.assertGreater(imports, 20)


if __name__ == "__main__":
    unittest.main()
