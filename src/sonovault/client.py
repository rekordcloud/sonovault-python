"""SonoVault API client.

Usage:
    from sonovault import SonoVault

    sv = SonoVault(api_key="...")
    page = sv.tracks.search(artist="Daft Punk", title="One More Time")
    print(page["results"][0]["isrc"])
"""

from __future__ import annotations

import time
from urllib.parse import quote
from typing import Any, Callable, Dict, List, Optional, Union

import requests

from ._version import __version__
from .errors import SonoVaultError

DEFAULT_BASE_URL = "https://api.sonovault.now"
USER_AGENT = f"sonovault-python/{__version__}"


class SonoVault:
    """Client for the SonoVault music metadata API (https://sonovault.now).

    Args:
        api_key: your API key. Get a free one at https://sonovault.now
            (1,000 requests/month, no credit card).
        base_url: override the API base URL.
        max_retries: retries on retryable 429/5xx responses. Default 2.
        timeout: per-request timeout in seconds. Default 30. Does not apply
            to the read side of ``streams.live()``, which stays open.
        session: optional ``requests.Session`` (for pooling or testing).
    """

    def __init__(
        self,
        api_key: str,
        *,
        base_url: str = DEFAULT_BASE_URL,
        max_retries: int = 2,
        timeout: float = 30.0,
        session: Optional[requests.Session] = None,
    ):
        if not api_key:
            raise ValueError("SonoVault: api_key is required")
        self._api_key = api_key
        self._base_url = base_url.rstrip("/")
        self._max_retries = max_retries
        self._timeout = timeout
        self._session = session or requests.Session()

        self._owns_session = session is None

        self.tracks = _Tracks(self)
        self.artists = _Artists(self)
        self.labels = _Labels(self)
        self.releases = _Releases(self)
        self.genres = _Genres(self)
        self.changes = _Changes(self)
        self.suggestions = _Suggestions(self)
        self.streams = _Streams(self)
        self.webhooks = _Webhooks(self)

    def close(self) -> None:
        """Close the underlying session (only if the client created it)."""
        if self._owns_session:
            self._session.close()

    def __enter__(self) -> "SonoVault":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    # -- plumbing ---------------------------------------------------------

    def _request(
        self,
        method: str,
        path: str,
        *,
        params: Optional[Dict[str, Any]] = None,
        json: Any = None,
        data: Optional[bytes] = None,
        content_type: Optional[str] = None,
    ) -> Any:
        url = self._base_url + path
        clean_params = {k: v for k, v in (params or {}).items() if v is not None}
        headers = {"x-api-key": self._api_key, "User-Agent": USER_AGENT}
        if content_type:
            headers["Content-Type"] = content_type

        last_error: Optional[SonoVaultError] = None
        for attempt in range(self._max_retries + 1):
            try:
                res = self._session.request(
                    method, url, params=clean_params, json=json, data=data,
                    headers=headers, timeout=self._timeout,
                )
            except requests.RequestException as exc:
                last_error = SonoVaultError(f"Network error: {exc}", 0)
                continue

            if res.ok:
                if res.status_code == 204 or not res.content:
                    return None
                return res.json()

            try:
                body = res.json()
            except ValueError:
                body = None
            message = None
            if isinstance(body, dict):
                message = body.get("error") or body.get("message")
            last_error = SonoVaultError(message or f"HTTP {res.status_code}", res.status_code, body)

            # Retry only transient failures. A 429 with Retry-After is a rate
            # limit (retryable); a 429 without one is usually quota exhaustion.
            retry_after = res.headers.get("Retry-After")
            retryable = res.status_code >= 500 or (res.status_code == 429 and retry_after is not None)
            if not retryable or attempt == self._max_retries:
                raise last_error
            time.sleep(float(retry_after) if retry_after else 0.5 * (2 ** attempt))

        raise last_error or SonoVaultError("Request failed", 0)

    def _sse(self, path: str):
        """Connect to an SSE endpoint. Yield one parsed JSON dict per event."""
        import json as _json

        url = self._base_url + path
        headers = {
            "x-api-key": self._api_key,
            "User-Agent": USER_AGENT,
            "Accept": "text/event-stream",
        }
        # Connect timeout only. The read side must stay open indefinitely.
        res = self._session.get(url, headers=headers, stream=True, timeout=(self._timeout, None))
        if not res.ok:
            try:
                body = res.json()
            except ValueError:
                body = None
            message = body.get("error") if isinstance(body, dict) else None
            raise SonoVaultError(message or f"HTTP {res.status_code}", res.status_code, body)

        def events():
            data_lines = []
            try:
                for line in res.iter_lines(decode_unicode=True):
                    if line is None:
                        continue
                    if line == "":
                        # Blank line ends the frame.
                        if data_lines:
                            raw = "\n".join(data_lines)
                            data_lines.clear()
                            try:
                                yield _json.loads(raw)
                            except ValueError:
                                pass  # skip non-JSON frames (keep-alives)
                    elif line.startswith("data:"):
                        data_lines.append(line[5:].lstrip(" "))
                    # event:, id:, retry:, and comment lines are ignored.
            finally:
                res.close()

        return events()


class _Namespace:
    def __init__(self, client: SonoVault):
        self._client = client


class _Tracks(_Namespace):
    def search(self, *, artist: str, title: str, limit: Optional[int] = None,
               cursor: Optional[str] = None) -> Dict[str, Any]:
        """Search by artist + title (both required — there is no free-text query)."""
        return self._client._request("GET", "/v1/tracks/search", params={
            "artist": artist, "title": title, "limit": limit, "cursor": cursor,
        })

    def get(self, track_id: int) -> Dict[str, Any]:
        """Fetch a track by its SonoVault ID.

        When the id was merged into another track, the response is the
        surviving track with ``merged_into`` set to its id; replace the id you
        stored with it. A removed track raises ``SonoVaultError`` with status
        410. See ``changes`` for the feed of both.
        """
        return self._client._request("GET", f"/v1/tracks/{track_id}")

    def by_isrc(self, isrc: str) -> Dict[str, Any]:
        """Look up a track by any of its ISRCs."""
        return self._client._request("GET", f"/v1/tracks/isrc/{isrc}")

    def iswc(self, *, isrc: Optional[str] = None, track_id: Optional[int] = None) -> Dict[str, Any]:
        """Recording → composition: the ISWC(s) behind a recording."""
        return self._client._request("GET", "/v1/tracks/iswc",
                                     params={"isrc": isrc, "id": track_id})

    def by_iswc(self, iswc: str, *, limit: Optional[int] = None) -> Dict[str, Any]:
        """Composition → recordings: every recording of a work, by ISWC."""
        return self._client._request("GET", f"/v1/tracks/iswc/{iswc}", params={"limit": limit})

    def links(self, **ids: Union[str, int]) -> Dict[str, Any]:
        """Cross-platform IDs + deep links, from any platform ID or ISRC.

        Keyword args (pass exactly one): ``id``, ``isrc``, ``spotify_id``,
        ``beatport_id``, ``discogs_id``, ``musicbrainz_id``, ``applemusic_id``,
        ``tidal_id``, ``youtube_id``, ``deezer_id``, ``soundcloud_id``.
        ``discogs_id`` is a Discogs track key (release ID plus track position,
        e.g. ``"2844-A"``); a bare release ID matches nothing. SoundCloud ids
        are numeric strings.

        Each entry in ``links`` has a ``source``: ``"spotify"``, ``"beatport"``,
        ``"discogs"``, ``"musicbrainz"``, ``"applemusic"``, ``"tidal"``,
        ``"youtube"``, ``"deezer"`` or ``"soundcloud"``. A ``"soundcloud"``
        link's ``url`` is the soundcloud.com permalink, or SoundCloud's embed
        player URL when no permalink is known.
        """
        return self._client._request("GET", "/v1/tracks/links", params=dict(ids))

    def resolve(self, *, input_type: str,
                items: List[Union[str, Dict[str, str]]]) -> Dict[str, Any]:
        """Resolve up to 100 track names, ISRCs, or platform IDs in one request.

        ``input_type`` is one of ``"track_name"`` (items are
        ``{"artist", "title"}`` dicts), ``"isrc"``, ``"sonovault_id"``,
        ``"spotify_id"``, ``"beatport_id"``, ``"discogs_id"``,
        ``"musicbrainz_id"``, ``"applemusic_id"``, ``"tidal_id"``,
        ``"deezer_id"`` or ``"soundcloud_id"``. Each result's ``links`` uses
        the same sources as :meth:`links`.

        For ``input_type="discogs_id"`` each item is a Discogs track key
        (release ID plus track position, e.g. ``"2844-A"``), not a bare release ID.
        """
        return self._client._request("POST", "/v1/tracks/resolve",
                                     json={"input_type": input_type, "items": items})

    def identify_audio(self, audio: bytes, *, length: Optional[int] = None,
                       top_n: Optional[int] = None) -> Dict[str, Any]:
        """Identify a track from raw audio bytes (any ffmpeg-decodable format).

        Send the whole track when you can — the matching section is often
        mid-track. Paid tiers; costs 10 + ceil(MB) credits.
        """
        return self._client._request(
            "POST", "/v1/tracks/identify",
            params={"length": length, "top_n": top_n},
            data=audio, content_type="application/octet-stream",
        )

    def browse(self, **params: Any) -> Dict[str, Any]:
        """Browse the catalog by ``labelId``, ``artistId``, ``genre``, ``genreId``,
        ``year``, or ``randomize``. Paid tiers."""
        return self._client._request("GET", "/v1/tracks/browse", params=dict(params))


class _Artists(_Namespace):
    def search(self, *, name: str, limit: Optional[int] = None,
               cursor: Optional[str] = None) -> Dict[str, Any]:
        return self._client._request("GET", "/v1/artists/search",
                                     params={"name": name, "limit": limit, "cursor": cursor})

    def get(self, artist_id: int) -> Dict[str, Any]:
        """One artist's public profile (``GET /v1/artists/:id``).

        Carries ``country``, ``formation_year``, ``formation_date``,
        ``social_links``, ``wikidata_id`` and ``musicbrainz_id`` (the
        MusicBrainz artist MBID), alongside a ``release_count`` summary. Any of
        the identifiers is ``None`` when we hold no mapping.
        """
        return self._client._request("GET", f"/v1/artists/{artist_id}")

    def releases(self, artist_id: int, *, limit: Optional[int] = None,
                 cursor: Optional[str] = None, from_: Optional[str] = None,
                 until: Optional[str] = None) -> Dict[str, Any]:
        """An artist's releases, newest first (``GET /v1/artists/:id/releases``).

        ``from_`` and ``until`` are inclusive ``YYYY-MM-DD`` release dates
        (``from_`` maps to the ``from`` param). Undated releases are left out
        when either is set.
        """
        return self._client._request("GET", f"/v1/artists/{artist_id}/releases",
                                     params={"limit": limit, "cursor": cursor,
                                             "from": from_, "until": until})


class _Labels(_Namespace):
    def search(self, *, name: str, limit: Optional[int] = None,
               cursor: Optional[str] = None) -> Dict[str, Any]:
        return self._client._request("GET", "/v1/labels/search",
                                     params={"name": name, "limit": limit, "cursor": cursor})

    def get(self, label_id: int) -> Dict[str, Any]:
        return self._client._request("GET", f"/v1/labels/{label_id}")

    def releases(self, label_id: int, *, limit: Optional[int] = None,
                 cursor: Optional[str] = None, from_: Optional[str] = None,
                 until: Optional[str] = None) -> Dict[str, Any]:
        """A label's releases, newest first (``GET /v1/labels/:id/releases``).

        ``from_`` and ``until`` are inclusive ``YYYY-MM-DD`` release dates
        (``from_`` maps to the ``from`` param), so
        ``releases(label_id, from_="2026-09-11", until="2026-09-11")`` lists
        what the label released that day. Undated releases are left out when
        either is set.
        """
        return self._client._request("GET", f"/v1/labels/{label_id}/releases",
                                     params={"limit": limit, "cursor": cursor,
                                             "from": from_, "until": until})

    def artists(self, label_id: int, *, limit: Optional[int] = None,
                cursor: Optional[str] = None) -> Dict[str, Any]:
        return self._client._request("GET", f"/v1/labels/{label_id}/artists",
                                     params={"limit": limit, "cursor": cursor})


class _Releases(_Namespace):
    def search(self, *, title: str, artist: Optional[str] = None,
               limit: Optional[int] = None, cursor: Optional[str] = None) -> Dict[str, Any]:
        """Search releases by title and optionally artist (``GET /v1/releases/search``).

        Each result carries ``digital_upc``, the UPC the release was delivered
        to digital stores with (``None`` when no digital edition carries one),
        so an artist and an album title are enough to get a barcode.
        """
        return self._client._request("GET", "/v1/releases/search", params={
            "title": title, "artist": artist, "limit": limit, "cursor": cursor,
        })

    def by_upc(self, upc: str) -> Dict[str, Any]:
        """The release behind a UPC, EAN or GTIN barcode (``GET /v1/releases/upc/:upc``).

        Accepts 8 to 14 digits (spaces and hyphens are ignored), and a 12-digit
        UPC-A finds the same release as its 13-digit EAN form with a leading
        zero. Returns ``{"upc": ..., "results": [...]}`` with the matching
        releases oldest first (usually one); each has ``id``, ``title``,
        ``artist``, ``label``, ``release_date``, ``digital_upc`` and
        ``formats``. Only barcodes with title evidence on the release are
        matched. Raises ``SonoVaultError`` with status 404 when no release
        carries the barcode. Free tier.
        """
        return self._client._request("GET", f"/v1/releases/upc/{quote(str(upc), safe='')}")

    def get(self, release_id: int, *, edition: Optional[int] = None) -> Dict[str, Any]:
        """One release, its tracklist and the editions behind it
        (``GET /v1/releases/:id``).

        ``musicbrainz_release_ids`` and ``musicbrainz_release_group_ids`` are
        lists, because a SonoVault release groups every edition of an album and
        each edition carries its own MBID, so you pick the edition you need.
        Empty when unmapped.

        ``tracks`` comes back in playing order: ``disc_number``, then
        ``track_number``, with any track whose position is unknown last and
        both fields ``None``. A position belongs to the pairing of track and
        release rather than to the track alone, so the same recording can be
        track 6 on an album and track 2 on a compilation.

        ``editions`` lists the real editions behind the record, at most 20,
        chosen so each is a genuinely different edition rather than twenty
        pressings of the same one. Each names the ``label`` that issued that
        pressing and its ``catalog_no``, which often differ between pressings
        of one album. Pass one of their ``id`` values as
        ``edition`` to render that edition's numbering instead of the default
        consensus; tracks the edition does not carry keep a ``None`` position
        and come last. ``edition`` on the response echoes what you asked for,
        or ``None``.

        ``digital_upc`` is the UPC the release was delivered to digital stores
        with, picked from its digital editions (Beatport, then Apple Music,
        then Spotify, then MusicBrainz and Discogs digital editions whose title
        matches the release): 12 digits (UPC-A) when it fits, otherwise the
        13-digit EAN, ``None`` when no digital edition carries one. Every
        barcode stays available per edition in ``editions``.
        """
        return self._client._request("GET", f"/v1/releases/{release_id}",
                                     params={"edition": edition})

    def latest(self, *, limit: Optional[int] = None,
               cursor: Optional[str] = None) -> Dict[str, Any]:
        """Newly released albums (``GET /v1/releases/new``). Paid tiers.

        Each result carries ``digital_upc``, the UPC the release was delivered
        to digital stores with, or ``None`` when no digital edition carries one.
        """
        return self._client._request("GET", "/v1/releases/new",
                                     params={"limit": limit, "cursor": cursor})


class _Genres(_Namespace):
    def list(self) -> Dict[str, Any]:
        """The canonical genre/subgenre hierarchy."""
        return self._client._request("GET", "/v1/genres")


class _Changes(_Namespace):
    """The catalog change feed (``GET /v1/changes``): records that were removed,
    merged into another record, or corrected for legal reasons. The Terms
    require you to apply these to Sonovault data you cache or store within 7
    days. Free: never counts toward your monthly quota (the burst limit applies).
    """

    def list(self, *, cursor: Optional[str] = None,
             limit: Optional[int] = None) -> Dict[str, Any]:
        """One page of events after ``cursor`` (omit it to start at the beginning),
        oldest first: ``{"changes": [...], "next_cursor": "...", "has_more": bool}``.

        Each change has ``seq``, ``entity_type`` (track, release, artist,
        label), ``entity_id``, ``kind`` (removed, merged, corrected),
        ``merged_into`` (the replacing id for ``merged``, else ``None``),
        ``reason`` and ``created_at``. ``next_cursor`` is never ``None``, so do
        not use ``paginate()`` on this; loop while ``has_more`` is true.
        """
        return self._client._request("GET", "/v1/changes",
                                     params={"cursor": cursor, "limit": limit})

    def sync(self, cursor: Optional[str],
             apply: Callable[[List[Dict[str, Any]], str], Any], *,
             limit: Optional[int] = None) -> str:
        """Read every event after ``cursor`` one page at a time and call
        ``apply(changes, next_cursor)`` for each page that has events. Store the
        cursor ``apply`` receives only after the page is applied, so a crash
        never skips an event (applying an event twice is harmless). Returns the
        cursor to start from next time. Run it on a schedule, at least daily::

            def apply(changes, cursor):
                for c in changes:
                    if c["kind"] == "removed":
                        db.delete_track(c["entity_id"])
                    elif c["kind"] == "merged":
                        db.replace_track_id(c["entity_id"], c["merged_into"])
                    elif c["kind"] == "corrected":
                        db.refresh_track(c["entity_id"])
                db.save_cursor(cursor)

            next_cursor = sv.changes.sync(saved_cursor, apply)
        """
        current = cursor
        while True:
            page = self.list(cursor=current, limit=limit)
            if page["changes"]:
                apply(page["changes"], page["next_cursor"])
            current = page["next_cursor"]
            if not page["has_more"]:
                return current


class _Suggestions(_Namespace):
    def submit(self, track_id: int, body: Dict[str, Any]) -> Dict[str, Any]:
        """Suggest a metadata correction for a track. Paid tiers."""
        return self._client._request("POST", f"/v1/tracks/{track_id}/suggestions", json=body)

    def list(self, *, limit: Optional[int] = None,
             cursor: Optional[str] = None) -> Dict[str, Any]:
        return self._client._request("GET", "/v1/suggestions",
                                     params={"limit": limit, "cursor": cursor})


class _Streams(_Namespace):
    def create(self, body: Dict[str, Any]) -> Dict[str, Any]:
        """Start monitoring an Icecast/Shoutcast stream. Paid tiers."""
        return self._client._request("POST", "/v1/streams", json=body)

    def list(self) -> Dict[str, Any]:
        return self._client._request("GET", "/v1/streams")

    def get(self, stream_id: str) -> Dict[str, Any]:
        return self._client._request("GET", f"/v1/streams/{stream_id}")

    def update(self, stream_id: str, body: Dict[str, Any]) -> Dict[str, Any]:
        """Change a stream's ``url``, ``format``, ``detection_mode`` and/or
        ``outage_notifications``. A new ``url`` keeps the stream's id, history
        and billing. The response echoes only the fields you sent. Paid tiers."""
        return self._client._request("PATCH", f"/v1/streams/{stream_id}", json=body)

    def history(self, stream_id: str, *, since: Optional[str] = None) -> Dict[str, Any]:
        return self._client._request("GET", f"/v1/streams/{stream_id}/history",
                                     params={"since": since})

    def report(self, *, from_: str, until: str,
               stream_id: Optional[str] = None) -> Dict[str, Any]:
        """Play report between two timestamps. ``from_`` maps to the ``from`` param."""
        return self._client._request("GET", "/v1/streams/report", params={
            "from": from_, "until": until, "stream_id": stream_id,
        })

    def live(self):
        """Real-time play events for your monitored streams.

        Yields one dict per Server-Sent Event. Blocks while waiting for
        events; run it in a thread if you need concurrency::

            for event in sv.streams.live():
                print(event["data"].get("track", {}).get("title"))
        """
        return self._client._sse("/v1/streams/live")

    def stop(self, stream_id: str) -> None:
        """Stop monitoring a stream."""
        return self._client._request("DELETE", f"/v1/streams/{stream_id}")


class _Webhooks(_Namespace):
    def create(self, *, url: str, event_types: Optional[List[str]] = None,
               description: Optional[str] = None) -> Dict[str, Any]:
        """Register a webhook. The response includes ``secret`` once — store it."""
        body: Dict[str, Any] = {"url": url}
        if event_types is not None:
            body["event_types"] = event_types
        if description is not None:
            body["description"] = description
        return self._client._request("POST", "/v1/webhooks", json=body)

    def list(self) -> Dict[str, Any]:
        return self._client._request("GET", "/v1/webhooks")

    def get(self, webhook_id: str) -> Dict[str, Any]:
        return self._client._request("GET", f"/v1/webhooks/{webhook_id}")

    def update(self, webhook_id: str, body: Dict[str, Any]) -> Dict[str, Any]:
        return self._client._request("PATCH", f"/v1/webhooks/{webhook_id}", json=body)

    def delete(self, webhook_id: str) -> None:
        return self._client._request("DELETE", f"/v1/webhooks/{webhook_id}")

    def test(self, webhook_id: str) -> Dict[str, Any]:
        return self._client._request("POST", f"/v1/webhooks/{webhook_id}/test")

    def deliveries(self, webhook_id: str) -> Dict[str, Any]:
        return self._client._request("GET", f"/v1/webhooks/{webhook_id}/deliveries")
