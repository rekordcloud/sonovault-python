# Changelog

All notable changes to this package are documented here.
Format based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/). Versions follow [SemVer](https://semver.org/).

## [Unreleased]

## [2.9.0] - 2026-12-11

### Added

- `changes.list(cursor=..., limit=...)` (`GET /v1/changes`): the catalog change feed, records that were removed, merged into another record, or corrected for legal reasons, oldest first. `next_cursor` is never `None`; loop while `has_more` is true. Free: never counts toward the monthly quota (the burst limit applies).
- `changes.sync(cursor, apply)`: reads every page after `cursor`, calls `apply(changes, next_cursor)` for each page, and returns the cursor to start from next time.
- `tracks.get()` returns `merged_into` when the id you asked for was merged into another track. A removed track raises `SonoVaultError` with status 410.

### Fixed

- README: the API coverage table was split in two by a stray paragraph.

## [2.8.0] - 2026-11-29

### Added

- Deezer and SoundCloud are now link platforms. `tracks.links()` accepts `deezer_id` and `soundcloud_id` (SoundCloud ids are numeric strings), and `tracks.resolve()` accepts `input_type="deezer_id"` and `input_type="soundcloud_id"`.
- A link's `source` can now also be `"deezer"` (url `https://www.deezer.com/track/<id>`) or `"soundcloud"` (url is the soundcloud.com permalink, or SoundCloud's embed player URL when no permalink is known), on both `tracks.links()` and `tracks.resolve()`.

## [2.7.0] - 2026-11-22

### Added

- `releases.by_upc(upc)` (`GET /v1/releases/upc/:upc`): the release behind a UPC, EAN or GTIN barcode. Accepts 8 to 14 digits with optional spaces and hyphens, and a 12-digit UPC-A finds the same release as its 13-digit EAN form. Only barcodes with title evidence on the release are matched. Raises `SonoVaultError` with status 404 when nothing carries the barcode. Free tier.
- Release search results now carry `digital_upc`, so an artist and album title are enough to get a UPC.

## [2.6.0] - 2026-11-16

### Added

- Releases now carry `digital_upc`: the UPC a release was delivered to digital stores with, on `releases.get()` and on every result of `releases.latest()`. A release groups every edition of an album (CD, vinyl, reissues, the digital album), so it often carries several barcodes; this is the one from a digital edition whose title matches the release, preferring Beatport, then Apple Music, then Spotify, then MusicBrainz and Discogs digital editions. 12 digits (UPC-A) when it fits, otherwise the 13-digit EAN. `None` when no digital edition carries one. Every barcode stays available per edition in `editions`.
- An edition's `source` can now also be `"beatport"` or `"applemusic"`.

## [2.5.0] - 2026-10-21

### Added

- `streams.update()` can change a stream's URL in place: pass `{"url": ...}` when a station moves or its old stream URL stops working. The stream keeps its id, its recognition history and its billing, so there is no need to delete and re-create it. If the stream was down, monitoring retries on the new URL straight away. The response includes `url`, the URL as stored (it may be normalised, so keep this value rather than the one you sent). Documented on `streams.update()`.

## [2.4.0] - 2026-10-19

### Added

- Documented BPM and musical key, now returned on every track (search, lookups, browse, resolve, stream events) and on each entry in `releases.get()`'s `tracks`: `bpm` (full tempo, up to 2 decimals), `key_alphanumeric` (e.g. `"10B"`), `key_musical` (e.g. `"D"`, `"F#m"`), `key_open` (Open Key, e.g. `"3d"`), and `keys`, every key held for the track as `{"key_alphanumeric", "key_musical", "key_open", "source"}`, one per source (`source` is currently `"openkeyscan"`). Each is `None`, and `keys` is `[]`, when the track has not been analysed. Key comes from OpenKeyScan and BPM from the Lexicon DJ beat detector, both run by SonoVault on the audio. Responses are plain dicts, so no code change is needed to read them.

### Changed

- The test fixtures use the current track shape: `genre` and `subgenre` are lists, plus the new BPM and key fields.

## [2.3.1] - 2026-09-25

### Changed

- Document that `discogs_id` (on `tracks.links` and as a `tracks.resolve` input type) is a Discogs track key: release ID plus track position, e.g. `"2844-A"`. A bare release ID returns not found.

## [2.3.0] - 2026-09-19

### Added

- Each entry in `releases.get()`'s `editions` now carries `label` and `catalog_no`: the label that issued that pressing and its catalog number. Pressings of one album often differ (the UK original and a US reissue each carry their own), which the single release-level `label` cannot show.
- `from_` and `until` on `artists.releases()` and `labels.releases()`: inclusive `YYYY-MM-DD` release-date bounds (`from_` maps to the `from` param), so `labels.releases(label_id, from_="2026-09-11", until="2026-09-11")` lists what a label released that day. Undated releases are left out when either is set.

## [2.2.0] - 2026-09-14

### Added

- `releases.get(release_id, edition=...)` renders one edition's track numbering instead of the default consensus. Tracks that edition does not carry keep a `None` position and come last, and `edition` on the response echoes what you asked for.
- `GET /v1/releases/:id` now returns `editions`: the real editions behind a release. A SonoVault release groups every edition of an album onto one record, so the single, the album, the deluxe edition and the box set share one ID; each entry carries its provider, format, release date, barcode, country and track count. At most 20, ordered so each is a genuinely different edition rather than twenty pressings of the same one.

## [2.1.0] - 2026-09-04

### Added

- `releases.get()` returns its `tracks` in playing order, each carrying `disc_number` and `track_number`. A track whose position is unknown sorts last with both fields `None`. A position belongs to the pairing of track and release rather than to the track alone, so the same recording can be track 6 on an album and track 2 on a compilation.
- `artists.get()`, `artists.search()` and `labels.artists()` return `musicbrainz_id`, the MusicBrainz artist MBID, alongside the existing `wikidata_id`. `None` when we hold no mapping.
- `releases.get()` returns `musicbrainz_release_ids` and `musicbrainz_release_group_ids`. Lists, because a SonoVault release groups every edition of an album and each edition carries its own MBID, so you pick the edition you need. Empty when unmapped.

## [2.0.0] - 2026-08-22

### Removed

- **BREAKING:** `sv.tracks.identify()`. The API's client-side-Chromaprint request body (`POST /v1/tracks/identify` with a JSON `fingerprint` array) was removed on 2026-08-22 and now returns 415, so the method could only fail. Use `sv.tracks.identify_audio()` instead: send the raw audio bytes and the server fingerprints them. It is also the more accurate route, because cross-window voting, the tempo cross-check, and a second independent matcher all need the audio itself.

## [1.2.0] - 2026-07-09

### Added

- `examples/` folder: find an ISRC, cross-platform links, play-log enrichment, live SSE events, and a webhook receiver with signature verification.
- `paginate()` helper: iterate every item across all pages of any cursor-paginated endpoint.
- Context-manager support: `with SonoVault(api_key=...) as sv:` closes the session on exit (injected sessions are left open).

## [1.1.0] - 2026-07-09

### Added

- `verify_webhook_signature()` helper for checking the `SonoVault-Signature` header on webhook deliveries (HMAC-SHA256, constant-time compare, replay-window check).
- `timeout` client option in seconds (default 30, was hardcoded).
- `webhooks.get(webhook_id)` for fetching a single webhook endpoint.
- `User-Agent: sonovault-python/<version>` header on every request.
- `py.typed` marker so mypy and pyright pick up the package's type hints.

### Fixed

- `streams.live()` now consumes the endpoint as Server-Sent Events and returns a generator of parsed events. It previously tried to parse the infinite stream as JSON and hung.

## [1.0.0] - 2026-07-09

### Added

- Initial release.
- `SonoVault` client covering the full public API: tracks (search, get, by_isrc, iswc, by_iswc, links, resolve, identify, identify_audio, browse), artists, labels, releases, genres, suggestions, streams, and webhooks.
- Cursor pagination on all list endpoints.
- Typed errors via `SonoVaultError` with `is_auth_error`, `is_forbidden`, and `is_rate_limited` properties.
- Automatic retry on 5xx responses and on 429 responses that carry a `Retry-After` header.
- Python 3.9+, `requests` as the only dependency.
- Live integration test suite, skipped unless `SONOVAULT_API_KEY` is set.
