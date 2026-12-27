"""Offline checks for channel naming, live data sources, setup and permissions."""
import asyncio
import os
import sys
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

ROOT = Path(__file__).resolve().parents[1]
os.chdir(ROOT)
sys.path.insert(0, str(ROOT))

import discord
from cogs import server_stats as stats


class FakeVoiceChannel:
    def __init__(self, guild, channel_id, name, voice_ids=()):
        self.guild = guild
        self.id = channel_id
        self.name = name
        self.voice_states = dict.fromkeys(voice_ids)
        self.manage = True
        self.edits = []

    def permissions_for(self, who):
        return SimpleNamespace(manage_channels=self.manage, view_channel=True, connect=False)

    async def edit(self, *, name, reason):
        self.edits.append(name)
        self.name = name
        return self


class FakeGuild:
    def __init__(self, guild_id=42):
        self.id = guild_id
        self.member_count = 12816
        self.me = object()
        self.default_role = object()
        self.unavailable = False
        self.voice_channels = [FakeVoiceChannel(self, i, f"counter-{i}") for i in range(1, 5)]
        self.voice_channels.append(FakeVoiceChannel(self, 10, "chat", (100, 101)))
        self.stage_channels = [FakeVoiceChannel(self, 11, "stage", (101, 102))]

    def get_channel(self, channel_id):
        return next((c for c in self.voice_channels if c.id == channel_id), None)


def fake_interaction(guild):
    return SimpleNamespace(
        guild=guild, user=object(),
        response=SimpleNamespace(send_message=AsyncMock(), defer=AsyncMock()),
        followup=SimpleNamespace(send=AsyncMock()),
    )


async def main():
    assert stats.channel_names(members=12816, online=2549, voice=0,
                               date=datetime(2026, 12, 27)) == {
        "members": "│ 👤・members: 12,816",
        "online": "│ 🌐・online: 2,549",
        "voice": "│ 🔊・voice: 0",
        "date": "│ 📅・27/12/2026",
    }
    assert stats.number(None) == "—"

    guild = FakeGuild()
    bot = SimpleNamespace(
        fetch_guild=AsyncMock(return_value=SimpleNamespace(
            approximate_presence_count=2549, approximate_member_count=12800)),
        is_ready=lambda:True,
        get_guild=lambda guild_id: guild if guild_id == guild.id else None,
    )
    with patch.object(stats, "load_json", return_value={}), \
         patch.object(stats.discord, "VoiceChannel", FakeVoiceChannel), \
         patch.object(stats, "save_json") as save:
        cog = stats.ServerStats(bot)
        assert stats.voice_count(guild) == 3
        interaction = fake_interaction(guild)

        with patch.object(stats, "is_admin", return_value=False):
            await cog.setup_server_stats.callback(cog, interaction, *guild.voice_channels[:4])
        assert not save.called
        assert interaction.response.send_message.await_count == 1

        with patch.object(stats, "is_admin", return_value=True):
            interaction = fake_interaction(guild)
            duplicate = [guild.voice_channels[0]] * 4
            await cog.setup_server_stats.callback(cog, interaction, *duplicate)
            assert not save.called

            interaction = fake_interaction(guild)
            guild.voice_channels[0].manage = False
            await cog.setup_server_stats.callback(cog, interaction, *guild.voice_channels[:4])
            assert not save.called
            guild.voice_channels[0].manage = True

            interaction = fake_interaction(guild)
            await cog.setup_server_stats.callback(cog, interaction, *guild.voice_channels[:4])
            assert interaction.response.defer.await_count == 1
            assert interaction.followup.send.await_count == 1
            assert save.call_args.args[0] == stats.STATE_FILE
            assert cog.settings == {"42": {"members": 1, "online": 2, "voice": 3, "date": 4}}
            assert guild.voice_channels[0].name.endswith("12,816")
            assert guild.voice_channels[1].name.endswith("2,549")
            assert guild.voice_channels[2].name.endswith("3")
            assert bot.fetch_guild.call_args.kwargs["with_counts"] is True
            assert all(len(c.edits) == 1 for c in guild.voice_channels[:4])

            # Unchanged values cause no rename request.
            await cog.refresh_guild(guild, cog.settings["42"])
            assert all(len(c.edits) == 1 for c in guild.voice_channels[:4])
            bot.fetch_guild.return_value.approximate_presence_count = 2550
            await cog.refresh_guild(guild, cog.settings["42"])
            assert guild.voice_channels[1].name.endswith("2,550")
            assert len(guild.voice_channels[1].edits) == 2
            assert all(len(guild.voice_channels[i].edits) == 1 for i in (0, 2, 3))

            # An unavailable count is shown as unknown, not a misleading zero.
            bot.fetch_guild.return_value.approximate_presence_count = None
            await cog.refresh_guild(guild, cog.settings["42"])
            assert guild.voice_channels[1].name.endswith("—")

            interaction = fake_interaction(guild)
            await cog.disable_server_stats.callback(cog, interaction)
            assert cog.settings == {}
            assert all(guild.get_channel(i) is not None for i in range(1, 5))

    print("Server stats: naming, counts, permissions, setup, updates and disabling OK")


if __name__ == "__main__":
    asyncio.run(main())
