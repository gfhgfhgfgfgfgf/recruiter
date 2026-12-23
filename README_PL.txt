NOWA WERSJA: ANIMOWANY HUB W LOBBY (POPRAWIONE ODSTEPY)
================================
Uruchom run.bat. Polecenia w konsoli: hub 0.2 / hub 0.5 / hub off /
hub on / hub status. JOIN jest czerwony i ma styl sans13. RU usuniete.
Link w reklamie zastapiono 21 literami x. Przywrocono oryginalne podwojne
spacje przy separatorach, a tor ruchu HUB zwezono z 16 do 8 znakow.
Dlugosc tytulu pozostala 80 znakow.
Wiecej: ZMIANA_ANIMOWANY_HUB_2026-10-18.txt

--- POPRZEDNIA INSTRUKCJA ---

TRYB BEZ DISCORDA (ZMIANA 2026-10-18)
==================================
Domyslnie Discord jest WYLACZONY. Uruchamiaj przez run.bat / start_bot.bat.
Jeden glowny przelacznik w recruiter_config.json:
  "discord_features": {"enabled": false}

Wylaczone w tym trybie:
- bot Discord (onboarding, role, kolejka 3v3 / 4v4, pingi i komendy),
- Discord GAME: wykrywanie pokoi z zaproszeniem i powiadomienia o nich,
- powiazane alarmy ntfy 8/8,
- prywatna automatyczna rekrutacja zakonczona zaproszeniem Discord,
  w tym "auto on", "contact ID" i automatyczna odpowiedz na dawne openery,
- link Discord w nazwie reklamowego pokoju w lobby.

Pozostaja: logowanie do gry, reklamowy pokoj ze zmiana kolorow JOIN i bumpem,
lista graczy, statystyki, zapis otrzymanych PM i reczne "send ID TEKST".
Oryginalne reklamy, rekrutacja i powiadomienia sa w kodzie; niczego nie usunieto.

Aby w przyszlosci przywrocic wszystko, zmien enabled na true i uruchom
ponownie ten sam run.bat. Wlacza to dawny community_bot.py oraz pozostale
funkcje Discord/ntfy zgodnie z ich oryginalnymi podustawieniami.

UWAGA: dalsza czesc README opisuje oryginalny tryb z Discordem (enabled=true).

HUSSARS COMMUNITY BOT - POLACZONA WERSJA
========================================

Ten katalog laczy dwa dotychczasowe programy w jeden proces:

1. recruiter_bot.py
   - caly dotychczasowy recruiter Cossacks 3,
   - pokoj reklamowy,
   - rozmowy/rekrutacja,
   - wykrywanie pokoju graczy z kodem Discorda,
   - dotychczasowe powiadomienia na stary kanal GAME,
   - dotychczasowe ntfy.

2. community_bot.py
   - caly dotychczasowy onboarding Discord i przyznawanie rang,
   - nowa kolejka do recznie organizowanych gier 3v3 / 4v4, 5k 15pt.

WAŻNE
-----
Nie zmieniono starego kanalu powiadomien GAME recruitera.
Jego ustawienia pozostaja w recruiter_config.json.

Nowe kanaly:
- queue: 1554055188824850463
- pings: 1554056030013628446

DZIALANIE KOLEJKI
-----------------
Na kanale queue bot utrzymuje jedna wiadomosc z przyciskami:
- JOIN
- LEAVE
- reset kolejki przez /queue_reset (tylko osoba z Manage Messages moze go uzyc)

0-5 osob:
- bot tylko aktualizuje liste,
- nie wysyla pingow.

6 osob:
- bot wysyla na kanal pings prawdziwe wzmianki @user do dokladnie tych 6 osob,
- informuje, ze jest komplet na 3v3.

7 osob:
- aktualizuje liste,
- bez kolejnego masowego pinga.

8 osob:
- bot wysyla drugi ping do dokladnie calej osemki,
- informuje, ze 4v4 jest gotowe.

Jesli liczba spadnie ponizej danego progu, prog moze zostac wyzwolony ponownie
po ponownym zebraniu odpowiedniej liczby osob. Pozwala to powiadomic nowy sklad.

Po zakonczonej / uruchomionej grze moderator klika reset kolejki przez /queue_reset albo uzywa
/queue_reset. Lista jest czyszczona i zaczyna sie zbieranie kolejnej gry.

STAN PO RESTARCIE
-----------------
Lista kolejki, ID panelu i informacja o wyslanych progach sa zapisywane w
onboarding.db. Restart programu nie usuwa ludzi z kolejki ani nie powoduje
automatycznego powtornego pinga tej samej grupy.

URUCHOMIENIE
------------
1. Jesli trzeba, uruchom install.bat.
2. Uruchom run.bat (lub start_bot.bat).

Program uruchamia recruitera w tle i jednoczesnie bota Discord z onboardingiem
i kolejka.

UPRAWNIENIA DISCORD DLA BOTA OD ONBOARDINGU / QUEUE
---------------------------------------------------
Na kanale queue:
- View Channel
- Send Messages
- Read Message History

Na kanale pings:
- View Channel
- Send Messages

Do pingowania konkretnych uzytkownikow nie jest potrzebne Mention @everyone.

KONFIGURACJA
------------
config.json:
- dotychczasowy guild_id, onboarding_channel_id, role i wiadomosci,
- nowa sekcja queue z ID kanalow.

recruiter_config.json:
- caly dotychczasowy config recruitera 1:1, lacznie z kontem gry,
  AI, Discord GAME i ntfy.

.env:
- dotychczasowy token bota Discord odpowiedzialnego za onboarding i teraz takze queue/pings.

Dane wrazliwe z przeslanych programow zostaly zachowane zgodnie z poleceniem.


AKTUALIZACJA QUEUE -> GAME (2026-09-28)
- Kanal queue: 1554077729081528320
- Kanal pings: 1554056030013628446
- Kanal GAME pozostaje starym kanalem recruitera: 1544378233800228914
- Gdy watcher wykryje NOWO utworzony prawdziwy pokoj z markerem Discorda, obecne powiadomienie ROOM OPEN na GAME pingnie graczy, ktorzy byli wtedy w kolejce.
- W tej samej chwili kolejka jest czyszczona i panel wraca do 0/8.
- Pokoj zastany dopiero po restarcie/reconnect nie konsumuje kolejki; dotyczy to tylko nowego zdarzenia utworzenia pokoju.
