"""Run the real startup hooks against an offline Discord HTTP stub."""
import os
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import PropertyMock, patch

ROOT = Path(__file__).resolve().parents[1]
os.chdir(ROOT)
sys.path.insert(0, str(ROOT))

import discord
from dotenv import dotenv_values

import bot
from services import review_bridge

PANELS = {
    "setup_robrun_price", "setup_rust_price", "setup_prices", "setup_statuses",
    "setup_server_stats", "disable_server_stats",
}


class CommandSyncTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.client = bot.MeersBot()
        await self.client.__aenter__()
        self.addAsyncCleanup(self.client.close)
        self.client._connection.application_id = 100
        self.global_commands = {}
        self.server_requests = []
        self.forbidden = False

        async def discord_request(route, *, json):
            if route.method == "PUT" and route.url.endswith("/applications/100/commands"):
                self.global_commands = {cmd["name"]: cmd for cmd in json}
                return [dict(cmd, id=str(i), application_id="100") for i, cmd in enumerate(json, 1)]
            self.assertEqual(route.method, "POST")
            self.assertTrue(route.url.endswith("/applications/100/guilds/42/commands"), route.url)
            self.assertFalse({"contexts", "dm_permission", "integration_types"} & json.keys())
            self.server_requests.append(json)
            if self.forbidden:
                raise discord.Forbidden(SimpleNamespace(status=403, reason="Forbidden"), "Missing Access")
            return dict(json, id="200", application_id="100", guild_id="42")

        http = patch.object(self.client.http, "request", side_effect=discord_request)
        http.start()
        self.addCleanup(http.stop)
        await self.client.setup_hook()

    async def ready(self, guild_ids, configured_id=""):
        me = SimpleNamespace(guild_permissions=discord.Permissions.all())
        guilds = [SimpleNamespace(id=i, me=me) for i in guild_ids]
        with patch.object(bot, "bot", self.client), \
             patch.object(bot, "DISCORD_GUILD_ID", configured_id), \
             patch.object(bot.MeersBot, "guilds", new_callable=PropertyMock, return_value=guilds):
            await bot.on_ready()

    async def test_single_server_and_reconnect(self):
        self.assertTrue(PANELS <= self.global_commands.keys())
        self.assertIn("setup_tickets", self.global_commands)
        await self.ready([42])
        await self.ready([42])
        self.assertCountEqual([c["name"] for c in self.server_requests], PANELS)
        for command in self.server_requests:
            name = command["name"]
            self.assertEqual(self.global_commands[name]["contexts"], [0])
            self.assertEqual(command["options"], self.global_commands[name]["options"])
            self.assertIs(self.client.tree.get_command(name, guild=discord.Object(id=42)),
                          self.client.tree.get_command(name))
        options = self.global_commands["setup_server_stats"]["options"]
        self.assertEqual([opt["name"] for opt in options], ["members", "online", "voice", "date"])
        self.assertTrue(all(opt["required"] and opt["channel_types"] == [2] for opt in options))

    async def test_explicit_server(self):
        await self.ready([99, 42], "42")
        self.assertCountEqual([c["name"] for c in self.server_requests], PANELS)

    async def test_ambiguous_server(self):
        await self.ready([99, 42])
        self.assertFalse(self.server_requests)

    async def test_wrong_id_never_targets_another_server(self):
        with self.assertLogs(bot.log, level="WARNING"):
            await self.ready([42], "99")
        self.assertFalse(self.server_requests)

    async def test_missing_access_keeps_global_commands(self):
        self.forbidden = True
        with self.assertLogs(bot.log, level="ERROR") as errors:
            await self.ready([42])
        self.assertIn("applications.commands", errors.output[0])
        self.assertEqual(len(self.server_requests), 1)
        self.assertTrue(PANELS <= self.global_commands.keys())

    async def test_optional_review_bridge(self):
        with patch.dict(os.environ, dotenv_values(ROOT / "bot.env.example")):
            self.assertFalse(review_bridge.enabled())
            os.environ["MEERS_SITE_URL"] = "https://example.org"
            reviews = self.client.get_cog("Reviews")
            with self.assertLogs(level="ERROR"):
                await reviews.on_ready()
            self.assertFalse(reviews.sync_reviews.is_running())
            await self.ready([42])
            self.assertCountEqual([c["name"] for c in self.server_requests], PANELS)


if __name__ == "__main__":
    unittest.main()
