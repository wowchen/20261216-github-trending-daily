from __future__ import annotations

import copy
import json
import logging
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "automation"))
sys.path.insert(0, str(Path(__file__).parent))

from test_core import git, make_repo
from trending_daily.aggregate import compute_derived, load_all_dailies
from trending_daily.direct import DirectFetchError
from trending_daily.gitrepo import GitRepo
from trending_daily.models import SOURCE_ARCHIVE, SOURCE_DIRECT, build_daily_document
from trending_daily.sync import load_config, sync_repository
from trending_daily.util import iso_utc, pretty_json

LOG = logging.getLogger("trending_daily.tests")
LOG.addHandler(logging.NullHandler())
LOG.propagate = False

TODAY = "2026-12-17"
D1 = "2026-12-14"
D2 = "2026-12-15"
D3 = "2026-12-16"
D4 = "2026-12-18"
CLOCK1 = datetime(2026, 12, 16, 16, 5, tzinfo=timezone.utc)   # 2026-12-17 00:05 Shanghai
CLOCK2 = datetime(2026, 12, 17, 16, 5, tzinfo=timezone.utc)   # 2026-12-18 00:05 Shanghai


def repo(owner, name, stars, today, order, *, source=SOURCE_ARCHIVE, fetched=None):
    return make_repo(owner, name, stars, today, order, source=source, fetched=fetched or "2026-12-16T10:00:00.000Z")


class FakeArchive:
    def __init__(self, snapshots):
        self.snapshots = snapshots
        self.ensure_calls = 0

    def ensure(self):
        self.ensure_calls += 1

    def available_dates(self):
        return sorted(self.snapshots)

    def load_document(self, date_str, *, archived_at, collected_by):
        repos = copy.deepcopy(self.snapshots[date_str])
        return build_daily_document(
            date_str=date_str,
            source=SOURCE_ARCHIVE,
            repos=repos,
            fetched_at=repos[0]["fetchedAt"],
            archived_at=archived_at,
            collected_by=collected_by,
            selection={"policy": "archive-final-snapshot"},
            provenance={"archiveCommit": "a" * 40, "archivePath": f".data/snapshots/{date_str}.json"},
        )


class DirectStub:
    def __init__(self, clock, plans):
        self.clock = clock
        self.plans = plans
        self.calls = []
        self.before_return = None

    def make(self, day):
        if self.before_return:
            self.before_return(day)
        repos = copy.deepcopy(self.plans[day])
        stamp = iso_utc(self.clock())
        for item in repos:
            item["fetchedAt"] = stamp
        return repos, stamp

    def __call__(self, day, now_dt):
        self.calls.append(day)
        return self.make(day)


def standard_archive():
    return FakeArchive(
        {
            D1: [repo("Alpha", "A", 80, 5, 1), repo("Beta", "B", 200, 8, 2)],
            D2: [repo("Alpha", "A", 90, 7, 1), repo("Gamma", "C", 30, 4, 2)],
            D3: [repo("Alpha", "A", 100, 10, 1), repo("Beta", "B", 210, 6, 2), repo("Gamma", "C", 40, 5, 3)],
        }
    )


def standard_plans():
    return {
        TODAY: [repo("Alpha", "A", 110, 12, 1, source=SOURCE_DIRECT), repo("Gamma", "C", 45, 3, 2, source=SOURCE_DIRECT), repo("Delta", "D", 10, 10, 3, source=SOURCE_DIRECT)],
        D4: [repo("Alpha", "A", 120, 9, 1, source=SOURCE_DIRECT), repo("Gamma", "C", 48, 2, 2, source=SOURCE_DIRECT)],
    }


class SyncTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="trending-sync-"))
        self.remote = self.tmp / "origin.git"
        subprocess.run(["git", "init", "--bare", "--initial-branch=main", "--quiet", str(self.remote)], check=True)
        self.mac = self.tmp / "mac"
        self._create_repo(self.mac)
        self.clock = [CLOCK1]
        self.now_fn = lambda: self.clock[0]

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _git(self, cwd: Path, *args: str) -> str:
        return git(cwd, *args)

    def _create_repo(self, directory: Path, *, clone=False):
        if clone:
            self._git(self.tmp, "clone", "--quiet", str(self.remote), str(directory))
        else:
            directory.mkdir(parents=True)
            self._git(directory, "init", "-b", "main")
        self._git(directory, "config", "user.name", "test-bot")
        self._git(directory, "config", "user.email", "test@example.invalid")
        if not clone:
            shutil.copy2(ROOT / ".gitignore", directory / ".gitignore")
            (directory / "README.md").write_text("# fixture\n", encoding="utf-8")
            self._git(directory, "add", ".gitignore", "README.md")
            self._git(directory, "commit", "-m", "initial fixture")
            self._git(directory, "remote", "add", "origin", str(self.remote))
            self._git(directory, "push", "--quiet", "-u", "origin", "main")

    def clone(self, name: str) -> Path:
        destination = self.tmp / name
        self._create_repo(destination, clone=True)
        return destination

    def config(self, device="macos-test", wait=1.0, poll=0.05, lease=300):
        return load_config(
            ROOT,
            {"deviceId": device, "claims": {"waitSeconds": wait, "pollIntervalSeconds": poll, "leaseSeconds": lease}},
        )

    def run_sync(self, work, cfg, direct, archive, now_fn=None):
        return sync_repository(
            work,
            config=cfg,
            trigger="test",
            now_fn=now_fn or self.now_fn,
            direct_fetcher=direct,
            archive_source=archive,
            logger_override=LOG,
        )

    def remote_file(self, relative: str) -> str:
        return self._git(self.tmp, "--git-dir", str(self.remote), "show", f"main:{relative}")

    def remote_head(self) -> str:
        return self._git(self.tmp, "--git-dir", str(self.remote), "rev-parse", "main").strip()

    def remote_claims(self):
        text = self._git(self.tmp, "--git-dir", str(self.remote), "for-each-ref", "--format=%(refname)", "refs/heads/claims")
        return [line for line in text.splitlines() if line.strip()]

    def load_manifest(self, work):
        return json.loads((work / "data" / "manifest.json").read_text(encoding="utf-8"))


class FirstRunAndIdempotencyTests(SyncTestCase):
    def test_initial_sync_backfills_history_publishes_today_and_is_idempotent(self):
        archive = standard_archive()
        direct = DirectStub(self.now_fn, standard_plans())
        cfg = self.config()
        first = self.run_sync(self.mac, cfg, direct, archive)
        self.assertTrue(first["ok"], first)
        self.assertEqual(first["status"], "published")
        self.assertTrue(first["directFetched"])
        self.assertEqual(first["directCount"], 3)
        self.assertEqual(first["backfilled"], [D1, D2, D3])
        self.assertEqual(first["backfilledCount"], 3)
        self.assertEqual(first["totals"]["totalDays"], 4)
        self.assertEqual(first["totals"]["totalProjects"], 4)
        self.assertEqual(len(first["commits"]), 1)
        self.assertEqual(self._git(self.mac, "rev-parse", "HEAD").strip(), self.remote_head())
        self.assertEqual(self.remote_claims(), [])
        self.assertEqual(self._git(self.mac, "status", "--porcelain"), "")
        # Raw facts: three historical archive files and one direct file for local today.
        files = sorted(path.name for path in (self.mac / "data" / "daily").glob("*.json"))
        self.assertEqual(files, [f"{D1}.json", f"{D2}.json", f"{D3}.json", f"{TODAY}.json"])
        self.assertEqual(json.loads(self.remote_file(f"data/daily/{TODAY}.json"))["source"], SOURCE_DIRECT)
        self.assertEqual(json.loads(self.remote_file(f"data/daily/{D1}.json"))["source"], SOURCE_ARCHIVE)
        manifest = self.load_manifest(self.mac)
        # Page views and static pages are published atomically with the facts.
        self.assertEqual(json.loads(self.remote_file("data/views/home.json"))["day"]["date"], TODAY)
        self.assertIn("Alpha", self.remote_file("p/alpha/a/index.html"))
        self.assertIn("完整榜单", self.remote_file(f"d/{TODAY}/index.html"))
        self.assertIn("<urlset", self.remote_file("sitemap.xml"))
        self.assertEqual(manifest["sourceCounts"], {SOURCE_DIRECT: 1, SOURCE_ARCHIVE: 3})
        self.assertEqual(manifest["aggregate"]["latestNewProjects"], 1)
        self.assertEqual(manifest["aggregate"]["latestUpdatedProjects"], 2)
        self.assertEqual(manifest["aggregate"]["latestUnchangedProjects"], 1)
        self.assertEqual(manifest["aggregate"]["latestUpdatedNetDelta"], 15)
        # Exactly one project row for repeated A, latest observation corrected to today's direct record.
        latest = json.loads((self.mac / "data" / "projects" / "latest.json").read_text(encoding="utf-8"))
        a = next(p for p in latest["projects"] if p["key"] == "alpha/a")
        self.assertEqual((a["firstSeen"], a["lastSeen"], a["appearances"], a["starsLatest"]), (D1, TODAY, 4, 110))
        self.assertEqual(a["latestSource"], SOURCE_DIRECT)
        self.assertEqual(a["firstSource"], SOURCE_ARCHIVE)
        # Same day, same facts: remote already contains today, so no direct call and no new commit.
        head_after_first = self._git(self.mac, "rev-parse", "HEAD").strip()
        second = self.run_sync(self.mac, cfg, direct, archive)
        self.assertTrue(second["ok"], second)
        self.assertEqual(second["status"], "pulled-existing")
        self.assertFalse(second["directFetched"])
        self.assertEqual(second["commits"], [])
        self.assertEqual(direct.calls, [TODAY])
        self.assertEqual(archive.ensure_calls, 1)  # archive not even opened again
        self.assertEqual(self._git(self.mac, "rev-parse", "HEAD").strip(), head_after_first)
        self.assertEqual(self._git(self.mac, "rev-parse", "HEAD").strip(), self.remote_head())

    def test_second_machine_directly_pulls_what_first_machine_published(self):
        archive = standard_archive()
        mac_direct = DirectStub(self.now_fn, standard_plans())
        first = self.run_sync(self.mac, self.config("macos-test"), mac_direct, archive)
        self.assertEqual(first["status"], "published")
        windows = self.clone("windows")
        windows_direct = DirectStub(self.now_fn, standard_plans())
        pulled = self.run_sync(windows, self.config("windows-test"), windows_direct, archive)
        self.assertTrue(pulled["ok"], pulled)
        self.assertEqual(pulled["status"], "pulled-existing")
        self.assertEqual(pulled["via"], "remote-main")
        self.assertEqual(windows_direct.calls, [])
        self.assertEqual(pulled["backfilled"], [])
        self.assertEqual(self._git(windows, "rev-parse", "HEAD").strip(), self._git(self.mac, "rev-parse", "HEAD").strip())
        self.assertEqual(json.loads((windows / "data" / "daily" / f"{TODAY}.json").read_text(encoding="utf-8"))["repos"][0]["stars"], 110)


class CoordinationTests(SyncTestCase):
    def test_waits_for_active_peer_then_pulls_without_calling_trending(self):
        other = self.clone("windows")
        archive = standard_archive()
        cfg_other = self.config("windows-test", wait=0.2, poll=0.02)
        cfg_mac = self.config("macos-test", wait=6.0, poll=0.05)
        real_direct = DirectStub(self.now_fn, standard_plans())
        fetching = threading.Event()
        results = {}

        def slow_peer_fetch(day, now_dt):
            fetching.set()
            time.sleep(0.35)
            return real_direct.make(day)

        def run_other():
            results["other"] = self.run_sync(other, cfg_other, slow_peer_fetch, archive)

        thread = threading.Thread(target=run_other)
        thread.start()
        self.assertTrue(fetching.wait(3), "peer never reached its direct fetch")
        mac_direct = DirectStub(self.now_fn, standard_plans())
        mac_result = self.run_sync(self.mac, cfg_mac, mac_direct, archive)
        thread.join(timeout=10)
        self.assertFalse(thread.is_alive())
        self.assertIn("other", results)
        peer_result = results["other"]
        self.assertEqual(peer_result["status"], "published", peer_result)
        self.assertTrue(mac_result["ok"], mac_result)
        self.assertEqual(mac_result["status"], "pulled-existing", mac_result)
        self.assertTrue(mac_result["via"].startswith("claim-wait:"), mac_result)
        self.assertEqual(mac_direct.calls, [])
        self.assertEqual(mac_result["commits"], [])
        self.assertEqual(mac_result["backfilled"], [])
        self.assertEqual(self._git(self.mac, "rev-parse", "HEAD").strip(), self.remote_head())
        self.assertEqual(self.remote_claims(), [])

    def _plant_claim(self, origin_clone: Path, payload: dict, date=TODAY):
        repo_git = GitRepo(origin_clone)
        base = repo_git.rev_parse("HEAD")
        claim_sha = repo_git.make_claim_commit(base, date, payload)
        pushed = repo_git.push_claim(claim_sha, date, "claims/")
        self.assertEqual(pushed.returncode, 0, pushed.stderr)
        return claim_sha

    def test_active_claim_is_respected_and_returns_waiting(self):
        other = self.clone("windows")
        now_epoch = int(self.clock[0].timestamp())
        self._plant_claim(
            other,
            {"device": "windows-other", "nonce": "peer-nonce", "createdEpoch": now_epoch - 10, "expiresEpoch": now_epoch + 300},
        )
        direct = DirectStub(self.now_fn, standard_plans())
        result = self.run_sync(self.mac, self.config("macos-test", wait=0.12, poll=0.03), direct, standard_archive())
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["status"], "waiting")
        self.assertIn("windows-other", result["via"])
        self.assertEqual(direct.calls, [])
        self.assertEqual(result["commits"], [])
        self.assertFalse((self.mac / "data" / "daily" / f"{TODAY}.json").exists())
        self.assertEqual(len(self.remote_claims()), 1)  # never delete a peer's live claim

    def test_expired_claim_is_atomically_taken_over(self):
        other = self.clone("windows")
        now_epoch = int(self.clock[0].timestamp())
        self._plant_claim(
            other,
            {"device": "windows-crashed", "nonce": "stale-nonce", "createdEpoch": now_epoch - 900, "expiresEpoch": now_epoch - 600},
        )
        self.assertEqual(len(self.remote_claims()), 1)
        direct = DirectStub(self.now_fn, standard_plans())
        result = self.run_sync(self.mac, self.config("macos-test"), direct, standard_archive())
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["status"], "published")
        self.assertTrue(result["directFetched"])
        self.assertEqual(direct.calls, [TODAY])
        self.assertEqual(json.loads(self.remote_file("data/manifest.json"))["lastDate"], TODAY)
        self.assertEqual(json.loads(self.remote_file(f"data/daily/{TODAY}.json"))["repos"][0]["owner"], "Alpha")
        self.assertEqual(self.remote_claims(), [])

    def test_push_conflict_adopts_remote_and_discards_local_result(self):
        competitor = self.clone("competitor")
        archive = standard_archive()
        direct = DirectStub(self.now_fn, standard_plans())
        competitor_repo = repo("Competitor", "Win", 999, 99, 1, source=SOURCE_DIRECT, fetched=iso_utc(self.now_fn()))
        competing_doc = build_daily_document(
            date_str=TODAY, source=SOURCE_DIRECT, repos=[competitor_repo], fetched_at=iso_utc(self.now_fn()),
            archived_at=iso_utc(self.now_fn()), collected_by="competitor-device", selection={"policy": "competitor"},
        )
        competitor_git = GitRepo(competitor)

        def competing_publish(_day):
            if direct.calls and getattr(self, "_published_by_stub", False):
                return
            self._published_by_stub = True
            target = competitor / "data" / "daily" / f"{TODAY}.json"
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(pretty_json(competing_doc), encoding="utf-8")
            commit = competitor_git.commit_paths(["data"], "competitor publishes today first")
            self.assertIsNotNone(commit)
            pushed = competitor_git.push_main()
            self.assertEqual(pushed.returncode, 0, pushed.stderr)

        direct.before_return = competing_publish
        result = self.run_sync(self.mac, self.config("macos-test"), direct, archive)
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["status"], "pulled-after-conflict", result)
        self.assertEqual(result["via"], "push-conflict-remote-wins")
        self.assertFalse(result["directFetched"])
        self.assertEqual(result["commits"], [])
        remote_today = json.loads(self.remote_file(f"data/daily/{TODAY}.json"))
        self.assertEqual([item["key"] for item in remote_today["repos"]], ["competitor/win"])
        self.assertEqual(json.loads((self.mac / "data" / "daily" / f"{TODAY}.json").read_text(encoding="utf-8"))["repos"][0]["key"], "competitor/win")
        self.assertEqual(self._git(self.mac, "rev-parse", "HEAD").strip(), self.remote_head())
        self.assertEqual(self._git(self.mac, "status", "--porcelain"), "")
        self.assertEqual(self.remote_claims(), [])
        self.assertEqual(direct.calls, [TODAY])

    def test_failed_direct_releases_claim_retries_later_and_keeps_history(self):
        archive = standard_archive()
        attempts = {"count": 0}

        def flaky(day, now_dt):
            attempts["count"] += 1
            if attempts["count"] == 1:
                raise DirectFetchError("simulated upstream 503")
            return DirectStub(self.now_fn, standard_plans())(day, now_dt)

        cfg = self.config("macos-test")
        first = self.run_sync(self.mac, cfg, flaky, archive)
        self.assertFalse(first["ok"])
        self.assertEqual(first["status"], "partial")
        self.assertEqual(first["errors"][0]["stage"], "direct")
        self.assertIn("503", first["errors"][0]["message"])
        self.assertFalse(first["directFetched"])
        self.assertEqual(first["backfilled"], [D1, D2, D3])
        self.assertEqual(len(first["commits"]), 1)
        self.assertIsNotNone(self.remote_file(f"data/daily/{D1}.json"))
        absent = subprocess.run(
            ["git", "--git-dir", str(self.remote), "cat-file", "-e", f"main:data/daily/{TODAY}.json"],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )
        self.assertNotEqual(absent.returncode, 0)
        self.assertFalse((self.mac / "data" / "daily" / f"{TODAY}.json").exists())
        self.assertEqual(self.remote_claims(), [])  # released on failure so another machine can try immediately
        self.assertEqual(self._git(self.mac, "status", "--porcelain"), "")
        manifest_after_partial = self.load_manifest(self.mac)
        self.assertEqual(manifest_after_partial["totalDays"], 3)
        second = self.run_sync(self.mac, cfg, flaky, archive)
        self.assertTrue(second["ok"], second)
        self.assertEqual(second["status"], "published")
        self.assertTrue(second["directFetched"])
        self.assertEqual(second["backfilled"], [])  # no duplicate backfill of immutable files
        self.assertEqual(second["directCount"], 3)
        self.assertEqual(attempts["count"], 2)
        self.assertEqual(self.load_manifest(self.mac)["totalDays"], 4)
        self.assertEqual(json.loads(self.remote_file(f"data/daily/{TODAY}.json"))["source"], SOURCE_DIRECT)


class NewDayAndLateBackfillTests(SyncTestCase):
    def test_next_day_updates_returning_projects_and_keeps_absent_rows(self):
        archive = standard_archive()
        plans = standard_plans()
        direct = DirectStub(self.now_fn, plans)
        cfg = self.config()
        self.assertEqual(self.run_sync(self.mac, cfg, direct, archive)["status"], "published")
        # Tomorrow: a new direct snapshot is required because remote lacks Dec 18.
        self.clock[0] = CLOCK2
        second = self.run_sync(self.mac, cfg, direct, archive)
        self.assertTrue(second["ok"], second)
        self.assertEqual(second["status"], "published")
        self.assertTrue(second["directFetched"])
        self.assertEqual(second["backfilled"], [])  # D1-D3 already frozen; archive does not overwrite
        self.assertEqual(second["totals"]["totalDays"], 5)
        latest = json.loads((self.mac / "data" / "projects" / "latest.json").read_text(encoding="utf-8"))
        projects = {item["key"]: item for item in latest["projects"]}
        self.assertEqual((projects["alpha/a"]["starsLatest"], projects["alpha/a"]["lastSeen"], projects["alpha/a"]["appearances"]), (120, D4, 5))
        self.assertEqual((projects["alpha/a"]["starsAtPrevious"], projects["alpha/a"]["deltaSincePrevious"]), (110, 10))
        self.assertEqual((projects["gamma/c"]["starsLatest"], projects["gamma/c"]["deltaSincePrevious"]), (48, 3))
        # Delta/D did not appear on Dec 18: its row keeps the Dec 17 observation untouched.
        self.assertEqual((projects["delta/d"]["starsLatest"], projects["delta/d"]["lastSeen"], projects["delta/d"]["appearances"]), (10, TODAY, 1))
        change = json.loads((self.mac / "data" / "projects" / "changes" / f"{D4}.json").read_text(encoding="utf-8"))
        self.assertEqual(change["comparedWith"], TODAY)
        self.assertEqual(change["summary"]["newProjects"], 0)
        self.assertEqual(change["summary"]["updatedProjects"], 2)
        self.assertEqual(change["summary"]["unchangedProjects"], 2)
        self.assertEqual(change["summary"]["updatedNetDelta"], 13)
        self.assertEqual(self._git(self.mac, "status", "--porcelain"), "")

    def test_late_archive_gap_triggers_full_recompute_and_new_change_table(self):
        archive = FakeArchive(
            {
                D2: [repo("Alpha", "A", 90, 7, 1), repo("Gamma", "C", 30, 4, 2)],
                D3: [repo("Alpha", "A", 100, 10, 1), repo("Gamma", "C", 40, 5, 2)],
            }
        )
        plans = standard_plans()
        direct = DirectStub(self.now_fn, plans)
        cfg = self.config()
        first = self.run_sync(self.mac, cfg, direct, archive)
        self.assertTrue(first["ok"], first)
        self.assertEqual(first["backfilled"], [D2, D3])
        a_before = next(p for p in json.loads((self.mac / "data/projects/latest.json").read_text(encoding="utf-8"))["projects"] if p["key"] == "alpha/a")
        self.assertEqual((a_before["firstSeen"], a_before["appearances"]), (D2, 3))
        self.assertFalse((self.mac / "data/projects/changes" / f"{D1}.json").exists())
        # Archive later gains the missing earliest day. Next effective trigger fills it and recomputes all derived truth.
        archive.snapshots[D1] = [repo("Alpha", "A", 80, 5, 1), repo("Zeta", "Z", 1, 1, 2)]
        self.clock[0] = CLOCK2
        second = self.run_sync(self.mac, cfg, direct, archive)
        self.assertTrue(second["ok"], second)
        self.assertEqual(second["status"], "published")
        self.assertTrue(second["directFetched"])
        self.assertEqual(second["backfilled"], [D1])
        self.assertEqual(second["totals"]["totalDays"], 5)
        latest = json.loads((self.mac / "data/projects/latest.json").read_text(encoding="utf-8"))
        projects = {item["key"]: item for item in latest["projects"]}
        a = projects["alpha/a"]
        self.assertEqual((a["firstSeen"], a["lastSeen"], a["appearances"]), (D1, D4, 5))
        self.assertEqual((a["starsAtFirst"], a["starsLatest"], a["deltaSinceFirst"]), (80, 120, 40))
        self.assertEqual([obs["date"] for obs in json.loads((self.mac / "data/projects/series.json").read_text(encoding="utf-8"))["projects"]["alpha/a"]], [D1, D2, D3, TODAY, D4])
        # Zeta's only observation was on newly backfilled D1; it is a new project in that date's change table.
        change_d1 = json.loads((self.mac / "data/projects/changes" / f"{D1}.json").read_text(encoding="utf-8"))
        self.assertEqual(change_d1["summary"]["newProjects"], 2)
        self.assertEqual({item["key"] for item in change_d1["newProjects"]}, {"alpha/a", "zeta/z"})
        # D2 change table is recomputed as compared with D1: A is now an update with delta +10, not a first appearance.
        change_d2 = json.loads((self.mac / "data/projects/changes" / f"{D2}.json").read_text(encoding="utf-8"))
        self.assertEqual(change_d2["comparedWith"], D1)
        self.assertEqual(change_d2["summary"]["newProjects"], 1)  # Gamma/C really first appears on D2
        self.assertEqual([item["key"] for item in change_d2["newProjects"]], ["gamma/c"])
        self.assertEqual([item["key"] for item in change_d2["updatedProjects"]], ["alpha/a"])
        self.assertEqual(change_d2["updatedProjects"][0]["deltaSincePrevious"], 10)
        self.assertEqual(change_d2["summary"]["unchangedProjects"], 1)  # Zeta unchanged
        # Derived tables equal a clean recomputation from all facts, with one row per normalized project.
        recomputed = compute_derived(load_all_dailies(self.mac))
        self.assertEqual(recomputed["files"]["data/projects/latest.json"], latest)
        self.assertEqual(len(latest["projects"]), len({item["key"] for item in latest["projects"]}))
        self.assertEqual(self._git(self.mac, "status", "--porcelain"), "")
        self.assertEqual(self.remote_claims(), [])


if __name__ == "__main__":
    unittest.main()
