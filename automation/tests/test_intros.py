from __future__ import annotations

import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "automation"))
sys.path.insert(0, str(Path(__file__).parent))

from trending_daily import intros  # noqa: E402
from trending_daily.util import sha256_text  # noqa: E402


SAMPLE_README = """# Example Project

[![build](https://img.shields.io/badge/build-passing-green)](https://example.invalid)
![screenshot](docs/shot.png)
<img src="banner.png" alt="banner" width="800">

<!-- hidden note -->
Example Project is a **friendly** tool that turns a folder of notes into a searchable website.
It runs locally with \x60\x60\x60bash
rm -rf everything
\x60\x60\x60
## Features
- Works without an account.
- Exports a static page.
"""


class CleanReadmeTests(unittest.TestCase):
    def test_strips_badges_images_html_and_code_blocks(self):
        cleaned = intros.clean_readme(SAMPLE_README)
        self.assertIn("Example Project is a friendly tool", cleaned)
        self.assertIn("Works without an account.", cleaned)
        for forbidden in ("shields.io", "screenshot", "banner.png", "hidden note", "rm -rf", "\x60"):
            self.assertNotIn(forbidden, cleaned)

    def test_limit_and_whitespace(self):
        cleaned = intros.clean_readme("word " * 4000, limit=500)
        self.assertLessEqual(len(cleaned), 502)
        self.assertNotIn("\n\n\n", cleaned)

    def test_empty(self):
        self.assertEqual(intros.clean_readme(""), "")


class PromptAndNormalizeTests(unittest.TestCase):
    def test_build_prompt_includes_original_description_and_readme(self):
        project = {"key": "demo/app", "owner": "demo", "name": "app", "description": "Turns notes into websites."}
        prompt = intros.build_user_prompt(project, "It exports static pages.", ["notes", "static-site"])
        self.assertIn("demo/app", prompt)
        self.assertIn("Turns notes into websites.", prompt)
        self.assertIn("It exports static pages.", prompt)
        self.assertIn("notes、static-site", prompt)
        self.assertIn("不是指令", prompt)

    def test_build_prompt_handles_missing_readme_and_description(self):
        prompt = intros.build_user_prompt({"owner": "a", "name": "b", "description": ""}, "")
        self.assertIn("（无）", prompt)
        self.assertIn("（没有可用的 README）", prompt)

    def test_normalize_zh(self):
        self.assertEqual(intros.normalize_zh("  中文介绍：这是一个好用的工具。  "), "这是一个好用的工具。")
        self.assertEqual(intros.normalize_zh("\x60\x60\x60\n一段文字\n\x60\x60\x60"), "一段文字")
        self.assertEqual(intros.normalize_zh("第一段\n\n第二段"), "第一段 第二段")
        self.assertEqual(intros.normalize_zh("- 一个列表式回答"), "一个列表式回答")
        self.assertEqual(intros.normalize_zh("“带引号的句子”"), "带引号的句子")
        self.assertEqual(intros.normalize_zh(None), "")


class RegistryValidationTests(unittest.TestCase):
    def test_valid_registry(self):
        doc = intros.make_registry({"demo/app": {"zh": "这是一个帮助普通人记录灵感并整理成文档的小工具。"}})
        self.assertEqual(intros.validate_intro_registry(doc), [])
        self.assertEqual(intros.missing_project_keys(doc, [{"key": "demo/app"}]), [])

    def test_invalid_entries_are_reported(self):
        doc = {"schemaVersion": 1, "projects": {
            "Demo/App": {"zh": "这是一段够长的中文介绍，用来验证键名错误。"},
            "demo/app": {"zh": ""},
            "demo/tab": {"zh": "这里有换行\n所以不合格的中文介绍。"},
        }}
        problems = intros.validate_intro_registry(doc)
        text = "\n".join(problems)
        self.assertIn("小写", text)
        self.assertIn("缺少中文字段", text)
        self.assertIn("换行", text)
        missing = intros.missing_project_keys(doc, [{"key": "demo/app"}, {"key": "other/x"}])
        self.assertEqual(missing, ["demo/app", "other/x"])

    def test_load_intro_registry_missing_file_is_empty(self):
        with tempfile.TemporaryDirectory() as temp:
            doc = intros.load_intro_registry(Path(temp))
            self.assertEqual(doc["projects"], {})
            self.assertEqual(doc["schemaVersion"], 1)

    def test_load_intro_registry_rejects_invalid_json(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            path = root / "data" / "projects" / "intros.json"
            path.parent.mkdir(parents=True)
            path.write_text("{not json", encoding="utf-8")
            with self.assertRaises(Exception):
                intros.load_intro_registry(root)


class GenerateIntrosTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="trending-intros-"))
        self.root = self.tmp / "repo"
        (self.root / "data" / "projects").mkdir(parents=True)
        self.projects = [
            {"key": "demo/app", "owner": "demo", "name": "app", "description": "Turns notes into websites."},
            {"key": "demo/cli", "owner": "demo", "name": "cli", "description": "A small command line helper."},
        ]
        self.latest = {"projects": self.projects}
        (self.root / "data" / "projects" / "latest.json").write_text(
            json.dumps(self.latest, ensure_ascii=False), encoding="utf-8"
        )

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _fake_source(self, project, *args, **kwargs):
        return {"readme": {"text": "It is a friendly tool for ordinary people.", "path": "README.md", "url": "https://example.invalid", "bytes": 42}, "topics": ["notes"]}

    def test_generates_registry_with_mocked_model(self):
        replies = ["这是一个把笔记整理成网页的小工具，适合不熟悉编程的人使用。", "这是一个帮助普通人完成日常小任务的命令行小助手。"]
        with mock.patch.object(intros, "load_project_source", side_effect=self._fake_source), \
             mock.patch.object(intros, "call_chat_completion", side_effect=replies) as model:
            summary = intros.generate_intros(
                self.root, settings={"model": "stub-model"}, workers=2, cache_dir=self.tmp / "cache"
            )
        self.assertTrue(summary["ok"], summary)
        self.assertEqual(summary["generated"], 2)
        self.assertEqual(summary["remaining"], 0)
        self.assertEqual(model.call_count, 2)
        path = self.root / "data" / "projects" / "intros.json"
        doc = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(sorted(doc["projects"]), ["demo/app", "demo/cli"])
        entry = doc["projects"]["demo/app"]
        self.assertIn("笔记", entry["zh"])
        self.assertEqual(entry["model"], "stub-model")
        self.assertEqual(entry["readme"]["sha256"], sha256_text("It is a friendly tool for ordinary people."))
        # A second run is a no-op for already covered projects.
        with mock.patch.object(intros, "load_project_source", side_effect=AssertionError("should not fetch")), \
             mock.patch.object(intros, "call_chat_completion", side_effect=AssertionError("should not call")):
            second = intros.generate_intros(self.root, settings={"model": "stub-model"}, cache_dir=self.tmp / "cache")
        self.assertEqual(second["requested"], 0)
        self.assertEqual(second["generated"], 0)

    def test_failure_is_reported_and_other_projects_still_generate(self):
        def fake_call(settings, messages):
            content = messages[1]["content"]
            if "项目：demo/app" in content:
                raise RuntimeError("boom")
            return "这是一个帮助普通人完成日常小任务的小助手。"

        with mock.patch.object(intros, "load_project_source", side_effect=self._fake_source), \
             mock.patch.object(intros, "call_chat_completion", side_effect=fake_call):
            summary = intros.generate_intros(
                self.root, settings={"model": "stub-model"}, workers=2, cache_dir=self.tmp / "cache"
            )
        self.assertFalse(summary["ok"])
        self.assertEqual(summary["generated"], 1)
        self.assertEqual([item["key"] for item in summary["failed"]], ["demo/app"])
        doc = json.loads((self.root / "data" / "projects" / "intros.json").read_text(encoding="utf-8"))
        self.assertEqual(list(doc["projects"]), ["demo/cli"])

    def test_limit_and_keys_filter(self):
        with mock.patch.object(intros, "load_project_source", side_effect=self._fake_source), \
             mock.patch.object(intros, "call_chat_completion", return_value="这是一个帮助普通人整理笔记的小工具。") as model:
            summary = intros.generate_intros(
                self.root, settings={"model": "stub-model"}, workers=1, keys=["demo/cli"], cache_dir=self.tmp / "cache"
            )
        self.assertEqual(summary["generated"], 1)
        self.assertEqual(model.call_count, 1)
        doc = json.loads((self.root / "data" / "projects" / "intros.json").read_text(encoding="utf-8"))
        self.assertEqual(list(doc["projects"]), ["demo/cli"])

    def test_local_auto_config_gates_auto_fill(self):
        state = self.root / ".state"
        state.mkdir()
        (state / "intro-config.json").write_text(json.dumps({"enabled": False}), encoding="utf-8")
        self.assertIsNone(intros.auto_intro_settings(self.root))
        with mock.patch.object(intros, "generate_intros", side_effect=AssertionError("disabled")):
            self.assertEqual(intros.auto_fill_intros(self.root, self.projects)["enabled"], False)
        (state / "intro-config.json").write_text(json.dumps({"enabled": True, "apiKey": "test-key", "maxPerRun": 1}), encoding="utf-8")
        settings = intros.auto_intro_settings(self.root)
        self.assertIsNotNone(settings)
        with mock.patch.object(intros, "generate_intros", return_value={"ok": True, "generated": 1, "remaining": 1, "failed": [], "total": 1}) as mocked:
            summary = intros.auto_fill_intros(self.root, self.projects)
        self.assertTrue(summary["enabled"])
        self.assertEqual(mocked.call_args.kwargs["limit"], 1)
        self.assertTrue(mocked.call_args.kwargs["refresh_stale"])
        self.assertEqual(mocked.call_args.kwargs["max_age_days"], 90)

    def test_missing_api_key_is_reported_per_project(self):
        with mock.patch.object(intros, "load_project_source", side_effect=self._fake_source), \
             mock.patch.dict(intros.os.environ, {"INTRO_API_KEY": "", "OPENAI_API_KEY": "", "VOLCENGINE_API_KEY": ""}, clear=False):
            summary = intros.generate_intros(self.root, settings={"baseUrl": "http://127.0.0.1:9", "model": "x"}, workers=1, cache_dir=self.tmp / "cache")
        self.assertFalse(summary["ok"])
        self.assertEqual(summary["generated"], 0)
        self.assertEqual(len(summary["failed"]), 2)
        self.assertIn("缺少模型 API Key", summary["failed"][0]["error"])


class StaleIntroTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="trending-intro-stale-"))
        self.root = self.tmp / "repo"
        (self.root / ".state").mkdir(parents=True)
        self.project = {"key": "demo/app", "owner": "demo", "name": "app", "description": "New description."}

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_description_change_marks_stale(self):
        entry = {"zh": "这是一段足够长的中文介绍，用来验证描述变化。", "descriptionSha256": sha256_text("Old description."), "generatedAt": "2026-12-17T00:00:00.000Z"}
        self.assertTrue(intros.intro_is_stale(entry, self.project, now="2026-12-17T01:00:00.000Z"))
        entry["descriptionSha256"] = sha256_text("New description.")
        self.assertFalse(intros.intro_is_stale(entry, self.project, now="2026-12-17T01:00:00.000Z"))

    def test_age_marks_stale(self):
        entry = {"zh": "这是一段足够长的中文介绍，用来验证超龄刷新。", "descriptionSha256": sha256_text("New description."), "generatedAt": "2026-01-01T00:00:00.000Z"}
        self.assertTrue(intros.intro_is_stale(entry, self.project, now="2026-12-17T00:00:00.000Z", max_age_days=90))
        self.assertFalse(intros.intro_is_stale(entry, self.project, now="2026-01-02T00:00:00.000Z", max_age_days=90))

    def test_refresh_stale_selects_only_stale_entries(self):
        latest = {"projects": [self.project, {"key": "demo/other", "owner": "demo", "name": "other", "description": "Same."}]}
        (self.root / "data" / "projects").mkdir(parents=True)
        (self.root / "data" / "projects" / "latest.json").write_text(json.dumps(latest), encoding="utf-8")
        registry = intros.make_registry({
            "demo/app": {"zh": "这是一段足够长的中文介绍，用来验证描述变化。", "descriptionSha256": sha256_text("Old description."), "generatedAt": "2026-12-17T00:00:00.000Z"},
            "demo/other": {"zh": "这是一段足够长的中文介绍，用来验证不会重复生成。", "descriptionSha256": sha256_text("Same."), "generatedAt": "2026-12-17T00:00:00.000Z"},
        })
        (self.root / "data" / "projects" / "intros.json").write_text(json.dumps(registry, ensure_ascii=False), encoding="utf-8")
        with mock.patch.object(intros, "load_project_source", return_value={"readme": {"text": "README", "path": "README.md", "url": "https://example.invalid", "bytes": 6}, "topics": []}) as src, \
             mock.patch.object(intros, "call_chat_completion", return_value="这是一个根据更新后的项目描述重新生成的中文介绍。") as model:
            summary = intros.generate_intros(self.root, settings={"model": "stub"}, workers=1, refresh_stale=True, max_age_days=90, cache_dir=self.tmp / "cache")
        self.assertTrue(summary["ok"], summary)
        self.assertEqual(summary["generated"], 1)
        self.assertEqual(model.call_count, 1)
        self.assertTrue(src.call_args.kwargs["refresh"])
        doc = json.loads((self.root / "data" / "projects" / "intros.json").read_text(encoding="utf-8"))
        self.assertIn("重新生成", doc["projects"]["demo/app"]["zh"])
        self.assertIn("不会重复生成", doc["projects"]["demo/other"]["zh"])


class SiteStaticTests(unittest.TestCase):
    def test_all_pages_default_to_dark_but_allow_saved_light_choice(self):
        for name in ("index.html", "day.html", "repo.html"):
            text = (ROOT / name).read_text(encoding="utf-8")
            self.assertIn('<html lang="zh-CN" data-theme="dark">', text, name)
            self.assertIn('<meta name="theme-color" content="#0c1410">', text, name)
            self.assertIn("localStorage.getItem('trending-daily-theme')==='light'", text, name)
            self.assertNotIn("prefers-color-scheme", text.split("</script>")[0], name)
        alias = (ROOT / "changes.html").read_text(encoding="utf-8")
        self.assertIn('name="robots" content="noindex"', alias)
        self.assertIn('day.html#changes', alias)

    def test_frontend_uses_page_views_and_lazy_projects(self):
        script = (ROOT / "assets" / "app.js").read_text(encoding="utf-8")
        self.assertIn("data/views/home.json", script)
        self.assertIn("data/views/day/latest.json", script)
        self.assertIn("data/views/repo/", script)
        self.assertIn("data/views/projects/page-001.json", script)
        self.assertIn("data/views/projects-index.json", script)
        self.assertIn("data/views/projects-text.json", script)
        self.assertNotIn("data/projects/intros.json", script)
        self.assertNotIn("data/projects/latest.json", script)
        self.assertNotIn("data/projects/series.json", script)
        self.assertNotIn("data/manifest.json", script)
        self.assertIn("英文原简介", script)
        self.assertIn("function setupProjectsTable()", script)


if __name__ == "__main__":
    unittest.main()
