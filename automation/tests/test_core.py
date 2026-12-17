from __future__ import annotations

import copy
import json
import logging
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "automation"))

from trending_daily.aggregate import compute_derived, rebuild, write_derived
from trending_daily.archive import ArchiveError, ArchiveSource
from trending_daily.direct import DirectFetchError, fetch_direct_repos, parse_count, parse_trending_html
from trending_daily.models import (
    SOURCE_ARCHIVE,
    SOURCE_DIRECT,
    build_daily_document,
    normalize_repo,
    repos_content_hash,
    validate_daily_document,
)
from trending_daily.sync import load_config
from trending_daily.util import DataValidationError, iso_utc, pretty_json

FIXTURE = (Path(__file__).parent / "fixtures" / "trending_sample.html").read_text(encoding="utf-8")
FETCHED = "2026-12-16T16:05:00.000Z"
ARCHIVED = "2026-12-16T16:06:00.000Z"


def git(cwd: Path, *args: str) -> str:
    proc = subprocess.run(["git", "-C", str(cwd), *args], check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace")
    return proc.stdout.strip()


def make_repo(owner, name, stars, stars_today=0, order=1, source=SOURCE_ARCHIVE, fetched=FETCHED, description="Demo", language="Python", forks=5):
    raw = {
        "owner": owner,
        "name": name,
        "description": description,
        "language": language,
        "stars": stars,
        "forks": forks,
        "starsToday": stars_today,
        "rank": order,
        "fetchedAt": fetched,
    }
    return normalize_repo(raw, order, source)


def make_doc(day: str, repos, source=SOURCE_ARCHIVE, archived=ARCHIVED):
    return build_daily_document(
        date_str=day,
        source=source,
        repos=repos,
        fetched_at=repos[0]["fetchedAt"],
        archived_at=archived,
        collected_by="test-device",
        selection={"policy": "test"},
    )


class DirectParserTests(unittest.TestCase):
    def test_parse_count_units(self):
        self.assertEqual(parse_count("108,105"), 108105)
        self.assertEqual(parse_count("1.2k"), 1200)
        self.assertEqual(parse_count("3M stars"), 3000000)
        self.assertIsNone(parse_count("no digits here"))

    def test_real_shape_is_parsed_and_normalized(self):
        repos = parse_trending_html(FIXTURE, fetched_at=FETCHED)
        self.assertEqual(len(repos), 2)
        first, second = repos
        self.assertEqual(first["key"], "heygen-com/hyperframes")
        self.assertEqual(first["stars"], 108105)
        self.assertEqual(first["forks"], 10184)
        self.assertEqual(first["starsToday"], 2126)
        self.assertEqual(first["language"], "TypeScript")
        self.assertEqual(first["order"], 1)
        self.assertEqual(first["rank"], 1)
        self.assertEqual(first["source"], SOURCE_DIRECT)
        self.assertIn("&", first["description"])
        self.assertEqual(second["key"], "example/thing")
        self.assertEqual(second["owner"], "Example")
        self.assertEqual(second["stars"], 2400)
        self.assertEqual(second["starsToday"], 830)
        self.assertEqual(second["description"], "A tiny project with <tags> & unicode 中文 description.")
        self.assertEqual(second["order"], 2)

    def test_empty_or_broken_page_is_rejected(self):
        with self.assertRaises(DirectFetchError):
            parse_trending_html("<html><body>rate limited</body></html>", fetched_at=FETCHED)
        broken = FIXTURE.replace('href="/heygen-com/hyperframes/stargazers"', 'href="/elsewhere"')
        with self.assertRaises(DirectFetchError):
            parse_trending_html(broken, fetched_at=FETCHED)

    def test_duplicate_rows_are_rejected(self):
        one = FIXTURE[FIXTURE.index("<article") : FIXTURE.index("</article>") + len("</article>")]
        with self.assertRaises(DirectFetchError):
            parse_trending_html(one + one, fetched_at=FETCHED)

    def test_fetch_direct_with_injected_opener(self):
        cfg = load_config(ROOT)
        now = datetime(2026, 12, 16, 16, 5, tzinfo=timezone.utc)
        repos, fetched = fetch_direct_repos(cfg, now=now, opener=lambda _cfg: FIXTURE)
        self.assertEqual(fetched, FETCHED)
        self.assertEqual(len(repos), 2)
        self.assertEqual(repos[0]["fetchedAt"], FETCHED)


class ModelValidationTests(unittest.TestCase):
    def test_document_validation_and_tamper_detection(self):
        repos = [make_repo("A", "one", 100, 10, 1)]
        doc = make_doc("2026-01-01", repos)
        self.assertEqual(validate_daily_document(doc)["count"], 1)
        tampered = copy.deepcopy(doc)
        tampered["repos"][0]["stars"] = 101
        with self.assertRaises(DataValidationError):
            validate_daily_document(tampered)
        duplicate = copy.deepcopy(doc)
        second = copy.deepcopy(doc["repos"][0])
        second["order"] = 2
        duplicate["repos"].append(second)
        duplicate["count"] = 2
        duplicate["contentHash"] = repos_content_hash(duplicate["repos"])
        with self.assertRaises(DataValidationError):
            validate_daily_document(duplicate)
        bad = copy.deepcopy(doc)
        bad["repos"][0]["stars"] = -1
        with self.assertRaises(DataValidationError):
            validate_daily_document(bad)

    def test_hash_is_stable_and_content_only(self):
        a = [make_repo("A", "one", 100, 10, 1)]
        self.assertEqual(repos_content_hash(a), repos_content_hash(copy.deepcopy(a)))
        b = [make_repo("A", "one", 101, 10, 1)]
        self.assertNotEqual(repos_content_hash(a), repos_content_hash(b))


class ArchiveTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="trending-core-"))
        self.upstream = self.tmp / "upstream"
        self.upstream.mkdir()
        git(self.upstream, "init", "-b", "main")
        git(self.upstream, "config", "user.name", "test")
        git(self.upstream, "config", "user.email", "test@example.invalid")
        (self.upstream / ".data" / "snapshots").mkdir(parents=True)
        for day, stars in (("2026-01-01", 100), ("2026-01-02", 120)):
            raw = [
                {
                    "owner": "Alpha",
                    "name": "One",
                    "description": "from archive",
                    "language": "Go",
                    "stars": stars,
                    "forks": 3,
                    "starsToday": 20,
                    "growth": 20,
                    "rank": 1,
                    "url": "https://github.com/Alpha/One",
                    "fetchedAt": f"{day}T10:00:00.000Z",
                    "source": "github-trending",
                }
            ]
            (self.upstream / ".data" / "snapshots" / f"{day}.json").write_text(json.dumps(raw), encoding="utf-8")
        git(self.upstream, "add", ".")
        git(self.upstream, "commit", "-m", "fixtures")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_clone_read_final_documents_and_refresh(self):
        cfg = load_config(ROOT)
        cfg["archive"]["url"] = str(self.upstream)
        cfg["archive"]["cacheDir"] = str(self.tmp / "mirror")
        source = ArchiveSource(self.tmp, cfg, logging.getLogger("test.archive"))
        commit = source.ensure()
        self.assertEqual(len(commit), 40)
        self.assertEqual(source.available_dates(), ["2026-01-01", "2026-01-02"])
        doc = source.load_document("2026-01-02", archived_at=ARCHIVED, collected_by="tester")
        self.assertEqual(doc["source"], SOURCE_ARCHIVE)
        self.assertEqual(doc["repos"][0]["key"], "alpha/one")
        self.assertEqual(doc["repos"][0]["stars"], 120)
        self.assertEqual(doc["provenance"]["archiveCommit"], commit)
        self.assertEqual(doc["provenance"]["archivePath"], ".data/snapshots/2026-01-02.json")
        validate_daily_document(doc)
        # Upstream gains another finalized day; the cached mirror refreshes.
        (self.upstream / ".data" / "snapshots" / "2026-01-03.json").write_text(
            json.dumps([{"owner": "Beta", "name": "Two", "description": "", "language": None, "stars": 8, "forks": 0,
                         "starsToday": 1, "rank": 1, "fetchedAt": "2026-01-03T10:00:00.000Z", "source": "github-trending"}]),
            encoding="utf-8",
        )
        git(self.upstream, "add", ".")
        git(self.upstream, "commit", "-m", "another day")
        new_commit = source.ensure()
        self.assertNotEqual(commit, new_commit)
        self.assertIn("2026-01-03", source.available_dates())
        self.assertIsNone(source.load_document("2026-01-03", archived_at=ARCHIVED, collected_by="tester")["repos"][0]["language"])
        with self.assertRaises(ArchiveError):
            source.load_document("2026-01-09", archived_at=ARCHIVED, collected_by="tester")


class AggregationTests(unittest.TestCase):
    def setUp(self):
        self.a1 = make_repo("Alpha", "A", 100, 10, 1)
        self.b1 = make_repo("Beta", "B", 200, 20, 2)
        self.a2 = make_repo("Alpha", "A", 130, 30, 1)
        self.c2 = make_repo("Gamma", "C", 50, 50, 2)
        self.c3 = make_repo("Gamma", "C", 90, 40, 1)
        self.a4 = make_repo("Alpha", "A", 190, 70, 1)
        self.c4 = make_repo("Gamma", "C", 95, 5, 2)
        self.d4 = make_repo("Delta", "D", 7, 7, 3)
        self.dailies = {
            "2026-01-01": make_doc("2026-01-01", [self.a1, self.b1]),
            "2026-01-02": make_doc("2026-01-02", [self.a2, self.c2]),
            "2026-01-03": make_doc("2026-01-03", [self.c3]),
            "2026-01-04": make_doc("2026-01-04", [self.a4, self.c4, self.d4]),
        }
        self.derived = compute_derived(self.dailies)
        self.latest = self.derived["files"]["data/projects/latest.json"]
        self.projects = {p["key"]: p for p in self.latest["projects"]}
        self.changes = {
            day: self.derived["files"][f"data/projects/changes/{day}.json"] for day in self.dailies
        }

    def test_dedup_one_row_per_project_and_preserved_daily_records(self):
        self.assertEqual(len(self.projects), 4)
        self.assertEqual(self.latest["summary"]["totalObservations"], 8)
        self.assertEqual(self.latest["days"], 4)
        self.assertEqual(self.changes["2026-01-01"]["summary"]["newProjects"], 2)
        self.assertEqual(self.changes["2026-01-01"]["summary"]["updatedProjects"], 0)
        # Raw daily facts are untouched and still contain duplicate appearances across dates.
        self.assertEqual(self.dailies["2026-01-02"]["repos"][0]["key"], "alpha/a")
        self.assertEqual(self.dailies["2026-01-01"]["repos"][0]["stars"], 100)

    def test_daily_delta_new_returning_and_unchanged(self):
        d2 = self.changes["2026-01-02"]["summary"]
        self.assertEqual((d2["trackedBefore"], d2["trackedAfter"], d2["newProjects"], d2["updatedProjects"], d2["unchangedProjects"]), (2, 3, 1, 1, 1))
        d3 = self.changes["2026-01-03"]["summary"]
        self.assertEqual((d3["newProjects"], d3["updatedProjects"], d3["unchangedProjects"]), (0, 1, 2))
        d4 = self.changes["2026-01-04"]["summary"]
        self.assertEqual((d4["newProjects"], d4["updatedProjects"], d4["unchangedProjects"]), (1, 2, 1))
        self.assertEqual(d4["updatedNetDelta"], 60 + 5)
        self.assertEqual([item["key"] for item in self.changes["2026-01-04"]["newProjects"]], ["delta/d"])
        self.assertEqual(self.changes["2026-01-04"]["newProjects"][0]["starsToday"], 7)
        self.assertEqual(self.changes["2026-01-02"]["newProjects"][0]["key"], "gamma/c")

    def test_latest_values_previous_comparison_and_elapsed_days(self):
        a = self.projects["alpha/a"]
        self.assertEqual((a["firstSeen"], a["lastSeen"], a["appearances"], a["bestRank"]), ("2026-01-01", "2026-01-04", 3, 1))
        self.assertEqual(a["starsLatest"], 190)
        self.assertEqual(a["starsAtFirst"], 100)
        self.assertEqual(a["starsAtPrevious"], 130)
        self.assertEqual(a["starsPreviousDate"], "2026-01-02")
        self.assertEqual(a["deltaSincePrevious"], 60)  # spans two days, not one
        self.assertEqual(a["elapsedDays"], 2)
        self.assertEqual(a["avgDailyDelta"], 30.0)
        self.assertEqual(a["deltaSinceFirst"], 90)
        self.assertEqual(a["latestStarsToday"], 70)
        self.assertEqual(a["bestStarsToday"], 70)
        b = self.projects["beta/b"]
        self.assertEqual((b["starsLatest"], b["lastSeen"], b["appearances"]), (200, "2026-01-01", 1))
        self.assertIsNone(b["deltaSincePrevious"])
        self.assertIsNone(b["starsAtPrevious"])
        c = self.projects["gamma/c"]
        self.assertEqual((c["starsLatest"], c["appearances"], c["deltaSincePrevious"], c["deltaSinceFirst"]), (95, 3, 5, 45))
        d = self.projects["delta/d"]
        self.assertEqual((d["appearances"], d["deltaSinceFirst"], d["deltaSincePrevious"]), (1, 0, None))

    def test_series_and_manifest_are_consistent(self):
        series = self.derived["files"]["data/projects/series.json"]["projects"]
        self.assertEqual([item["date"] for item in series["alpha/a"]], ["2026-01-01", "2026-01-02", "2026-01-04"])
        self.assertEqual([item["stars"] for item in series["alpha/a"]], [100, 130, 190])
        manifest = self.derived["files"]["data/manifest.json"]
        self.assertEqual((manifest["firstDate"], manifest["lastDate"], manifest["totalDays"], manifest["totalProjects"]), ("2026-01-01", "2026-01-04", 4, 4))
        self.assertEqual(len(manifest["dates"]), 4)
        self.assertEqual(manifest["aggregate"]["starsLatestTotal"], 190 + 200 + 95 + 7)
        self.assertEqual(manifest["aggregate"]["latestNewProjects"], 1)
        self.assertEqual(manifest["aggregate"]["latestUpdatedProjects"], 2)
        self.assertEqual(manifest["aggregate"]["latestUnchangedProjects"], 1)
        self.assertEqual(manifest["dates"][3]["starsTodayTotal"], 82)

    def test_historical_gap_recompute_repairs_first_seen_and_previous(self):
        late_x = make_repo("Xray", "X", 10, 1, 1)
        later_x = make_repo("Xray", "X", 30, 5, 1)
        docs = {"2026-02-01": make_doc("2026-02-01", [late_x]), "2026-02-03": make_doc("2026-02-03", [later_x])}
        before = compute_derived(docs)
        x = before["files"]["data/projects/latest.json"]["projects"][0]
        self.assertEqual((x["firstSeen"], x["appearances"], x["deltaSincePrevious"], x["elapsedDays"]), ("2026-02-01", 2, 20, 2))
        # The archive later supplies the missing middle day with X's true earlier observation.
        middle_x = make_repo("Xray", "X", 21, 3, 1)
        docs["2026-02-02"] = make_doc("2026-02-02", [middle_x])
        after = compute_derived(docs)
        x2 = after["files"]["data/projects/latest.json"]["projects"][0]
        self.assertEqual(x2["appearances"], 3)
        self.assertEqual(x2["starsAtFirst"], 10)
        self.assertEqual(x2["starsAtPrevious"], 21)
        self.assertEqual(x2["deltaSincePrevious"], 9)
        self.assertEqual(x2["elapsedDays"], 1)
        self.assertEqual(after["files"]["data/projects/changes/2026-02-02.json"]["summary"]["updatedProjects"], 1)
        self.assertEqual(after["files"]["data/projects/changes/2026-02-03.json"]["updatedProjects"][0]["deltaSincePrevious"], 9)
        self.assertEqual(len(after["files"]["data/projects/latest.json"]["projects"]), 1)

    def test_write_is_idempotent_and_cleans_stale_change_files(self):
        with tempfile.TemporaryDirectory(prefix="trending-derived-") as raw:
            root = Path(raw)
            for day, doc in self.dailies.items():
                path = root / "data" / "daily" / f"{day}.json"
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(pretty_json(doc), encoding="utf-8")
            stale = root / "data" / "projects" / "changes" / "2025-12-31.json"
            stale.parent.mkdir(parents=True, exist_ok=True)
            stale.write_text("{}", encoding="utf-8")
            derived, changed = rebuild(root)
            self.assertIn("data/projects/latest.json", changed)
            self.assertIn("data/manifest.json", changed)
            self.assertFalse(stale.exists())
            derived2, changed2 = rebuild(root)
            self.assertEqual(changed2, [])
            self.assertEqual(derived["fingerprint"], derived2["fingerprint"])


if __name__ == "__main__":
    unittest.main()

