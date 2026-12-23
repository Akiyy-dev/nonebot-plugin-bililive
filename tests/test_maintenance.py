import asyncio
import sys
import tempfile
import unittest
from contextlib import ExitStack
from importlib import import_module
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import nonebot
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from packaging.requirements import Requirement
from tortoise import Tortoise
from tortoise.context import get_current_context

if sys.version_info >= (3, 11):
    import tomllib
else:
    import tomli as tomllib


class DummyDriver:
    config = {}

    def on_startup(self, func, priority: int = 0):
        return func

    def on_shutdown(self, func, priority: int = 0):
        return func


fake_apscheduler = ModuleType("nonebot_plugin_apscheduler")
fake_localstore = ModuleType("nonebot_plugin_localstore")


class DummyScheduler:
    running = True

    def scheduled_job(self, *args, **kwargs):
        def decorator(func):
            return func

        return decorator

    def add_listener(self, *args, **kwargs):
        return None

    def add_job(self, *args, **kwargs):
        return None

    def get_job(self, *args, **kwargs):
        return None

    def remove_listener(self, *args, **kwargs):
        return None

    def remove_job(self, *args, **kwargs):
        return None


fake_apscheduler.scheduler = DummyScheduler()


def _get_plugin_data_dir() -> Path:
    return Path(tempfile.gettempdir()) / "nonebot_plugin_bililive"


fake_localstore.get_plugin_data_dir = _get_plugin_data_dir

nonebot.init(driver="~none", log_level="ERROR")


async def _load_plugin():
    # 与 NoneBot 异步加载一致，避免单元测试导入插件时下载、启动浏览器。
    return import_module("nonebot_plugin_bililive")


with patch("nonebot.get_driver", return_value=DummyDriver()), patch(
    "nonebot.get_plugin_config", side_effect=lambda cls: cls()
), patch("nonebot.require", return_value=None), patch.dict(
    sys.modules,
    {
        "nonebot_plugin_apscheduler": fake_apscheduler,
        "nonebot_plugin_localstore": fake_localstore,
    },
):
    plugin_entry = asyncio.run(_load_plugin())
    Config = import_module("nonebot_plugin_bililive.config").Config
    core_version = import_module("nonebot_plugin_bililive.version")
    db_module = import_module("nonebot_plugin_bililive.database.db")
    web_dynamic = import_module("nonebot_plugin_bililive.libs.dynamic.web")
    browser_module = import_module("nonebot_plugin_bililive.utils.browser")
    dynamic_pusher_module = import_module(
        "nonebot_plugin_bililive.plugins.pusher.dynamic_pusher"
    )
    DB = db_module.DB
    models = import_module("nonebot_plugin_bililive.database.models")
    Group = models.Group
    get_path = import_module("nonebot_plugin_bililive.utils").get_path


class ConfigTests(unittest.TestCase):
    def test_negative_intervals_fall_back_to_defaults(self):
        config = Config(
            bililive_interval=-1,
            bililive_live_interval=-1,
            bililive_dynamic_interval=-1,
        )

        self.assertEqual(config.bililive_interval, 10)
        self.assertEqual(config.bililive_live_interval, 10)
        self.assertEqual(config.bililive_dynamic_interval, 0)

    def test_non_mobile_screenshot_style_is_normalized(self):
        config = Config(bililive_screenshot_style="pc")

        self.assertEqual(config.bililive_screenshot_style, "mobile")

    def test_legacy_haruka_config_names_are_still_supported(self):
        config = Config(
            **{
                "haruka_interval": -1,
                "haruka_live_interval": 12,
                "haruka_command_prefix": "hb",
            }
        )

        self.assertEqual(config.bililive_interval, 10)
        self.assertEqual(config.bililive_live_interval, 12)
        self.assertEqual(config.bililive_command_prefix, "hb")

    def test_chromium_endpoint_is_trimmed(self):
        config = Config(bililive_chromium_endpoint="  http://127.0.0.1:9222  ")

        self.assertEqual(config.bililive_chromium_endpoint, "http://127.0.0.1:9222")

    def test_legacy_haruka_chromium_endpoint_is_migrated(self):
        config = Config(**{"haruka_chromium_endpoint": "http://127.0.0.1:9333"})

        self.assertEqual(config.bililive_chromium_endpoint, "http://127.0.0.1:9333")


class PluginEntryTests(unittest.TestCase):
    def test_plugin_entry_exposes_plugin_metadata(self):
        self.assertEqual(
            plugin_entry.__plugin_meta__.homepage,
            "https://github.com/Akiyy-dev/nonebot-plugin-bililive",
        )
        self.assertEqual(plugin_entry.__plugin_meta__.config, Config)
        self.assertEqual(plugin_entry.__plugin_meta__.extra["author"], "Akiyy_Lab")
        self.assertEqual(plugin_entry.__version__, core_version.__version__)

    def test_default_data_dir_uses_localstore(self):
        expected = _get_plugin_data_dir() / "data.sqlite3"

        self.assertEqual(Path(get_path("data.sqlite3")), expected)

    def test_pyproject_uses_direct_plugin_entrypoint(self):
        with Path("pyproject.toml").open("rb") as file:
            pyproject = tomllib.load(file)
        project = pyproject["project"]
        self.assertEqual(
            project["entry-points"]["nonebot.plugin"]["nonebot-plugin-bililive"],
            "nonebot_plugin_bililive",
        )
        self.assertEqual(
            project["scripts"]["bililive"], "nonebot_plugin_bililive.__main__:main"
        )
        self.assertEqual(
            pyproject["tool"]["pdm"]["build"]["includes"], ["nonebot_plugin_bililive"]
        )
        for dependency in map(Requirement, project["dependencies"]):
            self.assertNotEqual(dependency.name, "bilireq")
            if dependency.name == "nonebot2":
                self.assertNotIn("fastapi", dependency.extras)


class BrowserHelperTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        browser_module._browser = None
        browser_module._cdp_browser = None
        browser_module._browser_lock = None
        browser_module._browser_lock_loop = None

    def test_browser_keeps_space_referer_but_sets_its_own_origin(self):
        headers = browser_module.get_dynamic_api_headers(477332594)

        self.assertEqual(
            headers["referer"],
            "https://space.bilibili.com/477332594/dynamic",
        )
        self.assertNotIn("origin", {key.lower() for key in headers})
        self.assertIn("application/json", headers["accept"])

    async def test_init_browser_prefers_external_chromium_when_configured(self):
        cdp_context = object()
        with (
            patch.object(
                browser_module.plugin_config,
                "bililive_chromium_endpoint",
                "http://127.0.0.1:9222",
            ),
            patch.object(
                browser_module,
                "init_browser_cdp",
                new=AsyncMock(return_value=cdp_context),
            ) as init_browser_cdp,
            patch.object(
                browser_module,
                "init_browser_playwright",
                new=AsyncMock(),
            ) as init_browser_playwright,
        ):
            context = await browser_module.init_browser()

        self.assertIs(context, cdp_context)
        init_browser_cdp.assert_awaited_once_with("http://127.0.0.1:9222")
        init_browser_playwright.assert_not_awaited()

    async def test_init_browser_falls_back_to_playwright_when_cdp_fails(self):
        playwright_context = object()
        with (
            patch.object(
                browser_module.plugin_config,
                "bililive_chromium_endpoint",
                "http://127.0.0.1:9222",
            ),
            patch.object(
                browser_module,
                "init_browser_cdp",
                new=AsyncMock(side_effect=RuntimeError("connect failed")),
            ),
            patch.object(
                browser_module,
                "init_browser_playwright",
                new=AsyncMock(return_value=playwright_context),
            ) as init_browser_playwright,
        ):
            context = await browser_module.init_browser()

        self.assertIs(context, playwright_context)
        init_browser_playwright.assert_awaited_once()

    async def test_get_browser_reinits_when_stale(self):
        dead_context = MagicMock()
        fresh_context = object()
        browser_module._browser = dead_context
        browser_module._cdp_browser = None

        with (
            patch.object(browser_module, "_is_browser_healthy", return_value=False),
            patch.object(
                browser_module, "_reset_browser", new=AsyncMock()
            ) as reset_browser,
            patch.object(
                browser_module, "init_browser", new=AsyncMock(return_value=fresh_context)
            ) as init_browser,
        ):
            context = await browser_module.get_browser()

        self.assertIs(context, fresh_context)
        reset_browser.assert_awaited_once()
        init_browser.assert_awaited_once()
        browser_module._browser = None
        browser_module._cdp_browser = None
        browser_module._browser_lock = None
        browser_module._browser_lock_loop = None

    async def test_get_user_dynamics_payload_retries_after_target_closed(self):
        page = AsyncMock()
        page.evaluate = AsyncMock(return_value={"code": 0, "data": {"items": []}})
        calls = {"count": 0}
        context = SimpleNamespace()

        async def flaky_new_page():
            calls["count"] += 1
            if calls["count"] == 1:
                raise browser_module.TargetClosedError(
                    "BrowserContext.new_page: Target page, context or browser "
                    "has been closed"
                )
            return page

        context.new_page = flaky_new_page

        with (
            patch.object(
                browser_module,
                "get_browser",
                new=AsyncMock(return_value=context),
            ),
            patch.object(
                browser_module, "_reset_browser", new=AsyncMock()
            ) as reset_browser,
        ):
            payload = await browser_module.get_user_dynamics_payload_in_browser(477332594)

        self.assertEqual(payload, {"code": 0, "data": {"items": []}})
        reset_browser.assert_awaited_once()
        self.assertEqual(calls["count"], 2)


class DynamicSchedulerTests(unittest.TestCase):
    def test_default_scheduler_stops_without_interrupting_database_shutdown(self):
        scheduler = AsyncIOScheduler()
        pusher = dynamic_pusher_module
        scheduler.add_listener(pusher.dynamic_lisener, pusher._dynamic_listener_events)
        scheduler.add_job(pusher.dy_sched, id="dynamic_sched")
        with (
            patch.object(pusher, "scheduler", scheduler),
            patch.object(pusher, "_dynamic_scheduler_stopping", False),
        ):
            pusher._stop_dynamic_scheduler()
        self.assertIsNone(scheduler.get_job("dynamic_sched"))


class DynamicPusherFallbackTests(unittest.IsolatedAsyncioTestCase):
    async def test_get_user_dynamics_with_web_fallback_on_target_closed(self):
        web_items = [web_dynamic.WebDynamicItem(1, "DYNAMIC_TYPE_WORD", "tester")]

        with (
            patch.object(
                dynamic_pusher_module,
                "get_user_dynamics_payload_in_browser",
                new=AsyncMock(
                    side_effect=dynamic_pusher_module.TargetClosedError(
                        "BrowserContext.new_page: browser has been closed"
                    )
                ),
            ),
            patch.object(
                dynamic_pusher_module,
                "get_bilibili_cookies",
                new=AsyncMock(return_value={"SESSDATA": "test"}),
            ),
            patch.object(
                dynamic_pusher_module,
                "get_user_dynamics_web",
                new=AsyncMock(return_value=web_items),
            ) as get_user_dynamics_web,
        ):
            dynamics, use_web_fallback = (
                await dynamic_pusher_module.get_user_dynamics_with_web_fallback(
                    477332594
                )
            )

        self.assertEqual(dynamics, web_items)
        self.assertTrue(use_web_fallback)
        get_user_dynamics_web.assert_awaited_once()


class WebDynamicTests(unittest.TestCase):
    def test_null_feed_and_malformed_entries_do_not_interrupt_polling(self):
        self.assertEqual(
            web_dynamic.parse_web_dynamic_payload({"code": 0, "data": None}), []
        )
        items = [
            None,
            {"id_str": "1", "modules": ["bad"]},
            {"id_str": "2", "modules": {"module_author": "bad"}},
            {
                "id_str": "4",
                "type": [],
                "modules": {"module_author": {"name": "tester", "pub_ts": 1710000001}},
            },
            {
                "id_str": "3",
                "type": "DYNAMIC_TYPE_WORD",
                "modules": {"module_author": {"name": "tester", "pub_ts": 1710000001}},
            },
        ]
        parsed = web_dynamic.parse_web_dynamic_payload(
            {"code": 0, "data": {"items": items}}
        )
        self.assertEqual([item.dynamic_id for item in parsed], [3])

    def test_non_object_response_can_trigger_fallback(self):
        with self.assertRaises(web_dynamic.WebDynamicError):
            web_dynamic.parse_web_dynamic_payload([])

    def test_parse_web_dynamic_items_extracts_required_fields(self):
        payload = {
            "data": {
                "items": [
                    {
                        "id_str": "1190297023030493193",
                        "type": "DYNAMIC_TYPE_DRAW",
                        "modules": {
                            "module_author": {
                                "name": "玻啵莉Polly",
                                "pub_ts": "1710000000",
                            },
                        },
                    }
                ]
            }
        }

        items = web_dynamic.parse_web_dynamic_items(payload)

        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].dynamic_id, 1190297023030493193)
        self.assertEqual(items[0].dynamic_type, "DYNAMIC_TYPE_DRAW")
        self.assertEqual(items[0].author_name, "玻啵莉Polly")
        self.assertEqual(items[0].pub_ts, 1710000000)

    def test_parse_web_dynamic_items_skips_invalid_items(self):
        payload = {
            "data": {
                "items": [
                    {"id_str": "bad", "type": "DYNAMIC_TYPE_DRAW", "modules": {}},
                    {
                        "id_str": "1190297023030493193",
                        "type": "DYNAMIC_TYPE_DRAW",
                        "modules": {"module_author": {}},
                    },
                ]
            }
        }

        self.assertEqual(web_dynamic.parse_web_dynamic_items(payload), [])

    def test_parse_web_dynamic_payload_raises_for_error_code(self):
        payload = {
            "code": -412,
            "message": "request was banned",
            "data": None,
        }

        with self.assertRaises(web_dynamic.WebDynamicError) as context:
            web_dynamic.parse_web_dynamic_payload(payload)

        self.assertEqual(context.exception.code, -412)


class DynamicSubscriptionTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        stack.enter_context(patch.object(db_module, "get_path", lambda name: root / name))
        # 让 Tortoise 按模块名加载测试驱动下导入的同一组模型。
        stack.enter_context(patch.dict(sys.modules, {models.__name__: models}))
        stack.enter_context(patch.dict(db_module.dynamic_offset, clear=True))
        lists = {key: {"list": [], "index": 0} for key in ("live", "dynamic")}
        stack.enter_context(patch.dict(db_module.uid_list, lists))
        self.clock = stack.enter_context(patch("time.time", return_value=1_710_000_000))
        self.feed = stack.enter_context(
            patch.object(dynamic_pusher_module, "get_user_dynamics_payload_in_browser")
        )
        self.screenshot = stack.enter_context(
            patch.object(
                dynamic_pusher_module,
                "get_dynamic_screenshot",
                return_value=(b"img", None),
            )
        )
        self.sent = []
        self.send_apis = []

        async def record(api, *, message, **target):
            self.send_apis.append(api)
            url = str(message).splitlines()[-1]
            self.sent.append((target.get("group_id", target.get("user_id")), url))

        bot = SimpleNamespace(call_api=record)
        stack.enter_context(patch.object(nonebot, "get_bots", return_value={"7": bot}))
        await DB.init()
        self.addAsyncCleanup(DB.close)
        # 在替换 sys.modules 前导入 ORM 上下文，确保调度器看到同一连接。
        self.assertIsNotNone(get_current_context())
        self.assertTrue(await DB.wait_until_ready(timeout=0))
        await self.subscribe(10)

    async def subscribe(self, target, kind="group"):
        return await DB.add_sub(
            uid="123",
            type=kind,
            type_id=target,
            bot_id=7,
            name="tester",
            live=True,
            dynamic=True,
            at=False,
        )

    async def poll(self, *posts):
        items = [
            {
                "id_str": str(post_id),
                "type": "DYNAMIC_TYPE_WORD",
                "modules": {"module_author": {"name": "tester", "pub_ts": timestamp}},
            }
            for post_id, timestamp in posts
        ]
        self.feed.return_value = {"code": 0, "data": {"items": items}}
        await dynamic_pusher_module.process_dynamic_uid(123)

    async def test_partial_first_page_does_not_turn_history_into_news(self):
        await self.poll()
        await self.poll((100, 1600000000))
        await self.poll((100, 1600000000), (102, 1700000000), (101, 1650000000))
        self.assertEqual(self.sent, [])
        self.screenshot.assert_not_awaited()
        self.assertEqual(db_module.dynamic_offset[123], 102)

    async def test_subscribing_during_risk_control_does_not_replay_the_backlog(self):
        push = dynamic_pusher_module
        with (
            patch.dict(push.dynamic_risk_control_until, clear=True),
            patch.object(push, "monotonic", side_effect=lambda: self.clock.return_value),
            patch.object(push, "get_bilibili_cookies", return_value={"test": "local"}),
            patch.object(
                push,
                "get_user_dynamics_web",
                side_effect=web_dynamic.WebDynamicError(-352, "test"),
            ),
        ):
            self.feed.return_value = {"code": -352, "message": "test", "data": None}
            await push.dy_sched()
            self.clock.return_value += 400
            await self.subscribe(20)
            await self.poll((101, 1710000200))
            self.assertEqual(self.sent, [])
            self.clock.return_value += 201
            await self.poll((100, 1700000000), (101, 1710000200), (102, 1710000600))
        self.assertCountEqual(
            self.sent,
            [
                (10, "https://t.bilibili.com/101"),
                (10, "https://t.bilibili.com/102"),
                (20, "https://t.bilibili.com/102"),
            ],
        )

    async def test_first_nonempty_poll_delivers_only_new_posts_once_in_order(self):
        await self.poll()
        self.clock.return_value += 10
        posts = [(104, 1710000002), (100, 1700000000), (103, 1710000001)]
        await self.poll(*posts)
        await self.poll(*posts)
        self.assertEqual(
            self.sent,
            [
                (10, "https://t.bilibili.com/103"),
                (10, "https://t.bilibili.com/104"),
            ],
        )

    async def test_old_offset_and_invalid_times_do_not_allow_history(self):
        await DB.set_dynamic_offset(123, 0)
        self.clock.return_value += 10
        await self.poll(
            (100, None), (101, "bad"), (102, 0), (103, 1710000000), (104, 1710000001)
        )
        self.assertEqual(self.sent, [(10, "https://t.bilibili.com/104")])
        self.screenshot.assert_awaited_once_with(104)

    async def test_new_subscriber_does_not_receive_another_groups_backlog(self):
        await self.poll((100, 1700000000))
        self.clock.return_value += 10
        await self.subscribe(20, "private")
        self.clock.return_value += 10
        await self.poll((101, 1710000005), (102, 1710000015))
        self.assertCountEqual(
            self.sent,
            [
                (10, "https://t.bilibili.com/101"),
                (10, "https://t.bilibili.com/102"),
                (20, "https://t.bilibili.com/102"),
            ],
        )

    async def test_reenable_only_changes_the_affected_group(self):
        await self.subscribe(20)
        self.clock.return_value += 2
        await self.poll((100, 1710000001))
        self.sent.clear()
        await DB.set_sub("dynamic", False, uid="123", type="group", type_id=20)
        self.clock.return_value += 8
        await DB.set_sub("dynamic", True, uid="123", type="group", type_id=20)
        self.assertEqual(db_module.dynamic_offset[123], 100)
        self.clock.return_value += 10
        await self.poll((100, 1710000001), (101, 1710000005), (102, 1710000015))
        self.assertCountEqual(
            self.sent,
            [
                (10, "https://t.bilibili.com/101"),
                (10, "https://t.bilibili.com/102"),
                (20, "https://t.bilibili.com/102"),
            ],
        )

    async def test_restart_restores_offset_but_skips_posts_from_downtime(self):
        await DB.set_dynamic_offset(123, 100)
        await DB.close()
        db_module.dynamic_offset.clear()
        self.clock.return_value += 10
        await DB.init()
        self.assertEqual(db_module.dynamic_offset[123], 100)
        self.clock.return_value += 10
        await self.poll((101, 1710000005), (102, 1710000015))
        self.assertEqual(self.sent, [(10, "https://t.bilibili.com/102")])

    async def test_malformed_cache_does_not_block_startup_or_replay_history(self):
        await DB.close()
        db_module.dynamic_offset.clear()
        DB.get_dynamic_offset_path().write_text("[]", encoding="utf-8")
        self.clock.return_value += 10
        await DB.init()
        self.clock.return_value += 10
        await self.poll((101, 1710000005), (102, 1710000015))
        self.assertEqual(self.sent, [(10, "https://t.bilibili.com/102")])

    async def test_set_sub_disabling_dynamic_updates_uid_list(self):
        await self.poll((100, 1700000000))
        updated = await DB.set_sub("dynamic", False, uid="123", type="group", type_id=10)
        self.assertTrue(updated)
        self.assertEqual(await DB.get_uid_list("dynamic"), [])
        self.assertEqual(await DB.get_uid_list("live"), [123])
        self.assertNotIn(123, db_module.dynamic_offset)

    async def test_set_sub_enabling_dynamic_resets_offset_for_last_subscriber(self):
        await self.poll((100, 1700000000))
        await DB.set_sub("dynamic", False, uid="123", type="group", type_id=10)
        self.clock.return_value += 10
        updated = await DB.set_sub("dynamic", True, uid="123", type="group", type_id=10)
        self.assertTrue(updated)
        self.assertEqual(await DB.get_uid_list("dynamic"), [123])
        self.assertEqual(db_module.dynamic_offset[123], -1)
        self.clock.return_value += 10
        await self.poll((101, 1710000005), (102, 1710000015))
        self.assertEqual(self.sent, [(10, "https://t.bilibili.com/102")])

    async def test_set_sub_enabling_dynamic_skips_reset_when_already_enabled(self):
        await self.poll((100, 1700000000))
        self.clock.return_value += 10
        updated = await DB.set_sub("dynamic", True, uid="123", type="group", type_id=10)
        self.assertTrue(updated)
        self.assertEqual(db_module.dynamic_offset[123], 100)
        await self.poll((101, 1710000005))
        self.assertEqual(self.sent, [(10, "https://t.bilibili.com/101")])

    async def test_invalid_timestamp_does_not_advance_past_a_corrected_post(self):
        self.clock.return_value += 10
        await self.poll((100, None), (101, 1600000000000))
        self.assertEqual(self.sent, [])
        await self.poll((100, 1710000005))
        self.assertEqual(self.sent, [(10, "https://t.bilibili.com/100")])

    async def test_reenabling_during_screenshot_cancels_the_pending_send(self):
        await self.poll((100, 1700000000))
        self.clock.return_value += 10

        async def reenable(post_id):
            await DB.set_sub("dynamic", False, uid="123", type="group", type_id=10)
            await DB.set_sub("dynamic", True, uid="123", type="group", type_id=10)
            return b"img", None

        self.screenshot.side_effect = reenable
        await self.poll((101, 1710000005))
        self.assertEqual(self.sent, [])

    async def test_reenabling_during_at_all_lookup_cancels_the_pending_send(self):
        target = {"uid": "123", "type": "group", "type_id": 10}
        await DB.set_sub("at", True, **target)
        self.clock.return_value += 10

        async def check_quota(*, group_id):
            self.assertEqual(group_id, 10)
            await DB.set_sub("dynamic", False, **target)
            await DB.set_sub("dynamic", True, **target)
            return {"can_at_all": True}

        bot = nonebot.get_bots()["7"]
        bot.get_group_at_all_remain = check_quota
        config = dynamic_pusher_module.plugin_config
        with patch.object(config, "bililive_dynamic_at", True):
            await self.poll((101, 1710000005))
        self.assertEqual(self.sent, [])
        self.clock.return_value += 10
        await self.poll((101, 1710000005), (102, 1710000015))
        self.assertEqual(self.sent, [(10, "https://t.bilibili.com/102")])

    async def test_refollow_before_fallback_bot_does_not_replay_pending_post(self):
        self.clock.return_value += 10

        async def fail_first_bot(*args, **kwargs):
            await DB.delete_sub(uid="123", type="group", type_id=10)
            await self.subscribe(10)
            raise RuntimeError("first bot disconnected")

        bots = {
            "8": SimpleNamespace(call_api=AsyncMock(side_effect=fail_first_bot)),
            "9": nonebot.get_bots()["7"],
        }
        with (
            patch.object(nonebot, "get_bots", return_value=bots),
            patch.object(nonebot.logger, "error"),
        ):
            await self.poll((101, 1710000005))
            bots.pop("8").call_api.assert_awaited_once()
            self.assertEqual(self.sent, [])
            self.clock.return_value += 10
            await self.poll((101, 1710000005), (102, 1710000015))
        self.assertEqual(self.sent, [(10, "https://t.bilibili.com/102")])

    async def test_concurrent_disable_enable_cannot_keep_the_old_start_time(self):
        await self.subscribe(20)
        self.clock.return_value += 10
        target = {"uid": "123", "type": "group", "type_id": 10}
        await asyncio.gather(
            DB.set_sub("dynamic", False, **target),
            DB.set_sub("dynamic", True, **target),
        )
        self.clock.return_value += 10
        await self.poll((101, 1710000005), (102, 1710000015))
        self.assertCountEqual(
            self.sent,
            [
                (20, "https://t.bilibili.com/101"),
                (10, "https://t.bilibili.com/102"),
                (20, "https://t.bilibili.com/102"),
            ],
        )

    async def test_overlapping_polls_do_not_replay_or_rewind_progress(self):
        self.clock.return_value += 10
        started = asyncio.Event()
        release = asyncio.Event()

        async def slow_first_shot(post_id):
            if not started.is_set():
                started.set()
                await release.wait()
            return b"img", None

        self.screenshot.side_effect = slow_first_shot
        first = asyncio.create_task(self.poll((101, 1710000005)))
        posts = [(101, 1710000005), (102, 1710000007)]
        try:
            await asyncio.wait_for(started.wait(), 3)
            await asyncio.wait_for(self.poll(*posts), 3)
        finally:
            release.set()
            await first
        await self.poll(*posts)
        self.assertEqual(
            self.sent,
            [(10, "https://t.bilibili.com/101"), (10, "https://t.bilibili.com/102")],
        )
        self.assertEqual(self.screenshot.await_count, 2)
        self.assertEqual(db_module.dynamic_offset[123], 102)

    async def test_cancelled_screenshot_does_not_block_a_later_poll(self):
        self.clock.return_value += 10
        self.screenshot.side_effect = [asyncio.CancelledError(), (b"img", None)]
        with self.assertRaises(asyncio.CancelledError):
            await self.poll((101, 1710000005))
        await self.poll((101, 1710000005))
        self.assertEqual(self.sent, [(10, "https://t.bilibili.com/101")])

    async def test_resume_after_partial_send_does_not_repeat_successful_delivery(self):
        await self.subscribe(20)
        self.clock.return_value += 10
        attempts = 0
        original_send = dynamic_pusher_module.safe_send

        async def interrupt_second_send(**kwargs):
            nonlocal attempts
            attempts += 1
            if attempts == 2:
                raise asyncio.CancelledError
            return await original_send(**kwargs)

        with patch.object(dynamic_pusher_module, "safe_send", interrupt_second_send):
            with self.assertRaises(asyncio.CancelledError):
                await self.poll((101, 1710000005))
        self.assertEqual(len(self.sent), 1)
        await self.poll((101, 1710000005), (102, 1710000006))
        self.assertCountEqual(
            self.sent,
            [
                (10, "https://t.bilibili.com/101"),
                (20, "https://t.bilibili.com/101"),
                (10, "https://t.bilibili.com/102"),
                (20, "https://t.bilibili.com/102"),
            ],
        )

    async def test_deleted_dynamic_does_not_block_a_newer_post(self):
        self.clock.return_value += 10
        self.screenshot.side_effect = [(None, "动态不存在"), (b"img", None)]
        await self.poll((101, 1710000005), (102, 1710000006))
        self.assertEqual(self.sent, [(10, "https://t.bilibili.com/102")])
        self.assertEqual(db_module.dynamic_offset[123], 102)

    async def test_transient_screenshot_failure_retries_in_order(self):
        self.clock.return_value += 10
        self.screenshot.side_effect = [(None, "截图超时"), (b"img", None), (b"img", None)]
        posts = [(101, 1710000005), (102, 1710000006)]
        await self.poll(*posts)
        self.assertEqual(self.sent, [])
        await self.poll(*posts)
        self.assertEqual(
            self.sent,
            [(10, "https://t.bilibili.com/101"), (10, "https://t.bilibili.com/102")],
        )

    async def test_follow_after_changing_settings_does_not_duplicate_subscription(self):
        await DB.set_sub("at", True, uid=123, type="group", type_id=10)
        self.assertFalse(await self.subscribe(10))
        self.clock.return_value += 10
        await self.poll((101, 1710000005))
        self.assertEqual(self.sent, [(10, "https://t.bilibili.com/101")])

    async def test_concurrent_follows_only_create_one_subscription(self):
        added = await asyncio.gather(*(self.subscribe(20) for _ in range(6)))
        self.assertEqual(added.count(True), 1)
        self.assertEqual(len(await DB.get_sub_list("group", 20)), 1)

    async def test_unfollow_then_immediate_refollow_starts_a_fresh_subscription(self):
        self.clock.return_value += 10
        results = await asyncio.gather(
            DB.delete_sub(uid="123", type="group", type_id=10), self.subscribe(10)
        )
        self.assertEqual(results, [True, True])
        self.clock.return_value += 10
        await self.poll((101, 1710000005), (102, 1710000015))
        self.assertEqual(self.sent, [(10, "https://t.bilibili.com/102")])

    async def test_duplicate_legacy_rows_are_sent_only_once_per_target(self):
        await models.Sub.create(
            uid=123, type="group", type_id=10, bot_id=7, live=False, dynamic=True, at=True
        )
        await DB.update_uid_list()
        await self.subscribe(10, "private")
        self.clock.return_value += 10
        await self.poll((101, 1710000005))
        self.assertCountEqual(self.send_apis, ["send_group_msg", "send_private_msg"])


class DBPermissionTests(unittest.IsolatedAsyncioTestCase):
    async def test_db_init_enables_global_fallback(self):
        with (
            patch.object(Tortoise, "init", new=AsyncMock()) as init_db,
            patch.object(
                Tortoise,
                "generate_schemas",
                new=AsyncMock(),
            ) as generate_schemas,
            patch.object(DB, "migrate", new=AsyncMock()) as migrate,
            patch.object(DB, "update_uid_list", new=AsyncMock()) as update_uid_list,
        ):
            await DB.init()

        if db_module._TORTOISE_V1:
            self.assertTrue(
                init_db.await_args.kwargs["_enable_global_fallback"]
            )
        else:
            self.assertNotIn(
                "_enable_global_fallback", init_db.await_args.kwargs
            )
        self.assertTrue(DB._ready)
        generate_schemas.assert_awaited_once()
        migrate.assert_awaited_once()
        update_uid_list.assert_awaited_once()

    async def test_wait_until_ready_returns_false_before_init(self):
        DB._ready = False

        ready = await DB.wait_until_ready(timeout=0)

        self.assertFalse(ready)

    async def test_dynamic_offsets_are_persisted_and_restored(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            offset_path = Path(tmpdir) / "dynamic_offset.json"
            db_module.dynamic_offset.clear()
            db_module.dynamic_offset[123] = 456

            with patch.object(db_module, "get_path", return_value=str(offset_path)):
                await DB.save_dynamic_offsets()

                db_module.dynamic_offset.clear()
                db_module.dynamic_offset[123] = -1
                db_module.dynamic_offset[789] = -1
                await DB.load_dynamic_offsets()

            self.assertEqual(db_module.dynamic_offset[123], 456)
            self.assertEqual(db_module.dynamic_offset[789], -1)

    async def test_set_permission_creates_group_when_missing(self):
        with (
            patch.object(DB, "get_group", new=AsyncMock(return_value=None)),
            patch.object(DB, "add_group", new=AsyncMock(return_value=True)) as add_group,
            patch.object(Group, "update", new=AsyncMock()) as update,
        ):
            changed = await DB.set_permission(123, True)

        self.assertTrue(changed)
        add_group.assert_awaited_once_with(id=123, admin=True)
        update.assert_not_awaited()

    async def test_set_permission_updates_existing_group_when_state_changes(self):
        group = SimpleNamespace(admin=False)
        with (
            patch.object(DB, "get_group", new=AsyncMock(return_value=group)),
            patch.object(Group, "update", new=AsyncMock()) as update,
        ):
            changed = await DB.set_permission(123, True)

        self.assertTrue(changed)
        update.assert_awaited_once_with({"id": 123}, admin=True)

    async def test_set_permission_is_noop_when_state_matches(self):
        group = SimpleNamespace(admin=False)
        with (
            patch.object(DB, "get_group", new=AsyncMock(return_value=group)),
            patch.object(Group, "update", new=AsyncMock()) as update,
        ):
            changed = await DB.set_permission(123, False)

        self.assertFalse(changed)
        update.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
