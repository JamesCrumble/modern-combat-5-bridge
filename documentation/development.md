# Разработка

## Что нужно

Ничего не ставится глобально: тулчейны лежат в корне проекта, пути задаёт `env.sh` (`source env.sh`).

| Путь | Что | Откуда |
|---|---|---|
| `../__shared-third-party__/jdk/` | JDK 17+ (`javac`, `keytool`) | любой OpenJDK |
| `../__shared-third-party__/android-sdk/` | build-tools **34.0.0** (`aapt2`, `d8`, `zipalign`, `apksigner`), platform **android-34**, platform-tools (`adb`) | Android SDK command-line tools |
| `../__shared-third-party__/ndk/` | Android NDK **r27c** | developer.android.com |
| `../__shared-third-party__/pyandroid/` | распакованный `python-3.14.0-aarch64-linux-android.tar.gz` (`prefix/`) | python.org (официальная сборка для Android) |
| `../__shared-third-party__/tools/smali/` | `smali`, `smali-baksmali`, `smali-dexlib2`, `smali-util` **3.0.10**, `guava-31.1-android`, `failureaccess`, `antlr-runtime-3.5.2`, `jsr305` | Google Maven / Maven Central (`apktool.jar` не годится: урезан) |
| `bridge/build/wheels/` | `starlette`, `uvicorn`, `h11`, `anyio`, `click`, `idna`, `sniffio`, `typing_extensions` — чистые колёса `py3-none-any` | PyPI |
| `.venv/` | Python 3.8+ для сервера на ПК и инструментов: `pip install -r server/requirements.txt` | — |
| `gamebin/latest-from-google-play-6.0.12a/apks/` | оригинальные `base.apk`, `split_config.arm64_v8a.apk` (или `GAME_APKS=<папка>`) | ваша игра из Play |
| `server/data/` | данные сервера (`server-data/` архива кэша) | см. ниже |
| `gamebin/latest-from-google-play-6.0.12a/device_data*`, `external_files` | снимок установки из Play: приватная папка игры и `Android/data/<пакет>/files` (источник архива кэша; `CACHE_PRIVATE`, `CACHE_EXTERNAL`, `CACHE_EXTRA`) | копия с телефона (root или `run-as` debuggable-сборки) |

`smali` под API 35 пишет dex 041 с неверным заголовком, поэтому оверлей собирается под API 34 (dex 039).

## Сборка

```sh
tools/build_mc5trace.sh    # mc5trace/*.c -> work/mc5trace/{libmc5net.so, libmc5trace.so, wrap-*.sh}
bridge/build_apk.sh        # мост A для себя: bridge/MC5-Bridge-debug.apk (иконка игры, libmc5trace, server/data внутри)
RELEASE=1 bridge/build_apk.sh   # мост A релизный: bridge/MC5-Bridge-<версия>.apk, ключ bridge/build/release.keystore (+ release.pass)
tools/build_full.sh        # игра B на ПК: work/full/MC5-full.apk (ключ work/patched-apk.key); SKIP_BASE=1 — без пересборки моста
tools/build_debug.sh       # «MC5 Debug»: work/full/MC5-debug.apk (ключ work/debug-apk.key)
tools/make_release.sh      # release/<версия>/ и release/cache/ (архив кэша для игроков: tools/mk_cache_zip.py)
tools/build_ptrace_log.sh  # work/ptrace_log, work/campdump (отладка на телефоне)
```

Версия моста — `versionName` в `bridge/AndroidManifest.xml`. **Релизный ключ** (`bridge/build/release.keystore`, `release.pass`)
создаётся при первой сборке; храните копию: без него новая версия моста не встанет поверх старой.

Поставить игру B с ПК без потери данных: `tools/adb install -r work/full/MC5-full.apk` (ключ `work/patched-apk.key` должен совпадать
с ключом телефона `BridgeGames/<пакет>/patched-apk.key`, иначе `INSTALL_FAILED_UPDATE_INCOMPATIBLE`).

## Данные сервера

`server/data/` (или `--data <папка>`, `MC5_DATA`) — справочные данные Gameloft, в репозиторий не входят:

| Файл | Откуда |
|---|---|
| `ah/crm.json`, `ah/events.json`, `ah/config.bin`, `ah/new_profile.json`, `ah/meta.json`, `iris/*`, `ads_config.json` | из записи сессии: `tools/mk_seed_from_trace.py work/real/<запись>` (`--iris-only` — только картинки Iris другой записи) |
| `ah/levels_07.json` | зашифрованные блоки уровней кампании — ответы настоящего сервера на кадр `06` из записи (снимались разовым скриптом: `{уровень: hex}`) |
| `ah/campaign.json` | из памяти клиента: `tools/mk_campaign_json.py campdump.txt xp_dump.txt server/data/ah/campaign.json` (см. «Отладка») |
| `ah/match_data.bin`, `ah/match_state.bin`, `ah/entity_spawn.bin`, `ah/entity_remote.bin`, `ah/combat.json`, `ah/bot_paths.json`, `ah/spawns.json` | бой: боевая таблица `2f`, образцы `38[1c]`, длинных `1e` и пунктов `40`/`21`/`39`, позиции игроков на Streets (навигация ботов), точки возрождения Streets (id → место) — `tools/mk_match_data.py work/real/trace_full1 server/data/ah`. Необязательны: без них сервер работает, но бой не начнётся |

Обязательные файлы перечислены в `mc5server.DATA_FILES`: без них сервер пишет `NO SERVER DATA … missing …` и останавливается.
Готовый набор — папка `server-data/` архива кэша `MC5-cache-6.0.12a.zip`.

### Архив кэша

`tools/mk_cache_zip.py` собирает архив для игроков из снимка установки из Play: паки `files/assetpacks`, файлы `didomi_*` и четыре файла
согласия Didomi (после патча `didomi.spec` не обязательны, оставлены как проверенный набор) из `shared_prefs` (в `<пакет>_preferences.xml` скрипт допускает только ключи Didomi/IAB, иначе останавливается), главы `bald/`
(незавершённые `temp_*` — ошибка), `iris_*_cache.bin`, `compliancy.bin`, `dcsbin`, `InsTime`, плюс `server/data` как `server-data/`.
Записи без сжатия (паки и главы уже сжаты), архив ~2,2 ГБ с Zip64; на GitHub (лимит 2 ГБ на файл) он не помещается — выкладывается отдельно.

## Сервер на ПК

```sh
tools/run_servers.sh [--data <папка>] [--host 0.0.0.0]   # один процесс: HTTP 18080, HTTPS 18443, alert 33508, AH 33600; журнал work/server_run.log
tools/reverse_all.sh                                       # держит adb reverse на всех телефонах (пробросы слетают при переподключении USB)
```

Игра на телефоне ходит на `127.0.0.1`: с `adb reverse` она попадает на ПК (порты моста на телефоне при этом должны быть свободны:
остановите игру B). Для режима «Подключаться к другому серверу» сервер запускают с `--host 0.0.0.0`; WSL2 для этого не годится
(`localhostForwarding` не открывает порты в сеть) — запускайте сервер в Windows. Состояние — `work/state/mc5_state.json` (`--state`).
Сервер сохраняет любые ключи состояния: не кладите туда тестовые поля.

| Переменная | Что |
|---|---|
| `MC5_STATE`, `MC5_DATA` | путь состояния и данных (то же, что `--state`, `--data`) |
| `MC5_STATE_MIRROR` | куда копировать состояние (мост: `BridgeGames/<пакет>/mc5_state.json`), не чаще раза в 10 с |
| `MC5_UVICORN_LOG` | уровень журнала uvicorn (`debug` — подробно) |
| `MC5_DIDOMI=on` | оставить в CRM окно согласий Didomi (по умолчанию убрано) |
| `MC5_PUBLIC`, `MC5_PUBLIC_TLS` | адреса, которые сервер сообщает клиенту (по умолчанию `127.0.0.1:18080` / `:18443`) |
| `MC5_UPSTREAM`, `MC5_TRACE`, `MC5_SOCKS` | режим записи (ниже); `MC5_SOCKS_TCP=direct` — сырые сокеты мимо прокси (диагностика) |

## Режим записи

Как получен протокол: сервер пересылает трафик игры на настоящие серверы Gameloft и пишет всё целиком. Работает, пока серверы
Gameloft живы; учётку могут забанить (эталонную забанили на 7 дней 25.10.2026).

```sh
MC5_UPSTREAM=1 MC5_TRACE=work/real/<запись> MC5_SOCKS=<host:port SOCKS5> tools/run_servers.sh
```

- На телефоне — «MC5 Debug» (`libmc5trace.so` с `MC5_REDIRECT=1`): каждое имя Gameloft получает свой адрес `127.10.x.y`; HTTP(S) идёт на
  сервер ПК, остальные TCP — через туннель :33698, UDP боя — через туннель :33699 (оба по `adb reverse`), так что записываются и адреса
  из двоичных протоколов (лобби → контроллер матча).
- `server/mc5proxy.py`: маршрутизация по пути (Janus, Osiris, `sessions`, Anubis, GDID — на настоящие хосты), пул relay-портов
  33710–33809 для адресов из ответов, TLS терминируется у нас, повтор при обрыве прокси.
- Запись: `http.jsonl` (запросы и ответы целиком), `tcp.jsonl` (потоки `alert`, AH, чата, туннелей и `udp:<порт>` в hex), `relays.json`.
- `tools/import_from_trace.py <запись>` переносит записанного игрока на свой сервер; `tools/udp_decode.py <tcp.jsonl> [--stats]` —
  разбор UDP боя; `tools/mk_match_data.py` — данные боя для `server-data/ah`.

## Отладка

- **Журналы:** на телефоне — `BridgeGames/<пакет>/mc5.log` (установщик и мост) и `server.log` (сервер); экран моста → «Показать журнал
  сервера» или кнопка в уведомлении; на ПК — `work/server_run.log`;
  все кадры AH — `ah_frames.jsonl` рядом с состоянием; logcat: `python` (сервер в мосте), `mc5bridge` (мост), `mc5trace` («MC5 Debug»).
  Буфер logcat у некоторых прошивок вмещает меньше минуты: `adb logcat -G 16M`.
- **Данные B без root:** B — debuggable, поэтому `adb shell run-as com.gameloft.android.ANMP.GloftM5HM …` читает и пишет его папку;
  править состояние — только при остановленной игре (`am force-stop`), файлы — через `/data/local/tmp`.
- **`ptrace_log`** (`tools/ptrace_log.c`): точки останова в `libMC5.so`, печать строки (`std::string`, `:p` — `char*`) или 2 КБ памяти
  (`:x`) по регистру; `:x@o1@o2` — сначала пройти по указателям `*(адрес + o)` (смещение может быть отрицательным), `:x+off` — сдвиг адреса
  (вторая половина длинного объекта). Одна точка на адрес; точки на соседних инструкциях мешают друг другу. Без root: скопировать в папку B и запускать через `run-as` (`process_vm_readv` + `PTRACE_POKEDATA`):

  ```sh
  adb push work/ptrace_log /data/local/tmp/ && adb shell run-as <пакет> cp /data/local/tmp/ptrace_log .
  adb shell run-as <пакет> ./ptrace_log $(adb shell pidof <пакет>) libMC5.so 4fcc88:0:p    # все строки, которые клиент хэширует FNV-1a
  ```

  Полезные адреса (6.0.12a): `0x4fcc88` и `0x506218` — FNV-1a (имена id в кадрах), `0xc49c78` — журнал IAP-библиотеки (`:1`),
  `0x798b40` — таблица опыта (`:0:x`), `0x5c2d30` — узел миссии (`:0:x`).
- **`ptrace_poke`** (`tools/ptrace_poke.c`, собирается тем же `tools/build_ptrace_log.sh`): прочитать или записать несколько байт в работающей игре
  (`run-as`, как `ptrace_log`): `ptrace_poke <pid> libMC5.so <адрес>[@смещение…] [байты hex]`, `@o` — пройти по указателю `*(адрес) + o`.
  **Все игроки на миникарте** (отладка боя): поле настроек игры `bDetectAllPlayersOnRadar` (`+0x9d` объекта настроек, указатель — глобальная
  `0x1bbdf28`; проверка в клиенте — `0xa80c38`, действует и в мультиплеере):

  ```sh
  adb shell run-as <пакет> ./ptrace_poke $(adb shell pidof <пакет>) libMC5.so 1bbdf28@9d 01    # 00 — выключить
  ```

  Поле входит в `settings_new.dat` (зашифрован): игра сохраняет настройки при уходе в фон, так что включённый флаг переживает перезапуск —
  выключать тем же способом (`… 1bbdf28@9d 00`, затем свернуть игру). То же навсегда в сборке — опция `RADAR_ALL` в `bridge/patch/native.spec`
  (по умолчанию выключена: её нет в `Patcher.Options.flags`).
  `ptrace_poke <pid> libMC5.so scene [глубина]` — за одну остановку игры дерево сцены всех игроков (имя узла, мировой перенос, рамка,
  флаги `+0x148`: `0x08` свой Visible, `0x10` родитель видим, `0x100` преобразование устарело). У `ptrace_log` режим `:r` — x0..x3 и
  адрес возврата (кто вызвал), например `f147d0:0:r` (`setVisible`), `6538c8:0:r` (`SetRoom`).
- **Разбор `libMC5.so`** (карта найденного — [client.md](client.md)): `tools/re_index.py` (секунды) — `work/re/libMC5.asm` (все функции из `.eh_frame`, подписаны строки, вызовы,
  GOT, наши имена из `tools/re_names.tsv`), `funcs.tsv`, `strings.tsv`, `vtables.tsv`, `re.sqlite`; поиск — `tools/re_query.py`
  (`f <адрес|имя>`, `callers`, `callees`, `str <regex>`, `xref <адрес>`, `vt`, `name`). Псевдокод C всех функций — `tools/re_ghidra.sh`
  (Ghidra 11.0.3 в `../__shared-third-party__/ghidra`, JDK 17; первый прогон ~20 мин) → `work/re/decomp/<адрес>.c`, `re_query.py f` показывает
  его вместе с листингом; после новых имён в `re_names.tsv` — `tools/re_ghidra.sh export`. Адреса везде = смещения в файле (база 0).
- **Комнаты карты** (`ah/rooms.json`, видимость персонажей — `protocol.md`, «Комнаты»): `tools/mk_rooms.py work/real/trace_full1 server/data/ah`
  при запущенной игре в бою на этой карте (комнаты и порталы читаются из памяти через `ptrace_poke`, точки привязки — записанные `50`).
- **Бой (UDP):** все сообщения — `files/serverdata/udp_frames.jsonl` (кроме `15` и серверных `29`); в `server.log` — строки `udp:` (вход, старт раунда,
  смерти, `BOT_n life N at point …`, комнаты ботов `BOT_n room …`, вызовы поддержки `player N calls support …`).
- **Отладочные режимы боя** (`server/mc5/battle_debug/`, по модулю на режим). По умолчанию выключены: сервер не загружает их и не выполняет их код.
  Включаются файлом `battle_debug` рядом с состоянием сервера (на телефоне `files/serverdata/battle_debug`, через `run-as`): по строке на режим
  `имя [аргумент]`, `#` — комментарий. Файл читается, когда начинается матч (`expect`): изменения — со следующего матча; в журнале
  `udp: battle_debug on: …`. Выключить — удалить файл.

  | Режим | Что делает |
  |---|---|
  | `still` | боты стоят в точках появления и не стреляют |
  | `still_shoot` | боты стоят, поворачиваются к врагам в прямой видимости и стреляют |
  | `move_noshoot` | боты ходят как обычно, но не стреляют |
  | `replay` | каждый бот повторяет трек записанного игрока байт в байт (смерти и возрождения как в записи; смерть засчитывается самоубийством) |
  | `lineup` | боты стоят в ряд перед игроком; через 10 с после старта раунда бот 1 убит сервером (боты переставляются каждый тик — о ходьбе ничего не говорит) |
  | `cull [секунд]` | сервер убивает случайного бота каждые N с (по умолчанию 15), возрождение через 5 с |
  | `probe` | раз в секунду спрашивает клиента, где у него каждый бот (CustomAction `GetPlayerPosition`) → `udp: probe BOT_n ours … client …` |
  | `custom_action` | строки `ДЕЙСТВИЕ JSON` файла `udp_cmd` (рядом с состоянием; `tcp:ДЕЙСТВИЕ` — внутри `38` контроллера) уходят клиенту как CustomAction `7a`, ответ `7b` — в журнал; формат — `protocol.md` |

  Например: `adb shell run-as <пакет> sh -c 'echo "cull 10" > files/serverdata/battle_debug'`. Новый режим — модуль в `battle_debug/`
  (класс от `DebugMode`, точки подключения `control`, `step`, `pulse`, `on_message`) и строка в `REGISTRY`.
- **`campdump`** (`tools/campdump.c`): таблица кампании из памяти работающей игры (главы → локации → миссии, `node`);
  `run-as <пакет> ./campdump <pid> > campdump.txt`, затем `tools/mk_campaign_json.py`.
- **Перед разбором кода нативки — журнал** (`ptrace_log`): статический разбор без журнала долгий.
- **Правка сервера на телефоне без пересборки:** мост распаковывает код сервера из `serverroot.zip` в `files/serverroot/` только при новой
  сборке (метка — время сборки). Изменённые файлы `server/…` можно положить туда через `/data/local/tmp` и `run-as`, затем `am force-stop`
  и «Играть»; они живут до установки следующей сборки. Перед этим — копия `files/serverdata/mc5_state.json`.

## Релиз

1. Версия — `versionName` в `bridge/AndroidManifest.xml`; пункт в `CHANGELOG.md`; описание релиза — `tools/release_notes.md`
   (только «Что нового», пункты для игрока: что было и что стало, ссылка на issue).
2. `tools/make_release.sh` → `release/<версия>/`: `MC5-Bridge-<версия>.apk`, `MC5-Bridge-<версия>-src.zip`, `INSTALL.txt`, `RELEASE_NOTES.md`
   (с SHA-256 архива кэша), `SHA256SUMS`. Скрипт сначала стирает `release/cache` и пересобирает архив кэша (~2,2 ГБ): если `server/data`,
   `tools/mk_cache_zip.py` и файлы игры не менялись, его можно остановить после APK и дописать `RELEASE_NOTES.md` и `SHA256SUMS` вручную.
3. Коммит версии `<версия>: <кратко>` в `master`, лёгкий тег `v<версия>`; релиз на GitHub с заголовком-тегом и четырьмя файлами из
   `release/<версия>/`. Архив кэша выкладывается отдельно (больше лимита GitHub в 2 ГБ).

## Форматы данных игры

- Архивы `.gla2`/`.dcmp`: заголовок 16 байт (`d0 ee a8 9a`), данные, индекс в конце (Android: записи по 24 байта, 32-битный хэш;
  iOS: 22 байта, 64-битный хэш). `flags=8` — LZ4-блок, `0` — как есть, `1` — шифр (XOR с позиционной гаммой; только `strings`,
  `options`, `levels2`, один файл `sounds`; клиент читает их сам). Инструмент: `tools/gla.c` (`check`, `list`, `sums`, `extract`).
- Главы (BALD, внешняя папка игры `bald/`): `bald___index___.txt` (номер выпуска, 244), `bald___version___.txt` (6.0.12a),
  `bald___toc___.txt` (52 ассета `bald_android_astc_h_<архив>_gla2_<ревизия>`), `bald___hashes___.txt` (md5 чанков по 2 МБ).
- Паки (`files/assetpacks/assetPack_HighSlow0..4/601213/601213/assets/`): 72 архива `.gla2` с ASTC-текстурами, ~1,4 ГБ.

## Особенности окружения (WSL + Windows adb)

- `tools/adb` под WSL вызывает `adb.exe` Windows: пути для `push`/`install` — через `wslpath -w`, вывод с `\r\n`;
  `ANDROID_SERIAL` он не читает — с двумя телефонами всегда `-s <serial>`.
- WSL не видит `adb forward` Windows: проверять порты на телефоне через `adb shell … nc`.
- `adb shell appops`/`pm grant` для «доступа ко всем файлам» и `pm clear` на новых Android запрещены: разрешения выдаёт игрок.
