# Opcionális mikrofononkénti hangelemzés – implementációs terv

2026-12-27 · Tervezet jóváhagyásra · Célprojekt `Zsombor0918/Davinci-Resolve_MCP_Fork`

**P1 önállóan használható.** Egy explicit kérés egy már nyilvántartott klip megadott hangcsatornáit dolgozza fel. A felhasználó jelöli ki a klipeket. A kliens azonos forrásidőben kapja vissza a szavakat és a mérési adatokat. A vágó az AI javaslatát kézzel is alkalmazhatja. P2 külön döntés.

## Kiindulási állapot és bizonyíték

- A vizsgált helyi `main` csúcsa `90dedb35`. A korábbi `77f981d1` óta kizárólag az `AGENTS.md` és a `.kiro/steering/continuity.md` változott. A helyi `origin` a `samuelgursky/davinci-resolve-mcp` repó. A megnevezett fork távoli állapotát nem ellenőriztem. Portolás előtt a függvényneveket és a diffet kell egyeztetni.
- A helyi ellenőrzésben 43/43 meglévő riporthoz pontosan egy `clip_id → clip_uuid` találat tartozott. A `clip_dir`, a forrásútvonal és a Resolve-azonosító egyezett. Mindegyikben egy kétcsatornás 48 kHz-es `pcm_s16be` stream szerepelt, megadott csatornakiosztás nélkül. A leghosszabb 345,345 s. Ebből nem következik két mikrofon. Ezek ellenőrzési adatok, egyik sem aktiválási szabály.
- Az előző helyi szintetikus FFmpeg-próba igazolta a `pan` különválasztást. A venv csomagmetaadatai szerint `openai-whisper 20250625`, `torch 2.11.0+cu128`, `numpy 2.5.5` van telepítve. A `large-v3-turbo.pt` helyben megvan. A modell betöltése, a valódi mikrofonok kiosztása, az időzítés, a futásidő és a Resolve setter hatása P0/P2 mérési kérdés.
- Irányadó a [projektutasítás](../../AGENTS.md), a [médiaelemzési útmutató](../guides/media-analysis-guide.md), az [audio kernel](../kernels/audio-fairlight-kernel.md) és a [validációs eljárás](../process/release-process.md). A csatornaelemzés kiegészítő strata művelet. A teljes standard elemzés alapértékeit, a vision és writeback működését sem érinti.

## 1. Felhasználói és MCP-szerződés

A „Külön elemezd a kijelölt Panasonic klipek bal és jobb hangcsatornáját” kérésre a Codex/Kiro egyszer kérje le a [`media_pool.get_selected`](../../src/server.py#L27402) eredményét. A `clips[].id` a `GetUniqueId()` értéke. Rögzítse a listát, szűrje az ismétlődő azonosítókat, a név csak megjelenítésre szolgáljon. Vegyes vagy bizonytalan kijelölésnél egyeztesse a konkrét listát, ne terjessze ki név, márka vagy csatornaszám alapján. Üres kijelölésnél álljon meg. Explicit ID-lista is használható. Timeline-kijelölést csak a megfelelő Media Pool elemek egyértelmű feloldása után használjon.

A hang, modell, riport és számítás maradjon a helyi gépen. Az MCP-válasz csak a kért kivonatot adja a hívónak. A távoli nyelvi modellt használó kliens továbbíthatja ezt a kivonatot a saját szolgáltatójának. Ha az átirat sem hagyhatja el a gépet, a szöveges lekérdezést helyi klienssel kell végezni. A szerver maga ne indítson külső kérést.

Egy klip egy `strata_run` hívás. Több klipnél a kliens sorban járja be a rögzített listát, és klipenként összesítse a sikert, a cache-találatot és a hibát. Projektváltásnál álljon meg. Nincs új batch-feladat, queue vagy automatikus ismétlés. A projekt és a forrás azonosításához a szerver az aktív projektet és az adott ID-hoz a [`media_pool_item.get_clip_property`](../../src/server.py#L27800) szerinti `File Path` adatot használja. Futtatás előtt ezt egyeztesse a feloldott sorral.

Az alábbiak **tervezett** hívások a meglévő `media_analysis` TOOL-on, helykitöltő azonosítókkal.

```json
{"action":"strata_run","params":{"clip_id":"<id>","analyzers":["channel_audio"],"audio_stream_index":0,"audio_channels":[0,1]}}
```

```json
{"action":"strata_status","params":{"include_audio_channels":true,"limit":20,"offset":0}}
```

```json
{"action":"strata_query","params":{"clip_uuid":"<uuid>","audio_stream_index":0,"audio_channels":[0,1],"start_seconds":12.25,"end_seconds":18.5}}
```

| Paraméter | Típus és érvényesség |
|---|---|
| `clip_id` vagy `clip_uuid` | Egyetlen nem üres string. Futáshoz és lekérdezéshez kötelező. Státusznál hiánya projektleltár. A meglévő camelCase aliasokat a szerver egyszer normalizálja. Új ágon ne fogadjon nyers fájlutat, ellentmondó referenciát vagy kimeneti útvonalat. |
| `analyzers` | Futtatáskor pontosan `["channel_audio"]`. Az eddigi egyes számú `analyzer` alakot azonos jelentésre lehet normalizálni. Vegyes lista, hiányzó csatornalista vagy új paraméter jelölő nélkül hibás. |
| `audio_stream_index` | Egész ≥ 0, alapérték 0. Az audiosávok közötti sorszám. A konténer abszolút streamindexe külön mező. |
| `audio_channels` | Futáskor és csatornás lekérdezéskor kötelező, egyedi egész lista, `[0]`, `[1]` vagy mindkettő. A sorrend nem befolyásolja a kulcsot. V1-ben a kijelölt streamnek pontosan két csatornája legyen. `0` az első, `1` a második. |
| `force_channel_reanalysis` | Csak futtatáskor, bool, alapérték `false`. `true` csak a megadott csatornákat frissíti. |
| `language` | Futáskor opcionális, a [language_code](../../src/utils/transcription_names.py#L88) által elfogadott nyelv. Hiányában automatikus felismerés. Ismert közös nyelvnél mindkét oldalra ugyanazt add meg. |
| `start_seconds`, `end_seconds` | Csak csatornás query, véges számok, `0 ≤ start < end`, forrásmásodperc, jobb oldalon nyitott intervallum. Mindkettő kell. |
| `include_audio_channels` | Csak státusz, explicit `true` külön leltárt kér. `false` vagy hiány a korábbi viselkedés. |
| `limit`, `offset` | Csatornás leltárban alap 20, maximum 100 klip, offset ≥ 0. Queryben a `limit` szó/csatorna, alap 60, maximum 150. |

A számmezőkben a bool, NaN, végtelen és törtszámú index hibás. A csatornás kéréshez adott `match_word`, másik elemző, modellútvonal, HTTP-provider vagy letöltési kérés legyen `INVALID_CHANNEL_REQUEST`. A felhasználó által átadott paramétereket még a beállításokból hozzáadott alapértékek előtt különböztesd meg. Hibás csatornakérés soha ne essen vissza a normál elemzőlistára.

## 2. Fájlhatár, sorrend és becslés

P0 és P1 együtt **5 fájl**, ebből három meglévő módosul és kettő új. Ez a tervdokumentum nem része a későbbi kóddiffnek. A sorbecslés nettó új vagy érdemben módosított Python-sor, refaktorálási tartalék nélkül.

| Fájl | Változtatás és indok | Becsült sor |
|---|---|---:|
| [src/utils/strata_analyzers.py](../../src/utils/strata_analyzers.py#L147) | `decode_audio` opcionális stream- és csatornaválasztása. Maradjon egy FFmpeg-dekóder. | 15–25 |
| [src/utils/analysis_caps.py](../../src/utils/analysis_caps.py#L268) | `check_budget` opcionális már megnyitott, csak olvasható kapcsolattal. A jelenlegi belső `connect` sémát is inicializálhat. | 3–8 |
| [src/server.py](../../src/server.py#L28999) | A három meglévő action dokumentációja, explicit elágazás, ID- és projektellenőrzés. | 35–55 |
| `src/utils/channel_audio.py` (új) | A kizárólag erre a kérésre betöltött koordináció, helyi Whisper-hívás, mérés, riport és lekérdezés. Egy helyen marad az új fájlformátum. | 320–475 |
| `tests/test_channel_audio.py` (új) | Célzott unittest tesztek meglévő fixture-ök mintájára, valódi esküvői adat nélkül. | 175–260 |

**Összesen 373–563 működési sor és 175–260 tesztsor.** P0 a P1 első része, nem kell hozzáadni még egyszer. P0 kb. 5–8 óra, P1 további 10–16 óra, összesen 15–24 óra fejlesztés és tesztelés egy fejlesztővel. A modell és a kapcsolat valós idejű mérése ettől eltérhet. A lépésekhez tartozó tesztsorok a fenti közös tesztkeretben értendők.

### Végrehajtási térkép

| Lépés | Függőség | Működési sor | Nehézség | Kilépési feltétel és teszt |
|---|---|---:|---|---|
| A. Azonosítás és keret | meglévő regisztrált klip | 43–68 | közepes | 1 helyes ID, 0 írás, ismeretlen vagy kétértelmű ID kizárva, T1–T2 |
| B. Dekódolás és időalap | A | 45–70 | közepes | elkülönített, időhelyes minták, T3–T4 |
| C. Helyi Whisper | B | 60–90 | közepes | két saját időzített átirat, nulla letöltés, T5–T6 |
| D. Biztonságos mentés és újrakezdés | A–C | 75–110 | közepes | külön olvasható és újrahasználható fájlok, T7–T9 |
| E. Összehasonlítható ablakok | B–D | 55–80 | közepes | közös határok és mérési egységek, T10–T11 |
| F. Rövid query és státusz | D–E | 60–90 | közepes | időablakos válasz, hiány és lapozás, T12–T13 |
| G. MCP-bekötés | A–F | 35–55 | alacsony | teljes útvonal, régi viselkedés azonos, T14–T16 |

## P0 – Egyklipes technikai próba

Az első valódi próba csak jóváhagyás után, egy ismerten két mikrofonos, lehetőleg rövid klipen történjen. P0 a tervezett végleges függvényeket hívja közvetlenül egy célzott tesztből. A csatornás MCP-ág csak a P1 végén váljon elérhetővé. Ne kerüljön a projektbe külön PoC-szolgáltatás vagy médiamásolat.

### A. Klip feloldása és erőforráskorlát

**Jelenleg** a [strata.resolve_clip](../../src/utils/strata.py#L68) a [timeline_brain_db.connect](../../src/utils/timeline_brain_db.py#L335) és az automatikusan importálni is tudó feloldó útján működik. Ezt az új ág olvasásra se hívja. A normál út maradjon meg.

**Új szignatúrák** a `channel_audio.py` modulban, a típusnevek itt logikai adatstruktúrák, egyszerű dict elegendő.

```text
_open_index(project_root: str) -> sqlite3.Connection
_resolve_clip(conn, ref: str) -> dict
run(project_root: str, clip: dict, *, stream: int, channels: list[int],
    language: str | None = None, force: bool = False) -> dict
```

1. A [db_path_for_project](../../src/utils/timeline_brain_db.py#L90) útvonalát ellenőrizd a projekten belül. Meglévő fájlhoz `Path.resolve().as_uri() + "?mode=ro"`, `uri=True`, `row_factory=sqlite3.Row`, `PRAGMA query_only=ON`. Rövid kapcsolat, minden ágon lezárva, modellfutás alatt nincs nyitott tranzakció. Az aktív WAL miatt ne használd az `immutable=1` kapcsolót.
2. [analysis_store.clip_candidates](../../src/utils/analysis_store.py#L251) és paraméterezett SELECT a `clips` táblából. A szükséges mezők `clip_uuid, resolve_clip_id, clip_dir, clip_name, file_path, duration_seconds, fps`. Pontosan egy találat és a megadott azonosító pontos egyezése kell, mert a feloldó fájlnévvel és hash-sel is próbálkozik. A `clip_dir` egyetlen biztonságos, már létező könyvtárnév. Az aktív Media Pool eredetijének útja futáskor egyezzen a normalizált `file_path` értékkel. Proxyt ne válassz.
3. Hiányzó index vagy séma → `INDEX_UNAVAILABLE`, nulla találat → `CLIP_NOT_INDEXED`, több → `AMBIGUOUS_CLIP`, eltérő élő forrás → `SOURCE_MISMATCH`. Nincs automatikus import, adatbázis-létrehozás, relink vagy standard elemzés. A felhasználó külön azonosíthatja a klipet.
4. [analysis_caps.check_budget](../../src/utils/analysis_caps.py#L268) meglévő kulcsszavas paraméterei után `usage_conn: sqlite3.Connection | None = None` (szükség szerint annotációs import). Csak `None` esetén nyisson a mai módon kapcsolatot. A megadott kapcsolat tulajdonosa a hívó. A [meglévő átirat előellenőrzésének](../../src/utils/media_analysis.py#L4734) becslését használd cache-miss esetén csatornánként, ugyanazzal a klipazonosítóval, aktív limitekkel. Elutasítás → `CAPS_EXHAUSTED`, ellenőrzési hiba → `CAPS_UNAVAILABLE`. Az új ág nem ír a brain használati vagy hibanapló tábláiba. Az eltelt időt a saját eredményében adja vissza. A normál ágon a jelenlegi naplózás megmarad.

### B. Külön dekódolás és forrásóra

**Jelenleg** a [decode_audio](../../src/utils/strata_analyzers.py#L147) fixen `0:a:0`, `-ac 1`, 16 kHz, f32le stdout. A [szinkronkereső](../../src/utils/sync_detection.py#L376) már stream-sorszámmal dolgozik. Az új paraméterek csak kulcsszóval adhatók meg.

```text
decode_audio(path: str, sample_rate: int = AUDIO_SAMPLE_RATE, timeout: int = 600,
             *, audio_stream_index: int = 0, audio_channel_index: int | None = None,
             max_seconds: int = MAX_AUDIO_SECONDS) -> ndarray
_probe(path: str, stream: int) -> dict
```

- [media_analysis._ffprobe](../../src/utils/media_analysis.py#L2884) nyers `raw.streams` listájából csak `codec_type == "audio"`, fájlbeli sorrendben. A kiválasztott sáv `index` értékét is mentsd. Példa: az első videó után az első audio `index=1`, de a kapcsoló `-map 0:a:0`. Ellenőrizd a csatornaszámot és a pozitív mintavételt. Hiányzó sáv → `STREAM_NOT_FOUND`, mono, hiányos vagy többcsatornás kiosztás → `UNSUPPORTED_CHANNEL_LAYOUT`. Ismeretlen layout mellett két fizikai index választható, az L/R megnevezés a felhasználó értelmezése.
- A régi hívás argumentumlistája maradjon azonos. Kiválasztott csatornán `-map 0:a:S -af pan=mono|c0=cC`, ahol S és C ellenőrzött egész. A szűrő egy argumentum. A kiválasztás után nincs szükség keverő `-ac 1` opcióra. Marad a [ffmpeg_input](../../src/utils/local_media.py#L114), a [safe_run](../../src/utils/proc.py#L40), a stdout és a timeout. Hiba esetén nincs váltás a mono ágra.
- Két egyszerű hangdekódolás csatornánként. Az első a forrás mintavételén adja az abszolút méréseket. Ebből készüljenek az E lépés kis időblokkjai, majd szabaduljon fel a nagy tömb. A második ugyanazt a csatornát közvetlenül 16 000 Hz-re mintavételezi a Whisper számára. Ha a két ráta azonos, használd ugyanazt a tömböt. Nincs videódekódolási feladat, köztes WAV vagy állandó PCM.
- Erőforrásvédelem: a jelenlegi 4 órás plafon natív 48 kHz-en túl nagy lehet. A csatornás ágon javasolt kezdeti nyers PCM-keret 256 MiB/dekódolás, az itt mért leghosszabb klip kb. 63,2 MiB. A `max_seconds` a meglévő plafon és a bájtkeretből számolt egész másodpercek minimuma, az egy másodperces túlcsordulás-ellenőrzés helyével. Ismert túlméretnél még indítás előtt, túlfutáskor utólag is `AUDIO_TOO_LONG`. Nincs csonkolt siker. Ez erőforrás-javaslat, nem a Resolve korlátja.
- Időalap: klip eleje = 0 s, `offset = audio.start_time − első képi stream.start_time`, képi stream hiányában az audio a referencia. Használd a nyers `start_pts × time_base` értéket is, ha kell. Azonos fájlon egyetlen közös offset mindkét oldalnak. Hiányzó kezdőidőnél csak igazolt közös origóval folytass, különben `TIMEBASE_UNCERTAIN`. Az i. natív minta ideje `offset + i / sample_rate_hz`. A teljes klipet dekódold seek nélkül. A Whisper lokális másodperceihez egyszer add hozzá az offsetet. Negatív előfutást csak megjelenítéskor vágj a klip kezdetéhez.
- Ellenőrzés: natív és 16 kHz-es hossz eltérése legfeljebb 1 ms, a nyers stream ismert időtartamával összevetve legfeljebb egy forrásképkocka vagy 20 ms közül a nagyobb. Az L/R mintaszám és offset egyezzen. Réses PTS, dekódolási hiba vagy eltérés esetén `TIMING_MISMATCH` és nincs összehasonlítás. A hosszpróba önmagában nem igazol belső szinkront. P0-ban elején és végén is ellenőrizz ismert hangeseményt. Szokatlan szerkesztési listájú fájlnál kérj időellenőrzést.

### C. Whisper köztes fájl és letöltés nélkül

**Jelenleg** a [CLI-adapter](../../src/utils/media_analysis.py#L4531) útvonalat vár, másik FFmpeg-folyamatra bízza a keverést és üríti a közös `transcript-work` mappát. A [normál backendválasztó](../../src/utils/media_analysis.py#L4780) a letöltés tiltásakor még egy telepített modellt is kihagyhat. Mindkettő marad változatlan.

```text
_transcribe_pcm(pcm16k, *, language: str | None, timeout: float) -> dict
_whisper_main() -> int
```

A `channel_audio.py` ugyanazon fájlban tartalmazzon rövid, kizárólag helyi Python-belépési pontot. Célja, hogy időtúllépéskor a GPU-munka is leállítható legyen. A [run_with_timeout](../../src/utils/analysis_caps.py#L664) egy futó Python-szálat önmagában nem tud leállítani.

1. A szülő a [safe_run](../../src/utils/proc.py#L40) hívást használja `input=pcm16k.tobytes()`, `capture_output=True`, explicit timeout mellett. Az adat memóriában folytonos little-endian float32, egy csatorna, 16 kHz. A [run_tree](../../src/utils/bounded_work.py#L127) saját stdin-csövet nyit és leállítja a gyerekfolyamatot túllépéskor. Egy feldolgozás egy gyermek, utána kilép. Nem szolgáltatás. Egymás után futnak, a második modellbetöltés költsége P0-ban mérendő.
2. Csak a szerver megbízható venv-interpretere és a rögzített modulfájl indulhat `-I -B` kapcsolókkal. A szülő a CLI-adapter mintájára vegye ki a gyermek környezetéből a `PYTHONHOME` és `PYTHONPATH` értéket. Explicit UTF-8 byte be- és kimenet. Az izolált fájlindítás miatt a gyermek belépési ága a repófüggő importok előtt fusson, csak standard könyvtárat, NumPyt és a telepített Whispert importálja. P0 kapu az adott szerver Pythonjával ellenőrzött import. Ha a CLI másik interpreterben él, adj `LOCAL_WHISPER_UNAVAILABLE` hibát. Nincs caller által küldhető programútvonal vagy shell.
3. V1-ben rögzített `large-v3-turbo`, az [engedélyezett modellek](../../src/utils/transcription_names.py#L15) egyike. A helyi OpenAI Whisper cache-ből az `XDG_CACHE_HOME` alatt, annak hiányában a `~/.cache` alatt található `whisper/large-v3-turbo.pt` fájlt használd. A telepített csomag `whisper._MODELS` bejegyzéséből csak a várt fájlnevet és SHA-256-ot olvasd ki. Ellenőrizd a helyi fájlt blokkonként, ne fogadj el MCP-ből checkpointot. Hiány, hibás checksum vagy ismeretlen csomagfelület esetén állj meg. A teszt tiltsa a hálózatot és a `_download` meghívását is.
4. A telepített `whisper/__init__.py` 136–159. sora szerint névvel a loader letöltési ágra léphet, fájlúttal pedig kimaradnak a modellhez tartozó időzítési fejek. Az ellenőrzött helyi fájlútvonalat add át a `whisper.load_model` függvénynek, majd alkalmazd a csomag azonos modellhez tartozó `model.set_alignment_heads(whisper._ALIGNMENT_HEADS[name])` értékét. Ez a két belső Whisper-adat verzióérzékeny. Egyetlen adapterben maradjanak, eltéréskor `WHISPER_VERSION_UNSUPPORTED`. A teljes ágon tilos a HTTP/MLX fallback és az automatikus telepítés.
5. A telepített `whisper/transcribe.py:38` elfogad NumPy-tömböt. Írható, folytonos, véges float32 tömböt adj át, `word_timestamps=True`, `task="transcribe"`, `verbose=None`, CPU-n `fp16=False`. A stdout kizárólag gépi JSON legyen, a diagnosztika stderr. A gyermek csak nyelvet, szegmenseket, szavakat és verzióadatokat adjon vissza, hangmintát, tokenlistát nem. A szülő használja a [`_normalize_transcript_payload(raw, "whisper_python", language)`](../../src/utils/media_analysis.py#L4485) függvényt. A `start/end` másodpercek és a `probability` megmaradnak. Ne írd ki kétszer a szavakat a felső és a szegmensszinten is.
6. Az aktív `wall_clock_seconds_per_call` korlátot a normál Whisper-ág mintájára backendhívásonként alkalmazd, korlát hiányában az eddigi 1800 s védőkorlátot. Timeout, GPU-memóriahiba, nem nulla kilépés vagy értelmezhetetlen válasz csatornánkénti hiba. Nem üres szöveg használható szóidők nélkül → időzített szegmens, `timing="segment"`, szóalapú mutatók hiányosak. Üres sikeres átirat → `timing="none"`, nem bizonyít csendet. Valódi digitális csendnél a dekódolt mintákat is ellenőrizd.

### D. Tárolás, cache és megszakítás

A [szóimport](../../src/utils/strata.py#L520) törli a klip meglévő szólistáját. A [görbeolvasó](../../src/utils/strata.py#L319) külön forrásszűrő nélkül a legutóbbi görbét is felveheti. Ezért a csatornás ág egyik íróját sem hívja. A [standard riport cache](../../src/utils/media_analysis.py#L4040) kulcsa és az `ANALYSIS_VERSION` változatlan.

**Formátumdöntés.** A javasolt könyvtár és a csatornánkénti egy fájl marad. A fájl szöveges JSON Lines, soronként egy önálló JSON-objektummal. A különbség a monolitikus JSON-hoz képest az, hogy a rövid időablakhoz nem kell felépíteni a teljes szólistát. A standard könyvtár elegendő. Nincs új index, a helyi olvasás lineáris.

```text
clips/<clip_dir>/audio_channels/
  stream_0_channel_0.jsonl
  stream_0_channel_1.jsonl
```

```text
_report_path(project_root, clip_dir, stream, channel) -> Path
_cache_key(clip, source, stream, channel, language, versions) -> str
_read_report(path, *, start=None, end=None, summary_only=False) -> dict
_publish(path, header, rows) -> None
```

#### 1-es séma

UTF-8, másodpercekben mért lebegőpontos idő, véges számok. `?` jelentése JSON null is megengedett. Minden idő a forrásklip kezdetéhez viszonyított. Egy fejléc, majd növekvő sorrendben egy sor minden lefedett másodpercre.

| Fejlécmező | Típus és jelentés |
|---|---|
| `kind, schema_version, analyzer_version` | `"header"`, int `1`, string, pl. `"channel_audio/1"` |
| `status, created_at, cache_key` | `"complete"`, UTC ISO 8601 string, determinisztikus string |
| `clip_uuid, resolve_clip_id, clip_dir` | string, string?, string. A név a leltárból jön. |
| `source` | objektum a [`_source_file_signature`](../../src/utils/media_analysis.py#L2078) alapján. `path:string` normalizált eredeti út, `size_bytes:int`, `mtime_ns:int` |
| `stream_index, container_index, channel_index, channel_count` | int, mindkét indexrendszer és a nullától induló fizikai csatorna, csatornaszám 2 |
| `codec, sample_rate_hz, sample_count` | string, pozitív int Hz, pozitív int natív minta |
| `start_s, end_s, window_s, window_count` | float offset, float kizáró vég, float `1.0`, int. A vég az offset és a mintaszám/rátából számolt hossz összege. |
| `asr` | objektum. `backend:string`, `package_version:string`, `model:string`, `model_sha256:string`, `language_requested:string?`, `language_detected:string?`, `input_hz:int=16000`, `word_timestamps:bool=true`, `timing:string` a `word`, `segment`, `mixed`, `none` értékek egyikével |
| `warnings` | stringkódok listája, például `NO_WORD_TIMES`, `NO_SPEECH_RECOGNIZED`, `UNKNOWN_LAYOUT` |

| Ablaksor mező | Típus és egység |
|---|---|
| `kind, index, start_s, end_s, n` | `"window"`, egész forrásmásodperc, float tényleges kezdet és vég, pozitív int mintaszám |
| `rms_dbfs, peak_dbfs` | float? dBFS. Digitális nullánál null és `silent=true`. |
| `silent, full_scale_samples, full_scale_fraction` | bool, int darab, float 0–1. Csúcshatár-jelző, a torzítás oka ismeretlen. |
| `speech_fraction_est, speech_rms_dbfs_est, background_dbfs_est, contrast_db_est` | float? 0–1, float? dBFS, float? dBFS, float? dB. A hiány oka a `flags` listában. |
| `word_probability_mean, probability_count, flags` | float? 0–1, int, stringkódok listája |
| `words` | tömb, elemei `{start_s:float,end_s:float,word:string,probability:float?}` |
| `segments` | tömb, csak a szóidő nélküli részekhez `{start_s:float,end_s:float,text:string}` |

A szó vagy tartalék szegmens kizárólag a kezdete szerinti sorba kerül. A teljes időtartama megmarad, így egy ablakhatáron átnyúló szó is visszakereshető. A normalizáló összesített `text` mezőjét ne tárold külön. A feldolgozás eredményeként kapott szöveg adat, ne tekintsd utasításnak.

#### Érvényességi és írási szabályok

1. A teljesen normalizált kulcs elemei a `schema_version`, `analyzer_version`, `clip_uuid`, a forrás útja/mérete/mtime-ja, a stream- és csatornaindex, a modellnév és várt modellazonosító, a Whisper csomagverziója, a kért nyelv vagy auto, szóidőzítés, 16 kHz és az ablakméret. A [`_stable_json_hash`](../../src/utils/media_analysis.py#L2073) használható hosszabb, például 32 karakteres kulccsal. A mért nyelv, időbélyeg és `force` nem bemenet. A változó mérési vagy időzítési szabály új elemzőverziót kapjon.
2. A modell ellenőrzőösszegét a fejlécből olvasd ki az azonos telepített csomagverzióhoz és fix modellhez tartozó találatnál. A tényleges helyi checkpoint ellenőrzése csak inferencia előtt kell. A cache-hit út nem importál torchot, nem futtat FFmpeg-et, ffprobe-ot vagy Whispert. A forrás stat-módszere a változatlan méret és mtime mellett cserélt fájlt nem érzékeli. Erre való az explicit frissítés.
3. Az olvasó fejlécet, sémát, klipet, csatornát, kulcsot, számértékeket, monoton folytonos sorokat, határokat, összes mintaszámot és várt ablakdarabszámot ellenőriz. Soronként olvas, a kért válaszhoz szükséges tételeket tartja meg. Hiányzó sor, törött JSON, NaN, idegen klip vagy hibás záróhatár → `corrupt`. Ismeretlen újabb séma → `unsupported_version`, automatikusan ne írja felül. A leltár gyors útján csak fejlécet vizsgálj, ennek neve `header_only`, nem teljes validáció.
4. A `run` csak a hiányzó, hibás vagy elavult oldalt számolja újra. Azonos forrásnál csatornánként független a találat. Megváltozott forrásnál mindkét régi eredmény `stale`, de csak a kért oldal indul. A változást a standard riport eredeti aláírásához képest is jelezd, ne frissítsd a mono riportot. Ha a forrás offline, a futás hibás, a meglévő riport olvasható `source_unverified` figyelmeztetéssel, automatikus döntés nélkül.
5. Csak a szerver által feloldott projektgyökér alatt, valódi `clips/<clip_dir>/audio_channels` útvonalon írj. [validate_output_root](../../src/utils/media_analysis.py#L1129) a tényleges forrással, [is_inside](../../src/utils/output_paths.py#L169) a feloldott szülőkkel, hivatkozás vagy junction általi átirányítás kizárása. A fájlnév kizárólag ellenőrzött indexekből álljon. A [write_atomically](../../src/utils/output_paths.py#L386) azonos mappában készít privát átmeneti fájlt. Írd bele a fejlécet és a sorokat `allow_nan=False` beállítással. Zárd le, olvasd vissza, ellenőrizd újra a forrás statját, majd a [writing_results](../../src/utils/bounded_work.py#L66) védelmében fejezd be a cserét. Csak a szülő publikál. Forrásváltozás közben → `SOURCE_CHANGED`, az előző jó változat marad.
6. A meglévő MCP-kapu sorosítja a hívásokat. P0-ban egy tesztfolyamat fusson. Későbbi kapumentes vagy párhuzamos íráshoz külön zárolási vizsgálat kell. Az operációs rendszer által félbehagyott véletlen nevű staging fájl nem cache. Nem kell a projekt más fájljait takarítani.
7. Csatornánként külön commit. Ha a második félbeszakad, az első használható. Az újrakezdés egysége egy csatorna. Hibánál a futás válaszában `{channel_index, status:"error", code, stage, previous_valid:bool}`. A legutóbbi kezelt hibát külön kis `stream_S_channel_C.error.json` fájlban tárold ugyanazzal a védelemmel, `{cache_key:string?,at_utc:string,stage:string,code:string}` alakban. Azonos kulcsú korábbi hibát frissebb jó riport felülír időrendben. Sikertelen kényszerített frissítésnél `last_attempt_failed` és a régi érvényes eredmény együtt látszódjon. Kemény leállásnál nincs garantált hibanapló, a hiány vagy a korábbi érvényes fájl az igazság. Olvasási, lemez- vagy joghiba esetén az MCP-válaszban jelezd a naplózás hibáját is.
8. P0-ban használj ugyanilyen izolált próbagyökeret, a T1 fixture mintájára, a jóváhagyott eredeti fájlra mutatva. A mérés nélküli P0-változat `analyzer_version="p0"`, nem kaphat P1 cache-találatot. P1 végén az egyklipes elfogadási próbát a rendes elemzési gyökérben is végezd el.

## P1 – Minimális használható integráció

### E. Közös mérési ablakok

**Jelenleg** a [compute_energy_curve](../../src/utils/strata_analyzers.py#L221) a saját 95. percentilissel oszt. A [csenddetektálás](../../src/utils/silence_ripple.py#L306) összesíti a csatornákat. A [readthrough](../../src/utils/media_analysis.py#L3178) teljes videós elemzést is indítana. Egyiket se használd abszolút szintkülönbségként vagy új teljes futásként.

```text
_measure_native(samples, *, rate: int, offset_s: float, codec: str) -> list[dict]
_build_windows(blocks, transcript, *, offset_s: float) -> iterator[dict]
_summarize(rows, *, start: float, end: float) -> dict
```

A `channel_audio.py` a már használt NumPyval dolgozzon. A mérés a natív dekódolás után indulhat, a beszédcímkék csak a saját Whisper-eredmény után kerülnek rá.

1. Az ablakok a klip egész másodperceihez igazodjanak, a széleken ténylegesen lefedett tartománnyal. A k. határ natív mintája `ceil((k-offset_s) × rate)`, a forrás határain belül, lehetőleg racionális időszámítással. Ne halmozz kerekített lépéseket. Bontsd 50 ms-os, átfedésmentes mérőblokkokra, az utolsó rövid blokk is számít. Ideiglenesen elég blokkonként `start_s, end_s, n, sum_sq, max_abs, full_scale_samples`. A két oldalon azonos rács kell.
2. **Abszolút szint.** Egységnyi full scale mellett RMS = `10 log10(sum_sq/n)`, sample peak = `20 log10(max_abs)`. Float64 összegzés, nulla energiánál null és csendjelzés. A mintacsúcs nem true peak. A digitális csendet súlyozáskor nulla energiával vedd figyelembe.
3. **Clippinggyanú.** Még 48 kHz-en, resampling előtt, előjeles 16 bites PCM-nél `x ≤ -1` vagy `x ≥ 32767/32768`. Más igazolt egész PCM-nél a megfelelő bitmélység határa. Lebegőpontos vagy veszteséges forrásnál csak `abs(x) ≥ 1` indikátor és `FULL_SCALE_PROXY` jelzés. Mennyiség és arány a teljes ablakra. Ez határérték-elérés, önmagában nem bizonyított hallható clipping.
4. **Aktivitás.** Az időzített szavak intervallumainak egyesített hossza osztva a lefedett idővel. A blokk beszédgyanús, ha közepe szóintervallumba esik. A szavaktól legalább 150 ms távolságra lévő teljes blokkok háttérjelöltek. Átfedő szót csak egyszer számolj. Szegmensidőből legfeljebb durva aktivitás becsülhető, ezt külön jelöld. Időzítés nélkül null. Az üres átirat önmagában nem háttérminta.
5. **Háttér és kontraszt.** Legalább 250 ms háttérjelöltből a blokk-RMS-ek mediánja, legalább 100 ms beszédjelöltből energiasúlyozott RMS. A különbség csak két véges adatnál `speech_rms_dbfs_est − background_dbfs_est`. A küszöbök kiinduló becslések. Ha az adott másodpercben nincs elegendő adat, null és `INSUFFICIENT_BACKGROUND` vagy `INSUFFICIENT_SPEECH`. Hosszabb lekérésben a használható háttérablakok mediánja és a beszédablakok súlyozott szintje külön összesíthető. Eltérő szófelismerés miatt a beszédmaszk is eltérhet. A kontraszt becslés, nem kalibrált SNR. Zene, áthallás és kihagyott beszéd torzíthatja.
6. **Felismerés.** A ténylegesen rendelkezésre álló [szóvalószínűségek](../../src/utils/media_analysis.py#L4462) átlaga és darabszáma. Hiányzó érték null. Ne konvertálj tetszőleges modell-score-t valószínűséggé. Két különböző felismert szövegnél a valószínűség nem döntő bizonyíték. A tartalmat, a kívánt megszólalót és a kihagyott szavakat is nézze meg a kliens.
7. **Prozódia.** Az első változatban a szavak időközei elegendők. Ha szünet kell, a [detect_pauses](../../src/utils/strata_analyzers.py#L301) közvetlenül használható a `word, start_seconds, end_seconds` alakra átnevezett saját szavakon. A [run_prosody](../../src/utils/strata_analyzers.py#L388) a mono szavakat olvassa és adatbázisba ír. Ne hívd. A pitch, teljes beszédsebesség-görbe, LUFS és true peak nem szükséges a P1 döntéshez.

### F. Időablakos olvasás és leltár

**Jelenleg** a [strata_query](../../src/utils/strata_queries.py#L285) a közös `transcript_words` táblában keres, a [strata_status](../../src/utils/strata.py#L582) a közös adatbázist leltározza. Ezek belső működése maradjon érintetlen. Csatornamódban a szerver külön olvasót hívjon ugyanazon TOOL mögött.

```text
query(project_root, clip, *, stream, channels, start, end, limit=60) -> dict
status(project_root, *, clip=None, stream=0, limit=20, offset=0) -> dict
```

- Státusz: olvasd a `clips` minimális mezőit `clip_uuid` szerinti stabil sorrendben. Csak az adott stream két várt fájlnevét és esetleges hibafájljait vizsgáld. Projektlistában azokat add, amelyekhez létezik legalább egy riport vagy hiba. A szűrt listát lapozd. Egyetlen megadott klipnél teljes hiányt is jelezz. Válaszmezők `clip_uuid, clip_name, stream_index, channels, validation, next_offset`. Ne olvass képeket, teljes standard riportot, átiratot vagy másik projektet.
- Lekérdezés: az átfedés feltétele `item.start_s < end && item.end_s > start`. Megjelenítéskor a szó valódi határa maradjon meg, a statisztikában csak a metszet számít. A nullahosszú szót időpontként kezeld. A két oldalon azonos ablakokat kérj. A részben átfedő másodpercekre nincs mintapontos újramérés. A válasz külön közölje a `requested_range_s` és a teljes érintett ablakok `measured_range_s` határait. Értékeléskor a mért időtartományt használd.
- Több ablak RMS-e `10 log10(Σ(nᵢ × 10^(rmsᵢ/10))/Σnᵢ)`, peak a maximum, a határértékarány az összes érintett minta aránya. A beszédablakok súlya a beszédidő becslése. Szóvalószínűség a lekérdezett szavakból, darabszámmal. A számítást ne a már rövidített válaszon végezd.
- A helyi olvasó egy sort tartson memóriában a korlátozott válaszon és az összesítőn kívül. A sémaellenőrzés miatt a teljes csatornafájlt végigolvashatja, de a többi másodperc szavait ne gyűjtse listába. Legfeljebb 30 másodpercet adj egy oldalban, alapból egy összegzés és kivonat csatornánként. Hosszabb kérésnél `next_start_s`. Ha a szavak vagy az aktív `response_chars` keret miatt vágni kell, mindkét oldalnak azonos időhatárt válassz, adj `truncated=true` jelzést. Egyidejű, azonos időpontú túl sok szó esetén kérj rövidebb tartományt vagy nagyobb limitet, ne adj végtelenül ismétlődő kurzort.
- A query eredményében `success` a kért csatornák rendelkezésre állása, `comparable` az azonos forrásverzió, stream, rács, feldolgozási verzió, modell és kért nyelv egyezése két használható oldalon. Egy oldal önállóan is sikeres lehet. Egy hiányzó oldalnál add vissza a másikat és a hiány okát. Eltérő vagy ellenőrizhetetlen forrás, részleges lefedés vagy elavult riport esetén `comparable=false`. A hiányzó becsléseket egyenként jelöld. Ne pótold a mono eredménnyel.

**Rövidített, kitalált válaszrészlet** az adatok vágási célú értelmezéséhez.

```json
{
  "success": true, "clip_uuid": "<uuid>", "stream_index": 0,
  "requested_range_s": [12.25, 18.5], "measured_range_s": [12, 19],
  "comparable": true, "truncated": false,
  "channels": [
    {"channel_index":0, "status":"complete", "rms_dbfs":-19, "full_scale_fraction":0.003,
     "contrast_db_est":16, "word_probability_mean":0.81,
     "words":[{"start_s":12.3,"end_s":12.8,"word":"igen","probability":0.81}]},
    {"channel_index":1, "status":"complete", "rms_dbfs":-24, "full_scale_fraction":0,
     "contrast_db_est":27, "word_probability_mean":0.95,
     "words":[{"start_s":12.31,"end_s":12.79,"word":"igen","probability":0.95}]}
  ]
}
```

**Kliensoldali vágási javaslat** például „`<klip>`, forrásidő 12,25–18,50 s, első hangstream, második csatorna. Ugyanaz a megszólalás, nagyobb becsült beszéd–háttér különbség, kevesebb csúcshatár-elérés. A szintmérés 12–19 s-ra vonatkozik. A váltási pontot hallgasd vissza.” Ha különböző beszélők hallhatók, a statisztikák ellentmondanak vagy a szöveg bizonytalan, az AI adjon két opciót és jelölje a kézi ellenőrzést. Nincs szerveroldali automatikus pontozás, marker vagy timeline-írás.

### G. MCP-diszpécser és visszafelé kompatibilitás

1. A [media_analysis](../../src/server.py#L28361) docstringjében tedd láthatóvá a három külön felületet és a nullától induló indexeket. A [`_media_analysis_sync`](../../src/server.py#L28478) elején az eredeti `params` alapján különböztesd meg az explicit kérés típusát. Javasolt segéd `_channel_request(action: str, raw: dict) -> dict | None`. A `None` a régi út, hibás explicit kérésre strukturált hiba kell. A `channel_audio` kizárólag diszpécserjelölő.
2. Tartsd meg a [`_check()`](../../src/server.py#L28859) és a [projektgyökér kiválasztását](../../src/server.py#L28934). Csatornamódban a felülírt projektazonosítót egyeztesd az aktívval és `create=False` legyen. A már feloldott `project_root` után, a [régi strata ágak](../../src/server.py#L28999) előtt egy feltételes, helyi importtal irányíts a `channel_audio` függvényeire. Futás előtt [`_find_clip`](../../src/server.py#L4468) a Media Pool gyökeréből a tényleges Resolve ID-val. Ha az eredeti forrás nem egyeztethető, nincs automatikus helyettesítés.
3. A [`run_analyzers`](../../src/utils/strata_analyzers.py#L723) üres vagy hiányzó listánál minden elérhető regisztrált elemzőt futtat. **A `channel_audio` soha ne kerüljön az `ANALYZERS` regiszterbe.** A csatornaág ne hívja a `run_analyzers` függvényt. A meglévő közvetlen hívások és a standard batch sem kaphat implicit új munkát.
4. Futtatási válasz: `{success, clip_uuid, stream_index, channels:[{channel_index,status,cache_hit,elapsed_ms,code?,warnings?}]}`. Az elkészült és az újrahasznált oldal egyaránt siker. Részleges eredménynél `success=false`, `partial=true`, a jó oldal megmarad. Egy klip hibája ne indítsa más klip teljes elemzését. A `strata_status` és `strata_query` válasz ne tartalmazzon teljes forrásútvonalat vagy nyers stderr-t.
5. A meglévő [Resolve-kapu](../../src/server.py#L4110) a hívás alatt más Resolve-műveleteket várakoztathat. A kliens lemondása csak a szinkron törzs visszatérésekor látszhat. Időtúllépés vagy kapcsolatvesztés után először státuszt kérj, majd csak a hiányzó oldalt pótold. Szűk kliensidőkorlátnál egy kérés egyetlen csatornát dolgozzon fel.
6. **Offline határ.** A modul olvasói közvetlenül, explicit projektkönyvtárból tesztelhetők Resolve nélkül. Az MCP-n a [connection-free lista](../../src/utils/execution_lifecycle.py#L108), az async kapu, a `_check()` és az aktív projekt kiválasztása egymástól külön függőség. Csak a `_check` átugrása nem elég. P1-ben marad az élő MCP-kapcsolat követelménye. Ha később indokolt, kizárólag explicit azonosítójú, ellenőrzött projektgyökérre vonatkozó csatornás query/status kérés kapjon paraméterfüggő offline útvonalat. Ne sorold át globálisan a három actiont.

## 3. Tesztelés és kiadási feltételek

A [strata tesztek](../../tests/test_strata_analyzers.py#L158) mintájára `unittest`, `TemporaryDirectory`, generált jel, izolált tesztadatbázis. A [meglévő szervertesztek](../../tests/test_media_analysis_write_gate.py#L25) mintájára hamis projekt és Media Pool, `asyncio.run(server.media_analysis(...))`. CI-ben modell helyett determinisztikus stub. A valódi modellt és Resolve-ot csak a külön jóváhagyott helyi próbában használd.

| ID | Próba | Elvárt eredmény |
|---|---|---|
| T1 | Ideiglenes projekt, szintetikus, meglévő mono riporttal indexelt klip. Egyértelmű ID, azonos fájlnév másik binben, kétértelmű alias, eltérő élő út, hiányzó DB | Egyértelmű találat vagy az A szerinti hiba. Nem keletkezik új DB vagy automatikus import. |
| T2 | `check_budget` régi és átadott kapcsolat mellett, érvényes és kimerített kerettel | Azonos döntés. Átadott kapcsolatnál tiltsd le a tesztben a normál `connect` hívást. Elutasításkor nincs modellindítás. |
| T3 | Helyi mesterséges 48 kHz-es 16 bites sztereó jel, bal 400 Hz, amplitúdó 0,125, jobb 1000 Hz, amplitúdó 0,5. Külön bal impulzus, jobb csend. | RMS kb. −21,07 és −9,03 dBFS, tűrés 0,1 dB az állandó szakaszon. Keresztfrekvencia legalább 60 dB-lel gyengébb. A néma oldal az impulzustól is néma. A régi mono kimenet a korábbiéval egyezik. |
| T4 | Videó + két audio stream, második kiválasztása. Eltolt kezdőidő, nem egész hossz, mono és hiányzó sáv, túl hosszú vagy csonka dekódolás | Jó sorszám és abszolút index. Ismert impulzus időhibája legfeljebb 1 ms. Az utolsó részablak helyes. Hibás bemeneten nincs mono fallback. |
| T5 | Eltérő nyers Whisper-szavak csatornánként, szóidő nélküli szegmens, nulla valószínűség, üres átirat | Saját idők és szöveg, 0 megmarad, null külön kezelve. Az offset egyszer kerül hozzáadásra. A mono szólista érintetlen. |
| T6 | Hiányzó vagy sérült modell, tiltott hálózat, hibás gyermek-JSON, időtúllépés és folyamatleállás | Nincs letöltés, távoli fallback vagy közös munkakönyvtár. A sikertelen gyermek nem tud később eredményt publikálni. |
| T7 | Első L/R futás, változatlan újrahívás, csak jobb oldali force, csak bal fájl hiánya a tesztkönyvtárban | A Whisper-hívások száma rendre 2, 0, 1, 1. Cache-találatkor a dekóder sem fut. A másik fájl bájtra változatlan. |
| T8 | Forrásméret, mtime, nyelv és verzió módosítása, majd változás a feldolgozás alatt | Helyes invalidálás, nincs vegyes forrású összehasonlítás. Futás közbeni változáskor nincs új publikálás. |
| T9 | Vágott JSONL, hamis darabszám, nem véges szám, symlink/junction, félbeszakítás az első oldal után és csere előtt, írási hiba | Sérült fájl nem találat. Nincs útvonalkilépés. Jó előzmény megmarad, újrakezdés csak a hiányzó oldalt érinti. |
| T10 | Azonos jel két külön gainnel, mindkét PCM-szélsőérték, rövid kiugrás, végig nulla | Kétszeres amplitúdó kb. +6,02 dB. A teljes kivezérlés mintaszáma natív rátán pontos. Nincs JSON NaN vagy Infinity. |
| T11 | Folyamatos beszéd, ismert szünet, átfedő szavak, bizonytalan háttér és eltérő szófelismerés | Elegendő adat hiányában null és okkód. A beszédarány nem haladja meg az 1-et. Nincs automatikus győztes. |
| T12 | 12,25–18,50 s, határon átnyúló szó, pontosan a végén kezdődő szó, ismételt és külön L/R query | Az első megjelenik egyszer, a második kimarad. Mérési határ 12–19 s teljes lefedés esetén. Külön és közös eredmény egyezik. |
| T13 | Lejárat, sérült és hiányzó oldal, offline eredeti, projektlista több lappal, hosszú átirat | Rövid, korlátos válasz, előrehaladó lapozás, hiány és hiba felismerhető. Egyetlen oldalból nincs kétoldalú ajánlás. |
| T14 | MCP explicit ág, paraméter nélküli és üres elemzőlista, normál prosody, vegyes vagy elírt csatornakérés, hiányzó kijelölés | Kizárólag érvényes explicit kérés érheti el a modult. Hibás csatornakérés nem indít minden elemzőt. A régi sikeres hívások válaszformája változatlan. |
| T15 | Standard `analyze_clip` és batch teszt duplákkal, `run_analyzers` alapértelmezés, két egymás utáni kliens | Nincs csatornahívás vagy új fájl normál módban. A második kliens a kész eredményt olvassa. |
| T16 | Előtte/utána standard fájlok hash-e és a teszt-DB logikai tartalma. Tiltsd le mockkal az ingest, write_curve, replace_track_events, writeback és közös transcript-író útvonalakat. | Nincs módosult standard riport, szó, görbe, esemény, emberi javítás vagy séma. Élő WAL mellett sorokat és sémát hasonlíts, ne a WAL-fájl bájtjait. |

Tervezett célzott regressziós futtatás a Windows venv-ben, az implementáció után:

```powershell
venv\Scripts\python.exe -m unittest tests.test_channel_audio tests.test_strata_analyzers tests.test_strata tests.test_strata_story
venv\Scripts\python.exe -m unittest tests.test_analysis_caps tests.test_caps_integration tests.test_media_analysis_write_gate tests.test_local_media_input tests.test_subprocess_stdin_discipline
```

### Valódi egyklipes elfogadás

1. A vágó azonosítson egy olyan rövid Panasonic klipet, amelyen a két mikrofonnak hallhatóan eltérő eseménye van. Rögzítsd a konkrét Media Pool ID-t, az eredeti fájl statját, a mono fájlok hash-ét és az adott klip logikai DB-állapotát. Valódi azonosítók és átiratok kizárólag a helyi próbahelyen maradjanak.
2. **P0.** Izolált elemzési tesztgyökér, egyetlen eredeti fájl olvasása. FFprobe → két külön dekódolás → azonos időskála → helyi Whisper valódi modellből → két elkülönített próbaeredmény. Hallgasd vissza külön a csatornákat helyi lejátszással. A két átirat akár azonos is lehet. A szeparációt az ismert hangkülönbség és a T3 kontroll bizonyítja. Ellenőrizd a modell által adott szóhatárokat, jelöld az eltéréseket, mérd a futásidőt és a memóriaigényt. A Whisper szóhatáraira nem vonatkozik a dekóder 1 ms-os tűrése.
3. **P1.** Ugyanazon egy klip tényleges projektgyökerében kérd először a bal, majd a két csatornát. A második hívásnál kizárólag a jobb oldal fusson. Harmadszor kérd mindkettőt, két találat kell. Ezzel élő adatok törlése nélkül tesztelhető a pótlás.
4. Új kliensből kérj státuszt, külön L/R átiratot, közös beszéd- és szünetablakot, majd egy vágási javaslatot forrásidővel. Ellenőrizd a hallott tartalommal és a tényleges klipazonosítóval. A 23,976 és 59,94 fps közti különbséget szimulált adaton is ellenőrizd. Ne kerekíts idő előtt egész fps-re.
5. Ellenőrizd az eredeti fájlt, összes előzetesen rögzített értéket és az új könyvtár tartalmát. A megszakításos, sérüléses és törléses teszteket kizárólag ideiglenes fixture-ön végezd. P1 elfogadható, ha T1–T16 és az egyklipes próba sikeres, a hiányokat őszintén jelzi és a standard adatok sértetlenek. Nem kell hozzá timeline-írás.

## P2 – Opcionális Resolve-próba és minimális integráció

A helyi 21.2.1.7 telepítés SDK-jában a `Developer/Scripting/CHANGELOG.md:105` 21.1-től jelzi a settereket. A `README.md:340–381` és a `DaVinciResolveScript.pyi:3229–3233` szerint a timeline setter JSON-stringet vár, pontosan egy trackkel. A [repó saját bejegyzése](../../src/utils/api_truth.py#L898) szerint a működés nincs élőben igazolva. Az [AppendToTimeline paraméterei](../../src/server.py#L4932) között a `trackIndex` a célsávot adja meg.

1. Külön jóváhagyás után egy új, eldobható teszttimeline-on, ugyanazzal a klippel rögzítsd a buildet, a [Media Pool mappinget](../../src/server.py#L28201), az aktív timeline-t és az új elemek kezdeti kiosztását. Az eredeti timeline-t ne szerkeszd. A setter tényleges elérhetőségét az audioelemen ellenőrizd. A `MediaPoolItem.SetAudioMapping` végig tiltott ebben a próbában.
2. Azonos, jól felismerhető forrásszakaszt helyezz el kétszer egymás után a [`timeline.create_variant_from_ranges`](../../src/server.py#L9547) vagy a `media_pool.append_to_timeline` segítségével, audio-only módban. Az elemeket tényleges sáv, ID, forrás- és rekordtartomány szerint azonosítsd. A forrás IN/OUT képkockához a forrás racionális fps-ét használd, a rekordpozícióhoz a timeline saját időalapját és kezdőképkockáját.
3. Egyetlen kétcsatornás beágyazott stream és ellenőrzött kiosztás esetén FFmpeg 0 → Resolve 1, FFmpeg 1 → Resolve 2. A Resolve 0 bekötetlen csatorna. Több stream, kapcsolt hang vagy ismeretlen fizikai sorrend esetén nincs vak `+1` átváltás. A kezdeti kiosztásból őrizd meg a formátumot és az eredeti kulcsot. Mono célra `channel_idx:[1]` és `[2]`, sztereó célra próbajelölt `[1,1]` és `[2,2]`. A lista hossza a célformátum csatornaszáma. A kétszerezett index elfogadása és hallható eredménye ellenőrizendő.
4. A jelenlegi MCP-ben nincs setter. A fejlesztői élő próbában a két **teszt** audioelemen közvetlenül hívd a `TimelineItem.SetSourceAudioChannelMapping(json_string)` metódust. Mindkét írás után olvasd újra mindkét elemet [`timeline_item.get_source_audio_mapping`](../../src/server.py#L33288) vagy [`timeline.audio_mapping_report`](../../src/server.py#L12194) útján. JSON-parszolás után hasonlítsd össze a típust, az indexeket és a némítást. A második írás nem módosíthatja az első elemet.
5. Hallgasd vissza az azonos részlet két változatát és vesd össze a P0-ban azonosított külön mikrofonjellel. Ellenőrizd a Media Pool mapping változatlanságát és a kipróbált állapot tartósságát timeline-váltás után. Állítsd vissza az eredetileg aktív timeline-t. Egy `True` eredmény vagy pusztán az eltérő hangerő nem elegendő.
6. **Csak teljes siker esetén** javasolt egy külön `timeline_item.set_source_audio_mapping` action. A szerver azonosított audioelemre, a jelenlegi formátummal, ellenőrzött fizikai indexszel, előzetes állapotmentéssel, meglévő írásvédelemmel és kötelező visszaolvasással működjön. A meglévő elemek között kézzel vagy már rendelkezésre álló tartományépítéssel legyen vágáshatár. Az action nem vágja ketté a klipet.

| P2-ben feltételesen érintett fájl | Feladat |
|---|---|
| `src/server.py` | `timeline_item` új ága, a getter párjaként. |
| `src/utils/tool_action_index.py` | Az új action felvétele az actionjegyzékbe a repo generálási szabályai szerint. |
| `src/utils/execution_lifecycle.py`, `src/utils/destructive_hook.py` | A meglévő timeline-írási besorolás és védelem ellenőrzése, ahol név szerinti lista szükséges, kiegészítése. |
| `tests/test_audio_fairlight_probe.py` | Hiányzó setter, hamis siker, hibás readback, téves elem és formátum tesztje. |

P2 első lépése csak a próba, kb. 1–2 óra. Sikeres mérés után becsült további 60–110 működési és 40–70 tesztsor, 3–5 óra. A pontos guard- és generált fájllista ekkor véglegesíthető. Ha a viselkedés bizonytalan, itt meg kell állni. A P1 szerinti kézi vágási javaslat a végtermék. Nincs szükség forrásszintű átállításra, fájlkonverzióra vagy Edit Engine-átalakításra.

## 4. Tudatosan kihagyott változtatások

| Korábbi lehetőség | Miért marad ki P0/P1-ből |
|---|---|
| `media_analysis.py` standard Whisper-ágának módosítása | A PCM-adapter külön használja a meglévő normalizálót, forrásaláírást és ffprobe-ot. A CLI, a letöltési szabály és a közös munkakönyvtár változatlan. |
| `strata.py`, `strata_queries.py`, `timeline_brain_db.py` módosítása | A közös szavak, görbék és az SQL-kereső megőrizhetők. A célzott fájlolvasás elegendő. |
| Új MCP TOOL, action vagy külön folyamatkezelő szolgáltatás | A három action paraméteres ága elég. A Whisper egyszeri gyermekfolyamata a meglévő timeout- és stdio-védelmet használja. |
| `edit_engine.py`, teljes projekt szövegkeresése, Control Panel | Az ID és forrásidő alapján a kliens közvetlenül tud döntést javasolni. |
| Automatikus felismerés, pontszám, új modell, CLAP, beat grid, motion energy, vision | A felhasználó jelöl, a beszéd és a mért adatok elegendők. |
| Globális offline átállítás, régi riportok migrálása, 43 klip újrafuttatása | A meglévő működést és elemzési eredményeket érintetlenül kell hagyni. |

**Sorrend:** A–D → egyklipes P0 ellenőrzés → E–G → T1–T16 és P1 elfogadás → külön döntés P2-ről. Az előző teljes javaslat 550–1050 soros becsléséhez képest az új P0/P1 összesen 548–823 sor tesztekkel. A felső becslés kb. 22%-kal kisebb, az alsó lényegében egyezik. A biztos egyszerűsítés a kevesebb közös kódút, az adatbázis-migráció és az automatikus vágási integráció elhagyása. A becslés nem mért megtakarítás.
