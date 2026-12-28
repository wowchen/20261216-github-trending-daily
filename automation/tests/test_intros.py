from __future__ import annotations

import io
import json
import logging
import shutil
import sys
import tempfile
import unittest
import urllib.error
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "automation"))
sys.path.insert(0, str(Path(__file__).parent))

from trending_daily import intros, sync as sync_mod  # noqa: E402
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

    def test_condense_zh_keeps_leading_sentences_without_markdown(self):
        raw = (
            "《3FS：高性能分布式文件系统》 **3FS** 是一款为 AI 训练设计的高性能分布式文件系统。"
            "它利用 SSD 和 RDMA 网络提供共享存储层。\n- **第二点**：还有更多细节说明。"
        )
        condensed = intros.condense_zh(raw, limit=70)
        self.assertTrue(condensed.startswith("3FS 是一款"), condensed)
        self.assertNotIn("**", condensed)
        self.assertNotIn("《", condensed)
        self.assertLessEqual(len(condensed), 70)
        self.assertTrue(condensed.endswith("。"), condensed)
        self.assertEqual(intros.condense_zh("简短的一句话。", limit=70), "简短的一句话。")

    def test_local_ollama_model_uses_the_exact_installed_tag(self):
        mac_tags = ["qwen3.5:9b-mlx-32k", "qwen3.5:4b-mlx-128k", "qwen3.5:4b-mlx-32k", "qwen3.5:4b-mlx"]
        self.assertEqual(intros._pick_local_ollama_model(mac_tags), "qwen3.5:4b-mlx-32k")
        self.assertEqual(intros._pick_local_ollama_model(["qwen3.5:4b-mlx-32k", "qwen3.5:4b"]), "qwen3.5:4b")
        self.assertEqual(intros._pick_local_ollama_model(["qwen3.5:9b-mlx", "gemma4:12b-mlx"]), "")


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
        state.mkdir(exist_ok=True)
        with mock.patch.object(intros, "discover_local_ollama_fallback", return_value=None):
            missing = intros.auto_fill_intros(self.root, self.projects)
        self.assertFalse(missing["enabled"])
        self.assertEqual(missing["remaining"], 2)
        self.assertEqual(missing["disabledReason"], "config-missing")
        (state / "intro-config.json").write_text(json.dumps({"enabled": False}), encoding="utf-8")
        self.assertIsNone(intros.auto_intro_settings(self.root))
        with mock.patch.object(intros, "generate_intros", side_effect=AssertionError("disabled")):
            disabled = intros.auto_fill_intros(self.root, self.projects)
        self.assertFalse(disabled["enabled"])
        self.assertEqual(disabled["remaining"], 2)
        self.assertEqual(disabled["disabledReason"], "config-disabled")
        (state / "intro-config.json").write_text(json.dumps({"enabled": True, "apiKey": "test-key", "maxPerRun": 1}), encoding="utf-8")
        with mock.patch.object(intros, "discover_local_ollama_fallback", return_value=None):
            settings = intros.auto_intro_settings(self.root)
        self.assertIsNotNone(settings)
        with mock.patch.object(intros, "generate_intros", return_value={"ok": True, "generated": 1, "remaining": 1, "failed": [], "total": 1}) as mocked:
            with mock.patch.object(intros, "discover_local_ollama_fallback", return_value=None):
                summary = intros.auto_fill_intros(self.root, self.projects)
        self.assertTrue(summary["enabled"])
        self.assertEqual(mocked.call_args.kwargs["limit"], 1)
        self.assertTrue(mocked.call_args.kwargs["refresh_stale"])
        self.assertEqual(mocked.call_args.kwargs["max_age_days"], 90)

    def test_disabled_auto_fill_is_visible_in_sync_result_instead_of_silent_zero(self):
        (self.root / ".state").mkdir()
        result = {"warnings": []}
        log = logging.getLogger("trending_daily.tests.disabled-intros")
        log.addHandler(logging.NullHandler())
        log.propagate = False
        with mock.patch.object(intros, "discover_local_ollama_fallback", return_value=None):
            changed = sync_mod._auto_enrich_intros(self.root, self.projects, result, log)
        self.assertFalse(changed)
        self.assertEqual(result["intros"]["enabled"], False)
        self.assertEqual(result["intros"]["remaining"], 2)
        self.assertEqual(result["intros"]["reason"], "config-missing")
        self.assertEqual(len(result["warnings"]), 1)
        self.assertIn("2 个项目缺中文介绍", result["warnings"][0])

    def test_missing_api_key_is_reported_per_project(self):
        with mock.patch.object(intros, "load_project_source", side_effect=self._fake_source), \
             mock.patch.dict(intros.os.environ, {"INTRO_API_KEY": "", "OPENAI_API_KEY": "", "VOLCENGINE_API_KEY": ""}, clear=False):
            summary = intros.generate_intros(self.root, settings={"baseUrl": "http://127.0.0.1:9", "model": "x"}, workers=1, cache_dir=self.tmp / "cache")
        self.assertFalse(summary["ok"])
        self.assertEqual(summary["generated"], 0)
        self.assertEqual(len(summary["failed"]), 2)
        self.assertIn("缺少模型 API Key", summary["failed"][0]["error"])

    def _quota_http_error(self, code: str = "AccountQuotaExceeded") -> urllib.error.HTTPError:
        if "RateLimit" in code:
            message = "Requests are too frequent. Please reduce your request frequency, wait a short moment, and retry your request."
        else:
            message = (
                "You have exceeded the monthly usage quota. It will reset at 2027-01-01 23:59:59 +0800 CST. "
                "We recommend upgrading your plan for more quota, or waiting for the reset."
            )
        detail = json.dumps({"error": {"code": code, "message": message}}).encode("utf-8")
        return urllib.error.HTTPError("https://primary.invalid/v1/chat/completions", 429, "Too Many Requests", {}, io.BytesIO(detail))

    def test_quota_error_parks_primary_and_uses_local_fallback(self):
        called_urls = []

        class FakeResponse:
            def __init__(self, payload):
                self._body = json.dumps(payload, ensure_ascii=False).encode("utf-8")

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def read(self):
                return self._body

        def fake_urlopen(request, timeout=None):
            called_urls.append(request.full_url)
            if "primary.invalid" in request.full_url:
                raise self._quota_http_error()
            return FakeResponse({"choices": [{"message": {"content": "这是一个把笔记整理成网页的小工具，适合不熟悉编程的人使用。"}}]})

        settings = {
            "baseUrl": "https://primary.invalid/v1",
            "model": "stub-primary",
            "apiKey": "primary-test-key",
            "fallbacks": [
                {"name": "local", "baseUrl": "http://127.0.0.1:11434/v1", "model": "qwen3.5:4b", "apiKey": "ollama"},
            ],
        }
        with mock.patch.object(intros, "load_project_source", side_effect=self._fake_source), \
             mock.patch.object(intros.urllib.request, "urlopen", side_effect=fake_urlopen):
            summary = intros.generate_intros(self.root, settings=settings, workers=1, cache_dir=self.tmp / "cache")
        self.assertTrue(summary["ok"], summary)
        self.assertEqual(summary["generated"], 2)
        self.assertEqual(summary["remaining"], 0)
        # The exhausted primary is tried once, then parked for the second project.
        self.assertEqual(len([url for url in called_urls if "primary.invalid" in url]), 1)
        self.assertEqual(len([url for url in called_urls if "127.0.0.1:11434" in url]), 2)
        doc = json.loads((self.root / "data" / "projects" / "intros.json").read_text(encoding="utf-8"))
        self.assertEqual({entry["model"] for entry in doc["projects"].values()}, {"qwen3.5:4b"})
        self.assertIn("笔记", doc["projects"]["demo/app"]["zh"])
        state = json.loads((self.root / ".state" / "intro-provider-state.json").read_text(encoding="utf-8"))
        parked = [item for key, item in state["providers"].items() if key.startswith("primary:stub-primary@primary.invalid")]
        self.assertEqual(len(parked), 1)
        self.assertEqual(parked[0]["code"], "AccountQuotaExceeded")
        expected = datetime(2027, 1, 1, 15, 59, 59, tzinfo=timezone.utc).timestamp() + 60.0
        self.assertAlmostEqual(parked[0]["blockedUntil"], expected, places=1)
        self.assertNotIn("primary-test-key", json.dumps(state))

    def test_quota_error_without_fallback_parks_provider_without_retry_storm(self):
        calls = []

        def fake_urlopen(request, timeout=None):
            calls.append(request.full_url)
            raise self._quota_http_error()

        settings = {"baseUrl": "https://primary.invalid/v1", "model": "stub-primary", "apiKey": "primary-test-key"}
        with mock.patch.object(intros, "load_project_source", side_effect=self._fake_source), \
             mock.patch.object(intros.urllib.request, "urlopen", side_effect=fake_urlopen), \
             mock.patch.object(intros.time, "sleep", side_effect=AssertionError("quota failure must not back off and retry")):
            summary = intros.generate_intros(self.root, settings=settings, workers=1, cache_dir=self.tmp / "cache")
        self.assertFalse(summary["ok"])
        self.assertEqual(summary["generated"], 0)
        self.assertEqual(len(summary["failed"]), 2)
        self.assertEqual(len(calls), 1)
        self.assertIn("配额用尽", summary["failed"][0]["error"])
        self.assertIn("已暂停至", summary["failed"][1]["error"])

    def test_rate_limit_is_retried_and_not_parked(self):
        calls = []

        class FakeResponse:
            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def read(self):
                return json.dumps({"choices": [{"message": {"content": "这是一个帮助普通人整理笔记的小工具，打开就能用。"}}]}, ensure_ascii=False).encode("utf-8")

        def fake_urlopen(request, timeout=None):
            calls.append(request.full_url)
            if len(calls) == 1:
                raise self._quota_http_error(code="AccountRateLimitExceeded")
            return FakeResponse()

        settings = {"baseUrl": "https://primary.invalid/v1", "model": "stub-primary", "apiKey": "primary-test-key"}
        with mock.patch.object(intros, "load_project_source", side_effect=self._fake_source), \
             mock.patch.object(intros.urllib.request, "urlopen", side_effect=fake_urlopen), \
             mock.patch.object(intros.time, "sleep", return_value=None):
            summary = intros.generate_intros(self.root, settings=settings, workers=1, keys=["demo/cli"], cache_dir=self.tmp / "cache")
        self.assertTrue(summary["ok"], summary)
        self.assertEqual(summary["generated"], 1)
        self.assertEqual(len(calls), 2)
        self.assertFalse((self.root / ".state" / "intro-provider-state.json").exists())

    def _capturing_urlopen(self, payload_capturer, content):
        class FakeResponse:
            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def read(self):
                return json.dumps({"choices": [{"message": {"content": content}}]}, ensure_ascii=False).encode("utf-8")

        def fake_urlopen(request, timeout=None):
            payload_capturer.append(json.loads(request.data.decode("utf-8")))
            return FakeResponse()

        return fake_urlopen

    def test_extra_body_fields_are_merged_into_the_request_payload(self):
        captured = []
        settings = {
            "baseUrl": "https://primary.invalid/v1",
            "model": "qwen3.5:4b",
            "apiKey": "test-key",
            "disableThinking": False,
            "extraBody": {"reasoning_effort": "none"},
        }
        with mock.patch.object(intros, "load_project_source", side_effect=self._fake_source), \
             mock.patch.object(intros.urllib.request, "urlopen", side_effect=self._capturing_urlopen(captured, "这是一个帮助普通人整理笔记的小工具，打开就能用。")):
            summary = intros.generate_intros(self.root, settings=settings, workers=1, keys=["demo/cli"], cache_dir=self.tmp / "cache")
        self.assertTrue(summary["ok"], summary)
        payload = captured[0]
        self.assertEqual(payload["model"], "qwen3.5:4b")
        self.assertEqual(payload["reasoning_effort"], "none")
        self.assertNotIn("thinking", payload)

    def test_reasoning_only_reply_reports_the_missing_think_switch(self):
        class ReasoningResponse:
            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def read(self):
                return json.dumps({"choices": [{"message": {"content": "", "reasoning": "思考过程……"}}]}, ensure_ascii=False).encode("utf-8")

        settings = {"baseUrl": "https://primary.invalid/v1", "model": "think-model", "apiKey": "test-key"}
        with mock.patch.object(intros, "load_project_source", side_effect=self._fake_source), \
             mock.patch.object(intros.urllib.request, "urlopen", return_value=ReasoningResponse()), \
             mock.patch.object(intros.time, "sleep", return_value=None):
            summary = intros.generate_intros(self.root, settings=settings, workers=1, keys=["demo/cli"], cache_dir=self.tmp / "cache")
        self.assertFalse(summary["ok"])
        self.assertIn("extraBody", summary["failed"][0]["error"])
        self.assertIn("reasoning_effort", summary["failed"][0]["error"])


class DshBridgeSettingsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="trending-intros-bridge-"))
        self.root = self.tmp / "repo"
        self.state = self.root / ".state"
        self.state.mkdir(parents=True)
        self.projects = [{"key": "demo/app", "owner": "demo", "name": "app", "description": "A small test project."}]
        self.raw_config = {
            "enabled": True,
            "baseUrl": "https://ark.example.invalid/api/coding/v3",
            "model": "old-cloud-model",
            "apiKey": "old-cloud-key",
            "fallbacks": [{"name": "local", "baseUrl": "http://127.0.0.1:11434/v1", "model": "qwen3.5:4b", "apiKey": "ollama"}],
        }
        (self.state / "intro-config.json").write_text(json.dumps(self.raw_config, ensure_ascii=False), encoding="utf-8")
        self.bridge_descriptor = {
            "schemaVersion": 1,
            "baseUrl": "http://127.0.0.1:18488/v1",
            "apiKey": "bridge-token-test",
            "provider": "workbuddy",
            "model": "deepseek-v4.1-flash",
        }
        (self.state / "intro-llm-bridge.json").write_text(json.dumps(self.bridge_descriptor), encoding="utf-8")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    class _Response:
        def __init__(self, payload):
            self.status = 200
            self._body = json.dumps(payload, ensure_ascii=False).encode("utf-8")

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def read(self):
            return self._body

    def test_running_dsh_active_model_is_preferred_over_separate_cloud_config(self):
        health = {"ok": True, "service": "dsh-github-trending-daily", "provider": "workbuddy", "model": "deepseek-v4.1-flash"}
        with mock.patch.object(intros.urllib.request, "urlopen", return_value=self._Response(health)) as opener:
            settings = intros.auto_intro_settings(self.root)
        self.assertIsNotNone(settings)
        self.assertEqual(settings["baseUrl"], "http://127.0.0.1:18488/v1")
        self.assertEqual(settings["apiKey"], "bridge-token-test")
        self.assertEqual(settings["model"], "workbuddy/deepseek-v4.1-flash")
        self.assertFalse(settings["disableThinking"])
        # The local fallback chain stays configured behind the bridge.
        self.assertEqual(settings["fallbacks"][0]["model"], "qwen3.5:4b")
        request = next(call.args[0] for call in opener.call_args_list if call.args[0].full_url.endswith("/v1/healthz"))
        self.assertEqual(request.full_url, "http://127.0.0.1:18488/v1/healthz")
        self.assertEqual(request.get_header("Authorization"), "Bearer bridge-token-test")

        # The health reply's live selection wins over a stale descriptor.
        health["model"] = "glm-5-3-flash-260828"
        with mock.patch.object(intros.urllib.request, "urlopen", return_value=self._Response(health)):
            settings = intros.auto_intro_settings(self.root)
        self.assertEqual(settings["model"], "workbuddy/glm-5-3-flash-260828")

    def test_live_dsh_bridge_auto_enables_and_discovers_the_local_ollama_tag(self):
        (self.state / "intro-config.json").unlink()
        health = {"ok": True, "service": "dsh-github-trending-daily", "provider": "workbuddy", "model": "deepseek-v4.1-flash"}

        def routed_urlopen(request, timeout=None):
            if request.full_url.endswith("/api/tags"):
                return self._Response({"models": [{"name": "qwen3.5:4b-mlx-128k"}, {"name": "qwen3.5:4b-mlx-32k"}]})
            return self._Response(health)

        with mock.patch.object(intros.urllib.request, "urlopen", side_effect=routed_urlopen):
            settings = intros.auto_intro_settings(self.root)
        self.assertIsNotNone(settings)
        self.assertTrue(settings["enabled"])
        self.assertEqual(settings["model"], "workbuddy/deepseek-v4.1-flash")
        self.assertEqual(settings["fallbacks"][0]["name"], "local-ollama")
        self.assertEqual(settings["fallbacks"][0]["model"], "qwen3.5:4b-mlx-32k")
        self.assertEqual(settings["fallbacks"][0]["extraBody"], {"reasoning_effort": "none"})
        with mock.patch.object(intros.urllib.request, "urlopen", side_effect=routed_urlopen), \
             mock.patch.object(intros, "generate_intros", return_value={"ok": True, "generated": 1, "remaining": 0, "failed": [], "total": 1}) as mocked:
            intros.auto_fill_intros(self.root, self.projects)
        self.assertEqual(mocked.call_args.kwargs["limit"], 20, "backlog up to 20 items is handled in one trigger")
        self.assertEqual(mocked.call_args.kwargs["workers"], 2)

    def test_explicit_local_disable_still_opts_out_when_bridge_is_available(self):
        (self.state / "intro-config.json").write_text(json.dumps({"enabled": False}), encoding="utf-8")
        with mock.patch.object(intros.urllib.request, "urlopen", side_effect=AssertionError("explicit opt-out must not call models")):
            self.assertIsNone(intros.auto_intro_settings(self.root))
            summary = intros.auto_fill_intros(self.root, self.projects)
        self.assertFalse(summary["enabled"])
        self.assertEqual(summary["disabledReason"], "config-disabled")
        self.assertEqual(summary["remaining"], 1)

    def test_local_only_fallback_remains_usable_without_bridge_or_cloud_key(self):
        (self.state / "intro-llm-bridge.json").unlink()
        raw = {
            "enabled": True,
            "fallbacks": [{"name": "local-only", "baseUrl": "http://127.0.0.1:11434/v1", "model": "qwen3.5:4b", "apiKey": "ollama"}],
        }
        (self.state / "intro-config.json").write_text(json.dumps(raw), encoding="utf-8")
        with mock.patch.object(intros, "discover_local_ollama_fallback", return_value=None):
            settings = intros.auto_intro_settings(self.root)
        self.assertIsNotNone(settings)
        self.assertEqual(settings["fallbacks"][0]["name"], "local-only")
        self.assertNotIn("apiKey", settings)

    def test_stale_or_unreachable_bridge_falls_back_to_configured_provider(self):
        with mock.patch.object(intros.urllib.request, "urlopen", side_effect=urllib.error.URLError("connection refused")):
            settings = intros.auto_intro_settings(self.root)
        self.assertIsNotNone(settings)
        self.assertEqual(settings["baseUrl"], "https://ark.example.invalid/api/coding/v3")
        self.assertEqual(settings["model"], "old-cloud-model")
        self.assertEqual(settings["apiKey"], "old-cloud-key")

    def test_non_loopback_bridge_descriptor_is_rejected_without_probing(self):
        self.bridge_descriptor["baseUrl"] = "http://192.168.1.20:18488/v1"
        (self.state / "intro-llm-bridge.json").write_text(json.dumps(self.bridge_descriptor), encoding="utf-8")
        def guarded_urlopen(request, timeout=None):
            if request.full_url.startswith("http://127.0.0.1:11434/"):
                return self._Response({"models": []})
            raise AssertionError("must not probe non-loopback bridge")

        with mock.patch.object(intros.urllib.request, "urlopen", side_effect=guarded_urlopen):
            settings = intros.auto_intro_settings(self.root)
        self.assertEqual(settings["model"], "old-cloud-model")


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
