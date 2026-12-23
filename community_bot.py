from __future__ import annotations

import asyncio
import json
import os
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import discord
from discord import app_commands
from discord.ext import commands
from dotenv import load_dotenv

from recruiter_bot import (
    ConfigurationError as RecruiterConfigurationError,
    DatabaseError as RecruiterDatabaseError,
    RecruiterBot,
    load_config as load_recruiter_config,
)


BASE_DIR = Path(__file__).resolve().parent
CONFIG_PATH = BASE_DIR / "config.json"
DB_PATH = BASE_DIR / "onboarding.db"

LANGS = ("en", "uk", "ru", "pl")
RULE_KEYS = ("1k0", "5k0", "5k15", "none")

QUEUE_HEADER = "5k 15pt — 3v3 / 4v4"
QUEUE_JOIN_LABEL = "JOIN"
QUEUE_LEAVE_LABEL = "LEAVE"
QUEUE_RESET_LABEL = "NEW GAME / RESET"

LANGUAGE_PROMPT = (
    "Choose your language\n"
    "Оберіть мову\n"
    "Выберите язык\n"
    "Wybierz język"
)

TEXT = {
    "en": {
        "beginner_q": "Are you a beginner in Cossacks 3?",
        "yes": "Yes, I'm a beginner",
        "no": "No, I already know how to play",
        "rules_q": "Which ruleset do you usually play?",
        "role_error": "I could not assign the required role. Please contact an administrator.",
        "wrong_server": "This onboarding panel is not available here.",
        "done": "Done.",
    },
    "uk": {
        "beginner_q": "Ти початківець у Cossacks 3?",
        "yes": "Так, я початківець",
        "no": "Ні, я вже вмію грати",
        "rules_q": "За якими правилами ти зазвичай граєш?",
        "role_error": "Не вдалося видати потрібну роль. Звернися до адміністратора.",
        "wrong_server": "Ця панель онбордингу тут недоступна.",
        "done": "Готово.",
    },
    "ru": {
        "beginner_q": "Ты новичок в Cossacks 3?",
        "yes": "Да, я новичок",
        "no": "Нет, я уже умею играть",
        "rules_q": "По каким правилам ты обычно играешь?",
        "role_error": "Не удалось выдать нужную роль. Обратись к администратору.",
        "wrong_server": "Эта панель онбординга здесь недоступна.",
        "done": "Готово.",
    },
    "pl": {
        "beginner_q": "Czy jesteś początkującym graczem w Cossacks 3?",
        "yes": "Tak, jestem początkujący",
        "no": "Nie, umiem już grać",
        "rules_q": "Na jakich zasadach najczęściej grasz?",
        "role_error": "Nie udało się nadać wymaganej roli. Skontaktuj się z administratorem.",
        "wrong_server": "Ten panel onboardingu nie jest dostępny tutaj.",
        "done": "Gotowe.",
    },
}

RULE_BUTTON_LABELS = {
    "en": {
        "1k0": "1k 0pt",
        "5k0": "5k 0pt",
        "5k15": "5k 15pt",
        "none": "None of these",
    },
    "uk": {
        "1k0": "1k 0pt",
        "5k0": "5k 0pt",
        "5k15": "5k 15pt",
        "none": "Жодне з них",
    },
    "ru": {
        "1k0": "1k 0pt",
        "5k0": "5k 0pt",
        "5k15": "5k 15pt",
        "none": "Ни одно из них",
    },
    "pl": {
        "1k0": "1k 0pt",
        "5k0": "5k 0pt",
        "5k15": "5k 15pt",
        "none": "Żadne z nich",
    },
}


def load_config() -> dict[str, Any]:
    return json.loads(CONFIG_PATH.read_text(encoding="utf-8"))


class StateDB:
    """Local log only. It has no connection to the Hussars ranking database."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._init()

    def connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self.path)

    def _init(self) -> None:
        with self.connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS onboarding_state (
                    user_id INTEGER PRIMARY KEY,
                    language TEXT,
                    level TEXT,
                    ruleset TEXT,
                    completed_at TEXT,
                    updated_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS game_queue (
                    user_id INTEGER PRIMARY KEY,
                    display_name TEXT NOT NULL,
                    joined_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS bot_state (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                )
                """
            )

    def save(
        self,
        user_id: int,
        language: str,
        level: str | None = None,
        ruleset: str | None = None,
        complete: bool = False,
    ) -> None:
        now = datetime.now(timezone.utc).isoformat()
        completed_at = now if complete else None
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO onboarding_state
                    (user_id, language, level, ruleset, completed_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(user_id) DO UPDATE SET
                    language = excluded.language,
                    level = excluded.level,
                    ruleset = excluded.ruleset,
                    completed_at = excluded.completed_at,
                    updated_at = excluded.updated_at
                """,
                (user_id, language, level, ruleset, completed_at, now),
            )

    def queue_members(self) -> list[dict[str, Any]]:
        with self.connect() as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                "SELECT user_id, display_name, joined_at FROM game_queue ORDER BY joined_at ASC"
            ).fetchall()
        return [dict(row) for row in rows]

    def queue_add(self, user_id: int, display_name: str) -> bool:
        now = datetime.now(timezone.utc).isoformat()
        with self.connect() as conn:
            cursor = conn.execute(
                "INSERT OR IGNORE INTO game_queue (user_id, display_name, joined_at) VALUES (?, ?, ?)",
                (user_id, display_name, now),
            )
            if cursor.rowcount == 0:
                conn.execute(
                    "UPDATE game_queue SET display_name = ? WHERE user_id = ?",
                    (display_name, user_id),
                )
                return False
        return True

    def queue_remove(self, user_id: int) -> bool:
        with self.connect() as conn:
            cursor = conn.execute(
                "DELETE FROM game_queue WHERE user_id = ?",
                (user_id,),
            )
            return cursor.rowcount > 0

    def queue_clear(self) -> None:
        with self.connect() as conn:
            conn.execute("DELETE FROM game_queue")

    def queue_consume(self) -> list[dict[str, Any]]:
        """Atomically return the current queue and clear it.

        Used when the real Cossacks room is created: the exact people who were
        waiting are remembered for the GAME-channel ping, while the next game
        can immediately start gathering from 0/8.
        """
        with self.connect() as conn:
            conn.row_factory = sqlite3.Row
            conn.execute("BEGIN IMMEDIATE")
            rows = conn.execute(
                "SELECT user_id, display_name, joined_at FROM game_queue ORDER BY joined_at ASC"
            ).fetchall()
            conn.execute("DELETE FROM game_queue")
        return [dict(row) for row in rows]

    def get_state(self, key: str, default: str = "") -> str:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT value FROM bot_state WHERE key = ?",
                (key,),
            ).fetchone()
        if row is None:
            return default
        return str(row[0])

    def set_state(self, key: str, value: str) -> None:
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO bot_state (key, value) VALUES (?, ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value
                """,
                (key, value),
            )

    def get_bool_state(self, key: str, default: bool = False) -> bool:
        raw = self.get_state(key, "1" if default else "0").strip().lower()
        return raw in {"1", "true", "yes", "on"}

    def set_bool_state(self, key: str, value: bool) -> None:
        self.set_state(key, "1" if value else "0")


class OnboardingBot(commands.Bot):
    def __init__(self, config: dict[str, Any]) -> None:
        # We do not use on_member_join or DMs, so privileged Member Intent is unnecessary.
        intents = discord.Intents.default()
        super().__init__(command_prefix="!", intents=intents)

        self.config = config
        self.guild_id = int(config["guild_id"])
        self.channel_id = int(config["onboarding_channel_id"])
        self.db = StateDB(DB_PATH)
        self._panel_checked = False

        queue_config = config.get("queue", {})
        self.queue_enabled = bool(queue_config.get("enabled", True))
        self.queue_channel_id = int(queue_config.get("channel_id", 0) or 0)
        self.pings_channel_id = int(queue_config.get("pings_channel_id", 0) or 0)
        self.queue_min_players = max(2, int(queue_config.get("min_players", 6)))
        self.queue_max_players = max(self.queue_min_players, int(queue_config.get("max_players", 8)))
        self.queue_rules_label = str(queue_config.get("rules_label", "5k 15pt")).strip() or "5k 15pt"
        self.queue_lock = asyncio.Lock()
        self._queue_panel_checked = False
        self._discord_loop: asyncio.AbstractEventLoop | None = None

    async def setup_hook(self) -> None:
        self._discord_loop = asyncio.get_running_loop()
        # Persistent views keep old buttons working after bot restart.
        self.add_view(LanguageView(self))
        for lang in LANGS:
            self.add_view(BeginnerView(self, lang))
            self.add_view(RulesView(self, lang))
        if self.queue_enabled:
            self.add_view(QueueView(self))

        guild = discord.Object(id=self.guild_id)
        self.tree.copy_global_to(guild=guild)
        await self.tree.sync(guild=guild)

    async def on_ready(self) -> None:
        print(f"[BOT] Zalogowano jako {self.user} (ID: {self.user.id if self.user else '?'})")
        print(f"[BOT] Kanal onboardingu: {self.channel_id}")
        print("[BOT] PW/DM sa wylaczone.")
        print("[BOT] Bot nie laczy sie z baza rankingu Hussars.")

        if not self._panel_checked:
            self._panel_checked = True
            await self.ensure_panel()

        if self.queue_enabled and not self._queue_panel_checked:
            self._queue_panel_checked = True
            await self.ensure_queue_panel()

    async def get_onboarding_channel(self) -> discord.TextChannel | None:
        channel = self.get_channel(self.channel_id)
        if channel is None:
            try:
                channel = await self.fetch_channel(self.channel_id)
            except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                return None

        if not isinstance(channel, discord.TextChannel):
            return None
        return channel

    async def ensure_panel(self) -> None:
        """Create one permanent public language panel if it does not already exist."""
        channel = await self.get_onboarding_channel()
        if channel is None:
            print("[PANEL ERROR] Nie znaleziono skonfigurowanego kanalu tekstowego.")
            return

        try:
            async for message in channel.history(limit=100):
                if (
                    self.user is not None
                    and message.author.id == self.user.id
                    and message.content.strip() == LANGUAGE_PROMPT.strip()
                ):
                    print(f"[PANEL] Istniejacy panel: message_id={message.id}")
                    return

            message = await channel.send(LANGUAGE_PROMPT, view=LanguageView(self))
            print(f"[PANEL] Utworzono panel: message_id={message.id}")
        except discord.Forbidden:
            print("[PANEL ERROR] Bot nie ma View Channel / Send Messages / Read Message History.")
        except discord.HTTPException as exc:
            print(f"[PANEL ERROR] Discord HTTP error: {exc}")

    async def get_text_channel(self, channel_id: int) -> discord.TextChannel | None:
        if not channel_id:
            return None
        channel = self.get_channel(channel_id)
        if channel is None:
            try:
                channel = await self.fetch_channel(channel_id)
            except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                return None
        if not isinstance(channel, discord.TextChannel):
            return None
        return channel

    async def get_queue_channel(self) -> discord.TextChannel | None:
        return await self.get_text_channel(self.queue_channel_id)

    async def get_pings_channel(self) -> discord.TextChannel | None:
        return await self.get_text_channel(self.pings_channel_id)

    def render_queue_message(self) -> str:
        members = self.db.queue_members()
        count = len(members)
        lines = [
            f"**{QUEUE_HEADER}**",
            f"**Players: {count}/{self.queue_max_players}**",
            "",
        ]

        if members:
            for index, member in enumerate(members, start=1):
                safe_name = discord.utils.escape_markdown(str(member["display_name"]))
                safe_name = discord.utils.escape_mentions(safe_name)
                lines.append(f"{index}. {safe_name}")
        else:
            lines.append("Nobody is waiting yet.")

        lines.append("")
        if count < self.queue_min_players:
            missing = self.queue_min_players - count
            lines.append(f"Need **{missing}** more for 3v3.")
        elif count < self.queue_max_players:
            missing = self.queue_max_players - count
            lines.append(f"✅ **3v3 ready.** Need **{missing}** more for 4v4.")
        else:
            lines.append("✅ **4v4 ready — full 8/8.**")

        lines.append("")
        lines.append("Click **JOIN** if you want to play the next game. Click **LEAVE** if you change your mind.")
        return "\n".join(lines)

    @staticmethod
    def queue_roster_signature(members: list[dict[str, Any]]) -> str:
        return ",".join(str(int(member["user_id"])) for member in members)

    async def maybe_ping_queue_threshold(self, count: int) -> None:
        if count not in {self.queue_min_players, self.queue_max_players}:
            return
        members = self.db.queue_members()
        signature = self.queue_roster_signature(members)
        state_key = f"queue_ping_signature_{count}"
        if self.db.get_state(state_key, "") == signature:
            return
        if await self.send_queue_ping(count):
            self.db.set_state(state_key, signature)

    async def ensure_queue_panel(self) -> None:
        channel = await self.get_queue_channel()
        if channel is None:
            print("[QUEUE ERROR] Nie znaleziono kanalu queue albo bot nie ma do niego dostepu.")
            return

        message: discord.Message | None = None
        saved_message_id = self.db.get_state("queue_message_id", "").strip()
        if saved_message_id.isdigit():
            try:
                message = await channel.fetch_message(int(saved_message_id))
            except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                message = None

        if message is None:
            try:
                async for candidate in channel.history(limit=100):
                    if (
                        self.user is not None
                        and candidate.author.id == self.user.id
                        and candidate.content.startswith(f"**{QUEUE_HEADER}**")
                    ):
                        message = candidate
                        break
            except (discord.Forbidden, discord.HTTPException):
                message = None

        try:
            if message is None:
                message = await channel.send(
                    self.render_queue_message(),
                    view=QueueView(self),
                    allowed_mentions=discord.AllowedMentions.none(),
                )
                print(f"[QUEUE] Utworzono panel: message_id={message.id}")
            else:
                await message.edit(
                    content=self.render_queue_message(),
                    view=QueueView(self),
                    allowed_mentions=discord.AllowedMentions.none(),
                )
                print(f"[QUEUE] Istniejacy panel: message_id={message.id}")
            self.db.set_state("queue_message_id", str(message.id))
        except discord.Forbidden:
            print("[QUEUE ERROR] Brak View Channel / Send Messages / Read Message History.")
        except discord.HTTPException as exc:
            print(f"[QUEUE ERROR] Discord HTTP error: {exc}")

    async def refresh_queue_panel(self) -> None:
        channel = await self.get_queue_channel()
        if channel is None:
            return
        message_id = self.db.get_state("queue_message_id", "").strip()
        if not message_id.isdigit():
            await self.ensure_queue_panel()
            return
        try:
            message = await channel.fetch_message(int(message_id))
            await message.edit(
                content=self.render_queue_message(),
                view=QueueView(self),
                allowed_mentions=discord.AllowedMentions.none(),
            )
        except discord.NotFound:
            self.db.set_state("queue_message_id", "")
            await self.ensure_queue_panel()
        except (discord.Forbidden, discord.HTTPException) as exc:
            print(f"[QUEUE ERROR] Nie udalo sie odswiezyc panelu: {exc}")

    async def send_queue_ping(self, player_count: int) -> bool:
        channel = await self.get_pings_channel()
        if channel is None:
            print("[QUEUE PING ERROR] Nie znaleziono kanalu pings albo bot nie ma do niego dostepu.")
            return False

        members = self.db.queue_members()
        mentions = " ".join(f"<@{int(member['user_id'])}>" for member in members)
        if player_count >= self.queue_max_players:
            title = f"🔔 **4v4 READY — {self.queue_rules_label}**"
            text = "Full squad: **8/8**. Join the game."
        else:
            title = f"🔔 **3v3 READY — {self.queue_rules_label}**"
            text = "We have **6 players**. Join the game. If we reach 8/8, you will get one more ping."

        try:
            await channel.send(
                f"{title}\n{mentions}\n{text}",
                allowed_mentions=discord.AllowedMentions(
                    everyone=False,
                    users=True,
                    roles=False,
                    replied_user=False,
                ),
            )
            print(f"[QUEUE PING] Wyslano prog {player_count}/{self.queue_max_players}.")
            return True
        except (discord.Forbidden, discord.HTTPException) as exc:
            print(f"[QUEUE PING ERROR] {exc}")
            return False

    async def _ack_queue_interaction_by_editing_panel(
        self,
        interaction: discord.Interaction,
    ) -> None:
        """Acknowledge a queue button without creating an ephemeral reply.

        Discord requires every component interaction to be acknowledged. Editing the
        queue panel itself satisfies that requirement and keeps #queue completely
        clean: no "Joined", "Left the queue" or similar personal messages.
        """
        if interaction.message is not None:
            self.db.set_state("queue_message_id", str(interaction.message.id))

        await interaction.response.edit_message(
            content=self.render_queue_message(),
            view=QueueView(self),
            allowed_mentions=discord.AllowedMentions.none(),
        )

    async def queue_join(self, interaction: discord.Interaction) -> None:
        if not self.is_valid_interaction(interaction):
            await interaction.response.send_message("Wrong server.", ephemeral=True)
            return

        async with self.queue_lock:
            members_before = self.db.queue_members()
            if any(int(member["user_id"]) == interaction.user.id for member in members_before):
                await self._ack_queue_interaction_by_editing_panel(interaction)
                return
            if len(members_before) >= self.queue_max_players:
                await self._ack_queue_interaction_by_editing_panel(interaction)
                return

            display_name = getattr(interaction.user, "display_name", interaction.user.name)
            self.db.queue_add(interaction.user.id, str(display_name))
            count = len(self.db.queue_members())

            # No private/ephemeral "Joined" message. The single queue panel is the
            # only visible UI and is updated as the interaction response.
            await self._ack_queue_interaction_by_editing_panel(interaction)
            await self.maybe_ping_queue_threshold(count)

    async def queue_leave(self, interaction: discord.Interaction) -> None:
        if not self.is_valid_interaction(interaction):
            await interaction.response.send_message("Wrong server.", ephemeral=True)
            return

        async with self.queue_lock:
            removed = self.db.queue_remove(interaction.user.id)
            count = len(self.db.queue_members())

            # Clicking LEAVE while not queued is intentionally a silent no-op.
            # This still acknowledges the Discord interaction by refreshing the panel.
            await self._ack_queue_interaction_by_editing_panel(interaction)
            if removed:
                await self.maybe_ping_queue_threshold(count)

    def consume_queue_for_new_game_room(self) -> list[int]:
        """Called by the Cossacks watcher thread when a real game room appears.

        Returns the Discord user IDs that were waiting, clears the queue, resets
        threshold-ping deduplication, and refreshes the single queue panel.
        The recruiter uses the returned IDs in the existing GAME notification.
        """
        members = self.db.queue_consume()
        user_ids = [int(member["user_id"]) for member in members]

        self.db.set_state(f"queue_ping_signature_{self.queue_min_players}", "")
        self.db.set_state(f"queue_ping_signature_{self.queue_max_players}", "")

        loop = self._discord_loop
        if loop is not None and loop.is_running():
            asyncio.run_coroutine_threadsafe(self.refresh_queue_panel(), loop)

        if user_ids:
            print(
                f"[QUEUE -> GAME] Pokoj utworzony: ping {len(user_ids)} graczy; "
                "kolejka wyczyszczona."
            )
        else:
            print("[QUEUE -> GAME] Pokoj utworzony; kolejka byla pusta.")
        return user_ids

    async def queue_reset(self, interaction: discord.Interaction) -> None:
        if not isinstance(interaction.user, discord.Member) or not interaction.user.guild_permissions.manage_messages:
            await interaction.response.send_message(
                "Only moderators can reset the queue.",
                ephemeral=True,
            )
            return

        async with self.queue_lock:
            self.db.queue_clear()
            self.db.set_state(f"queue_ping_signature_{self.queue_min_players}", "")
            self.db.set_state(f"queue_ping_signature_{self.queue_max_players}", "")
            # Reset is silent as well: only the main panel changes back to 0/8.
            await self._ack_queue_interaction_by_editing_panel(interaction)

    def is_valid_interaction(self, interaction: discord.Interaction) -> bool:
        return interaction.guild_id == self.guild_id

    def role_name(self, category: str, key: str) -> str:
        return str(self.config["roles"][category][key])

    def managed_role_names(self) -> set[str]:
        result: set[str] = set()
        for category in ("language", "beginner", "rules"):
            result.update(str(v) for v in self.config["roles"][category].values())
        return result

    def exact_role(self, guild: discord.Guild, name: str) -> discord.Role | None:
        matches = [role for role in guild.roles if role.name == name]
        if len(matches) == 1:
            return matches[0]
        if not matches:
            print(f"[ROLE ERROR] Nie znaleziono roli: {name}")
        else:
            print(f"[ROLE ERROR] Kilka rol ma identyczna nazwe: {name}")
        return None

    async def replace_managed_roles(
        self,
        member: discord.Member,
        desired_names: list[str],
    ) -> bool:
        desired_roles: list[discord.Role] = []
        for name in desired_names:
            role = self.exact_role(member.guild, name)
            if role is None:
                return False
            desired_roles.append(role)

        managed_names = self.managed_role_names()

        to_remove = [
            role
            for role in member.roles
            if role.name in managed_names and role not in desired_roles
        ]
        to_add = [
            role
            for role in desired_roles
            if role not in member.roles
        ]

        try:
            if to_remove:
                await member.remove_roles(*to_remove, reason="Hussars onboarding")
            if to_add:
                await member.add_roles(*to_add, reason="Hussars onboarding")
            return True
        except (discord.Forbidden, discord.HTTPException) as exc:
            print(f"[ROLE ERROR] user={member.id}: {exc}")
            return False

    def final_message(self, lang: str, kind: str, rules: str = "") -> str:
        template = str(
            self.config.get("messages", {}).get(kind, {}).get(lang, "")
        ).strip()
        if not template:
            return TEXT[lang]["done"]
        return template.format(rules=rules)


class QueueView(discord.ui.View):
    def __init__(self, bot: OnboardingBot) -> None:
        super().__init__(timeout=None)
        self.bot = bot

    @discord.ui.button(
        label=QUEUE_JOIN_LABEL,
        style=discord.ButtonStyle.success,
        custom_id="community_queue:join",
    )
    async def join_button(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        await self.bot.queue_join(interaction)

    @discord.ui.button(
        label=QUEUE_LEAVE_LABEL,
        style=discord.ButtonStyle.danger,
        custom_id="community_queue:leave",
    )
    async def leave_button(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        await self.bot.queue_leave(interaction)



class LanguageView(discord.ui.View):
    def __init__(self, bot: OnboardingBot) -> None:
        super().__init__(timeout=None)
        self.bot = bot

    async def choose(self, interaction: discord.Interaction, lang: str) -> None:
        if not self.bot.is_valid_interaction(interaction):
            await interaction.response.send_message(
                TEXT[lang]["wrong_server"],
                ephemeral=True,
            )
            return

        self.bot.db.save(interaction.user.id, lang)

        # IMPORTANT:
        # Never edit the public language panel.
        # Every next step is visible only to the user who clicked.
        await interaction.response.send_message(
            TEXT[lang]["beginner_q"],
            view=BeginnerView(self.bot, lang),
            ephemeral=True,
        )

    @discord.ui.button(
        label="English",
        style=discord.ButtonStyle.primary,
        custom_id="onboard:lang:en",
    )
    async def en(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        await self.choose(interaction, "en")

    @discord.ui.button(
        label="Українська",
        style=discord.ButtonStyle.primary,
        custom_id="onboard:lang:uk",
    )
    async def uk(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        await self.choose(interaction, "uk")

    @discord.ui.button(
        label="Русский",
        style=discord.ButtonStyle.primary,
        custom_id="onboard:lang:ru",
    )
    async def ru(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        await self.choose(interaction, "ru")

    @discord.ui.button(
        label="Polski",
        style=discord.ButtonStyle.primary,
        custom_id="onboard:lang:pl",
    )
    async def pl(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        await self.choose(interaction, "pl")


class BeginnerView(discord.ui.View):
    def __init__(self, bot: OnboardingBot, lang: str) -> None:
        super().__init__(timeout=None)
        self.bot = bot
        self.lang = lang

        yes = discord.ui.Button(
            label=TEXT[lang]["yes"],
            style=discord.ButtonStyle.success,
            custom_id=f"onboard:beginner:{lang}:yes",
        )
        no = discord.ui.Button(
            label=TEXT[lang]["no"],
            style=discord.ButtonStyle.secondary,
            custom_id=f"onboard:beginner:{lang}:no",
        )
        yes.callback = self.yes_clicked
        no.callback = self.no_clicked
        self.add_item(yes)
        self.add_item(no)

    async def yes_clicked(self, interaction: discord.Interaction) -> None:
        if not isinstance(interaction.user, discord.Member):
            await interaction.response.send_message(
                TEXT[self.lang]["role_error"],
                ephemeral=True,
            )
            return

        role_name = self.bot.role_name("beginner", self.lang)
        if not await self.bot.replace_managed_roles(interaction.user, [role_name]):
            await interaction.response.send_message(
                TEXT[self.lang]["role_error"],
                ephemeral=True,
            )
            return

        self.bot.db.save(
            interaction.user.id,
            self.lang,
            level="beginner",
            complete=True,
        )

        await interaction.response.edit_message(
            content=self.bot.final_message(self.lang, "beginner"),
            view=None,
        )

    async def no_clicked(self, interaction: discord.Interaction) -> None:
        self.bot.db.save(
            interaction.user.id,
            self.lang,
            level="regular",
        )

        await interaction.response.edit_message(
            content=TEXT[self.lang]["rules_q"],
            view=RulesView(self.bot, self.lang),
        )


class RulesView(discord.ui.View):
    def __init__(self, bot: OnboardingBot, lang: str) -> None:
        super().__init__(timeout=None)
        self.bot = bot
        self.lang = lang

        for key in RULE_KEYS:
            button = discord.ui.Button(
                label=RULE_BUTTON_LABELS[lang][key],
                style=discord.ButtonStyle.primary,
                custom_id=f"onboard:rules:{lang}:{key}",
            )

            async def callback(
                interaction: discord.Interaction,
                selected: str = key,
            ) -> None:
                await self.choose(interaction, selected)

            button.callback = callback
            self.add_item(button)

    async def choose(self, interaction: discord.Interaction, rule_key: str) -> None:
        if not isinstance(interaction.user, discord.Member):
            await interaction.response.send_message(
                TEXT[self.lang]["role_error"],
                ephemeral=True,
            )
            return

        language_role = self.bot.role_name("language", self.lang)
        rules_role = self.bot.role_name("rules", rule_key)

        if not await self.bot.replace_managed_roles(
            interaction.user,
            [language_role, rules_role],
        ):
            await interaction.response.send_message(
                TEXT[self.lang]["role_error"],
                ephemeral=True,
            )
            return

        self.bot.db.save(
            interaction.user.id,
            self.lang,
            level="regular",
            ruleset=rule_key,
            complete=True,
        )

        await interaction.response.edit_message(
            content=self.bot.final_message(
                self.lang,
                "regular",
                RULE_BUTTON_LABELS[self.lang][rule_key],
            ),
            view=None,
        )


config = load_config()
bot = OnboardingBot(config)


@bot.tree.command(
    name="onboarding",
    description="Show where to complete Cossacks 3 onboarding.",
)
async def onboarding(interaction: discord.Interaction) -> None:
    channel = bot.get_channel(bot.channel_id)
    if channel is not None:
        await interaction.response.send_message(
            f"Onboarding: {channel.mention}",
            ephemeral=True,
        )
    else:
        await interaction.response.send_message(
            "Onboarding channel is not available.",
            ephemeral=True,
        )


@bot.tree.command(
    name="onboarding_panel",
    description="Repost the onboarding panel in the configured onboarding channel.",
)
@app_commands.checks.has_permissions(manage_roles=True)
async def onboarding_panel(interaction: discord.Interaction) -> None:
    if interaction.guild_id != bot.guild_id:
        await interaction.response.send_message("Wrong server.", ephemeral=True)
        return

    channel = await bot.get_onboarding_channel()
    if channel is None:
        await interaction.response.send_message(
            "Configured onboarding channel was not found.",
            ephemeral=True,
        )
        return

    await channel.send(LANGUAGE_PROMPT, view=LanguageView(bot))
    await interaction.response.send_message(
        f"Panel posted in {channel.mention}.",
        ephemeral=True,
    )


@onboarding_panel.error
async def onboarding_panel_error(
    interaction: discord.Interaction,
    error: app_commands.AppCommandError,
) -> None:
    if isinstance(error, app_commands.MissingPermissions):
        await interaction.response.send_message(
            "You need Manage Roles permission.",
            ephemeral=True,
        )
        return
    raise error


@bot.tree.command(
    name="queue_reset",
    description="Clear the 3v3/4v4 community queue and start gathering a new game.",
)
@app_commands.checks.has_permissions(manage_messages=True)
async def queue_reset_command(interaction: discord.Interaction) -> None:
    if interaction.guild_id != bot.guild_id:
        await interaction.response.send_message("Wrong server.", ephemeral=True)
        return
    await bot.queue_reset(interaction)


@queue_reset_command.error
async def queue_reset_command_error(
    interaction: discord.Interaction,
    error: app_commands.AppCommandError,
) -> None:
    if isinstance(error, app_commands.MissingPermissions):
        await interaction.response.send_message(
            "You need Manage Messages permission.",
            ephemeral=True,
        )
        return
    raise error


def _run_recruiter() -> None:
    try:
        recruiter_config = load_recruiter_config()
        recruiter = RecruiterBot(
            recruiter_config,
            on_community_room_created=bot.consume_queue_for_new_game_room,
        )
        recruiter.run()
    except (RecruiterConfigurationError, RecruiterDatabaseError) as exc:
        print(f"[RECRUITER ERROR] {exc}")
    except Exception as exc:
        print(f"[RECRUITER ERROR] Nieoczekiwany blad: {exc}")


def main() -> None:
    load_dotenv(BASE_DIR / ".env")

    token = os.getenv("DISCORD_BOT_TOKEN", "").strip()
    if not token:
        raise RuntimeError(
            "Brak DISCORD_BOT_TOKEN. Skopiuj .env.example jako .env i wklej token."
        )

    if not bot.guild_id:
        raise RuntimeError("Uzupelnij guild_id w config.json.")

    if not bot.channel_id:
        raise RuntimeError("Uzupelnij onboarding_channel_id w config.json.")

    if bot.queue_enabled and (not bot.queue_channel_id or not bot.pings_channel_id):
        raise RuntimeError("Uzupelnij queue.channel_id oraz queue.pings_channel_id w config.json.")

    recruiter_thread = threading.Thread(
        target=_run_recruiter,
        name="hussars-recruiter",
        daemon=True,
    )
    recruiter_thread.start()

    bot.run(token)


if __name__ == "__main__":
    main()
