from __future__ import annotations

import csv
import io
import json
import shutil
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "automation"))
sys.path.insert(0, str(Path(__file__).parent))

from test_core import make_repo  # noqa: E402
from trending_daily.aggregate import compute_derived  # noqa: E402
from trending_daily.intros import make_registry  # noqa: E402
from trending_daily.models import SOURCE_ARCHIVE  # noqa: E402
from trending_daily.models import build_daily_document  # noqa: E402
from trending_daily.publish import build_public_artifacts  # noqa: E402
from trending_daily.sitegen import compute_site_artifacts, render_redirect_alias, write_site_artifacts  # noqa: E402
from trending_daily.util import compact_json, sha256_text  # noqa: E402
from trending_daily.views import compute_views, view_documents, write_views  # noqa: E402

D1 = "2026-01-01"
D2 = "2026-01-02"


def daily_doc(date, repos):
    return build_daily_document(
        date_str=date,
        source=SOURCE_ARCHIVE,
        repos=repos,
        fetched_at="2026-01-02T01:00:00.000Z",
        archived_at="2026-01-02T01:01:00.000Z",
        collected_by="test-device",
        selection={"policy": "archive-final-snapshot"},
        provenance={"archiveCommit": "a" * 40, "archivePath": ".data/snapshots/%s.json" % date},
    )


def fixture():
    dailies = {
        D1: daily_doc(D1, [
            make_repo("Alpha", "A", 100, 10, 1, description="Alpha tool for writers."),
            make_repo("Beta", "B", 50, 5, 2, description=""),
        ]),
        D2: daily_doc(D2, [
            make_repo("Alpha", "A", 120, 8, 1, description="Alpha tool for writers, updated."),
            make_repo("Gamma", "C", 30, 7, 2, description="Gamma tool for teams."),
        ]),
    }
    derived = compute_derived(dailies)
    intros = make_registry({
        "alpha/a": {"zh": "这是一个帮助普通人整理素材并生成网页的小工具。", "descriptionSha256": sha256_text("Alpha tool for writers, updated."), "generatedAt": "2026-01-02T00:00:00.000Z", "readme": {"path": "README.md", "url": "https://github.com/Alpha/A", "sha256": "b" * 64, "bytes": 100}},
        "beta/b": {"zh": "这是一个用来收集日常灵感并自动分类的小助手。", "descriptionSha256": sha256_text(""), "generatedAt": "2026-01-02T00:00:00.000Z", "readme": None},
        "gamma/c": {"zh": "这是一个方便团队共享资料与进度的轻量协作工具。", "descriptionSha256": sha256_text("Gamma tool for teams."), "generatedAt": "2026-01-02T00:00:00.000Z", "readme": None},
    })
    return dailies, derived, intros


class ViewBuilderTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="trending-views-"))
        self.dailies, self.derived, self.intros = fixture()
        self.views = compute_views(self.dailies, self.derived, self.intros)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_home_view_is_tailored_and_uses_string_intros(self):
        home = self.views["home"]
        self.assertEqual(home["day"]["date"], D2)
        self.assertEqual(len(home["trend"]), 2)
        self.assertEqual(home["trend"][-1][0], D2)
        self.assertEqual(home["intros"]["alpha/a"], self.intros["projects"]["alpha/a"]["zh"])
        self.assertEqual(set(home["intros"]), {"alpha/a", "gamma/c"})
        self.assertIsInstance(home["intros"]["alpha/a"], str)
        self.assertNotIn("projects", home)
        self.assertEqual(home["meta"]["totalProjects"], 3)

    def test_projects_index_text_and_pages(self):
        index = self.views["projects_index"]
        self.assertEqual(index["total"], 3)
        self.assertEqual([row[0] for row in index["rows"]], ["alpha/a", "beta/b", "gamma/c"])
        text = self.views["projects_text"]["projects"]
        self.assertEqual(text["beta/b"], [self.intros["projects"]["beta/b"]["zh"], ""])
        page = self.views["project_pages"][0]
        self.assertEqual(page["page"], 1)
        self.assertEqual(len(page["rows"]), 3)
        self.assertEqual(page["rows"][0]["zh"], self.intros["projects"]["alpha/a"]["zh"])
        self.assertEqual(page["rows"][0]["en"], "Alpha tool for writers, updated.")

    def test_day_view_only_includes_local_intros(self):
        view = self.views["days"][D2]
        self.assertEqual(set(view["intros"]), {"alpha/a", "gamma/c"})
        self.assertNotIn("beta/b", view["intros"])
        self.assertEqual(view["dates"], [D1, D2])
        self.assertEqual(view["changes"]["summary"]["newProjects"], 1)
        self.assertLess(len(compact_json(view)), len(compact_json(self.derived["files"]["data/projects/latest.json"])) + len(compact_json(self.intros)))

    def test_repo_view_has_single_project_series_and_intro(self):
        view = self.views["repos"]["alpha/a"]
        self.assertEqual(view["project"]["key"], "alpha/a")
        self.assertEqual([item["date"] for item in view["series"]], [D1, D2])
        self.assertEqual(view["intro"]["zh"], self.intros["projects"]["alpha/a"]["zh"])
        self.assertLess(len(compact_json(view)), 4000)

    def test_view_documents_paths(self):
        docs = view_documents(self.views)
        for rel in ("data/views/home.json", "data/views/meta.json", "data/views/projects-index.json", "data/views/projects-text.json", "data/views/day/latest.json", "data/views/day/%s.json" % D2, "data/views/repo/alpha__a.json", "data/views/projects/page-001.json"):
            self.assertIn(rel, docs)
        self.assertIn("zh", json.loads(compact_json(docs["data/views/repo/alpha__a.json"]))["intro"])

    def test_write_views_is_idempotent_and_cleans_stale(self):
        changed = write_views(self.tmp, self.views)
        self.assertIn("data/views/home.json", changed)
        self.assertTrue((self.tmp / "data/views/day/latest.json").is_file())
        self.assertEqual(write_views(self.tmp, self.views), [])
        stale_repo = self.tmp / "data/views/repo/stale__x.json"
        stale_repo.parent.mkdir(parents=True, exist_ok=True)
        stale_repo.write_text("{}", encoding="utf-8")
        stale_day = self.tmp / "data/views/day/1999-01-01.json"
        stale_day.write_text("{}", encoding="utf-8")
        changed = write_views(self.tmp, self.views)
        self.assertIn("data/views/repo/stale__x.json", changed)
        self.assertIn("data/views/day/1999-01-01.json", changed)
        self.assertFalse(stale_repo.exists())
        self.assertFalse(stale_day.exists())


class StaticSiteTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="trending-site-"))
        self.dailies, self.derived, self.intros = fixture()
        self.views = compute_views(self.dailies, self.derived, self.intros)
        self.base = "https://example.test/site"
        self.artifacts = compute_site_artifacts(self.views, self.dailies, self.base)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_expected_static_files_and_internal_links(self):
        required = [
            "p/alpha/a/index.html", "p/beta/b/index.html", "p/gamma/c/index.html",
            "d/2026-01-01/index.html", "d/2026-01-02/index.html",
            "sitemap.xml", "feed.xml", "feed.json", "robots.txt", "changes.html",
            "exports/projects.csv", "exports/projects.ndjson", "exports/observations.ndjson",
        ]
        for rel in required:
            self.assertIn(rel, self.artifacts, rel)
        project_html = self.artifacts["p/alpha/a/index.html"]
        self.assertIn("这是一个帮助普通人整理素材并生成网页的小工具。", project_html)
        self.assertIn("英文原简介", project_html)
        self.assertIn("Alpha tool for writers, updated.", project_html)
        self.assertIn("<svg", project_html)
        self.assertIn(self.base + "/p/alpha/a/", project_html)
        self.assertIn("../../../d/2026-01-02/index.html", project_html)
        self.assertNotIn("assets/app.js", project_html)
        self.assertIn('data-theme="dark"', project_html)
        day_html = self.artifacts["d/2026-01-02/index.html"]
        self.assertIn("href=\"../../p/alpha/a/index.html\"", day_html)
        self.assertIn("id=\"updated-list\"", day_html)
        self.assertIn("这是一个方便团队共享资料与进度的轻量协作工具。", day_html)
        self.assertIn("Gamma tool for teams.", day_html)
        self.assertIn("id=\"new-list\"", day_html)

    def test_feeds_sitemap_and_exports(self):
        sitemap = ET.fromstring(self.artifacts["sitemap.xml"])
        urls = [node.text for node in sitemap.iter() if node.tag.endswith("loc")]
        self.assertIn(self.base + "/p/alpha/a/", urls)
        self.assertIn(self.base + "/d/2026-01-02/", urls)
        feed = json.loads(self.artifacts["feed.json"])
        self.assertEqual(len(feed["items"]), 2)
        rss = ET.fromstring(self.artifacts["feed.xml"])
        self.assertEqual(rss.tag, "rss")
        rows = list(csv.DictReader(io.StringIO(self.artifacts["exports/projects.csv"])))
        self.assertEqual(len(rows), 3)
        self.assertEqual(rows[0]["key"], "alpha/a")
        self.assertIn("descriptionZh", rows[0])
        projects = [json.loads(line) for line in self.artifacts["exports/projects.ndjson"].splitlines()]
        self.assertEqual(len(projects), 3)
        observations = [json.loads(line) for line in self.artifacts["exports/observations.ndjson"].splitlines()]
        self.assertEqual(len(observations), 4)
        self.assertEqual(json.loads(self.artifacts["feed.json"])["version"], "https://jsonfeed.org/version/1.1")

    def test_write_site_artifacts_idempotent_and_cleanup(self):
        changed = write_site_artifacts(self.tmp, self.artifacts)
        self.assertIn("p/alpha/a/index.html", changed)
        self.assertEqual(write_site_artifacts(self.tmp, self.artifacts), [])
        stale = self.tmp / "p/stale/x/index.html"
        stale.parent.mkdir(parents=True, exist_ok=True)
        stale.write_text("old", encoding="utf-8")
        changed = write_site_artifacts(self.tmp, self.artifacts)
        self.assertIn("p/stale/x/index.html", changed)
        self.assertFalse(stale.exists())

    def test_redirect_alias(self):
        alias = render_redirect_alias()
        self.assertIn('name="robots" content="noindex"', alias)
        self.assertIn("day.html#changes", alias)
        self.assertIn("location.replace", alias)

    def test_public_artifact_build_roundtrip(self):
        root = self.tmp / "repo"
        (root / "automation").mkdir(parents=True)
        (root / "data" / "daily").mkdir(parents=True)
        (root / "data" / "projects").mkdir(parents=True)
        (root / "automation" / "config.json").write_text(json.dumps({"site": {"baseUrl": self.base}}), encoding="utf-8")
        for date, doc in self.dailies.items():
            (root / "data" / "daily" / (date + ".json")).write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
        (root / "data" / "projects" / "intros.json").write_text(json.dumps(self.intros, ensure_ascii=False), encoding="utf-8")
        views, artifacts, changed, derived = build_public_artifacts(root, write=True)
        self.assertIn("p/alpha/a/index.html", changed)
        self.assertEqual(artifacts["p/alpha/a/index.html"], compute_site_artifacts(views, self.dailies, self.base)["p/alpha/a/index.html"])
        second_views, _, second_changed, _ = build_public_artifacts(root, write=True)
        self.assertEqual(second_changed, [])


class PayloadBudgetTests(unittest.TestCase):
    def test_page_budgets_on_real_repository_artifacts(self):
        repo = ROOT
        views_root = repo / "data" / "views"
        if not (views_root / "home.json").is_file():
            self.skipTest("views not generated")
        home = json.loads((views_root / "home.json").read_text(encoding="utf-8"))
        self.assertLess(len((views_root / "home.json").read_bytes()), 40 * 1024, "home initial view stays small")
        day_view = views_root / "day" / "2026-12-17.json"
        if day_view.is_file():
            self.assertLess(len(day_view.read_bytes()), 80 * 1024, "single day view stays small")
        repo_dir = views_root / "repo"
        if repo_dir.is_dir():
            sizes = sorted(path.stat().st_size for path in repo_dir.glob("*.json"))
            self.assertLess(sizes[len(sizes) // 2], 5 * 1024, "median project shard stays under 5KB")
        index_path = repo / "exports" / "projects.ndjson"
        if index_path.is_file():
            self.assertGreaterEqual(len(index_path.read_text(encoding="utf-8").splitlines()), 1)


if __name__ == "__main__":
    unittest.main()
