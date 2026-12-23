from __future__ import annotations

import json
import os
import queue
import random
import re
import socket
import struct
import threading
import time
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable
from urllib import error as urllib_error, request as urllib_request

import pymysql
from pymysql.cursors import DictCursor

try:
    from openai import OpenAI
except ImportError:  # AI jest opcjonalne
    OpenAI = None  # type: ignore[assignment]


CONFIG_PATH = Path(__file__).with_name("recruiter_config.json")
CONFIG_EXAMPLE_PATH = Path(__file__).with_name("recruiter_config.example.json")
KNOWLEDGE_PATH = Path(__file__).with_name("HUSSARS_BOT_KNOWLEDGE.md")
EXCLUSIONS_PATH = Path(__file__).with_name("recruitment_exclusions_seed.json")
HEADER_SIZE = 14

# ---------------------------------------------------------------------------
# PROMOCYJNY POKOJ HUSSARS / COMMUNITY HUB
# ---------------------------------------------------------------------------
# Pokoj korzysta z tego samego polaczenia i tego samego konta co recruiter.
# Nie uruchamiamy drugiego klienta / drugiego logowania.
DISCORD_INVITE = "discord.gg/QZqzGMyjPk"  # Pozostawione dla wylaczonego flow Discord.
# W tytule reklamowym wstawiamy dokladnie tyle x, ile znakow ma oryginalny link.
# Zostaja UA / PL / EN oraz NOOB / REGULAR / PRO; RU usuniete.
ROOM_AD_LINK_PLACEHOLDER = "x" * len(DISCORD_INVITE)
ROOM_AD_HUB_TRACK_WIDTH = 16  # oryginalna szerokosc sprzed przywracania podwojnych spacji
ROOM_AD_HUB_TEXT = "HUB"
ROOM_AD_TITLE_MAX_BYTES = 255  # 1-bajtowe pole opisu w protokole gry
ROOM_AD_RED_BANNER = " JOIN\t\t\t\t\t"
ROOM_AD_JOIN_STYLE = "sans13"  # rozmiar potwierdzony na zrzucie uzytkownika
ROOM_AD_JOIN_COLOR = "FF0000"  # jedyny aktywny kolor JOIN
ROOM_AD_HUB_DEFAULT_INTERVAL = 0.2
ROOM_AD_HUB_MIN_INTERVAL = 0.3
ROOM_AD_HUB_MAX_INTERVAL = 60.0
ROOM_AD_BUILD = "03EEB"
ROOM_AD_CREATE_VALUE = 11
ROOM_AD_BUMP_DEBOUNCE_SECONDS = 0.8
ROOM_AD_BUMP_COOLDOWN_SECONDS = 5.0

# ---------------------------------------------------------------------------
# COMMUNITY 4V4 ROOM WATCHER / DISCORD NOTIFICATIONS
# ---------------------------------------------------------------------------
# Domyslny znacznik jest ten sam co kod zaproszenia widoczny w nazwie pokoju.
# Wlasny pokoj reklamowy jest ignorowany po ID hosta, nie po samej nazwie.
COMMUNITY_ROOM_DEFAULT_MARKER = "ajq9yUpq86"
COMMUNITY_ROOM_DEFAULT_MONITOR_DELAY_SECONDS = 3.0
COMMUNITY_ROOM_MAX_PLAYERS = 8

STATUS_TEXT = {
    0x01: "lobby",
    0x03: "room_player",
    0x05: "room_host",
    0x0B: "game_player",
    0x0F: "game_host",
}


@dataclass(frozen=True)
class Packet:
    cmd: int
    id1: int
    id2: int
    body: bytes


@dataclass
class LobbyPlayer:
    player_id: int
    nick: str
    status: int
    last_seen_at: float
    score_raw: str = ""
    ranked_score: int | None = None
    ranked_wins: int | None = None
    ranked_games: int | None = None
    overall_score: int | None = None
    overall_games: int | None = None
    overall_wins: int | None = None
    segment: str = "unknown"
    excluded_reason: str = ""


@dataclass
class CommunityRoomState:
    host_id: int
    title: str
    password: str | None = None
    player_ids: set[int] = field(default_factory=set)
    full_notified: bool = False

    @property
    def player_count(self) -> int:
        return len(self.player_ids)


class DiscordNotifier:
    """Asynchroniczny, best-effort wysylacz wiadomosci na jeden kanal Discord.

    Sieciowy watek Cossacks nigdy nie czeka na Discorda. Dzieki temu awaria,
    timeout albo rate-limit Discorda nie moze zatrzymac obslugi lobby/AI.
    """

    def __init__(self, config: dict[str, Any]) -> None:
        self.enabled = bool(config.get("enabled", False))
        self.channel_id = str(config.get("channel_id", "")).strip()
        self.bot_token = str(config.get("bot_token", "")).strip() or os.getenv("DISCORD_BOT_TOKEN", "").strip()
        self.timeout_seconds = float(config.get("timeout_seconds", 8.0))
        self.queue: queue.Queue[dict[str, Any]] = queue.Queue()

        if self.enabled and (not self.channel_id or not self.bot_token):
            print(
                "[DISCORD] Powiadomienia wylaczone: ustaw channel_id oraz "
                "DISCORD_BOT_TOKEN (lub discord_notifications.bot_token)."
            )
            self.enabled = False

        if self.enabled:
            threading.Thread(
                target=self._worker,
                name="discord-notifications",
                daemon=True,
            ).start()

    def send(self, content: str) -> None:
        """Backward-compatible plain Discord message."""
        if self.enabled and content.strip():
            self.queue.put({"content": content.strip()[:2000]})

    def send_embed(
        self,
        embed: dict[str, Any],
        user_mentions: list[int] | None = None,
    ) -> None:
        """Send one clean Discord embed, optionally pinging exact users only."""
        if not self.enabled:
            return
        payload_embed = dict(embed)
        # Discord limits. Truncate defensively instead of failing the whole notifier.
        if "title" in payload_embed:
            payload_embed["title"] = str(payload_embed["title"])[:256]
        if "description" in payload_embed:
            payload_embed["description"] = str(payload_embed["description"])[:4096]
        fields = []
        for field_item in payload_embed.get("fields", [])[:25]:
            fields.append(
                {
                    "name": str(field_item.get("name", ""))[:256],
                    "value": str(field_item.get("value", ""))[:1024],
                    "inline": bool(field_item.get("inline", False)),
                }
            )
        if fields:
            payload_embed["fields"] = fields

        payload: dict[str, Any] = {"embeds": [payload_embed]}
        mention_ids = [int(user_id) for user_id in (user_mentions or []) if int(user_id) > 0]
        if mention_ids:
            payload["content"] = " ".join(f"<@{user_id}>" for user_id in mention_ids)
            payload["allowed_mentions"] = {
                "parse": [],
                "users": [str(user_id) for user_id in mention_ids],
                "roles": [],
                "replied_user": False,
            }
        self.queue.put(payload)

    def _worker(self) -> None:
        while True:
            message_payload = self.queue.get()
            try:
                self._post(message_payload)
            except Exception as error:
                print(f"[DISCORD ERROR] Nie udalo sie wyslac powiadomienia: {error}")
            finally:
                self.queue.task_done()

    def _post(self, message_payload: dict[str, Any]) -> None:
        url = f"https://discord.com/api/v10/channels/{self.channel_id}/messages"
        body = dict(message_payload)
        # Domyslnie blokujemy wszystkie wzmianki. Dla kontrolowanego pinga
        # kolejki send_embed() podaje jawna liste dozwolonych user_id.
        body.setdefault("allowed_mentions", {"parse": []})
        payload = json.dumps(
            body,
            ensure_ascii=False,
        ).encode("utf-8")
        request = urllib_request.Request(
            url,
            data=payload,
            headers={
                "Authorization": f"Bot {self.bot_token}",
                "Content-Type": "application/json",
                "User-Agent": "HussarsRecruiter/2.0",
            },
            method="POST",
        )
        try:
            with urllib_request.urlopen(request, timeout=self.timeout_seconds) as response:
                if not 200 <= int(response.status) < 300:
                    raise RuntimeError(f"Discord HTTP {response.status}")
        except urllib_error.HTTPError as error:
            detail = error.read(500).decode("utf-8", errors="replace")
            raise RuntimeError(f"Discord HTTP {error.code}: {detail}") from error


class NtfyNotifier:
    """Asynchroniczny push notifier uzywany tylko dla alarmu 8/8.

    ntfy dziala niezaleznie od Discorda i od watku sieciowego Cossacks.
    Priority=5 daje powiadomienie wysokiego priorytetu; dzwiek/wibracje sa
    ostatecznie kontrolowane przez ustawienia telefonu/przegladarki odbiorcy.
    """

    def __init__(self, config: dict[str, Any]) -> None:
        self.enabled = bool(config.get("enabled", False))
        self.server_url = str(config.get("server_url", "https://ntfy.sh")).strip().rstrip("/")
        self.topic = str(config.get("topic", "")).strip().strip("/")
        self.priority = int(config.get("priority", 5))
        self.timeout_seconds = float(config.get("timeout_seconds", 8.0))
        self.queue: queue.Queue[tuple[str, str]] = queue.Queue()

        if self.enabled and (not self.server_url or not self.topic):
            print("[NTFY] Push 8/8 wylaczony: ustaw ntfy_notifications.topic.")
            self.enabled = False

        if self.enabled:
            threading.Thread(
                target=self._worker,
                name="ntfy-notifications",
                daemon=True,
            ).start()

    @property
    def subscribe_url(self) -> str:
        if not self.server_url or not self.topic:
            return ""
        return f"{self.server_url}/{self.topic}"

    def send(self, title: str, content: str) -> None:
        if self.enabled and content.strip():
            self.queue.put((title.strip() or "Cossacks 3", content.strip()))

    def _worker(self) -> None:
        while True:
            title, content = self.queue.get()
            try:
                self._post(title, content)
            except Exception as error:
                print(f"[NTFY ERROR] Nie udalo sie wyslac push 8/8: {error}")
            finally:
                self.queue.task_done()

    def _post(self, title: str, content: str) -> None:
        request = urllib_request.Request(
            self.subscribe_url,
            data=content.encode("utf-8"),
            headers={
                "Content-Type": "text/plain; charset=utf-8",
                "Title": title[:200],
                "Priority": str(max(1, min(5, self.priority))),
                "Tags": "video_game,rotating_light",
                "User-Agent": "HussarsRecruiter/2.0",
            },
            method="POST",
        )
        try:
            with urllib_request.urlopen(request, timeout=self.timeout_seconds) as response:
                if not 200 <= int(response.status) < 300:
                    raise RuntimeError(f"ntfy HTTP {response.status}")
        except urllib_error.HTTPError as error:
            detail = error.read(500).decode("utf-8", errors="replace")
            raise RuntimeError(f"ntfy HTTP {error.code}: {detail}") from error


class ConfigurationError(RuntimeError):
    pass


class DatabaseError(RuntimeError):
    pass


def pb(value: int) -> bytes:
    return struct.pack("<B", value & 0xFF)


def ps(value: int) -> bytes:
    return struct.pack("<H", value & 0xFFFF)


def pi(value: int) -> bytes:
    return struct.pack("<I", value & 0xFFFFFFFF)


def recv_exact(sock: socket.socket, size: int) -> bytes:
    data = bytearray()
    while len(data) < size:
        chunk = sock.recv(size - len(data))
        if not chunk:
            raise ConnectionError("Serwer zamknal polaczenie.")
        data.extend(chunk)
    return bytes(data)


def recv_packet(sock: socket.socket) -> Packet:
    header = recv_exact(sock, HEADER_SIZE)
    size, cmd, id1, id2 = struct.unpack("<I H I I", header)
    if size > 1_048_576:
        raise ConnectionError(f"Odrzucono zbyt duzy pakiet: {size} bajtow.")
    body = recv_exact(sock, size) if size else b""
    return Packet(cmd=cmd, id1=id1, id2=id2, body=body)


def send_packet(sock: socket.socket, cmd: int, id1: int, id2: int, body: bytes) -> None:
    sock.sendall(pi(len(body)) + ps(cmd) + pi(id1) + pi(id2) + body)


def read_byte_string_raw(data: bytes, offset: int) -> tuple[bytes, int]:
    if offset >= len(data):
        raise ValueError("Brak bajtu dlugosci tekstu.")
    length = data[offset]
    offset += 1
    end = offset + length
    if end > len(data):
        raise ValueError("Tekst wychodzi poza pakiet.")
    return data[offset:end], end


def read_u32(data: bytes, offset: int) -> tuple[int, int]:
    if offset + 4 > len(data):
        raise ValueError("Brak liczby u32 w pakiecie.")
    return struct.unpack_from("<I", data, offset)[0], offset + 4


def parse_ranked_score(raw: bytes | str) -> tuple[str, int | None, int | None, int | None]:
    """Parse the ranked score string exposed by Cossacks packets.

    The supplied reverse-engineered protocol describes it as:
        ps=%d|pw=%d|pg=%d

    We interpret pw as ranked wins and pg as ranked games. If the field is
    absent or malformed, all numeric values remain None and the player is
    treated as stats_unknown rather than being guessed as a beginner.
    """
    if isinstance(raw, bytes):
        text = raw.decode("ascii", errors="ignore")
    else:
        text = str(raw or "")
    text = "".join(character for character in text if character.isprintable()).strip()
    values: dict[str, int] = {}
    for key, value in re.findall(r"(?:^|\|)(ps|pw|pg)=(-?\d+)", text):
        try:
            values[key] = int(value)
        except ValueError:
            continue
    return text, values.get("ps"), values.get("pw"), values.get("pg")


def room_wins(base_wins: int | None, ranked_wins: int | None) -> int | None:
    """Return the Wins value displayed in a Cossacks 3 multiplayer room.

    Packet captures compared 1:1 with the room UI show that the third binary
    counter is the non-ranked/base wins component, while pw from
    ps=...|pw=...|pg=... is the ranked wins component. The room displays the
    sum of both. If the binary/base component is unavailable, we keep the
    result unknown rather than guessing from ranked data alone.
    """
    if base_wins is None:
        return None
    return int(base_wins) + int(ranked_wins or 0)


def classify_player_segment(
    base_wins: int | None,
    ranked_wins: int | None,
    beginner_win_threshold: int,
) -> str:
    """Classify by the total Wins value shown in Cossacks rooms."""
    total = room_wins(base_wins, ranked_wins)
    if total is None:
        return "unknown"
    return "beginner" if total < beginner_win_threshold else "regular"


LANGUAGE_CODES = {"en", "pl", "ru", "uk", "ua"}


def normalize_language_code(value: str | None) -> str:
    code = str(value or "").strip().lower()
    if code == "ua":
        return "uk"
    return code if code in {"en", "pl", "ru", "uk"} else ""


def detect_message_language(text: str, language_hint: str = "") -> str:
    """Detect the language from the actual message text.

    The two-byte prefix received from Cossacks describes the sender's client
    language/encoding, not necessarily the language used in the message.

    IMPORTANT: when the text itself is ambiguous (for example "?", "+2", "s",
    "ok"), this function must not invent English merely because there is no
    Cyrillic. It returns the supplied hint when one exists, otherwise an empty
    string so the conversation resolver can keep the previous language or use
    the recruiter's Russian default.
    """
    hint = normalize_language_code(language_hint)
    lowered = " ".join(str(text).casefold().split())

    # Script-specific characters are the strongest signal.
    if re.search(r"[іїєґ]", lowered):
        return "uk"
    if re.search(r"[ąćęłńóśźż]", lowered):
        return "pl"

    words = set(re.findall(r"[\w']+", lowered, flags=re.UNICODE))

    ukrainian_words = {
        "привіт", "вітаю", "добрий", "доброго", "дякую", "будь", "ласка",
        "що", "як", "чому", "де", "можна", "хочу", "так", "ні",
        "pryvit", "vitayu", "dyakuyu", "bud", "laska", "shcho", "yak",
    }
    russian_words = {
        "привет", "здравствуйте", "добрый", "спасибо", "пожалуйста", "что",
        "как", "почему", "где", "можно", "хочу", "да", "нет",
        "privet", "zdravstvuyte", "spasibo", "pozhaluysta", "chto", "kak",
        # Common Russian written with Latin letters.
        "da", "net", "davai", "davaj", "daway", "spasibo", "priv",
    }
    polish_words = {
        "co", "jak", "czy", "gdzie", "dlaczego", "ranking", "dolaczyc",
        "rejestracja", "witam", "hej", "czesc", "siema", "dzien", "dobry",
        "dzieki", "prosze", "tak", "nie", "chce", "mozna", "pomoc",
    }
    english_words = {
        "hi", "hello", "hey", "what", "whats", "what's", "how", "why",
        "where", "who", "when", "thanks", "thank", "yes", "no", "join",
        "register", "rating", "matchmaking", "up", "you", "your", "the",
        "nice", "cool", "great", "awesome", "interesting", "sounds",
    }

    if words.intersection(ukrainian_words):
        return "uk"
    if words.intersection(russian_words):
        return "ru"
    if words.intersection(polish_words):
        return "pl"
    if words.intersection(english_words):
        return "en"

    # Generic Cyrillic without Ukrainian-specific evidence is most often Russian.
    if re.search(r"[а-яё]", lowered):
        return "ru"

    # Ambiguous text: keep a trustworthy protocol hint if the caller wants it.
    # Without a hint return "unknown" instead of silently turning it into English.
    if hint:
        return hint
    return ""


def decode_game_text(
    raw: bytes,
    configured_encoding: str,
    language_hint: str = "",
) -> str:
    hint = normalize_language_code(language_hint)
    preferred: list[str]
    if hint in {"ru", "uk"}:
        preferred = ["utf-8", "cp1251", configured_encoding, "cp1250", "latin1"]
    elif hint == "pl":
        preferred = ["utf-8", "cp1250", configured_encoding, "cp1251", "latin1"]
    else:
        preferred = ["utf-8", configured_encoding, "cp1250", "cp1251", "latin1"]

    candidates: list[tuple[str, str]] = []
    seen: set[str] = set()
    for encoding in preferred:
        normalized = str(encoding).strip().lower()
        if not normalized or normalized in seen:
            continue
        seen.add(normalized)
        try:
            candidates.append((normalized, raw.decode(normalized)))
        except (UnicodeDecodeError, LookupError):
            continue

    if not candidates:
        return raw.decode("latin1", errors="replace").strip()

    def score(item: tuple[str, str]) -> int:
        encoding, value = item
        printable = sum(character.isprintable() for character in value)
        controls = sum(not character.isprintable() for character in value)
        replacement = value.count("\ufffd")
        cyrillic = len(re.findall(r"[А-Яа-яЁёІіЇїЄєҐґ]", value))
        polish = len(re.findall(r"[ĄąĆćĘęŁłŃńÓóŚśŹźŻż]", value))
        mojibake = sum(value.count(marker) for marker in ("Ð", "Ñ", "Р", "С", "Â", "Ã"))

        result = printable - controls * 8 - replacement * 40 - mojibake * 8
        if hint in {"ru", "uk"}:
            result += cyrillic * 8
            if encoding == "cp1251":
                result += 2
        elif hint == "pl":
            result += polish * 8
            if encoding == "cp1250":
                result += 2
        elif encoding == "utf-8":
            result += 1
        return result

    return max(candidates, key=score)[1].strip()


def decode_private_message(raw: bytes, configured_encoding: str) -> tuple[str, str]:
    language_hint = ""
    payload = raw
    if len(raw) >= 2:
        prefix = raw[:2].decode("ascii", errors="ignore").lower()
        if prefix in LANGUAGE_CODES:
            language_hint = normalize_language_code(prefix)
            payload = raw[2:]

    text = decode_game_text(payload, configured_encoding, language_hint)
    language = detect_message_language(text, language_hint)
    return text.strip(), language


def ascii_sanitize(value: str) -> str:
    normalized = unicodedata.normalize("NFKD", value)
    return normalized.encode("ascii", errors="ignore").decode("ascii")


def _encode_text_with_limit(value: str, encoding: str, byte_limit: int) -> bytes:
    output = bytearray()
    for character in value:
        encoded = character.encode(encoding, errors="ignore")
        if len(output) + len(encoded) > byte_limit:
            break
        output.extend(encoded)
    return bytes(output)


def outgoing_language_settings(language: str) -> tuple[str, str]:
    normalized = normalize_language_code(language) or "en"
    if normalized == "uk":
        return "uk", "cp1251"
    if normalized == "ru":
        return "ru", "cp1251"
    if normalized == "pl":
        return "pl", "cp1250"
    return "en", "ascii"


def encode_game_text(
    value: str,
    encoding: str,
    max_bytes: int,
    ascii_only: bool,
    language: str = "",
) -> bytes:
    cleaned = " ".join(str(value).replace("\r", " ").replace("\n", " ").split())
    normalized_language = normalize_language_code(language) or detect_message_language(cleaned)
    _wire_language, selected_encoding = outgoing_language_settings(normalized_language)

    if ascii_only:
        cleaned = ascii_sanitize(cleaned)
        selected_encoding = "ascii"

    # Oficjalny serwer nie wymaga prefiksu jezyka w wiadomosci wychodzacej.
    # Dodawanie "en"/"pl"/"ru"/"ua"/"uk" powodowalo, ze prefix byl
    # wyswietlany graczowi jako zwykly fragment tekstu (np. "uaHi").
    byte_limit = max(0, min(max_bytes, 255))
    try:
        payload = _encode_text_with_limit(cleaned, selected_encoding, byte_limit)
    except LookupError as error:
        raise ConfigurationError(f"Nieznane kodowanie wiadomosci: {selected_encoding}") from error

    return pb(len(payload)) + payload


def status_name(status: int) -> str:
    return STATUS_TEXT.get(status, f"0x{status:02X}")


def load_config() -> dict[str, Any]:
    if not CONFIG_PATH.exists():
        if CONFIG_EXAMPLE_PATH.exists():
            CONFIG_PATH.write_text(CONFIG_EXAMPLE_PATH.read_text(encoding="utf-8"), encoding="utf-8")
        raise ConfigurationError(
            "Utworzono recruiter_config.json. Otworz go, wpisz dane konta Cossacks i uruchom program ponownie."
        )

    try:
        config = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise ConfigurationError(f"Nie mozna odczytac recruiter_config.json: {error}") from error

    required_paths = (
        ("cossacks", "email"),
        ("cossacks", "password"),
        ("cossacks", "game_key"),
        ("database", "database"),
    )
    for section, key in required_paths:
        value = str(config.get(section, {}).get(key, "")).strip()
        if not value or value.startswith("WSTAW_"):
            raise ConfigurationError(f"Uzupelnij recruiter_config.json: {section}.{key}")

    return config


class RecruitmentDatabase:
    def __init__(self, config: dict[str, Any], beginner_win_threshold: int = 60) -> None:
        self.host = str(config.get("host", "127.0.0.1"))
        self.port = int(config.get("port", 3306))
        self.user = str(config.get("user", "root"))
        self.password = str(config.get("password", ""))
        self.database = str(config.get("database", "hussars_recruiter"))
        self.beginner_win_threshold = max(0, int(beginner_win_threshold))

        if not re.fullmatch(r"[A-Za-z0-9_]+", self.database):
            raise ConfigurationError("Nazwa bazy moze zawierac tylko litery, cyfry i podkreslenie.")

    def initialize(self) -> None:
        try:
            connection = pymysql.connect(
                host=self.host,
                port=self.port,
                user=self.user,
                password=self.password,
                charset="utf8mb4",
                autocommit=True,
                connect_timeout=5,
            )
            with connection.cursor() as cursor:
                cursor.execute(
                    f"CREATE DATABASE IF NOT EXISTS `{self.database}` "
                    "CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci"
                )
            connection.close()

            with self.connect() as connection:
                with connection.cursor() as cursor:
                    cursor.execute(
                        """
                        CREATE TABLE IF NOT EXISTS recruitment_contacts (
                            player_id BIGINT UNSIGNED NOT NULL PRIMARY KEY,
                            last_nick VARCHAR(100) NOT NULL,
                            last_status INT NOT NULL DEFAULT 1,
                            status VARCHAR(32) NOT NULL DEFAULT 'new',
                            do_not_contact TINYINT(1) NOT NULL DEFAULT 0,
                            first_seen_at DATETIME NOT NULL,
                            last_seen_at DATETIME NOT NULL,
                            first_contacted_at DATETIME NULL,
                            last_contacted_at DATETIME NULL,
                            contact_count INT NOT NULL DEFAULT 0,
                            last_incoming_at DATETIME NULL,
                            last_outgoing_at DATETIME NULL,
                            conversation_summary TEXT NULL,
                            created_at DATETIME NOT NULL,
                            updated_at DATETIME NOT NULL,
                            INDEX idx_recruitment_status (status),
                            INDEX idx_recruitment_last_seen (last_seen_at)
                        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
                        """
                    )
                    cursor.execute(
                        """
                        CREATE TABLE IF NOT EXISTS recruitment_messages (
                            id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
                            player_id BIGINT UNSIGNED NOT NULL,
                            direction VARCHAR(16) NOT NULL,
                            message_kind VARCHAR(24) NOT NULL DEFAULT 'chat',
                            content TEXT NOT NULL,
                            ai_generated TINYINT(1) NOT NULL DEFAULT 0,
                            created_at DATETIME NOT NULL,
                            INDEX idx_messages_player_time (player_id, created_at),
                            CONSTRAINT fk_messages_contact
                                FOREIGN KEY (player_id)
                                REFERENCES recruitment_contacts(player_id)
                                ON DELETE CASCADE
                        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
                        """
                    )
                    cursor.execute(
                        """
                        CREATE TABLE IF NOT EXISTS recruitment_exclusions (
                            player_id BIGINT UNSIGNED NOT NULL PRIMARY KEY,
                            last_nick VARCHAR(100) NOT NULL DEFAULT '',
                            reason VARCHAR(64) NOT NULL,
                            note VARCHAR(255) NULL,
                            created_at DATETIME NOT NULL,
                            updated_at DATETIME NOT NULL,
                            INDEX idx_exclusion_reason (reason)
                        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
                        """
                    )
                    for statement in (
                        "ALTER TABLE recruitment_contacts ADD COLUMN IF NOT EXISTS score_raw VARCHAR(128) NULL",
                        "ALTER TABLE recruitment_contacts ADD COLUMN IF NOT EXISTS ranked_score INT NULL",
                        "ALTER TABLE recruitment_contacts ADD COLUMN IF NOT EXISTS ranked_wins INT NULL",
                        "ALTER TABLE recruitment_contacts ADD COLUMN IF NOT EXISTS ranked_games INT NULL",
                        "ALTER TABLE recruitment_contacts ADD COLUMN IF NOT EXISTS overall_score INT NULL",
                        "ALTER TABLE recruitment_contacts ADD COLUMN IF NOT EXISTS overall_games INT NULL",
                        "ALTER TABLE recruitment_contacts ADD COLUMN IF NOT EXISTS overall_wins INT NULL",
                        "ALTER TABLE recruitment_contacts ADD COLUMN IF NOT EXISTS overall_losses INT NULL",
                        "ALTER TABLE recruitment_contacts ADD COLUMN IF NOT EXISTS player_segment VARCHAR(24) NOT NULL DEFAULT 'unknown'",
                        "ALTER TABLE recruitment_contacts ADD COLUMN IF NOT EXISTS conversation_language VARCHAR(8) NULL",
                    ):
                        cursor.execute(statement)
                    # Migracja z wersji testowej 11.08: wtedy drugie pole binarne
                    # bylo blednie zapisane jako overall_wins, a trzecie jako overall_losses.
                    # Porownanie 1:1 z kolumna Wins w pokoju Cossacks potwierdzilo:
                    #   pole 1 = overall_score, pole 2 = overall_games, pole 3 = overall_wins.
                    # Wykonaj migracje tylko dla rekordow ze starym ukladem.
                    cursor.execute(
                        """
                        UPDATE recruitment_contacts
                        SET overall_games = overall_wins,
                            overall_wins = overall_losses,
                            overall_losses = NULL,
                            player_segment = CASE
                                WHEN overall_losses IS NULL THEN 'unknown'
                                WHEN overall_losses < %s THEN 'beginner'
                                ELSE 'regular'
                            END
                        WHERE overall_games IS NULL AND overall_losses IS NOT NULL
                        """,
                        (self.beginner_win_threshold,),
                    )
                    # The multiplayer room Wins column is base/non-ranked wins + ranked pw.
                    # Recalculate persisted segments from the corrected formula.
                    cursor.execute(
                        """
                        UPDATE recruitment_contacts
                        SET player_segment = CASE
                            WHEN overall_wins IS NULL THEN 'unknown'
                            WHEN overall_wins + COALESCE(ranked_wins, 0) < %s THEN 'beginner'
                            ELSE 'regular'
                        END
                        """,
                        (self.beginner_win_threshold,),
                    )

            self._seed_exclusions()
        except pymysql.MySQLError as error:
            raise DatabaseError(
                "Nie mozna polaczyc z MySQL w XAMPP. Uruchom MySQL w XAMPP i sprawdz recruiter_config.json. "
                f"Szczegoly: {error}"
            ) from error

    def _seed_exclusions(self) -> None:
        try:
            payload = json.loads(EXCLUSIONS_PATH.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return

        now = datetime.now()
        entries: list[tuple[int, str, str, str | None]] = []
        for item in payload.get("already_in_hussars", []):
            entries.append((
                int(item["player_id"]),
                str(item.get("nick", "")),
                "already_in_hussars",
                "registered in Hussars",
            ))
        for item in payload.get("declined_previous_test", []):
            entries.append((
                int(item["player_id"]),
                str(item.get("nick", "")),
                "declined_previous_test",
                str(item.get("note") or "previous explicit refusal"),
            ))

        if not entries:
            return
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.executemany(
                    """
                    INSERT IGNORE INTO recruitment_exclusions (
                        player_id, last_nick, reason, note, created_at, updated_at
                    ) VALUES (%s, %s, %s, %s, %s, %s)
                    """,
                    [(pid, nick, reason, note, now, now) for pid, nick, reason, note in entries],
                )

    def get_exclusion(self, player_id: int) -> dict[str, Any] | None:
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT * FROM recruitment_exclusions WHERE player_id = %s",
                    (player_id,),
                )
                return cursor.fetchone()

    def is_excluded(self, player_id: int) -> bool:
        return self.get_exclusion(player_id) is not None

    def connect(self):
        return pymysql.connect(
            host=self.host,
            port=self.port,
            user=self.user,
            password=self.password,
            database=self.database,
            charset="utf8mb4",
            autocommit=True,
            cursorclass=DictCursor,
            connect_timeout=5,
        )

    def observe_player(
        self,
        player_id: int,
        nick: str,
        status: int,
        score_raw: str = "",
        ranked_score: int | None = None,
        ranked_wins: int | None = None,
        ranked_games: int | None = None,
        overall_score: int | None = None,
        overall_games: int | None = None,
        overall_wins: int | None = None,
        player_segment: str = "unknown",
    ) -> None:
        now = datetime.now()
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    INSERT INTO recruitment_contacts (
                        player_id, last_nick, last_status, status,
                        first_seen_at, last_seen_at, created_at, updated_at,
                        score_raw, ranked_score, ranked_wins, ranked_games,
                        overall_score, overall_games, overall_wins, player_segment
                    ) VALUES (%s, %s, %s, 'new', %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    ON DUPLICATE KEY UPDATE
                        last_nick = VALUES(last_nick),
                        last_status = VALUES(last_status),
                        last_seen_at = VALUES(last_seen_at),
                        score_raw = CASE WHEN VALUES(score_raw) <> '' THEN VALUES(score_raw) ELSE score_raw END,
                        ranked_score = COALESCE(VALUES(ranked_score), ranked_score),
                        ranked_wins = COALESCE(VALUES(ranked_wins), ranked_wins),
                        ranked_games = COALESCE(VALUES(ranked_games), ranked_games),
                        overall_score = COALESCE(VALUES(overall_score), overall_score),
                        overall_games = COALESCE(VALUES(overall_games), overall_games),
                        overall_wins = COALESCE(VALUES(overall_wins), overall_wins),
                        player_segment = CASE
                            WHEN VALUES(player_segment) <> 'unknown' THEN VALUES(player_segment)
                            ELSE player_segment
                        END,
                        updated_at = VALUES(updated_at)
                    """,
                    (
                        player_id, nick, status, now, now, now, now,
                        score_raw, ranked_score, ranked_wins, ranked_games,
                        overall_score, overall_games, overall_wins, player_segment,
                    ),
                )

    def update_status(self, player_id: int, status: int) -> None:
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    UPDATE recruitment_contacts
                    SET last_status = %s, last_seen_at = %s, updated_at = %s
                    WHERE player_id = %s
                    """,
                    (status, datetime.now(), datetime.now(), player_id),
                )

    def get_contact(self, player_id: int) -> dict[str, Any] | None:
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT * FROM recruitment_contacts WHERE player_id = %s",
                    (player_id,),
                )
                return cursor.fetchone()

    def set_conversation_language(self, player_id: int, language: str) -> None:
        normalized = normalize_language_code(language)
        if not normalized:
            return
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    UPDATE recruitment_contacts
                    SET conversation_language = %s,
                        updated_at = %s
                    WHERE player_id = %s
                    """,
                    (normalized, datetime.now(), player_id),
                )

    def can_auto_contact(self, player_id: int, recontact_after_days: int) -> bool:
        if self.is_excluded(player_id):
            return False
        contact = self.get_contact(player_id)
        if contact is None:
            return True
        if bool(contact["do_not_contact"]):
            return False
        if str(contact["status"]) in {"registered", "not_interested", "do_not_contact"}:
            return False
        count = int(contact["contact_count"] or 0)
        if count == 0:
            return True
        last_contacted = contact.get("last_contacted_at")
        if last_contacted is None:
            return False
        return last_contacted <= datetime.now() - timedelta(days=recontact_after_days)

    def count_initial_messages_today(self) -> int:
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    SELECT COUNT(*) AS total
                    FROM recruitment_messages
                    WHERE direction = 'outgoing'
                      AND message_kind = 'initial'
                      AND DATE(created_at) = CURDATE()
                    """
                )
                row = cursor.fetchone() or {"total": 0}
                return int(row["total"])

    def add_message(
        self,
        player_id: int,
        direction: str,
        content: str,
        message_kind: str = "chat",
        ai_generated: bool = False,
    ) -> None:
        now = datetime.now()
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    INSERT INTO recruitment_messages (
                        player_id, direction, message_kind, content, ai_generated, created_at
                    ) VALUES (%s, %s, %s, %s, %s, %s)
                    """,
                    (player_id, direction, message_kind, content, int(ai_generated), now),
                )

                if direction == "incoming":
                    cursor.execute(
                        """
                        UPDATE recruitment_contacts
                        SET status = CASE WHEN status = 'new' THEN 'talking' ELSE status END,
                            last_incoming_at = %s,
                            updated_at = %s
                        WHERE player_id = %s
                        """,
                        (now, now, player_id),
                    )
                else:
                    cursor.execute(
                        """
                        UPDATE recruitment_contacts
                        SET status = CASE WHEN status = 'new' THEN 'contacted' ELSE status END,
                            first_contacted_at = COALESCE(first_contacted_at, %s),
                            last_contacted_at = %s,
                            last_outgoing_at = %s,
                            contact_count = contact_count + CASE WHEN %s = 'initial' THEN 1 ELSE 0 END,
                            updated_at = %s
                        WHERE player_id = %s
                        """,
                        (now, now, now, message_kind, now, player_id),
                    )

    def mark_do_not_contact(self, player_id: int, nick: str = "", note: str = "explicit refusal") -> None:
        now = datetime.now()
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    UPDATE recruitment_contacts
                    SET do_not_contact = 1,
                        status = 'do_not_contact',
                        updated_at = %s
                    WHERE player_id = %s
                    """,
                    (now, player_id),
                )
                cursor.execute(
                    """
                    INSERT INTO recruitment_exclusions (
                        player_id, last_nick, reason, note, created_at, updated_at
                    ) VALUES (%s, %s, 'do_not_contact', %s, %s, %s)
                    ON DUPLICATE KEY UPDATE
                        last_nick = CASE WHEN VALUES(last_nick) <> '' THEN VALUES(last_nick) ELSE last_nick END,
                        reason = 'do_not_contact',
                        note = VALUES(note),
                        updated_at = VALUES(updated_at)
                    """,
                    (player_id, nick, note, now, now),
                )

    def unblock(self, player_id: int) -> None:
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    UPDATE recruitment_contacts
                    SET do_not_contact = 0,
                        status = 'new',
                        updated_at = %s
                    WHERE player_id = %s
                    """,
                    (datetime.now(), player_id),
                )
                cursor.execute(
                    """
                    DELETE FROM recruitment_exclusions
                    WHERE player_id = %s
                      AND reason <> 'already_in_hussars'
                    """,
                    (player_id,),
                )

    def recent_messages(self, player_id: int, limit: int) -> list[dict[str, Any]]:
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    SELECT direction, content, message_kind, created_at
                    FROM recruitment_messages
                    WHERE player_id = %s
                    ORDER BY created_at DESC, id DESC
                    LIMIT %s
                    """,
                    (player_id, max(1, min(limit, 50))),
                )
                rows = list(cursor.fetchall())
                rows.reverse()
                return rows

    def latest_recruitment_opener(self, player_id: int) -> dict[str, Any] | None:
        """Return the latest recruitment opener/follow-up question sent to the player.

        This is queried directly from MySQL instead of relying on the short AI
        conversation history, so Stage 1 remains pending even if the player first
        says hello or there is an intermediate reply.
        """
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    SELECT content, message_kind, created_at
                    FROM recruitment_messages
                    WHERE player_id = %s
                      AND direction = 'outgoing'
                      AND message_kind IN ('initial', 'initial_part', 'opener_followup')
                    ORDER BY id DESC
                    LIMIT 1
                    """,
                    (player_id,),
                )
                return cursor.fetchone()

    def opener_repeat_count(self, player_id: int) -> int:
        """Count opener_followup messages sent after the latest initial opener.

        The repeat limit must survive restarts, so this is read from MySQL rather
        than kept only in memory.
        """
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    SELECT COUNT(*) AS total
                    FROM recruitment_messages
                    WHERE player_id = %s
                      AND direction = 'outgoing'
                      AND message_kind = 'opener_followup'
                      AND id > COALESCE(
                          (
                              SELECT MAX(id)
                              FROM recruitment_messages
                              WHERE player_id = %s
                                AND direction = 'outgoing'
                                AND message_kind IN ('initial', 'initial_part')
                          ),
                          0
                      )
                    """,
                    (player_id, player_id),
                )
                row = cursor.fetchone() or {"total": 0}
                return int(row.get("total") or 0)

    def latest_campaign_stage(self, player_id: int) -> int:
        """Return the latest Hussars campaign stage sent after the newest initial opener."""
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    SELECT message_kind
                    FROM recruitment_messages
                    WHERE player_id = %s
                      AND direction = 'outgoing'
                      AND message_kind IN ('campaign_stage1', 'campaign_stage2', 'campaign_stage3')
                      AND id > COALESCE(
                          (
                              SELECT MAX(id)
                              FROM recruitment_messages
                              WHERE player_id = %s
                                AND direction = 'outgoing'
                                AND message_kind = 'initial'
                          ),
                          0
                      )
                    ORDER BY id DESC
                    LIMIT 1
                    """,
                    (player_id, player_id),
                )
                row = cursor.fetchone()
        if not row:
            return 0
        return {
            'campaign_stage1': 1,
            'campaign_stage2': 2,
            'campaign_stage3': 3,
        }.get(str(row.get('message_kind', '')), 0)

    def regular_community_followup_needed(self, player_id: int) -> bool:
        """Return True after a regular-player rules opener until its community invite is sent.

        The state is derived from persisted messages so it survives restarts.
        """
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    SELECT id, content
                    FROM recruitment_messages
                    WHERE player_id = %s
                      AND direction = 'outgoing'
                      AND message_kind = 'initial'
                    ORDER BY id DESC
                    LIMIT 1
                    """,
                    (player_id,),
                )
                opener = cursor.fetchone()
                if not opener:
                    return False

                opener_text = str(opener.get("content") or "").lower()
                if "5k 15pt" not in opener_text or "1k 0pt" not in opener_text:
                    return False

                cursor.execute(
                    """
                    SELECT 1
                    FROM recruitment_messages
                    WHERE player_id = %s
                      AND direction = 'outgoing'
                      AND message_kind IN ('regular_community', 'regular_community_part')
                      AND id > %s
                    LIMIT 1
                    """,
                    (player_id, int(opener["id"])),
                )
                return cursor.fetchone() is None


    def community_invite_sent_for_current_cycle(self, player_id: int) -> bool:
        """True if a community Discord invite was sent after the latest cold opener."""
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    SELECT id
                    FROM recruitment_messages
                    WHERE player_id = %s
                      AND direction = 'outgoing'
                      AND message_kind = 'initial'
                    ORDER BY id DESC
                    LIMIT 1
                    """,
                    (player_id,),
                )
                opener = cursor.fetchone()
                if not opener:
                    return False

                cursor.execute(
                    """
                    SELECT 1
                    FROM recruitment_messages
                    WHERE player_id = %s
                      AND direction = 'outgoing'
                      AND message_kind = 'community_invite'
                      AND id > %s
                    LIMIT 1
                    """,
                    (player_id, int(opener["id"])),
                )
                return cursor.fetchone() is not None


    def simple_flow_closed_for_current_cycle(self, player_id: int) -> bool:
        """True after a negative answer or after the bilingual Discord invite was sent."""
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    SELECT id
                    FROM recruitment_messages
                    WHERE player_id = %s
                      AND direction = 'outgoing'
                      AND message_kind = 'initial'
                    ORDER BY id DESC
                    LIMIT 1
                    """,
                    (player_id,),
                )
                opener = cursor.fetchone()
                if not opener:
                    return False

                cursor.execute(
                    """
                    SELECT 1
                    FROM recruitment_messages
                    WHERE player_id = %s
                      AND id > %s
                      AND (
                           (direction = 'incoming' AND message_kind = 'negative_answer')
                           OR
                           (direction = 'outgoing' AND message_kind IN ('community_invite', 'community_invite_part'))
                      )
                    LIMIT 1
                    """,
                    (player_id, int(opener['id'])),
                )
                return cursor.fetchone() is not None


class AIResponder:
    FALLBACK_KNOWLEDGE = (
        "This recruiter invites Cossacks 3 players to a new community for UA/PL/EN players. "
        "The community helps players find people and games more easily and helps newcomers get started. "
        f"The current Discord invite is {DISCORD_INVITE}. "
        "Do not proactively promote old Hussars systems, rankings, registration or hussars.eu."
    )

    LANGUAGE_NAMES = {
        "en": "English",
        "pl": "Polish",
        "ru": "Russian",
        "uk": "Ukrainian",
    }

    def __init__(self, config: dict[str, Any], bot_config: dict[str, Any]) -> None:
        self.enabled = bool(config.get("enabled", False))
        self.model = str(config.get("model", "gpt-5-mini"))
        self.max_output_tokens = int(config.get("max_output_tokens", 400))
        self.reasoning_effort = str(config.get("reasoning_effort", "minimal")).strip().lower()
        self.verbosity = str(config.get("verbosity", "low")).strip().lower()
        self.api_key = os.getenv("OPENAI_API_KEY") or str(config.get("api_key", "")).strip()
        self.bot_config = bot_config
        try:
            loaded_knowledge = KNOWLEDGE_PATH.read_text(encoding="utf-8").strip()
        except OSError:
            loaded_knowledge = ""
        self.knowledge = loaded_knowledge or self.FALLBACK_KNOWLEDGE
        # Stare instrukcje wiedzy nie moga przywrocic nieaktualnego zaproszenia.
        self.knowledge = re.sub(
            r"(?i)(?:https?://)?discord\.gg/[A-Za-z0-9]+",
            DISCORD_INVITE,
            self.knowledge,
        )
        self.client = None
        self.translation_cache: dict[tuple[str, str], str] = {}

        if self.enabled:
            if OpenAI is None:
                raise ConfigurationError(
                    "AI jest wlaczone, ale nie zainstalowano pakietu openai. Uruchom install.bat."
                )
            if not self.api_key:
                raise ConfigurationError(
                    "AI jest wlaczone, ale brakuje OPENAI_API_KEY albo ai.api_key w recruiter_config.json."
                )
            self.client = OpenAI(api_key=self.api_key)

    def translate_to_polish(self, text: str, language: str) -> str:
        normalized_language = normalize_language_code(language)
        if normalized_language not in {"ru", "uk"}:
            return ""

        cleaned = " ".join(str(text).replace("\r", " ").replace("\n", " ").split())
        if not cleaned or not self.enabled or self.client is None:
            return ""

        cache_key = (normalized_language, cleaned)
        cached = self.translation_cache.get(cache_key)
        if cached is not None:
            return cached

        source_language = "Russian" if normalized_language == "ru" else "Ukrainian"
        try:
            response = self.client.responses.create(
                model=self.model,
                instructions=(
                    f"Translate the following {source_language} message into natural Polish. "
                    "Return only the Polish translation. Do not answer the message and do not add notes. "
                    "Preserve nicknames, URLs, Discord handles, game names and numbers exactly."
                ),
                input=cleaned,
                reasoning={"effort": "minimal"},
                text={"verbosity": "low"},
                max_output_tokens=300,
                store=False,
            )
            translated = self._extract_output_text(response)
            translated = " ".join(translated.replace("\r", " ").replace("\n", " ").split())
            translated = translated.strip(" \t\"'")
        except Exception:
            translated = ""

        if len(self.translation_cache) >= 500:
            self.translation_cache.clear()
        self.translation_cache[cache_key] = translated
        return translated

    def detect_conversation_language(
        self,
        incoming: str,
        history: list[dict[str, Any]],
        established_language: str = "",
    ) -> str:
        """Let AI decide which language the player actually wants to use.

        This intentionally avoids hard-coded word lists. Cossacks players often
        write Russian/Ukrainian with Latin transliteration, while very short
        lobby messages can be language-neutral. The model receives recent
        conversation context and an already established language, if one exists.
        """
        established = normalize_language_code(established_language)
        if not self.enabled or self.client is None:
            return established or "unknown"

        transcript_lines: list[str] = []
        for row in history[-10:]:
            speaker = "PLAYER" if row.get("direction") == "incoming" else "BOT"
            transcript_lines.append(f"{speaker}: {row.get('content', '')}")

        instructions = (
            "You are a language-selection classifier for private Cossacks 3 lobby chat. "
            "Return exactly ONE token: RU, UK, PL, EN, or UNKNOWN. No explanation. "
            "Decide the language the PLAYER wants to use, from meaning and conversation context, not from alphabet alone. "
            "Russian and Ukrainian are frequently written with Latin transliteration, so Latin letters by themselves are NOT evidence of English. "
            "Polish may be written without Polish diacritics. Slang, typos and abbreviated game phrases are common. "
            "Very short or language-neutral messages such as ok, go, +, ?, 5k, 15pt, numbers, a single letter, or a generic greeting may be insufficient evidence. "
            "If there is no established language and the evidence is genuinely insufficient, return UNKNOWN rather than guessing. "
            "If an established language is provided, keep it for ambiguous later messages unless the player clearly switches language or explicitly names another language. "
            "An explicit answer such as English, Polish, Russian, Ukrainian, po polsku, русский, українська, etc. is strong evidence. "
            "Bot messages are NOT evidence of the player's language because the opening advertisement can be bilingual. "
            "Differentiate Russian vs Ukrainian semantically, including transliterated forms, instead of treating all Cyrillic or all Latin text as one language."
        )
        input_text = (
            f"Established player language: {established or 'none'}\n"
            "Recent conversation:\n"
            + "\n".join(transcript_lines)
            + f"\nLatest player message: {incoming}\nClassification:"
        )

        try:
            response = self.client.responses.create(
                model=self.model,
                instructions=instructions,
                input=input_text,
                reasoning={"effort": str(self.bot_config.get("language_reasoning_effort", "low"))},
                text={"verbosity": "low"},
                max_output_tokens=32,
                store=False,
            )
            token = self._extract_output_text(response).strip().upper()
        except Exception as error:
            print(f"[AI LANG] Blad wykrywania jezyka: {error}")
            return established or "unknown"

        mapping = {
            "RU": "ru",
            "RUSSIAN": "ru",
            "UK": "uk",
            "UA": "uk",
            "UKRAINIAN": "uk",
            "PL": "pl",
            "POLISH": "pl",
            "EN": "en",
            "ENGLISH": "en",
            "UNKNOWN": "unknown",
        }
        selected = mapping.get(token, "unknown")
        if selected == "unknown" and established:
            return established
        return selected

    def decide_campaign_action(
        self,
        *,
        campaign_stage: int,
        opener_text: str,
        incoming: str,
        history: list[dict[str, Any]],
        player_segment: str,
        opener_repeat_count: int = 0,
    ) -> str:
        """Semantically route the old Hussars opener/campaign flow."""
        if not self.enabled or self.client is None:
            return "NATURAL"

        transcript_lines: list[str] = []
        for row in history[-10:]:
            speaker = "PLAYER" if row.get("direction") == "incoming" else "BOT"
            transcript_lines.append(f"{speaker}: {row.get('content', '')}")

        allowed_by_stage = {
            0: {
                "STAGE1",
                "ASK_RULES",
                "REPEAT_BEGINNER_OPENER",
                "REPEAT_RULES_OPENER",
                "STOP_ABUSE",
                "NATURAL",
            },
            1: {"STAGE2", "STAGE3", "STOP_ABUSE", "NATURAL"},
            2: {"STAGE3", "STOP_ABUSE", "NATURAL"},
            3: {"STOP_ABUSE", "NATURAL"},
        }
        allowed = set(allowed_by_stage.get(int(campaign_stage), {"STOP_ABUSE", "NATURAL"}))
        if int(opener_repeat_count) >= 1:
            allowed.discard("REPEAT_BEGINNER_OPENER")
            allowed.discard("REPEAT_RULES_OPENER")

        instructions = (
            "You are a routing classifier for a Cossacks 3 Hussars recruitment conversation. "
            "Return exactly ONE action token and nothing else. Understand meaning, typos, slang and transliteration. "
            "The opening question is deliberately bilingual Russian + English, so bot language is not evidence of player language. "
            "STAGE1: stage=0 and the player meaningfully answered the opener. This includes confirming they recently started, "
            "answering which rules they play, saying yes to the rules question, naming rules, saying they play everything, or otherwise giving a substantive answer. "
            "If the bot had to ask which language the player prefers because their substantive answer was language-neutral, and the latest message now only selects a language, "
            "look at the immediately earlier player reply in the transcript. If that earlier reply answered the opener, choose STAGE1 now. "
            "ASK_RULES: stage=0, beginner opener only, when the player clearly says they are not new. "
            "REPEAT_BEGINNER_OPENER or REPEAT_RULES_OPENER: stage=0 only when the reply is just greeting/noise and the opener still has no answer. "
            "STAGE2: stage=1 when the player asks what the system is, how it works, asks to see it, or wants more information. "
            "STAGE3: stage=1 or 2 when the player asks what to do, how to join, how to start or register. "
            "STOP_ABUSE: clear hostile abuse where continuing recruitment is inappropriate. "
            "NATURAL: separate question/topic, ordinary acknowledgement, thanks, closure, or anything that should not advance the campaign. "
            "Never promote Hussars yourself. The program sends the fixed campaign messages."
        )
        input_text = (
            f"Campaign stage: {int(campaign_stage)}\n"
            f"Player segment hint: {player_segment or 'unknown'}\n"
            f"Opener repeat count: {int(opener_repeat_count)}\n"
            f"Actual opener: {opener_text or '[none]'}\n"
            "Recent conversation:\n"
            + "\n".join(transcript_lines)
            + f"\nLatest player message: {incoming}\n"
            + "Allowed actions: "
            + ", ".join(sorted(allowed))
            + "\nAction:"
        )
        try:
            response = self.client.responses.create(
                model=self.model,
                instructions=instructions,
                input=input_text,
                reasoning={"effort": str(self.bot_config.get("language_reasoning_effort", "low"))},
                text={"verbosity": "low"},
                max_output_tokens=40,
                store=False,
            )
            raw = self._extract_output_text(response).strip().upper()
            match = re.search(
                r"\b(STAGE1|STAGE2|STAGE3|ASK_RULES|REPEAT_BEGINNER_OPENER|REPEAT_RULES_OPENER|STOP_ABUSE|NATURAL)\b",
                raw,
            )
            if match and match.group(1) in allowed:
                return match.group(1)
            print(f"[AI ROUTER] Niepoprawna decyzja: {raw!r}. Uzywam NATURAL.")
        except Exception as error:
            print(f"[AI ROUTER] Blad klasyfikacji: {error}. Uzywam NATURAL.")
        return "NATURAL"

    def should_reply_to_player(
        self,
        incoming: str,
        history: list[dict[str, Any]],
    ) -> bool:
        """Return True only when the player's latest message actually needs a reply.

        After the community/Discord invite has been sent, the recruiter should be
        quiet by default. Reactions and acknowledgements such as "+", "ok",
        "thanks", "nice", a greeting, or a plain statement do not start another
        bot message. We answer only when the player asks a real question, requests
        information/help/a link, or is answering a question the bot explicitly
        asked (for example the language-selection prompt).
        """
        cleaned = " ".join(str(incoming).replace("\r", " ").replace("\n", " ").split()).strip()
        if not cleaned:
            return False

        # Conservative local fallback. In normal operation the AI classifier below
        # is used, but this keeps the intended silence if OpenAI is unavailable.
        def fallback() -> bool:
            lowered = cleaned.casefold().strip()
            acknowledgement_only = {
                "+", "++", "ok", "okay", "k", "yes", "no", "yep", "nope",
                "thanks", "thank you", "thx", "ty", "nice", "cool", "great",
                "lol", "haha", "da", "net", "ага", "спасибо", "спс", "дякую",
                "так", "ні", "dzieki", "dzięki", "tak", "nie",
            }
            if lowered in acknowledgement_only:
                return False
            if "?" in cleaned:
                return True
            words = set(re.findall(r"[\w']+", lowered, flags=re.UNICODE))
            request_words = {
                "what", "how", "where", "why", "who", "when", "which", "help",
                "link", "invite", "discord", "explain", "tell",
                "co", "jak", "gdzie", "dlaczego", "kto", "kiedy", "który", "ktory",
                "pomoc", "pomóż", "pomoz", "link", "discord",
                "что", "как", "где", "почему", "кто", "когда", "какой", "помоги",
                "ссылка", "дискорд", "расскажи", "объясни",
                "що", "як", "де", "чому", "хто", "коли", "який", "допоможи",
                "посилання", "дискорд", "розкажи", "поясни",
            }
            return bool(words.intersection(request_words))

        if not self.enabled or self.client is None:
            return fallback()

        transcript_lines: list[str] = []
        for row in history[-8:]:
            speaker = "PLAYER" if row.get("direction") == "incoming" else "BOT"
            transcript_lines.append(f"{speaker}: {row.get('content', '')}")

        instructions = (
            "You are a strict reply-gating classifier for a Cossacks 3 community recruiter. "
            "Return exactly one token: REPLY or IGNORE. No explanation. "
            "The community/Discord invitation has already been sent, so the bot must now stay silent by default. "
            "Return REPLY only when the player's latest message genuinely asks a question, requests information, asks for help, asks for the Discord/link, asks what the community is, or otherwise clearly requests an answer. "
            "Also return REPLY when the latest player message is a direct answer to a question the BOT explicitly asked immediately before, such as choosing a requested language. "
            "Return IGNORE for acknowledgements, reactions, greetings, thanks, approval, a plus sign, emoji, laughter, short confirmations, game-rule statements, or ordinary statements that do not request an answer. "
            "Examples that must be IGNORE: +, ok, okay, thanks, nice, cool, yes, da, ага, 5k 15pt, I play 20pt. "
            "Examples that must be REPLY: what is this?, who are you?, how do I join?, discord?, send link, can you help?, explain this. "
            "Do not interpret the bot's advertisement itself as a reason to reply."
        )
        input_text = (
            "Recent conversation:\n"
            + "\n".join(transcript_lines)
            + f"\nLatest player message: {cleaned}\nDecision:"
        )

        try:
            response = self.client.responses.create(
                model=self.model,
                instructions=instructions,
                input=input_text,
                reasoning={"effort": "minimal"},
                text={"verbosity": "low"},
                max_output_tokens=16,
                store=False,
            )
            token = self._extract_output_text(response).strip().upper()
            if token == "REPLY":
                return True
            if token == "IGNORE":
                return False
        except Exception as error:
            print(f"[AI GATE] Blad oceny czy odpowiadac: {error}")

        return fallback()

    def reply(
        self,
        nick: str,
        incoming: str,
        history: list[dict[str, Any]],
        language: str,
        player_context: dict[str, Any] | None = None,
    ) -> tuple[str, bool]:
        language = normalize_language_code(language)
        if language not in {"ru", "uk", "pl", "en"}:
            return self._fallback_reply(incoming, "en"), False
        if not self.enabled or self.client is None:
            return self._fallback_reply(incoming, language), False

        transcript_lines: list[str] = []
        for row in history[-12:]:
            speaker = "PLAYER" if row["direction"] == "incoming" else "BOT"
            transcript_lines.append(f"{speaker}: {row['content']}")

        language_name = self.LANGUAGE_NAMES[language]
        instructions = (
            "You are a helpful community recruiter speaking privately with players inside the Cossacks 3 multiplayer lobby. "
            f"Reply ONLY in {language_name}. The language is selected separately, do not second-guess it. "
            "The purpose of the conversation is a new Cossacks 3 community for UA/PL/EN players. "
            "The community helps people find games more easily and faster, and new players can get help learning the game. "
            f"The current Discord invite is {DISCORD_INVITE}. "
            "The player has already received the community Discord invite. Do not repeat the advertisement or link without a reason. "
            "If the player asks what the Discord/community is for, explain it naturally. If they ask for the invite or how to join, give the current invite. "
            "Do not proactively promote old Hussars systems, hussars.eu, rankings, registration, or any old Hussars campaign. "
            "Answer the player's actual message first. Keep the conversation natural and concise. "
            "Never tell the player that their wins, profile statistics or recruitment segment were inspected. "
            "If directly asked whether you are a bot or AI, answer truthfully and briefly. Never claim to be a specific human. "
            "Never request passwords, game keys, payment data or other secrets. Never invent facts. "
            "Keep replies concise and natural. No markdown, bullets or emoji. Avoid em dashes and en dashes. "
            "The knowledge below is supporting background, but the fixed stage messages and campaign state above take priority. "
            "\n\nHUSSARS AND GAME KNOWLEDGE\n" + self.knowledge + "\nEND OF KNOWLEDGE"
        )
        context = player_context or {}
        segment = str(context.get("player_segment") or "unknown")
        campaign_stage = int(context.get("campaign_stage") or 0)
        pending_opener_text = str(context.get("pending_opener_text") or "")
        input_text = (
            f"Player nickname: {nick}\n"
            f"Reply language: {language_name}\n"
            f"Internal player segment: {segment}\n"
            f"Campaign stage: {campaign_stage}\n"
            f"Pending opener: {pending_opener_text or 'none'}\n"
            "Recent conversation:\n"
            + "\n".join(transcript_lines)
            + f"\nLatest player message: {incoming}\nReply:"
        )

        try:
            response = self.client.responses.create(
                model=self.model,
                instructions=instructions,
                input=input_text,
                reasoning={"effort": self.reasoning_effort},
                text={"verbosity": self.verbosity},
                max_output_tokens=max(192, min(self.max_output_tokens, 600)),
                store=False,
            )
            result = self._clean_reply(self._extract_output_text(response))
            if not result:
                raise RuntimeError("Model nie zwrocil tekstu.")
            return result, True
        except Exception as error:
            print(f"[AI] Blad modelu, uzywam odpowiedzi awaryjnej: {error}")
            return self._fallback_reply(incoming, language), False

    @staticmethod
    def _extract_output_text(response: Any) -> str:
        direct = getattr(response, "output_text", None)
        if isinstance(direct, str) and direct.strip():
            return direct.strip()

        parts: list[str] = []
        for item in getattr(response, "output", None) or []:
            if str(getattr(item, "type", "")) != "message":
                continue
            for content in getattr(item, "content", None) or []:
                if str(getattr(content, "type", "")) != "output_text":
                    continue
                value = getattr(content, "text", "")
                if isinstance(value, str) and value:
                    parts.append(value)
        return "".join(parts).strip()

    @staticmethod
    def _clean_reply(value: str) -> str:
        cleaned = value.replace("—", ". ").replace("–", ". ")
        cleaned = re.sub(r"\s+-\s+", ". ", cleaned)
        cleaned = " ".join(cleaned.replace("\r", " ").replace("\n", " ").split())
        cleaned = re.sub(r"^[\-*•]+\s*", "", cleaned)
        cleaned = cleaned.strip(" \t\"'")
        if len(cleaned) <= 700:
            return cleaned

        shortened = cleaned[:700]
        sentence_end = max(shortened.rfind(". "), shortened.rfind("! "), shortened.rfind("? "))
        if sentence_end >= 350:
            return shortened[: sentence_end + 1].strip()
        return shortened.rsplit(" ", 1)[0].rstrip(" ,;:-") + "."

    @classmethod
    def _fallback_reply(cls, incoming: str, language: str) -> str:
        language = normalize_language_code(language) or "en"
        replies = {
            "en": f"I can help with Cossacks 3 and the player community. Discord: {DISCORD_INVITE}",
            "pl": f"Mogę pomóc w sprawach Cossacks 3 i społeczności graczy. Discord: {DISCORD_INVITE}",
            "ru": f"Могу помочь с Cossacks 3 и сообществом игроков. Discord: {DISCORD_INVITE}",
            "uk": f"Можу допомогти з Cossacks 3 і спільнотою гравців. Discord: {DISCORD_INVITE}",
        }
        return replies.get(language, replies["en"])


class RecruiterBot:
    def __init__(
        self,
        config: dict[str, Any],
        on_community_room_created: Callable[[], list[int]] | None = None,
    ) -> None:
        self.config = config
        # Jeden globalny przelacznik. False: zadnego polaczenia z Discordem,
        # ntfy zwiazanego z Discordem, powiadomien o pokojach ani zaproszen DM.
        self.discord_features_enabled = bool(
            config.get("discord_features", {}).get("enabled", False)
        )
        self.on_community_room_created = (
            on_community_room_created if self.discord_features_enabled else None
        )
        self.cossacks = config["cossacks"]
        self.bot_config = config.get("bot", {})
        self.database = RecruitmentDatabase(
            config["database"],
            beginner_win_threshold=int(self.bot_config.get("beginner_win_threshold", 60)),
        )
        self.ai = AIResponder(config.get("ai", {}), self.bot_config)
        self.discord_config = config.get("discord_notifications", {})
        self.discord = DiscordNotifier({
            **self.discord_config,
            "enabled": self.discord_features_enabled
            and bool(self.discord_config.get("enabled", False)),
        })
        self.ntfy_config = config.get("ntfy_notifications", {})
        # ntfy w tym programie sluzy do alarmow pokoju powiazanego z Discordem.
        self.ntfy = NtfyNotifier({
            **self.ntfy_config,
            "enabled": self.discord_features_enabled
            and bool(self.ntfy_config.get("enabled", False)),
        })

        self.stop_event = threading.Event()
        self.connected_event = threading.Event()
        self.socket_lock = threading.Lock()
        self.state_lock = threading.Lock()
        self.sock: socket.socket | None = None
        self.my_id: int | None = None
        self.my_nick: str = ""
        self.players: dict[int, LobbyPlayer] = {}
        self.pending_contacts: dict[int, float] = {}
        self.pending_contact_modes: dict[int, str] = {}

        # Dodatkowe zapytania 0x192 -> 0x193 dla graczy, dla ktorych
        # poczatkowa lista lobby nie zawiera opcjonalnego score ps/pw/pg.
        # Jedna proba na gracza na polaczenie; brak score po odpowiedzi/timeout
        # pozostawia bezpieczny segment "unknown".
        self.pending_stat_requests: dict[int, float] = {}
        self.stat_requests_sent_at: dict[int, float] = {}
        self.stat_requests_completed: set[int] = set()
        self.last_stat_request_sent_at = 0.0
        self.console_queue: queue.Queue[str] = queue.Queue()
        # Rekrutacja przez prywatne wiadomosci gry jest niezalezna od API Discorda.
        # Integracje Discord/ntfy pozostaja wylaczone przez discord_features.enabled.
        # Domyslnie OFF; wlaczaj recznie komenda 'auto on'.
        self.auto_contact = bool(self.bot_config.get("auto_contact", False))
        self.show_lobby_events = bool(self.bot_config.get("show_lobby_events", False))
        self.last_initial_sent_at = 0.0
        self.initial_auto_batch_started = False
        self.console_visible_conversations: set[int] = set()

        # Stan promocyjnego pokoju. Standardowe zdarzenia pokoju nie sa
        # wypisywane do konsoli; recruiter ma pozostac czytelny.
        self.room_ad_active = False
        self.room_ad_last_bump_at = 0.0
        self.room_ad_bump_due_at = 0.0
        # Oddzielny timer, by animacja 0.2 s nie zależala od receive_timeout
        # (socket moze czekac 0.5 s na nastepny pakiet).
        room_ad_options = config.get("room_ad", {})
        self.room_ad_lock = threading.RLock()
        self.room_ad_animation_wakeup = threading.Event()
        self.room_ad_hub_enabled = bool(room_ad_options.get("hub_enabled", True))
        requested_interval = float(room_ad_options.get("hub_interval_seconds", ROOM_AD_HUB_DEFAULT_INTERVAL))
        self.room_ad_hub_interval = max(
            ROOM_AD_HUB_MIN_INTERVAL, min(ROOM_AD_HUB_MAX_INTERVAL, requested_interval)
        )
        self.room_ad_hub_position = 0
        self.room_ad_hub_direction = 1
        self.room_ad_last_frame_at = 0.0

        # Niezalezny watcher pokoju 4v4 tworzonego przez graczy.
        self.community_room_marker = str(
            self.discord_config.get("room_name_contains", COMMUNITY_ROOM_DEFAULT_MARKER)
        ).strip() or COMMUNITY_ROOM_DEFAULT_MARKER
        self.community_room_monitor_delay_seconds = max(
            0.0,
            float(
                self.discord_config.get(
                    "monitor_delay_seconds",
                    COMMUNITY_ROOM_DEFAULT_MONITOR_DELAY_SECONDS,
                )
            ),
        )
        self.community_room_monitor_enable_at = 0.0
        self.community_rooms: dict[int, CommunityRoomState] = {}
        self.community_pending_notifications: list[
            tuple[float, dict[str, Any], list[int] | None]
        ] = []
        self.community_pending_ntfy_notifications: list[tuple[float, str, str]] = []

    @property
    def encoding(self) -> str:
        return str(self.bot_config.get("message_encoding", "latin1"))

    @property
    def ascii_only(self) -> bool:
        return bool(self.bot_config.get("ascii_only", True))

    @property
    def max_message_bytes(self) -> int:
        return int(self.bot_config.get("max_message_bytes", 230))

    def run(self) -> None:
        self.database.initialize()
        print(f"[DB] Gotowe. Baza: {self.database.database} na {self.database.host}:{self.database.port}")

        network_thread = threading.Thread(target=self._network_loop, name="cossacks-network", daemon=True)
        input_thread = threading.Thread(target=self._input_loop, name="console-input", daemon=True)
        hub_thread = threading.Thread(target=self._room_ad_animation_loop, name="hub-animation", daemon=True)
        network_thread.start()
        hub_thread.start()
        input_thread.start()

        print(
            "[DISCORD] Integracja "
            + ("WLACZONA" if self.discord_features_enabled else "WYLACZONA")
            + ". Zmiana: recruiter_config.json -> discord_features.enabled."
        )
        self._print_help()
        try:
            while not self.stop_event.is_set():
                try:
                    command = self.console_queue.get(timeout=0.5)
                except queue.Empty:
                    continue
                self._handle_command(command)
        except KeyboardInterrupt:
            pass
        finally:
            self.stop_event.set()
            self.room_ad_animation_wakeup.set()
            self._close_socket()
            print("[BOT] Zatrzymano.")

    def _input_loop(self) -> None:
        while not self.stop_event.is_set():
            try:
                command = input("bot> ").strip()
            except (EOFError, OSError):
                self.stop_event.set()
                return
            self.console_queue.put(command)

    def _network_loop(self) -> None:
        reconnect_delay = int(self.bot_config.get("reconnect_delay_seconds", 5))
        while not self.stop_event.is_set():
            try:
                self._connect_and_receive()
            except Exception as error:
                if not self.stop_event.is_set():
                    print(f"[COSSACKS] Polaczenie przerwane: {error}")
            finally:
                self.connected_event.clear()
                with self.room_ad_lock:
                    self.room_ad_active = False
                self.room_ad_animation_wakeup.set()
                self._close_socket()

            if not self.stop_event.is_set():
                print(f"[COSSACKS] Ponowna proba za {reconnect_delay} s...")
                self.stop_event.wait(reconnect_delay)

    def _connect_and_receive(self) -> None:
        server_ip = str(self.cossacks.get("server_ip", "138.201.198.174"))
        server_port = int(self.cossacks.get("server_port", 31523))
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.settimeout(float(self.cossacks.get("connect_timeout", 10)))
        print(f"[COSSACKS] Laczenie z {server_ip}:{server_port}...")
        sock.connect((server_ip, server_port))
        sock.settimeout(float(self.cossacks.get("receive_timeout", 0.5)))

        with self.socket_lock:
            self.sock = sock

        login_packet = self._login(sock)
        self.my_id = int(login_packet.id1)
        self.my_nick, initial_players = self._parse_login_packet(login_packet.body)
        initial_community_rooms = (
            self._parse_initial_community_rooms(login_packet.body)
            if self.discord_features_enabled else []
        )

        # Stan dodatkowych odczytow statystyk jest per-polaczenie. Po reconnect
        # mozemy ponownie wykonac jedna bezpieczna probe dla nadal nieznanych graczy.
        with self.state_lock:
            self.pending_stat_requests.clear()
            self.stat_requests_sent_at.clear()
            self.stat_requests_completed.clear()
        self.last_stat_request_sent_at = 0.0

        self.connected_event.set()
        print(f"[COSSACKS] Zalogowano jako {self.my_nick} (ID {self.my_id}).")

        for player in initial_players:
            self._observe_player(
                player.player_id,
                player.nick,
                player.status,
                allow_schedule=not self.auto_contact,
                score_raw=player.score_raw,
                ranked_score=player.ranked_score,
                ranked_wins=player.ranked_wins,
                ranked_games=player.ranked_games,
                overall_score=player.overall_score,
                overall_games=player.overall_games,
                overall_wins=player.overall_wins,
                segment=player.segment,
            )

        refresh_count = self._queue_all_unknown_stats_refreshes()
        if refresh_count:
            print(
                f"[STATS] Zaplanowano dodatkowe sprawdzenie {refresh_count} graczy "
                f"bez zwyklego Wins (0x192 -> 0x193)."
            )

        if self.auto_contact and not self.initial_auto_batch_started:
            self.initial_auto_batch_started = True
            scheduled_count = self._start_initial_auto_batch()
            print(
                f"[AUTO] Poczatkowa kolejka: {scheduled_count} graczy, "
                "kazdy dostal losowe opoznienie kontaktu z configu."
            )

        # Po kazdym poprawnym logowaniu tworzymy promocyjny pokoj
        # na tym samym koncie i tym samym sockecie.
        with self.room_ad_lock:
            self.room_ad_active = False
            self.room_ad_bump_due_at = 0.0
            self.room_ad_hub_position = 0
            self.room_ad_hub_direction = 1
            self.room_ad_last_frame_at = 0.0
        self.community_rooms.clear()
        self.community_pending_notifications.clear()
        self.community_room_monitor_enable_at = (
            time.monotonic() + self.community_room_monitor_delay_seconds
        )
        if self.discord_features_enabled:
            self._seed_initial_community_rooms(initial_community_rooms)
        self._room_ad_create()

        while not self.stop_event.is_set():
            self._process_room_ad_bump()
            if self.discord_features_enabled:
                self._process_community_room_notifications()

            # Statystyki maja pierwszenstwo przed cold openerem, aby przed wysylka
            # poznac zwykly licznik Wins z pokoju, jesli serwer go udostepnia.
            self._process_pending_stat_requests()
            self._process_due_contacts()
            try:
                packet = recv_packet(sock)
            except socket.timeout:
                continue
            self._handle_packet(packet)

    # ------------------------------------------------------------------
    # PROMOCYJNY POKOJ - wspoldzieli socket z recruiterem
    # ------------------------------------------------------------------

    def _room_ad_title(self) -> str:
        """Staly dlugoscia tytul; jedynie pozycja HUB zmienia sie miedzy nawiasami."""
        with self.room_ad_lock:
            position = self.room_ad_hub_position
        max_position = ROOM_AD_HUB_TRACK_WIDTH - len(ROOM_AD_HUB_TEXT)
        if not 0 <= position <= max_position:
            raise ValueError("Nieprawidlowa pozycja HUB.")
        moving = (
            " " * position
            + ROOM_AD_HUB_TEXT
            + " " * (max_position - position)
        )
        # Uklad z pierwszej wersji animacji, sprzed przywracania podwojnych spacji.
        # Pojedyncze spacje wokol separatorow |, bez zmiany linku.
        title = (
            f"UA | PL | EN | ({moving}) {DISCORD_INVITE} "
            "| NOOB | REGULAR | PRO |"
        )
        return title

    def _room_ad_password_payload(self) -> str:
        # Nie zmieniamy koloru co kilka sekund. Tylko czerwony JOIN,
        # w stylu sans13 (dokladnie jak na zrzucie uzytkownika).
        return (
            "x\t  "
            f"%color({ROOM_AD_JOIN_COLOR})%%style({ROOM_AD_JOIN_STYLE})%"
            + ROOM_AD_RED_BANNER
            + "%color(default)%"
            "\t"
        )

    def _room_ad_description(self) -> str:
        description = (
            f'"{self._room_ad_title()}"\t'
            f'"{self._room_ad_password_payload()}"\t'
            f'{ROOM_AD_BUILD}'
        )
        encoded_length = len(description.encode("ascii"))
        if encoded_length > ROOM_AD_TITLE_MAX_BYTES:
            raise ValueError(
                f"Opis pokoju ma {encoded_length} B; protokol dopuszcza "
                f"maksymalnie {ROOM_AD_TITLE_MAX_BYTES} B."
            )
        return description

    def _room_ad_create_body(self) -> bytes:
        desc = self._room_ad_description()
        return (
            pi(ROOM_AD_CREATE_VALUE)
            + pb(0)
            + self._encode_protocol_field(desc)
            + self._encode_protocol_field("0")
            + pi(0)
            + ps(0)
        )

    def _room_ad_create(self) -> None:
        """Utworz pokoj po zalogowaniu. Bez standardowych logow w konsoli."""
        if self.my_id is None:
            return
        try:
            self._send_raw(0x019C, self.my_id, 0, self._room_ad_create_body())
        except Exception as error:
            print(f"[ROOM ERROR] Nie udalo sie utworzyc pokoju: {error}")

    def _room_ad_update_body(self) -> bytes:
        """0x1AA: aktualizacja istniejacego pokoju bez leave/create."""
        return (
            self._encode_protocol_field(self._room_ad_description())
            + self._encode_protocol_field("0")
            + b"\x00" * 6
        )

    def _room_ad_advance_hub(self) -> None:
        """Odbicie HUB od brzegow nawiasow, bez zmiany dlugosci tytulu."""
        with self.room_ad_lock:
            max_position = ROOM_AD_HUB_TRACK_WIDTH - len(ROOM_AD_HUB_TEXT)
            next_position = self.room_ad_hub_position + self.room_ad_hub_direction
            if next_position > max_position or next_position < 0:
                self.room_ad_hub_direction *= -1
                next_position = self.room_ad_hub_position + self.room_ad_hub_direction
            self.room_ad_hub_position = next_position

    def _room_ad_animation_loop(self) -> None:
        """Odmierzaj co np. 0.2 s niezaleznie od blokujacego odczytu socketu."""
        while not self.stop_event.is_set():
            with self.room_ad_lock:
                enabled = self.room_ad_hub_enabled
                interval = self.room_ad_hub_interval
                last_frame_at = self.room_ad_last_frame_at
                active = self.room_ad_active and self.connected_event.is_set()
            if not enabled or not active:
                self.room_ad_animation_wakeup.wait(0.2)
                self.room_ad_animation_wakeup.clear()
                continue

            remaining = max(0.0, last_frame_at + interval - time.monotonic())
            if self.room_ad_animation_wakeup.wait(remaining):
                self.room_ad_animation_wakeup.clear()
                continue

            # Ten lock porzadkuje wysylki wzgledem leave+create podczas bumpa.
            with self.room_ad_lock:
                if not (self.room_ad_active and self.connected_event.is_set()
                        and self.room_ad_hub_enabled):
                    continue
                now = time.monotonic()
                if now - self.room_ad_last_frame_at < self.room_ad_hub_interval:
                    continue
                self.room_ad_last_frame_at = now
                self._room_ad_advance_hub()
                if self.my_id is None:
                    continue
                try:
                    self._send_raw(0x01AA, self.my_id, 0, self._room_ad_update_body())
                except Exception as error:
                    print(f"[ROOM ERROR] Nie udalo sie przesunac HUB: {error}")
                    # Krotka przerwa po bledzie, bez blokowania callbackow pokoju.
                    self.room_ad_last_frame_at = time.monotonic() + 0.5

    def _room_ad_fast_recreate(self) -> None:
        """Prawdziwy bump: leave + create back-to-back w jednym sendall()."""
        if self.my_id is None:
            return

        create_body = self._room_ad_create_body()
        leave_packet = pi(0) + ps(0x01A0) + pi(self.my_id) + pi(0)
        create_packet = (
            pi(len(create_body))
            + ps(0x019C)
            + pi(self.my_id)
            + pi(0)
            + create_body
        )

        with self.socket_lock:
            if self.sock is None:
                raise ConnectionError("Brak polaczenia z Cossacks.")
            self.sock.sendall(leave_packet + create_packet)

    @staticmethod
    def _parse_normal_room_description(desc: str) -> tuple[str, str] | None:
        """Odczytaj pelna nazwe oraz haslo z formatu "name"\t"password"\tBUILD."""
        if not desc.startswith('"'):
            return None

        parts = desc.split("\t", 2)
        if len(parts) < 2:
            return None

        title_field, password_field = parts[0], parts[1]
        if (
            len(title_field) < 2
            or not title_field.startswith('"')
            or not title_field.endswith('"')
            or len(password_field) < 2
            or not password_field.startswith('"')
            or not password_field.endswith('"')
        ):
            return None

        # Zachowujemy pelna nazwe i haslo bez skracania/stripowania.
        title = title_field[1:-1]
        password = password_field[1:-1]
        if not title:
            return None
        return title, password

    def _room_ad_parse_normal_room(self, body: bytes) -> tuple[str, str] | None:
        """Z 0x19D wyciagnij pelna nazwe i haslo normalnego pokoju."""
        try:
            if len(body) < 6:
                return None
            desc_raw, _offset = read_byte_string_raw(body, 5)
            desc = desc_raw.decode("latin1", errors="replace")
        except Exception:
            return None
        return self._parse_normal_room_description(desc)

    def _room_ad_parse_normal_title(self, body: bytes) -> str | None:
        """Kompatybilny helper dla istniejacej logiki bumpowania reklamy."""
        parsed = self._room_ad_parse_normal_room(body)
        return parsed[0] if parsed is not None else None

    def _room_ad_handle_19d(self, packet: Packet) -> None:
        """Reaguj na powstanie normalnego pokoju, ale niczego nie loguj."""
        if self.my_id is None:
            return

        now = time.monotonic()

        if packet.id1 == self.my_id:
            with self.room_ad_lock:
                self.room_ad_active = True
                self.room_ad_last_bump_at = now
                self.room_ad_bump_due_at = 0.0
                self.room_ad_last_frame_at = now
            self.room_ad_animation_wakeup.set()
            return

        if not self.room_ad_active:
            return

        title = self._room_ad_parse_normal_title(packet.body)
        if title is None:
            return

        # Zbieramy burst nowych pokojow, a jednoczesnie respektujemy cooldown.
        due = max(
            now + ROOM_AD_BUMP_DEBOUNCE_SECONDS,
            self.room_ad_last_bump_at + ROOM_AD_BUMP_COOLDOWN_SECONDS,
        )
        if self.room_ad_bump_due_at <= 0.0:
            self.room_ad_bump_due_at = due
        else:
            self.room_ad_bump_due_at = max(self.room_ad_bump_due_at, due)

    def _room_ad_handle_1a1(self, packet: Packet) -> None:
        if self.my_id is not None and packet.id1 == self.my_id:
            with self.room_ad_lock:
                self.room_ad_active = False
            self.room_ad_animation_wakeup.set()

    def _process_room_ad_bump(self) -> None:
        """Wykonaj zaplanowany bump poza obsluga samego pakietu."""
        if not self.room_ad_active or self.room_ad_bump_due_at <= 0.0:
            return

        now = time.monotonic()
        if now < self.room_ad_bump_due_at:
            return

        with self.room_ad_lock:
            self.room_ad_bump_due_at = 0.0
            self.room_ad_active = False
            self.room_ad_last_bump_at = now
            try:
                self._room_ad_fast_recreate()
            except Exception as error:
                print(f"[ROOM ERROR] Nie udalo sie odswiezyc pozycji pokoju: {error}")
        self.room_ad_animation_wakeup.set()

    # ------------------------------------------------------------------
    # COMMUNITY 4V4 ROOM WATCHER
    # ------------------------------------------------------------------

    def _is_community_room_title(self, title: str | None) -> bool:
        return bool(title and self.community_room_marker in title)

    def _community_player_name(self, player_id: int) -> str:
        with self.state_lock:
            player = self.players.get(player_id)
        if player is not None and player.nick:
            return player.nick
        return f"ID {player_id}"

    def _queue_community_notification(
        self,
        embed: dict[str, Any],
        user_mentions: list[int] | None = None,
    ) -> None:
        # Timer dotyczy tylko watchera community. Zdarzenia odebrane w pierwszych
        # sekundach nie przepadaja - czekaja lokalnie do chwili aktywacji.
        due_at = max(time.monotonic(), self.community_room_monitor_enable_at)
        self.community_pending_notifications.append((due_at, embed, user_mentions))

    def _queue_community_ntfy_notification(self, title: str, content: str) -> None:
        due_at = max(time.monotonic(), self.community_room_monitor_enable_at)
        self.community_pending_ntfy_notifications.append((due_at, title, content))

    def _process_community_room_notifications(self) -> None:
        now = time.monotonic()

        if self.community_pending_notifications:
            ready: list[tuple[dict[str, Any], list[int] | None]] = []
            waiting: list[tuple[float, dict[str, Any], list[int] | None]] = []
            for due_at, embed, user_mentions in self.community_pending_notifications:
                if due_at <= now:
                    ready.append((embed, user_mentions))
                else:
                    waiting.append((due_at, embed, user_mentions))
            self.community_pending_notifications = waiting
            for embed, user_mentions in ready:
                self.discord.send_embed(embed, user_mentions=user_mentions)

        if self.community_pending_ntfy_notifications:
            ready_push: list[tuple[str, str]] = []
            waiting_push: list[tuple[float, str, str]] = []
            for due_at, title, content in self.community_pending_ntfy_notifications:
                if due_at <= now:
                    ready_push.append((title, content))
                else:
                    waiting_push.append((due_at, title, content))
            self.community_pending_ntfy_notifications = waiting_push
            for title, content in ready_push:
                self.ntfy.send(title, content)

    @staticmethod
    def _community_password_display(room: CommunityRoomState) -> str:
        if room.password is None:
            return "Not detected"
        if room.password == "":
            return "No password"
        return room.password

    @staticmethod
    def _community_room_title_for_discord(title: str) -> str:
        # W powiadomieniach Discord ukrywamy sam link zaproszenia.
        # Oryginalna nazwa pokoju pozostaje bez zmian w stanie watchera,
        # wiec wykrywanie po aktualnym kodzie zaproszenia nadal dziala.
        invite_code = DISCORD_INVITE.rsplit("/", 1)[-1]
        return re.sub(
            rf"(?i)(?:https?://)?(?:www\.)?discord\.gg/{re.escape(invite_code)}",
            "",
            title,
        )

    @staticmethod
    def _community_code(value: str) -> str:
        # Avoid breaking Discord inline code formatting if a room title/nick contains a backtick.
        return str(value).replace("`", "ˋ")

    def _community_room_created_message(self, room: CommunityRoomState) -> dict[str, Any]:
        room_title = self._community_code(self._community_room_title_for_discord(room.title).strip())
        password = self._community_code(self._community_password_display(room))
        return {
            "title": "🎮  4v4 ROOM OPEN",
            "description": "**A new Cossacks 3 game is ready to fill.**",
            "color": 0x2ECC71,
            "fields": [
                {"name": "ROOM", "value": f"`{room_title}`", "inline": False},
                {"name": "PASSWORD", "value": f"`{password}`", "inline": True},
                {"name": "PLAYERS", "value": f"**{min(room.player_count, COMMUNITY_ROOM_MAX_PLAYERS)} / {COMMUNITY_ROOM_MAX_PLAYERS}**", "inline": True},
            ],
            "footer": {"text": "Open Cossacks 3 and join from the multiplayer lobby"},
        }

    def _community_player_joined_message(
        self,
        room: CommunityRoomState,
        player_id: int,
    ) -> dict[str, Any]:
        nick = self._community_code(self._community_player_name(player_id))
        room_title = self._community_code(self._community_room_title_for_discord(room.title).strip())
        password = self._community_code(self._community_password_display(room))
        shown_count = min(room.player_count, COMMUNITY_ROOM_MAX_PLAYERS)
        return {
            "title": f"➕  {nick} joined",
            "description": f"**{shown_count} / {COMMUNITY_ROOM_MAX_PLAYERS} players** are now in the room.",
            "color": 0x3498DB,
            "fields": [
                {"name": "ROOM", "value": f"`{room_title}`", "inline": True},
                {"name": "PASSWORD", "value": f"`{password}`", "inline": True},
            ],
        }

    def _community_room_full_message(self, room: CommunityRoomState) -> dict[str, Any]:
        room_title = self._community_code(self._community_room_title_for_discord(room.title).strip())
        password = self._community_code(self._community_password_display(room))
        return {
            "title": "🔔  ROOM FULL — 8 / 8",
            "description": "**Everyone is in. Time to start the game.**",
            "color": 0xF1C40F,
            "fields": [
                {"name": "ROOM", "value": f"`{room_title}`", "inline": False},
                {"name": "PASSWORD", "value": f"`{password}`", "inline": True},
                {"name": "PLAYERS", "value": "**8 / 8**", "inline": True},
            ],
        }

    def _community_room_full_ntfy_message(self, room: CommunityRoomState) -> str:
        room_title = self._community_room_title_for_discord(room.title).strip()
        return (
            "4v4 room is full (8/8). Time to play!\n"
            f"Room: {room_title}"
        )

    def _community_get_or_create_room(
        self,
        host_id: int,
        title: str,
        password: str | None = None,
    ) -> tuple[CommunityRoomState, bool]:
        room = self.community_rooms.get(host_id)
        created = room is None
        if room is None:
            room = CommunityRoomState(
                host_id=host_id,
                title=title,
                password=password,
                player_ids={host_id},
            )
            self.community_rooms[host_id] = room
        else:
            room.title = title
            if password is not None:
                room.password = password
            room.player_ids.add(host_id)
        return room, created

    def _community_maybe_notify_full(self, room: CommunityRoomState) -> None:
        if room.player_count >= COMMUNITY_ROOM_MAX_PLAYERS and not room.full_notified:
            room.full_notified = True
            # Na Discordzie zwykla informacja, bez @everyone/@here.
            self._queue_community_notification(self._community_room_full_message(room))
            # Osobny push wysokiego priorytetu przez ntfy - to jest kanal
            # przeznaczony na dzwiekowy alarm dopiero po osiagnieciu 8/8.
            self._queue_community_ntfy_notification(
                "Cossacks 3 - 4v4 full (8/8)",
                self._community_room_full_ntfy_message(room),
            )
        elif room.player_count < COMMUNITY_ROOM_MAX_PLAYERS:
            # Jezeli ktos wyjdzie, kolejne realne ponowne 8/8 moze znowu powiadomic.
            room.full_notified = False

    def _parse_initial_community_rooms(
        self,
        body: bytes,
    ) -> list[tuple[int, str, str, set[int]]]:
        """Odczytaj target room takze z poczatkowego 0x19B po reconnect/loginie."""
        rooms: list[tuple[int, str, str, set[int]]] = []
        try:
            offset = 0
            if offset >= len(body):
                return rooms
            offset += 1  # response code
            _my_nick, offset = read_byte_string_raw(body, offset)
            _my_score, offset = read_byte_string_raw(body, offset)
            if offset + 20 > len(body):
                return rooms
            offset += 20
            _my_props, offset = read_byte_string_raw(body, offset)

            # players section
            while offset + 4 <= len(body):
                player_id, offset = read_u32(body, offset)
                if player_id == 0:
                    break
                if offset >= len(body):
                    return rooms
                offset += 1
                _nick, offset = read_byte_string_raw(body, offset)
                _score, offset = read_byte_string_raw(body, offset)
                _props, offset = read_byte_string_raw(body, offset)
                if offset + 28 > len(body):
                    return rooms
                offset += 28

            # open rooms section; host_id==0 konczy caly pakiet.
            while offset + 4 <= len(body):
                host_id, offset = read_u32(body, offset)
                if host_id == 0:
                    break
                _constant, offset = read_u32(body, offset)
                desc_raw, offset = read_byte_string_raw(body, offset)
                _info_raw, offset = read_byte_string_raw(body, offset)
                if offset + 6 > len(body):
                    break
                offset += 6
                player_count, offset = read_u32(body, offset)
                if player_count > 64:
                    break
                player_ids: set[int] = set()
                for _ in range(int(player_count)):
                    player_id, offset = read_u32(body, offset)
                    player_ids.add(int(player_id))

                desc = desc_raw.decode("latin1", errors="replace")
                parsed_desc = self._parse_normal_room_description(desc)
                if parsed_desc is None:
                    continue
                title, password = parsed_desc
                if self._is_community_room_title(title):
                    player_ids.add(int(host_id))
                    rooms.append((int(host_id), title, password, player_ids))
        except Exception as error:
            print(f"[4V4] Nie udalo sie odczytac pokojow z poczatkowego lobby: {error}")
        return rooms

    def _seed_initial_community_rooms(
        self,
        rooms: list[tuple[int, str, str, set[int]]],
    ) -> None:
        for host_id, title, password, player_ids in rooms:
            if self.my_id is not None and host_id == self.my_id:
                continue
            room, created = self._community_get_or_create_room(host_id, title, password)
            room.player_ids = set(player_ids) or {host_id}
            room.player_ids.add(host_id)
            if created:
                self._queue_community_notification(self._community_room_created_message(room))
                print(f"[4V4] Pokoj byl juz w lobby przy logowaniu: {title} ({room.player_count}/8).")
            self._community_maybe_notify_full(room)

    def _community_handle_19d(self, packet: Packet) -> None:
        # 0x19D = serwerowe powiadomienie o utworzeniu pokoju.
        # Wlasny promocyjny pokoj ma ten sam marker, dlatego filtrujemy go po ID.
        if self.my_id is not None and packet.id1 == self.my_id:
            return
        parsed_room = self._room_ad_parse_normal_room(packet.body)
        if parsed_room is None:
            return
        title, password = parsed_room
        if not self._is_community_room_title(title):
            return
        room, created = self._community_get_or_create_room(
            int(packet.id1),
            title,
            password,
        )
        if created:
            queued_user_ids: list[int] = []
            if self.on_community_room_created is not None:
                try:
                    queued_user_ids = list(self.on_community_room_created() or [])
                except Exception as error:
                    print(f"[QUEUE -> GAME ERROR] Nie udalo sie pobrac/wyczyscic kolejki: {error}")

            # Zachowujemy dotychczasowy ROOM OPEN na tym samym kanale GAME.
            # Jedyna roznica: jezeli ktos czekal w kolejce, ta sama wiadomosc
            # pingnie wylacznie tych konkretnych uzytkownikow Discorda.
            self._queue_community_notification(
                self._community_room_created_message(room),
                user_mentions=queued_user_ids,
            )
            print(f"[4V4] Wykryto pokoj gracza: {title} (host ID {packet.id1}).")
        self._community_maybe_notify_full(room)

    def _community_handle_19f(self, packet: Packet) -> None:
        # 0x19F = gracz dolaczyl do pokoju; body zaczyna sie od ID hosta pokoju.
        try:
            room_host_id, _ = read_u32(packet.body, 0)
        except Exception:
            return
        room = self.community_rooms.get(int(room_host_id))
        if room is None:
            return
        joining_player_id = int(packet.id1)
        if joining_player_id in room.player_ids:
            return
        room.player_ids.add(joining_player_id)
        # Po osiagnieciu 8/8 nie publikujemy kolejnych "9/8" itp.
        # Stan nadal jest sledzony, ale Discord dostaje tylko sensowne zdarzenia.
        if room.player_count <= COMMUNITY_ROOM_MAX_PLAYERS:
            self._queue_community_notification(
                self._community_player_joined_message(room, joining_player_id)
            )
        print(
            f"[4V4] Dolaczyl {self._community_player_name(joining_player_id)} "
            f"do {room.title}: {room.player_count}/8."
        )
        self._community_maybe_notify_full(room)

    def _parse_community_room_update_1a5(
        self,
        packet: Packet,
    ) -> tuple[str, str, set[int]] | None:
        # Format serwerowego 0x1A5 wg protokolu:
        # u32(8), byte-string description, byte-string info,
        # u32(0), u16(0), u32 player_count, a nastepnie (u32 id + u8 role)*.
        try:
            offset = 0
            _constant, offset = read_u32(packet.body, offset)
            desc_raw, offset = read_byte_string_raw(packet.body, offset)
            _info_raw, offset = read_byte_string_raw(packet.body, offset)
            _unknown, offset = read_u32(packet.body, offset)
            if offset + 2 > len(packet.body):
                return None
            offset += 2
            player_count, offset = read_u32(packet.body, offset)
            if player_count > 64:
                return None
            player_ids: set[int] = set()
            for _ in range(int(player_count)):
                player_id, offset = read_u32(packet.body, offset)
                if offset >= len(packet.body):
                    return None
                offset += 1  # role/status
                player_ids.add(int(player_id))
            desc = desc_raw.decode("latin1", errors="replace")
            parsed_desc = self._parse_normal_room_description(desc)
            if parsed_desc is None:
                return None
            title, password = parsed_desc
            return title, password, player_ids
        except Exception:
            return None

    def _community_handle_1a5(self, packet: Packet) -> None:
        parsed = self._parse_community_room_update_1a5(packet)
        if parsed is None:
            return
        title, password, player_ids = parsed
        if self.my_id is not None and packet.id1 == self.my_id:
            return
        if not self._is_community_room_title(title):
            return

        room, created = self._community_get_or_create_room(
            int(packet.id1),
            title,
            password,
        )
        previous_ids = set(room.player_ids)
        room.player_ids = set(player_ids) or {int(packet.id1)}
        room.player_ids.add(int(packet.id1))

        if created:
            self._queue_community_notification(self._community_room_created_message(room))
            print(f"[4V4] Wykryto pokoj gracza z aktualizacji: {title}.")
        else:
            # 1A5 jest dodatkowa siatka bezpieczenstwa. Normalnie wejscie przychodzi
            # jako 0x19F; tutaj dopowiadamy tylko ID, ktorych jeszcze nie widzielismy.
            for joined_id in sorted(room.player_ids - previous_ids):
                if joined_id == room.host_id:
                    continue
                if room.player_count <= COMMUNITY_ROOM_MAX_PLAYERS:
                    self._queue_community_notification(
                        self._community_player_joined_message(room, joined_id)
                    )

        self._community_maybe_notify_full(room)

    def _community_handle_leave(self, leaving_player_id: int) -> None:
        if leaving_player_id in self.community_rooms:
            self.community_rooms.pop(leaving_player_id, None)
            print(f"[4V4] Pokoj hosta ID {leaving_player_id} zostal zamkniety.")
            return
        for room in self.community_rooms.values():
            if leaving_player_id in room.player_ids:
                room.player_ids.discard(leaving_player_id)
                self._community_maybe_notify_full(room)
                break

    def _community_handle_game_started(self, host_id: int) -> None:
        room = self.community_rooms.pop(int(host_id), None)
        if room is None:
            return
        room_title = self._community_code(
            self._community_room_title_for_discord(room.title).strip()
        )
        self._queue_community_notification(
            {
                "title": "▶️  GAME STARTED",
                "description": "**The 4v4 match has started. Good luck!**",
                "color": 0x9B59B6,
                "fields": [
                    {"name": "ROOM", "value": f"`{room_title}`", "inline": False},
                ],
            }
        )
        print(f"[4V4] Gra wystartowala: {room.title}.")

    def _login(self, sock: socket.socket) -> Packet:
        email = str(self.cossacks["email"])
        password = str(self.cossacks["password"])
        game_key = str(self.cossacks["game_key"])
        ver1 = str(self.cossacks.get("ver1", "1.0.0.7"))
        ver2 = str(self.cossacks.get("ver2", "2.2.3"))

        send_packet(sock, 0x01A8, 0, 0, self._encode_protocol_field(email))
        while True:
            packet = recv_packet(sock)
            if packet.cmd == 0x01A9:
                break

        body = b"".join(
            self._encode_protocol_field(value)
            for value in (ver1, ver2, email, password, game_key)
        )
        send_packet(sock, 0x019A, 0, 0, body)

        while True:
            packet = recv_packet(sock)
            if packet.cmd == 0x019B:
                return packet

    @staticmethod
    def _encode_protocol_field(value: str) -> bytes:
        raw = str(value).encode("ascii", errors="ignore")[:255]
        return pb(len(raw)) + raw

    def _parse_login_packet(self, body: bytes) -> tuple[str, list[LobbyPlayer]]:
        players: list[LobbyPlayer] = []
        try:
            offset = 0
            if offset >= len(body):
                raise ValueError("Pusty pakiet logowania.")
            offset += 1  # kod odpowiedzi

            nick_raw, offset = read_byte_string_raw(body, offset)
            my_nick = decode_game_text(nick_raw, self.encoding)

            _score_raw, offset = read_byte_string_raw(body, offset)
            offset += 20  # 5 x u32
            _props_raw, offset = read_byte_string_raw(body, offset)

            while offset + 4 <= len(body):
                player_id, offset = read_u32(body, offset)
                if player_id == 0:
                    break
                if offset >= len(body):
                    break
                status = body[offset]
                offset += 1
                nick_bytes, offset = read_byte_string_raw(body, offset)
                score_bytes, offset = read_byte_string_raw(body, offset)
                _props, offset = read_byte_string_raw(body, offset)
                if offset + 28 > len(body):
                    break
                overall_score, offset = read_u32(body, offset)
                overall_games, offset = read_u32(body, offset)
                overall_wins, offset = read_u32(body, offset)
                offset += 16  # cztery pozostale pola u32, niepotrzebne recruiterowi

                player_nick = decode_game_text(nick_bytes, self.encoding)
                score_raw, ranked_score, ranked_wins, ranked_games = parse_ranked_score(score_bytes)
                threshold = int(self.bot_config.get("beginner_win_threshold", 60))
                segment = classify_player_segment(overall_wins, ranked_wins, threshold)
                if player_nick:
                    players.append(
                        LobbyPlayer(
                            player_id=int(player_id),
                            nick=player_nick,
                            status=int(status),
                            last_seen_at=time.time(),
                            score_raw=score_raw,
                            ranked_score=ranked_score,
                            ranked_wins=ranked_wins,
                            ranked_games=ranked_games,
                            overall_score=overall_score,
                            overall_games=overall_games,
                            overall_wins=overall_wins,
                            segment=segment,
                        )
                    )

            return my_nick, players
        except Exception as error:
            print(f"[COSSACKS] Nie udalo sie odczytac poczatkowej listy lobby: {error}")
            # Nick jest potrzebny tylko informacyjnie; ID z naglowka nadal jest poprawne.
            return "Recruiter", []

    def _handle_packet(self, packet: Packet) -> None:
        if packet.cmd == 0x01A6:
            parsed = self._parse_player_join(packet)
            if parsed is not None:
                self._observe_player(
                    parsed.player_id, parsed.nick, parsed.status, allow_schedule=True,
                    score_raw=parsed.score_raw, ranked_score=parsed.ranked_score,
                    ranked_wins=parsed.ranked_wins, ranked_games=parsed.ranked_games,
                    overall_score=parsed.overall_score, overall_games=parsed.overall_games,
                    overall_wins=parsed.overall_wins, segment=parsed.segment,
                )

        elif packet.cmd == 0x0193:
            parsed = self._parse_player_info(packet.body)
            if parsed is not None:
                self._mark_stats_refresh_completed(parsed.player_id)
                self._observe_player(
                    parsed.player_id, parsed.nick, parsed.status, allow_schedule=True,
                    score_raw=parsed.score_raw, ranked_score=parsed.ranked_score,
                    ranked_wins=parsed.ranked_wins, ranked_games=parsed.ranked_games,
                    overall_score=parsed.overall_score, overall_games=parsed.overall_games,
                    overall_wins=parsed.overall_wins, segment=parsed.segment,
                )

        elif packet.cmd == 0x01A7:
            self._mark_offline(packet.id1)

        elif packet.cmd == 0x01AC and packet.body:
            self._update_player_status(packet.id1, int(packet.body[0]))

        elif packet.cmd == 0x01A1:
            self._room_ad_handle_1a1(packet)
            if self.discord_features_enabled:
                self._community_handle_leave(int(packet.id1))
            for player_id, status in self._parse_status_list(packet.body):
                self._update_player_status(player_id, status)

        elif packet.cmd == 0x019D:
            self._room_ad_handle_19d(packet)
            if self.discord_features_enabled:
                self._community_handle_19d(packet)
            # Recruiter nadal zachowuje swoje dotychczasowe zachowanie dla
            # obcych hostow. Nie odpytujemy tylko samych siebie.
            if self.my_id is None or packet.id1 != self.my_id:
                self._request_player_info(packet.id1)

        elif packet.cmd == 0x019F:
            if self.discord_features_enabled:
                self._community_handle_19f(packet)
            self._request_player_info(packet.id1)

        elif packet.cmd == 0x01A5:
            if self.discord_features_enabled:
                self._community_handle_1a5(packet)

        elif packet.cmd == 0x01A3:
            if self.discord_features_enabled:
                self._community_handle_game_started(int(packet.id1))

        elif packet.cmd == 0x0197:
            self._handle_lobby_message(packet)

    def _parse_player_join(self, packet: Packet) -> LobbyPlayer | None:
        try:
            offset = 0
            nick_raw, offset = read_byte_string_raw(packet.body, offset)
            score_raw_bytes, offset = read_byte_string_raw(packet.body, offset)
            _props, offset = read_byte_string_raw(packet.body, offset)
            status = int(packet.body[offset]) if offset < len(packet.body) else 1
            nick = decode_game_text(nick_raw, self.encoding)
            score_raw, ranked_score, ranked_wins, ranked_games = parse_ranked_score(score_raw_bytes)
            threshold = int(self.bot_config.get("beginner_win_threshold", 60))
            return LobbyPlayer(
                player_id=int(packet.id1),
                nick=nick,
                status=status,
                last_seen_at=time.time(),
                score_raw=score_raw,
                ranked_score=ranked_score,
                ranked_wins=ranked_wins,
                ranked_games=ranked_games,
                overall_score=None,
                overall_games=None,
                overall_wins=None,
                segment=classify_player_segment(None, ranked_wins, threshold),
            )
        except Exception:
            return None

    def _parse_player_info(self, body: bytes) -> LobbyPlayer | None:
        try:
            player_id, offset = read_u32(body, 0)
            if offset >= len(body):
                return None
            status = int(body[offset])
            offset += 1
            nick_raw, offset = read_byte_string_raw(body, offset)
            score_raw_bytes, offset = read_byte_string_raw(body, offset)
            if offset + 20 > len(body):
                return None
            overall_score, offset = read_u32(body, offset)
            overall_games, offset = read_u32(body, offset)
            overall_wins, offset = read_u32(body, offset)
            _unknown_4, offset = read_u32(body, offset)
            _unknown_5, offset = read_u32(body, offset)
            _props, offset = read_byte_string_raw(body, offset)
            nick = decode_game_text(nick_raw, self.encoding)
            score_raw, ranked_score, ranked_wins, ranked_games = parse_ranked_score(score_raw_bytes)
            threshold = int(self.bot_config.get("beginner_win_threshold", 60))
            return LobbyPlayer(
                player_id=int(player_id),
                nick=nick,
                status=status,
                last_seen_at=time.time(),
                score_raw=score_raw,
                ranked_score=ranked_score,
                ranked_wins=ranked_wins,
                ranked_games=ranked_games,
                overall_score=overall_score,
                overall_games=overall_games,
                overall_wins=overall_wins,
                segment=classify_player_segment(overall_wins, ranked_wins, threshold),
            )
        except Exception:
            return None

    @staticmethod
    def _parse_status_list(body: bytes) -> list[tuple[int, int]]:
        results: list[tuple[int, int]] = []
        try:
            if len(body) < 5:
                return results
            offset = 1
            count, offset = read_u32(body, offset)
            for _ in range(count):
                player_id, offset = read_u32(body, offset)
                if offset >= len(body):
                    break
                status = int(body[offset])
                offset += 1
                results.append((int(player_id), status))
        except Exception:
            return results
        return results

    def _handle_lobby_message(self, packet: Packet) -> None:
        if self.my_id is None:
            return
        if packet.id1 == self.my_id:
            return
        if packet.id2 != self.my_id:
            return

        try:
            raw, _offset = read_byte_string_raw(packet.body, 0)
        except ValueError:
            return

        message, _decoded_language = decode_private_message(raw, self.encoding)
        if not message:
            return

        player_id = int(packet.id1)
        if self.database.is_excluded(player_id):
            return

        with self.state_lock:
            player = self.players.get(player_id)
        nick = player.nick if player is not None else f"Player-{player_id}"

        self.database.observe_player(player_id, nick, player.status if player else 1)

        # Powitanie wysylamy tylko po ukrainsku i angielsku.
        # Polski tekst zaproszenia pojawi sie dopiero po polskiej odpowiedzi.
        # Odpowiedz negatywna konczy rozmowe bez wysylania linku.
        negative_answer = self._is_simple_negative_answer(message)
        self.database.add_message(
            player_id,
            "incoming",
            message,
            message_kind="negative_answer" if negative_answer else "chat",
        )

        self._show_console_conversation_message(
            player_id=player_id,
            nick=nick,
            direction="incoming",
            text=message,
            language="",
        )

        # Jednoznaczna prosba o brak kontaktu ma pierwszenstwo i trafia do wykluczen.
        if self._contains_stop_request(message) or self._contains_hard_rejection(message):
            self.database.mark_do_not_contact(
                player_id,
                nick=nick,
                note="explicit rejection/stop request",
            )
            return

        # Rozmowy rekrutacyjne przez Cossacks sa niezalezne od powiadomien Discord.
        # Odpowiadamy tylko osobom, ktorym zostal wyslany opener (ponizej).

        # Jezeli ten cykl rozmowy zostal juz zakonczony, nic wiecej nie robimy.
        if self.database.simple_flow_closed_for_current_cycle(player_id):
            print(f"[BOT] Koniec kontaktu z {nick}: rozmowa w tym cyklu jest juz zamknieta.")
            return

        # Proste 'no / нет / nie / ні' itp. = brak linku i koniec kontaktu.
        if negative_answer:
            print(f"[BOT] Koniec kontaktu z {nick}: odpowiedz negatywna.")
            return

        # Nie odpowiadamy przypadkowym wiadomosciom od osoby, ktorej bot nie wyslal openeru.
        if not self.database.latest_recruitment_opener(player_id):
            print(f"[BOT] Brak odpowiedzi dla {nick}: brak aktywnego openeru rekrutacyjnego.")
            return

        # Wiadomosc po polsku dopiero po odpowiedzi gracza w tym jezyku.
        # Dla innych odpowiedzi zachowujemy wersje ukrainska i angielska.
        invitation_languages = ("pl",) if self._is_polish_reply(message) else ("uk", "en")
        invitations = [
            (language, text)
            for language, text in self._community_invite_messages_multilingual()
            if language in invitation_languages
        ]
        for index, (language, text) in enumerate(invitations):
            self._wait_before_reply()
            if not self._send_message(
                player_id,
                text,
                message_kind="community_invite" if index == 0 else "community_invite_part",
                ai_generated=False,
                language=language,
            ):
                print(f"[BOT] Nie udalo sie dokonczyc zaproszenia dla {nick}.")
                return
        print(f"[BOT] Koniec kontaktu z {nick}: wyslano link w jezyku/jezykach {', '.join(invitation_languages)}.")
        return

    def _show_console_conversation_message(
        self,
        player_id: int,
        nick: str,
        direction: str,
        text: str,
        language: str,
    ) -> None:
        normalized_language = normalize_language_code(language)
        visible_text = "".join(character if character.isprintable() else " " for character in str(text))
        visible_text = " ".join(visible_text.split())

        with self.state_lock:
            first_visible_message = player_id not in self.console_visible_conversations
            if direction == "incoming":
                self.console_visible_conversations.add(player_id)
            conversation_is_visible = player_id in self.console_visible_conversations

        if not conversation_is_visible:
            return

        if direction == "incoming" and first_visible_message:
            print("\n" + "=" * 64)
            print(f"[ROZMOWA] {nick} (ID {player_id})")

        speaker = "GRACZ" if direction == "incoming" else "BOT"
        language_label = normalized_language.upper() if normalized_language else "?"
        print(f"[{speaker} {language_label}] {visible_text}")

        if normalized_language in {"ru", "uk"}:
            translated = self.ai.translate_to_polish(visible_text, normalized_language)
            if translated:
                print(f"[TLUMACZENIE PL] {translated}")

    def _wait_before_reply(self) -> None:
        min_delay = max(
            0.0,
            float(self.bot_config.get("reply_delay_min_seconds", 1.5)),
        )
        max_delay = max(
            min_delay,
            float(self.bot_config.get("reply_delay_max_seconds", 2.8)),
        )
        delay = random.uniform(min_delay, max_delay)
        if delay > 0:
            self.stop_event.wait(delay)

    @staticmethod
    def _is_simple_negative_answer(message: str) -> bool:
        """Short negative answer to either recruitment opener. This is not a permanent exclusion."""
        normalized = " ".join(str(message).casefold().split()).strip(" .,!?:;\"'()[]{}")
        if not normalized:
            return False

        exact = {
            "no", "nope", "nah", "n", "not really",
            "нет", "неа", "не", "нету",
            "nie", "niee", "nieee",
            "ні", "нi", "не",
        }
        if normalized in exact:
            return True

        prefixes = (
            "no ", "no,", "no.", "nope ", "nah ",
            "нет ", "неа ", "не играю", "не новичок", "не новый",
            "nie ", "nie gram", "nie jestem",
            "ні ", "не граю", "не новачок", "не новий",
        )
        return any(normalized.startswith(prefix) for prefix in prefixes)

    @staticmethod
    def _contains_hard_rejection(message: str) -> bool:
        normalized = " ".join(message.casefold().split()).strip(" .,!?:;")
        phrases = (
            "no thanks", "no thx", "not interested", "dont contact me", "don't contact me",
            "fuck off", "go away", "leave me alone",
            "nie interesuje", "nie jestem zainteresowany", "nie chce", "nie chcę", "spierdalaj", "odpierdol sie", "odpierdol się",
            "не интересно", "неинтересно", "не интересует", "не хочу", "не надо", "отвали", "иди нахуй", "иди на хуй", "пошел нахуй", "пошёл нахуй",
            "не цікаво", "нецікаво", "не цікавить", "не хочу", "не треба", "іди нахуй", "відчепись",
            "ne m'interesse pas", "ça ne m'intéresse pas", "ca ne m'interesse pas",
        )
        return any(phrase in normalized for phrase in phrases)

    @staticmethod
    def _decline_confirmation(language: str) -> str:
        replies = {
            "en": "Understood. I will not contact you again.",
            "pl": "Rozumiem. Nie będę już do Ciebie pisać.",
            "ru": "Понял. Больше не буду тебе писать.",
            "uk": "Зрозумів. Більше не буду тобі писати.",
        }
        return replies.get(normalize_language_code(language), replies["ru"])

    @staticmethod
    def _is_polish_reply(message: str) -> bool:
        """Recognize Polish replies from their text, even without Polish diacritics.

        Do not trust the game client language prefix alone: it can differ from
        the actual language of a private message. Short language-neutral replies
        without a useful Polish signal keep the normal UK+EN follow-up.
        """
        normalized = " ".join(str(message).casefold().split())
        if re.search(r"[ąćęłńóśźż]", normalized):
            return True
        words = set(re.findall(r"[a-z]+", normalized))
        polish_words = {
            "gram", "gralem", "gralam", "grywam", "grac", "zaczalem", "zaczelam",
            "polsku", "polski", "polska", "polskie", "czesc", "siema", "hejka",
            "jasne", "pewnie", "oczywiscie", "chetnie", "chcialbym", "chcialabym",
            "jestem", "nowy", "nowa", "poczatkujacy", "poczatkujaca", "niedawno",
            "mozna", "dzieki", "dziekuje", "dobrze", "spoko", "zwykle", "czasem",
            "interesuje", "prosze", "rozumiem", "raczej", "najczesciej",
            "mozliwe", "chce", "chcialem", "chcialam", "trzeba", "wlasnie",
        }
        # Samo lacinskie 'tak' jest dwuznaczne, ale w polskiej rozmowie z
        # pytaniem rekrutacyjnym traktujemy je jak odpowiedz po polsku.
        return bool(words.intersection(polish_words) or normalized.strip(" .,!?:;") == "tak")

    def _initial_messages_for_player(self, recipient_id: int) -> list[tuple[str, str]]:
        """Recruitment opener only in Ukrainian and English.

        Beginner: asks whether they recently started playing.
        Regular/unknown: asks which standard rules they play.
        Polish is used only later, when the player replies in Polish.
        """
        contact = self.database.get_contact(recipient_id) or {}
        segment = str(contact.get("player_segment") or "unknown").strip().lower()

        if segment == "beginner":
            return [
                ("uk", "Привіт! Ти нещодавно почав грати в Cossacks 3?"),
                ("en", "Hi! Did you recently start playing Cossacks 3?"),
            ]

        return [
            ("uk", "Привіт! Граєш 5k 15pt? Може, 5k 0pt або 1k 0pt?"),
            ("en", "Hi! Do you play 5k 15pt? Maybe 5k 0pt or 1k 0pt?"),
        ]

    @staticmethod
    def _community_invite_messages_multilingual() -> list[tuple[str, str]]:
        """One current Discord invitation in UK, EN and PL; never Russian."""
        return [
            (
                "uk",
                "Ми створюємо нову спільноту Cossacks 3 для гравців UA/PL/EN. "
                "Новачкам допоможемо освоїтися, а кожен зможе грати на своєму рівні. "
                f"Приєднуйся до Discord: {DISCORD_INVITE}",
            ),
            (
                "en",
                "We're creating a new Cossacks 3 community for UA/PL/EN players. "
                "We'll help new players get started, and everyone can play at their own level. "
                f"Join our Discord: {DISCORD_INVITE}",
            ),
            (
                "pl",
                "Tworzymy nową społeczność Cossacks 3 dla graczy UA/PL/EN. "
                "Pomagamy początkującym w nauce, a każdy może grać na swoim poziomie. "
                f"Dołącz do Discorda: {DISCORD_INVITE}",
            ),
        ]

    @staticmethod
    def _campaign_stage_messages(language: str) -> tuple[str, str, str]:
        """Fixed Hussars campaign copy. Stage 1 matches the older recruiter flow."""
        messages = {
            "en": (
                "Got it. The game is no longer actively maintained by its developers, so we created an external fully automated system for Cossacks 3. No mods or installation are required.",
                "The system supervises the match and automatically detects the result. We are building a large multilingual Cossacks 3 community, and new players can get help while everyone can play at their own level.",
                "Go to hussars.eu and register. I can guide you through it step by step. If you need help, add me on Discord: _aowe_ or search YouTube for: Hussars - Cossacks 3 System.",
            ),
            "pl": (
                "Rozumiem. Gra nie jest już aktywnie wspierana przez twórców, dlatego stworzyliśmy zewnętrzny, w pełni automatyczny system do Cossacks 3. Nie są potrzebne żadne mody ani instalacja.",
                "System nadzoruje przebieg meczu i automatycznie wykrywa wynik. Budujemy dużą wielojęzyczną społeczność Cossacks 3, początkujący mogą otrzymać pomoc, a każdy może grać na swoim poziomie.",
                "Wejdź na hussars.eu i zarejestruj się. Mogę przeprowadzić Cię przez to krok po kroku. Jeśli potrzebujesz pomocy, dodaj mnie na Discordzie: _aowe_ albo wyszukaj na YouTube: Hussars - Cossacks 3 System.",
            ),
            "ru": (
                "Понял. Игра больше активно не поддерживается разработчиками, поэтому мы создали внешнюю полностью автоматическую систему для Cossacks 3. Моды и установка не нужны.",
                "Система контролирует ход матча и автоматически определяет результат. Мы создаём большое многоязычное сообщество Cossacks 3, новички могут получить помощь, а каждый сможет играть на своём уровне.",
                "Зайди на hussars.eu и зарегистрируйся. Я могу провести тебя через все шаги. Если нужна помощь, добавь меня в Discord: _aowe_ или найди на YouTube: Hussars - Cossacks 3 System.",
            ),
            "uk": (
                "Зрозумів. Гра більше активно не підтримується розробниками, тому ми створили зовнішню повністю автоматичну систему для Cossacks 3. Моди та встановлення не потрібні.",
                "Система контролює перебіг матчу та автоматично визначає результат. Ми створюємо велику багатомовну спільноту Cossacks 3, новачки можуть отримати допомогу, а кожен зможе грати на своєму рівні.",
                "Зайди на hussars.eu і зареєструйся. Я можу провести тебе через усі кроки. Якщо потрібна допомога, додай мене в Discord: _aowe_ або знайди на YouTube: Hussars - Cossacks 3 System.",
            ),
        }
        normalized = normalize_language_code(language) or "en"
        return messages.get(normalized, messages["en"])

    @staticmethod
    def _followup_opener_message(opener_kind: str, language: str) -> str:
        language = normalize_language_code(language) or "en"
        beginner = {
            "ru": "Ты недавно начал играть в Cossacks 3?",
            "uk": "Ти нещодавно почав грати в Cossacks 3?",
            "pl": "Niedawno zacząłeś grać w Cossacks 3?",
            "en": "Did you recently start playing Cossacks 3?",
        }
        rules = {
            "ru": "Играешь 5k 15pt, 5k 0pt или 1k 0pt?",
            "uk": "Граєш 5k 15pt, 5k 0pt чи 1k 0pt?",
            "pl": "Grasz 5k 15pt, 5k 0pt czy 1k 0pt?",
            "en": "Do you play 5k 15pt, 5k 0pt or 1k 0pt?",
        }
        return (beginner if opener_kind == "beginner" else rules).get(language, beginner["en"] if opener_kind == "beginner" else rules["en"])

    def _split_message_for_game(self, text: str, language: str) -> list[str]:
        cleaned = " ".join(str(text).replace("\r", " ").replace("\n", " ").split())
        if not cleaned:
            return []

        normalized_language = normalize_language_code(language) or detect_message_language(cleaned)
        _wire_language, selected_encoding = outgoing_language_settings(normalized_language)
        if self.ascii_only:
            cleaned = ascii_sanitize(cleaned)
            selected_encoding = "ascii"

        byte_limit = max(1, min(int(self.max_message_bytes), 255))

        def encoded_length(value: str) -> int:
            return len(value.encode(selected_encoding, errors="ignore"))

        def split_oversized_piece(piece: str) -> list[str]:
            words = piece.split()
            result: list[str] = []
            current = ""
            for word in words:
                candidate = word if not current else current + " " + word
                if encoded_length(candidate) <= byte_limit:
                    current = candidate
                    continue
                if current:
                    result.append(current)
                    current = ""
                if encoded_length(word) <= byte_limit:
                    current = word
                    continue
                fragment = ""
                for character in word:
                    candidate_fragment = fragment + character
                    if encoded_length(candidate_fragment) <= byte_limit:
                        fragment = candidate_fragment
                    else:
                        if fragment:
                            result.append(fragment)
                        fragment = character
                current = fragment
            if current:
                result.append(current)
            return result

        sentences = [part.strip() for part in re.split(r"(?<=[.!?])\s+", cleaned) if part.strip()]
        chunks: list[str] = []
        current = ""
        for sentence in sentences:
            candidate = sentence if not current else current + " " + sentence
            if encoded_length(candidate) <= byte_limit:
                current = candidate
                continue
            if current:
                chunks.append(current)
                current = ""
            if encoded_length(sentence) <= byte_limit:
                current = sentence
            else:
                chunks.extend(split_oversized_piece(sentence))
        if current:
            chunks.append(current)
        return chunks

    def _send_reply_sequence(
        self,
        recipient_id: int,
        messages: list[str],
        language: str,
        ai_generated: bool,
    ) -> bool:
        parts: list[str] = []
        for message in messages:
            parts.extend(self._split_message_for_game(message, language))
        if not parts:
            return False

        min_interval = max(
            2.0,
            float(self.bot_config.get("intro_message_interval_min_seconds", 2.0)),
        )
        max_interval = max(
            min_interval,
            float(self.bot_config.get("intro_message_interval_max_seconds", 3.0)),
        )

        for index, part in enumerate(parts):
            if not self._send_message(
                recipient_id,
                part,
                message_kind="chat",
                ai_generated=ai_generated,
                language=language,
            ):
                return False
            if index < len(parts) - 1:
                self.stop_event.wait(random.uniform(min_interval, max_interval))
        return True

    def _contains_stop_request(self, message: str) -> bool:
        normalized = " ".join(message.casefold().split())
        exact_refusals = {
            "no thanks", "not interested", "nie dziekuje",
            "не интересно", "неинтересно", "не надо",
            "не цікаво", "нецікаво", "не треба",
        }
        if normalized.strip(" .,!?") in exact_refusals:
            return True

        phrases = self.bot_config.get(
            "stop_words",
            [
                "stop", "do not contact", "dont contact", "leave me alone",
                "nie pisz", "nie kontaktuj", "odczep sie",
                "не пиши", "не надо", "отстань", "не связывайся",
                "не пиши", "не треба", "відчепись", "не зв'язуйся",
            ],
        )
        for raw_phrase in phrases:
            phrase = " ".join(str(raw_phrase).casefold().split())
            if phrase and phrase in normalized:
                return True
        return False

    @staticmethod
    def _stop_confirmation(language: str) -> str:
        confirmations = {
            "pl": "Rozumiem. Nie bede juz do Ciebie pisac.",
            "ru": "Понял. Больше не буду тебе писать.",
            "uk": "Зрозумів. Більше не буду тобі писати.",
            "en": "Understood. I will not contact you again.",
        }
        return confirmations.get(normalize_language_code(language), confirmations["ru"])

    def _observe_player(
        self,
        player_id: int,
        nick: str,
        status: int,
        allow_schedule: bool,
        score_raw: str = "",
        ranked_score: int | None = None,
        ranked_wins: int | None = None,
        ranked_games: int | None = None,
        overall_score: int | None = None,
        overall_games: int | None = None,
        overall_wins: int | None = None,
        segment: str = "unknown",
    ) -> None:
        if not nick or player_id <= 0:
            return
        if self.my_id is not None and player_id == self.my_id:
            return

        exclusion = self.database.get_exclusion(player_id)

        # Pakiety nie zawsze niosa oba zestawy statystyk. 0x1A6 ma opcjonalne
        # ps/pw/pg, ale nie ma zwyklego licznika Wins. 0x193 moze miec puste
        # ps/pw/pg, lecz nadal niesie binarne pola overall_score/games/wins. Scal dane.
        with self.state_lock:
            existing = self.players.get(player_id)
        if existing is not None:
            if ranked_wins is None and existing.ranked_wins is not None:
                score_raw = existing.score_raw
                ranked_score = existing.ranked_score
                ranked_wins = existing.ranked_wins
                ranked_games = existing.ranked_games
            if overall_wins is None and existing.overall_wins is not None:
                overall_score = existing.overall_score
                overall_games = existing.overall_games
                overall_wins = existing.overall_wins

        threshold = int(self.bot_config.get("beginner_win_threshold", 60))
        segment = classify_player_segment(overall_wins, ranked_wins, threshold)

        player = LobbyPlayer(
            player_id=player_id,
            nick=nick,
            status=status,
            last_seen_at=time.time(),
            score_raw=score_raw,
            ranked_score=ranked_score,
            ranked_wins=ranked_wins,
            ranked_games=ranked_games,
            overall_score=overall_score,
            overall_games=overall_games,
            overall_wins=overall_wins,
            segment=segment,
            excluded_reason=str(exclusion.get("reason") or "") if exclusion else "",
        )
        with self.state_lock:
            self.players[player_id] = player

        if exclusion is not None:
            if self.show_lobby_events:
                total_wins = room_wins(overall_wins, ranked_wins)
                wins_text = "?" if total_wins is None else str(total_wins)
                print(
                    f"[LOBBY] {nick} (ID {player_id}) - {status_name(status)} "
                    f"wins={wins_text} segment={segment} EXCLUDED={player.excluded_reason}"
                )
            return

        self.database.observe_player(
            player_id, nick, status,
            score_raw=score_raw, ranked_score=ranked_score, ranked_wins=ranked_wins,
            ranked_games=ranked_games, overall_score=overall_score, overall_games=overall_games,
            overall_wins=overall_wins, player_segment=segment,
        )

        if overall_wins is None and segment == "unknown":
            self._queue_stats_refresh(player_id)

        if self.show_lobby_events:
            total_wins = room_wins(overall_wins, ranked_wins)
            wins_text = "?" if total_wins is None else str(total_wins)
            print(
                f"[LOBBY] {nick} (ID {player_id}) - {status_name(status)} "
                f"wins={wins_text} segment={segment}"
            )

        if allow_schedule and status == 0x01:
            self._schedule_auto_contact(player_id)

    def _update_player_status(self, player_id: int, status: int) -> None:
        with self.state_lock:
            player = self.players.get(player_id)
            if player is not None:
                player.status = status
                player.last_seen_at = time.time()
        self.database.update_status(player_id, status)

        if status == 0x01:
            self._schedule_auto_contact(player_id)

    def _mark_offline(self, player_id: int) -> None:
        with self.state_lock:
            player = self.players.pop(player_id, None)
            self.pending_contacts.pop(player_id, None)
            self.pending_contact_modes.pop(player_id, None)
            self.pending_stat_requests.pop(player_id, None)
            self.stat_requests_sent_at.pop(player_id, None)
        if player is not None and self.show_lobby_events:
            print(f"[LOBBY] Wyszedl: {player.nick} (ID {player_id})")

    def _unknown_stats_refresh_enabled(self) -> bool:
        return bool(self.bot_config.get("unknown_stats_refresh_enabled", True))

    def _stats_request_interval_seconds(self) -> float:
        return max(0.1, float(self.bot_config.get("stats_request_interval_seconds", 0.5)))

    def _stats_response_timeout_seconds(self) -> float:
        return max(0.5, float(self.bot_config.get("stats_response_timeout_seconds", 2.0)))

    def _queue_stats_refresh(self, player_id: int, immediate: bool = False) -> bool:
        """Queue one 0x192 request when the ordinary room Wins value is unknown."""
        if not self._unknown_stats_refresh_enabled():
            return False
        if self.my_id is None or player_id <= 0 or player_id == self.my_id:
            return False
        if self.database.is_excluded(player_id):
            return False

        with self.state_lock:
            player = self.players.get(player_id)
            if player is None or player.overall_wins is not None or player.segment != "unknown":
                return False
            if (
                player_id in self.stat_requests_completed
                or player_id in self.stat_requests_sent_at
                or player_id in self.pending_stat_requests
            ):
                return False
            self.pending_stat_requests[player_id] = time.time() if immediate else time.time() + 0.05
        return True

    def _queue_all_unknown_stats_refreshes(self) -> int:
        if not self._unknown_stats_refresh_enabled():
            return 0
        with self.state_lock:
            player_ids = [
                player_id
                for player_id, player in self.players.items()
                if player.overall_wins is None and player.segment == "unknown"
            ]
        queued = 0
        for player_id in player_ids:
            if self._queue_stats_refresh(player_id):
                queued += 1
        return queued

    def _mark_stats_refresh_completed(self, player_id: int) -> None:
        with self.state_lock:
            self.pending_stat_requests.pop(player_id, None)
            self.stat_requests_sent_at.pop(player_id, None)
            self.stat_requests_completed.add(player_id)

    def _stats_resolution_pending(self, player_id: int) -> bool:
        if not self._unknown_stats_refresh_enabled():
            return False
        with self.state_lock:
            player = self.players.get(player_id)
            if player is None or player.overall_wins is not None or player.segment != "unknown":
                return False
            return player_id not in self.stat_requests_completed

    def _process_pending_stat_requests(self) -> None:
        if not self._unknown_stats_refresh_enabled() or self.my_id is None:
            return

        now = time.time()
        timeout = self._stats_response_timeout_seconds()
        timed_out: list[int] = []
        with self.state_lock:
            for player_id, sent_at in list(self.stat_requests_sent_at.items()):
                if now - sent_at >= timeout:
                    self.stat_requests_sent_at.pop(player_id, None)
                    self.stat_requests_completed.add(player_id)
                    timed_out.append(player_id)

        if self.show_lobby_events:
            for player_id in timed_out:
                print(f"[STATS] ID {player_id}: brak 0x193 po timeout, zwykle Wins pozostaje unknown.")

        interval = self._stats_request_interval_seconds()
        if now - self.last_stat_request_sent_at < interval:
            return

        with self.state_lock:
            due = [
                (due_at, player_id)
                for player_id, due_at in self.pending_stat_requests.items()
                if due_at <= now
            ]
            if not due:
                return
            _due_at, player_id = min(due)
            player = self.players.get(player_id)
            self.pending_stat_requests.pop(player_id, None)
            if player is None:
                self.stat_requests_completed.add(player_id)
                return
            self.stat_requests_sent_at[player_id] = now

        try:
            self._request_player_info(player_id)
            self.last_stat_request_sent_at = time.time()
        except Exception:
            # Przy problemie z polaczeniem pozwalamy petli reconnect zajac sie
            # transportem; nie klasyfikujemy gracza na podstawie zgadywania.
            with self.state_lock:
                self.stat_requests_sent_at.pop(player_id, None)
                self.pending_stat_requests[player_id] = time.time() + interval
            raise

    def _initial_batch_interval_seconds(self) -> int:
        return max(
            1,
            int(self.bot_config.get("initial_batch_interval_seconds", 5)),
        )

    def _new_contact_interval_seconds(self) -> int:
        return max(
            1,
            int(self.bot_config.get("new_contact_interval_seconds", 5)),
        )

    def _contact_delay_seconds(self) -> float:
        minimum = max(
            0.0,
            float(self.bot_config.get("contact_delay_min_seconds", 60)),
        )
        maximum = max(
            minimum,
            float(self.bot_config.get("contact_delay_max_seconds", 180)),
        )
        return random.uniform(minimum, maximum)

    def _is_ignored_player(self, player_id: int) -> bool:
        if self.my_id is not None and player_id == self.my_id:
            return True
        ignore_ids = {
            int(value)
            for value in self.bot_config.get("ignore_player_ids", [])
        }
        return player_id in ignore_ids or self.database.is_excluded(player_id)

    def _start_initial_auto_batch(self) -> int:
        if not self.auto_contact:
            return 0

        recontact_days = int(self.bot_config.get("recontact_after_days", 30))
        with self.state_lock:
            current_lobby_ids = [
                player_id
                for player_id, player in self.players.items()
                if player.status == 0x01
            ]
            self.pending_contacts.clear()
            self.pending_contact_modes.clear()

        eligible_ids = [
            player_id
            for player_id in current_lobby_ids
            if not self._is_ignored_player(player_id)
            and self.database.can_auto_contact(player_id, recontact_days)
        ]

        now = time.time()
        with self.state_lock:
            for player_id in eligible_ids:
                self.pending_contacts[player_id] = now + self._contact_delay_seconds()
                self.pending_contact_modes[player_id] = "initial_batch"

        return len(eligible_ids)

    def _schedule_auto_contact(self, player_id: int) -> None:
        if not self.auto_contact:
            return
        if self._is_ignored_player(player_id):
            return

        recontact_days = int(self.bot_config.get("recontact_after_days", 30))
        if not self.database.can_auto_contact(player_id, recontact_days):
            return

        # Nowy gracz nie dostaje reklamy kilka sekund po wejsciu. Kazdy kontakt
        # otrzymuje osobny losowy czas oczekiwania z przedzialu contact_delay_*.
        due_at = time.time() + self._contact_delay_seconds()
        with self.state_lock:
            self.pending_contacts.setdefault(player_id, due_at)
            self.pending_contact_modes.setdefault(player_id, "new")

    def _reschedule_auto_contact(self, player_id: int, mode: str) -> None:
        interval = (
            self._initial_batch_interval_seconds()
            if mode == "initial_batch"
            else self._new_contact_interval_seconds()
        )
        with self.state_lock:
            self.pending_contacts[player_id] = time.time() + interval
            self.pending_contact_modes[player_id] = mode

    def _process_due_contacts(self) -> None:
        if not self.auto_contact:
            return
        # Wartosc 0 oznacza brak dziennego limitu nowych kontaktow.
        daily_limit = int(self.bot_config.get("daily_contact_limit", 0))
        if daily_limit > 0 and self.database.count_initial_messages_today() >= daily_limit:
            return

        now = time.time()

        # Kazdy gracz ma wlasny czas oczekiwania. Nie blokujemy nowych wejsc
        # tylko dlatego, ze istnieje jeszcze poczatkowa kolejka po uruchomieniu.
        # Gdy kilka kontaktow dojrzewa naraz, wybieramy ten z najwczesniejszym
        # terminem i zachowujemy globalny odstep miedzy wysylkami.
        selected_player_id: int | None = None
        selected_mode = "new"
        selected_interval = self._new_contact_interval_seconds()
        with self.state_lock:
            due_candidates: list[tuple[float, int, str]] = []

            for player_id in list(self.pending_contacts):
                player = self.players.get(player_id)
                if player is None or player.status != 0x01:
                    self.pending_contacts.pop(player_id, None)
                    self.pending_contact_modes.pop(player_id, None)

            for player_id, due_at in self.pending_contacts.items():
                mode = self.pending_contact_modes.get(player_id, "new")
                if due_at <= now:
                    due_candidates.append((due_at, player_id, mode))

            if due_candidates:
                _due_at, selected_player_id, selected_mode = min(due_candidates)
                selected_interval = (
                    self._initial_batch_interval_seconds()
                    if selected_mode == "initial_batch"
                    else self._new_contact_interval_seconds()
                )

        if selected_player_id is None:
            return

        if now - self.last_initial_sent_at < selected_interval:
            return

        # Jesli zwykly licznik Wins jest unknown, daj najpierw jednej dodatkowej
        # probie 0x192 szanse na uzyskanie go z 0x193. Po odpowiedzi lub timeout
        # kontakt idzie jako beginner/regular/unknown.
        if self._stats_resolution_pending(selected_player_id):
            self._queue_stats_refresh(selected_player_id, immediate=True)
            with self.state_lock:
                self.pending_contacts[selected_player_id] = time.time() + 0.75
                self.pending_contact_modes[selected_player_id] = selected_mode
            return

        with self.state_lock:
            self.pending_contacts.pop(selected_player_id, None)
            self.pending_contact_modes.pop(selected_player_id, None)

        recontact_days = int(self.bot_config.get("recontact_after_days", 30))
        if not self.database.can_auto_contact(selected_player_id, recontact_days):
            return

        if self._send_initial_multilingual_sequence(selected_player_id):
            self.last_initial_sent_at = time.time()
        else:
            # Przy chwilowym problemie z wysylka gracz wraca do tej samej kolejki.
            self._reschedule_auto_contact(selected_player_id, selected_mode)

    def _send_initial_multilingual_sequence(self, recipient_id: int) -> bool:
        # Wysylka prywatnych wiadomosci nie potrzebuje polaczenia z API Discord.
        parts = self._initial_messages_for_player(recipient_id)
        min_interval = max(0.0, float(self.bot_config.get("intro_message_interval_min_seconds", 1.5)))
        max_interval = max(min_interval, float(self.bot_config.get("intro_message_interval_max_seconds", 2.5)))

        for index, (language, text) in enumerate(parts):
            kind = "initial" if index == 0 else "initial_part"
            if not self._send_message(
                recipient_id,
                text,
                message_kind=kind,
                ai_generated=False,
                language=language,
            ):
                return False
            if index < len(parts) - 1:
                self.stop_event.wait(random.uniform(min_interval, max_interval))
        return True

    def _request_player_info(self, player_id: int) -> None:
        if self.my_id is None:
            return
        self._send_raw(0x0192, self.my_id, 0, pi(player_id))

    def _send_message(
        self,
        recipient_id: int,
        text: str,
        message_kind: str,
        ai_generated: bool,
        language: str = "",
    ) -> bool:
        if self.my_id is None:
            print("[BOT] Nie jestesmy jeszcze zalogowani do lobby.")
            return False

        exclusion = self.database.get_exclusion(recipient_id)
        if exclusion is not None and message_kind != "stop_confirmation":
            print(
                f"[BOT] ID {recipient_id} jest wykluczony z rekrutacji "
                f"(powod: {exclusion.get('reason', 'unknown')})."
            )
            return False

        contact = self.database.get_contact(recipient_id)
        if contact is None:
            with self.state_lock:
                known_player = self.players.get(recipient_id)
            fallback_nick = known_player.nick if known_player is not None else f"Player-{recipient_id}"
            fallback_status = known_player.status if known_player is not None else 1
            self.database.observe_player(recipient_id, fallback_nick, fallback_status)
            contact = self.database.get_contact(recipient_id)

        if contact is not None and bool(contact["do_not_contact"]) and message_kind != "stop_confirmation":
            print(f"[BOT] ID {recipient_id} ma blokade kontaktu.")
            return False

        normalized_language = normalize_language_code(language) or detect_message_language(text)
        # Ukraiński (CP1251) i polski (CP1250) muszą zachować własne znaki,
        # nawet gdy stara konfiguracja ma bot.ascii_only=true.
        use_ascii_only = self.ascii_only and normalized_language not in {"uk", "pl"}
        body = encode_game_text(
            text,
            encoding=self.encoding,
            max_bytes=self.max_message_bytes,
            ascii_only=use_ascii_only,
            language=normalized_language,
        )
        if len(body) <= 1:
            print("[BOT] Wiadomosc po zakodowaniu jest pusta.")
            return False

        try:
            self._send_raw(0x0196, self.my_id, recipient_id, body)
        except Exception as error:
            print(f"[BOT] Nie udalo sie wyslac wiadomosci: {error}")
            return False

        # Wiemy, w jakim jezyku i kodowaniu przygotowalismy wiadomosc.
        # Nie przepuszczamy wlasnych bajtow przez automatyczne wykrywanie
        # kodowania, bo rosyjski i ukrainski CP1251 mogly zostac omylkowo
        # odczytane jako CP1250 podczas zapisu do MySQL.
        _wire_language, selected_encoding = outgoing_language_settings(normalized_language)
        if use_ascii_only:
            selected_encoding = "ascii"
        try:
            sent_text = body[1:].decode(selected_encoding, errors="replace").strip()
        except LookupError:
            sent_text = body[1:].decode("latin1", errors="replace").strip()

        self.database.add_message(
            recipient_id,
            "outgoing",
            sent_text,
            message_kind=message_kind,
            ai_generated=ai_generated,
        )

        # Pierwsze automatyczne zaczepienie pozostaje ukryte w CMD.
        # Odpowiedzi bota sa pokazywane dopiero po tym, jak gracz odpisze.
        if message_kind not in {"initial", "initial_part"}:
            with self.state_lock:
                player = self.players.get(recipient_id)
            nick = player.nick if player is not None else f"Player-{recipient_id}"
            self._show_console_conversation_message(
                player_id=recipient_id,
                nick=nick,
                direction="outgoing",
                text=sent_text,
                language=normalized_language,
            )
        return True

    def _send_raw(self, cmd: int, id1: int, id2: int, body: bytes) -> None:
        with self.socket_lock:
            if self.sock is None:
                raise ConnectionError("Brak polaczenia z Cossacks.")
            send_packet(self.sock, cmd, id1, id2, body)

    def _close_socket(self) -> None:
        with self.socket_lock:
            sock = self.sock
            self.sock = None
        if sock is not None:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                sock.close()
            except OSError:
                pass

    def _handle_command(self, raw: str) -> None:
        if not raw:
            return
        parts = raw.split(" ", 2)
        command = parts[0].lower()

        if command in {"quit", "exit", "q"}:
            self.stop_event.set()
            return

        if command in {"help", "?"}:
            self._print_help()
            return

        if command == "status":
            print(
                f"Polaczenie: {'TAK' if self.connected_event.is_set() else 'NIE'}, "
                f"bot ID: {self.my_id}, nick: {self.my_nick}, "
                f"auto: {'ON' if self.auto_contact else 'OFF'}, "
                f"Discord: {'ON' if self.discord_features_enabled else 'OFF'}, "
                f"AI: {'ON' if self.ai.enabled else 'OFF'} ({self.ai.model}), "
                f"kodowanie: {self.encoding}, "
                f"log lobby: {'ON' if self.show_lobby_events else 'OFF'}, "
                f"stats refresh: {'ON' if self._unknown_stats_refresh_enabled() else 'OFF'}, "
                f"HUB: {'ON' if self.room_ad_hub_enabled else 'OFF'} "
                f"({self.room_ad_hub_interval:.2f} s)"
            )
            return

        if command == "hub":
            argument = parts[1].strip().lower() if len(parts) >= 2 else "status"
            if argument == "status":
                with self.room_ad_lock:
                    active = self.room_ad_hub_enabled
                    interval = self.room_ad_hub_interval
                    title = self._room_ad_title()
                print(
                    f"[HUB] Animacja {'ON' if active else 'OFF'}, "
                    f"interwal {interval:.2f} s, tytul ({len(title)} znakow): {title}"
                )
                return
            if argument in {"off", "on"}:
                with self.room_ad_lock:
                    self.room_ad_hub_enabled = argument == "on"
                    self.room_ad_last_frame_at = time.monotonic()
                self.room_ad_animation_wakeup.set()
                print(f"[HUB] Animacja {'wlaczona' if argument == 'on' else 'wylaczona'}.")
                return
            try:
                interval = float(argument.replace(",", "."))
                if not ROOM_AD_HUB_MIN_INTERVAL <= interval <= ROOM_AD_HUB_MAX_INTERVAL:
                    raise ValueError
            except ValueError:
                print(
                    f"[HUB] Uzycie: hub 0.2 | hub on | hub off | hub status "
                    f"(zakres {ROOM_AD_HUB_MIN_INTERVAL}-{ROOM_AD_HUB_MAX_INTERVAL} s)."
                )
                return
            with self.room_ad_lock:
                self.room_ad_hub_interval = interval
                self.room_ad_hub_enabled = True
                self.room_ad_last_frame_at = time.monotonic()
            self.room_ad_animation_wakeup.set()
            print(f"[HUB] Animacja ON, nowy interwal: {interval:.2f} s.")
            return

        if command == "list":
            self._print_players()
            return

        if command == "stats" and len(parts) >= 2:
            try:
                player_id = int(parts[1])
            except ValueError:
                print("ID musi byc liczba.")
                return
            with self.state_lock:
                player = self.players.get(player_id)
            if player is None:
                print("Nie ma teraz takiego gracza na rozpoznanej liscie lobby.")
                return
            print(
                f"ID={player.player_id} nick={player.nick} status={status_name(player.status)} "
                f"overall_score={player.overall_score} games={player.overall_games} "
                f"room_wins={room_wins(player.overall_wins, player.ranked_wins)} "
                f"base_wins={player.overall_wins} score_raw={player.score_raw!r} "
                f"ps={player.ranked_score} ranked_pw={player.ranked_wins} "
                f"ranked_pg={player.ranked_games} segment={player.segment} "
                f"excluded={player.excluded_reason or '-'}"
            )
            return

        if command == "refreshstats":
            if len(parts) >= 2:
                try:
                    player_id = int(parts[1])
                except ValueError:
                    print("ID musi byc liczba.")
                    return
                with self.state_lock:
                    player = self.players.get(player_id)
                    if player is None:
                        print("Nie ma teraz takiego gracza na rozpoznanej liscie lobby.")
                        return
                    self.stat_requests_completed.discard(player_id)
                    self.stat_requests_sent_at.pop(player_id, None)
                    self.pending_stat_requests.pop(player_id, None)
                if self._queue_stats_refresh(player_id, immediate=True):
                    print(f"[STATS] ID {player_id}: zaplanowano 0x192.")
                else:
                    print(f"[STATS] ID {player_id}: dodatkowe sprawdzenie nie jest potrzebne lub gracz jest wykluczony.")
            else:
                with self.state_lock:
                    unknown_ids = [
                        player_id for player_id, player in self.players.items()
                        if player.overall_wins is None and player.segment == "unknown"
                    ]
                    for player_id in unknown_ids:
                        self.stat_requests_completed.discard(player_id)
                        self.stat_requests_sent_at.pop(player_id, None)
                        self.pending_stat_requests.pop(player_id, None)
                queued = self._queue_all_unknown_stats_refreshes()
                print(f"[STATS] Zaplanowano ponowne sprawdzenie {queued} graczy bez zwyklego Wins.")
            return

        if command == "lobbylog" and len(parts) >= 2:
            value = parts[1].strip().lower()
            if value not in {"on", "off"}:
                print("Uzycie: lobbylog on albo lobbylog off")
                return
            self.show_lobby_events = value == "on"
            print(f"Wyswietlanie wejsc/wyjsc z lobby: {'ON' if self.show_lobby_events else 'OFF'}")
            return

        if command == "auto" and len(parts) >= 2:
            value = parts[1].strip().lower()
            if value not in {"on", "off"}:
                print("Uzycie: auto on albo auto off")
                return

            was_enabled = self.auto_contact
            self.auto_contact = value == "on"
            print(f"Automatyczne rozpoczynanie rozmow: {'ON' if self.auto_contact else 'OFF'}")

            if not self.auto_contact:
                with self.state_lock:
                    self.pending_contacts.clear()
                    self.pending_contact_modes.clear()
                return

            if was_enabled:
                return

            if not self.initial_auto_batch_started:
                self.initial_auto_batch_started = True
                scheduled_count = self._start_initial_auto_batch()
                print(
                    f"[AUTO] Poczatkowa kolejka: {scheduled_count} graczy. "
                    "Kazdy dostal osobne losowe opoznienie kontaktu z configu."
                )
            else:
                with self.state_lock:
                    player_ids = [
                        player_id
                        for player_id, player in self.players.items()
                        if player.status == 0x01
                    ]
                for player_id in player_ids:
                    self._schedule_auto_contact(player_id)
                print(
                    "[AUTO] Nowi i jeszcze nieobsluzeni gracze zostali zaplanowani "
                    "z losowym opoznieniem contact_delay_min/max_seconds."
                )
            return

        if command == "contact" and len(parts) >= 2:
            try:
                player_id = int(parts[1])
            except ValueError:
                print("ID musi byc liczba.")
                return
            self._send_initial_multilingual_sequence(player_id)
            return

        if command == "send" and len(parts) >= 3:
            try:
                player_id = int(parts[1])
            except ValueError:
                print("ID musi byc liczba.")
                return
            self._send_message(player_id, parts[2], "manual", False)
            return

        if command == "history" and len(parts) >= 2:
            try:
                player_id = int(parts[1])
            except ValueError:
                print("ID musi byc liczba.")
                return
            rows = self.database.recent_messages(player_id, 30)
            if not rows:
                print("Brak zapisanych wiadomosci.")
            for row in rows:
                arrow = "<-" if row["direction"] == "incoming" else "->"
                print(f"{row['created_at']} {arrow} {row['content']}")
            return

        if command == "block" and len(parts) >= 2:
            try:
                player_id = int(parts[1])
            except ValueError:
                print("ID musi byc liczba.")
                return
            self.database.mark_do_not_contact(player_id)
            print(f"Zablokowano kontakt z ID {player_id}.")
            return

        if command == "unblock" and len(parts) >= 2:
            try:
                player_id = int(parts[1])
            except ValueError:
                print("ID musi byc liczba.")
                return
            self.database.unblock(player_id)
            print(f"Odblokowano kontakt z ID {player_id}.")
            return

        print("Nieznana komenda. Wpisz help.")

    def _print_players(self) -> None:
        with self.state_lock:
            players = sorted(self.players.values(), key=lambda item: item.nick.lower())
        if not players:
            print("Brak rozpoznanych graczy. Poczekaj na wejscie kogos do lobby.")
            return
        print("ID           STATUS        GAMES  WINS   BASE_WINS  RANKED_WINS  SEGMENT      EXCLUSION                 NICK")
        print("-" * 145)
        for player in players:
            games_text = "?" if player.overall_games is None else str(player.overall_games)
            total_wins = room_wins(player.overall_wins, player.ranked_wins)
            wins_text = "?" if total_wins is None else str(total_wins)
            base_wins_text = "?" if player.overall_wins is None else str(player.overall_wins)
            ranked_wins_text = "?" if player.ranked_wins is None else str(player.ranked_wins)
            exclusion_text = player.excluded_reason or "-"
            print(
                f"{player.player_id:<12} {status_name(player.status):<13} "
                f"{games_text:<6} {wins_text:<6} {base_wins_text:<10} {ranked_wins_text:<12} "
                f"{player.segment:<12} {exclusion_text:<25} {player.nick}"
            )

    @staticmethod
    def _print_help() -> None:
        print(
            """
Komendy:
  status                    - stan polaczenia
  list                      - gracze + gry, Wins z pokoju, base wins, ranked wins i segment
  stats ID                  - pokaz Wins z pokoju, base wins oraz rankingowe ps/pw/pg
  refreshstats [ID]         - ponow 0x192 dla ID lub wszystkich bez zwyklego Wins
  contact ID                - wyslij pierwsza wiadomosc do ID
  send ID TEKST             - wyslij dowolna prywatna wiadomosc
  history ID                - pokaz rozmowe zapisana w MySQL
  block ID                  - nigdy wiecej nie pisz do gracza
  unblock ID                - usun blokade
  auto on / auto off        - wlacz/wylacz automatyczne zaczepianie
  lobbylog on / off         - pokazuj/ukrywaj wejscia i wyjscia z lobby
  hub 0.2                   - przesuwanie HUB co 0.2 s (zakres 0.1-60 s)
  hub on / hub off          - wlacz lub zatrzymaj animacje (bez zamykania pokoju)
  hub status                - pokaz tempo i aktualny tytul pokoju
  help                      - pokaz pomoc
  quit                      - zamknij program

Domyslnie auto jest wylaczone, zeby bot nie wyslal automatycznie masowych wiadomosci.
""".strip()
        )


def main() -> None:
    try:
        config = load_config()
        bot = RecruiterBot(config)
        bot.run()
    except (ConfigurationError, DatabaseError) as error:
        print(f"\nBLAD: {error}\n")
        input("Nacisnij ENTER, aby zamknac...")
    except Exception as error:
        print(f"\nNIEOCZEKIWANY BLAD: {error}\n")
        input("Nacisnij ENTER, aby zamknac...")


if __name__ == "__main__":
    main()
