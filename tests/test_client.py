import hashlib
import hmac
import json
import time
from unittest.mock import MagicMock

import pytest

from sonovault import SonoVault, SonoVaultError, paginate, verify_webhook_signature

TRACK = {
    "id": 123,
    "title": "One More Time",
    "artists": [{"id": 1, "name": "Daft Punk"}],
    "isrc": "GBDUW0000053",
    "releases": [],
    "duration": 320,
    "bpm": 123,
    "key_alphanumeric": "10B",
    "key_musical": "D",
    "key_open": "3d",
    "keys": [
        {"key_alphanumeric": "10B", "key_musical": "D", "key_open": "3d", "source": "openkeyscan"},
    ],
    "genre": ["House"],
    "subgenre": [],
}

UNANALYSED = {"bpm": None, "key_alphanumeric": None, "key_musical": None, "key_open": None, "keys": []}


def make_response(status=200, body=None, headers=None):
    res = MagicMock()
    res.ok = 200 <= status < 300
    res.status_code = status
    res.headers = headers or {}
    res.content = b"" if body is None else json.dumps(body).encode()
    if body is None:
        res.json.side_effect = ValueError("no body")
    else:
        res.json.return_value = body
    return res


def make_client(*responses):
    session = MagicMock()
    session.request.side_effect = list(responses)
    return SonoVault(api_key="svk_test", session=session), session


def test_requires_api_key():
    with pytest.raises(ValueError):
        SonoVault(api_key="")


def test_search_sends_key_and_params():
    sv, session = make_client(make_response(body={"results": [TRACK], "next_cursor": None}))

    page = sv.tracks.search(artist="Daft Punk", title="One More Time", limit=5)

    assert page["results"][0]["isrc"] == "GBDUW0000053"
    method, url = session.request.call_args[0]
    kwargs = session.request.call_args[1]
    assert method == "GET"
    assert url == "https://api.sonovault.now/v1/tracks/search"
    assert kwargs["params"] == {"artist": "Daft Punk", "title": "One More Time", "limit": 5}
    assert kwargs["headers"]["x-api-key"] == "svk_test"


def test_none_params_are_dropped():
    sv, session = make_client(make_response(body={"results": [], "next_cursor": None}))

    sv.tracks.search(artist="Daft Punk", title="Around the World")

    assert "cursor" not in session.request.call_args[1]["params"]
    assert "limit" not in session.request.call_args[1]["params"]


def test_resolve_posts_json_body():
    sv, session = make_client(make_response(body={"results": [], "partial": False}))

    sv.tracks.resolve(input_type="isrc", items=["GBDUW0000053"])

    method, url = session.request.call_args[0]
    assert (method, url) == ("POST", "https://api.sonovault.now/v1/tracks/resolve")
    assert session.request.call_args[1]["json"] == {
        "input_type": "isrc",
        "items": ["GBDUW0000053"],
    }


def test_links_by_deezer_and_soundcloud_id():
    body = {
        "track_id": 123,
        "title": "One More Time",
        "isrc": "GBDUW0000053",
        "links": [
            {"source": "deezer", "external_id": "3135556", "url": "https://www.deezer.com/track/3135556"},
            {"source": "soundcloud", "external_id": "255227981",
             "url": "https://soundcloud.com/daftpunk/one-more-time"},
        ],
    }
    sv, session = make_client(make_response(body=body), make_response(body=body))

    by_deezer = sv.tracks.links(deezer_id="3135556")
    deezer_call = session.request.call_args
    sv.tracks.links(soundcloud_id="255227981")
    soundcloud_call = session.request.call_args

    assert deezer_call[0] == ("GET", "https://api.sonovault.now/v1/tracks/links")
    assert deezer_call[1]["params"] == {"deezer_id": "3135556"}
    assert soundcloud_call[1]["params"] == {"soundcloud_id": "255227981"}
    assert [link["source"] for link in by_deezer["links"]] == ["deezer", "soundcloud"]


@pytest.mark.parametrize("input_type,item", [("deezer_id", "3135556"), ("soundcloud_id", "255227981")])
def test_resolve_deezer_and_soundcloud_ids(input_type, item):
    sv, session = make_client(make_response(body={"results": [], "partial": False}))

    sv.tracks.resolve(input_type=input_type, items=[item])

    assert session.request.call_args[1]["json"] == {"input_type": input_type, "items": [item]}


def test_error_carries_status_and_message():
    sv, _ = make_client(make_response(status=403, body={"error": "Paid plan required"}))

    with pytest.raises(SonoVaultError) as exc:
        sv.tracks.browse(genre="House")

    assert exc.value.status == 403
    assert exc.value.is_forbidden
    assert "Paid plan required" in str(exc.value)


def test_retries_429_with_retry_after():
    sv, session = make_client(
        make_response(status=429, body={"error": "rate limited"}, headers={"Retry-After": "0"}),
        make_response(body=TRACK),
    )

    track = sv.tracks.get(123)

    assert track["title"] == "One More Time"
    assert session.request.call_count == 2


def test_does_not_retry_quota_429():
    sv, session = make_client(make_response(status=429, body={"error": "Monthly quota exceeded"}))

    with pytest.raises(SonoVaultError) as exc:
        sv.tracks.get(123)

    assert exc.value.is_rate_limited
    assert session.request.call_count == 1


def test_stream_report_maps_from_param():
    sv, session = make_client(make_response(body={"plays": []}))

    sv.streams.report(from_="2026-07-01", until="2026-07-08")

    assert session.request.call_args[1]["params"] == {"from": "2026-07-01", "until": "2026-07-08"}


def test_label_and_artist_releases_map_the_date_range():
    sv, session = make_client(
        make_response(body={"results": [], "next_cursor": None}),
        make_response(body={"results": [], "next_cursor": None}),
    )

    sv.labels.releases(11933, from_="2026-09-11", until="2026-09-11")
    label_call = session.request.call_args_list[0]
    assert label_call[0][1].endswith("/v1/labels/11933/releases")
    assert label_call[1]["params"] == {"from": "2026-09-11", "until": "2026-09-11"}

    sv.artists.releases(42, from_="2001-01-01")
    assert session.request.call_args_list[1][1]["params"] == {"from": "2001-01-01"}


def test_delete_returns_none_on_204():
    sv, _ = make_client(make_response(status=204))

    assert sv.webhooks.delete("wh_1") is None


def test_streams_live_parses_sse_frames():
    sv, session = make_client()
    res = MagicMock()
    res.ok = True
    res.iter_lines.return_value = [
        'data: {"id": "e1", "type": "stream.play.started", "created": 1, "data": {"stream_id": "s1"}}',
        "",
        ": keep-alive comment",
        "",
        "event: stream.online",
        'data: {"id": "e2", "type": "stream.online", "created": 2, "data": {"stream_id": "s1"}}',
        "",
    ]
    session.get.return_value = res

    events = list(sv.streams.live())

    assert [e["id"] for e in events] == ["e1", "e2"]
    assert events[1]["type"] == "stream.online"
    res.close.assert_called_once()


def test_streams_live_raises_on_error_response():
    sv, session = make_client()
    res = MagicMock()
    res.ok = False
    res.status_code = 401
    res.json.return_value = {"error": "nope"}
    session.get.return_value = res

    with pytest.raises(SonoVaultError) as exc:
        sv.streams.live()

    assert exc.value.status == 401


def _sign(secret, timestamp, payload):
    return hmac.new(
        secret.encode(), f"{timestamp}.{payload}".encode(), hashlib.sha256
    ).hexdigest()


def test_verify_webhook_signature_valid_and_tampered():
    secret = "whsec_test"
    payload = '{"id": "evt_1", "type": "stream.play.started"}'
    t = int(time.time())
    header = f"t={t},v1={_sign(secret, t, payload)}"

    assert verify_webhook_signature(secret, header, payload)
    assert verify_webhook_signature(secret, header, payload.encode())
    assert not verify_webhook_signature(secret, header, payload + "x")
    assert not verify_webhook_signature("whsec_other", header, payload)
    assert not verify_webhook_signature(secret, "garbage", payload)


def test_verify_webhook_signature_stale_timestamp():
    secret = "whsec_test"
    payload = "{}"
    t = int(time.time()) - 3600
    header = f"t={t},v1={_sign(secret, t, payload)}"

    assert not verify_webhook_signature(secret, header, payload)
    assert verify_webhook_signature(secret, header, payload, tolerance_seconds=0)


def test_custom_base_url():
    sv, session = make_client(make_response(body={"genres": []}))
    sv2 = SonoVault(api_key="svk_test", base_url="http://localhost:3000/", session=session)

    sv2.genres.list()

    assert session.request.call_args[0][1] == "http://localhost:3000/v1/genres"


def test_timeout_is_configurable():
    session = MagicMock()
    session.request.return_value = make_response(body={"genres": []})
    sv = SonoVault(api_key="svk_test", timeout=7.5, session=session)

    sv.genres.list()

    assert session.request.call_args[1]["timeout"] == 7.5


def test_sends_user_agent_header():
    sv, session = make_client(make_response(body={"genres": []}))

    sv.genres.list()

    ua = session.request.call_args[1]["headers"]["User-Agent"]
    assert ua.startswith("sonovault-python/")


def test_paginate_walks_all_pages():
    sv, session = make_client(
        make_response(body={"results": [{"id": 1}, {"id": 2}], "next_cursor": "c1"}),
        make_response(body={"results": [{"id": 3}], "next_cursor": None}),
    )

    items = list(paginate(lambda cursor: sv.suggestions.list(cursor=cursor)))

    assert [i["id"] for i in items] == [1, 2, 3]
    assert session.request.call_count == 2


def test_context_manager_closes_owned_session(monkeypatch):
    sv = SonoVault(api_key="svk_test")
    closed = []
    monkeypatch.setattr(sv._session, "close", lambda: closed.append(True))

    with sv:
        pass

    assert closed == [True]


def test_context_manager_leaves_injected_session_open():
    session = MagicMock()
    with SonoVault(api_key="svk_test", session=session):
        pass

    session.close.assert_not_called()


# --- release tracklists and the artist MusicBrainz id -----------------------

RELEASE_WITH_POSITIONS = {
    "id": 7,
    "title": "Discovery",
    "artist": {"id": 1, "name": "Daft Punk"},
    "tracks": [
        {"id": 1, "title": "One More Time", "artists": [], "isrc": None,
         "duration": 320, "bpm": 123, "key_alphanumeric": "10B",
         "key_musical": "D", "key_open": "3d",
         "keys": [{"key_alphanumeric": "10B", "key_musical": "D",
                   "key_open": "3d", "source": "openkeyscan"}],
         "genre": [], "subgenre": [],
         "disc_number": 1, "track_number": 1},
        {"id": 2, "title": "Aerodynamic", "artists": [], "isrc": None,
         "duration": 212, **UNANALYSED, "genre": [], "subgenre": [],
         "disc_number": 1, "track_number": 2},
        {"id": 3, "title": "Unknown Slot", "artists": [], "isrc": None,
         "duration": None, **UNANALYSED, "genre": [], "subgenre": [],
         "disc_number": None, "track_number": None},
    ],
}


def test_release_tracklist_carries_positions_in_order():
    sv, _ = make_client(make_response(body=RELEASE_WITH_POSITIONS))

    release = sv.releases.get(7)

    assert [t["track_number"] for t in release["tracks"]] == [1, 2, None]
    assert release["tracks"][0]["disc_number"] == 1


def test_release_track_without_a_position_stays_none():
    # None, not 0: an unknown position must not read as "track zero".
    sv, _ = make_client(make_response(body=RELEASE_WITH_POSITIONS))

    release = sv.releases.get(7)

    assert release["tracks"][2]["track_number"] is None
    assert release["tracks"][2]["disc_number"] is None


def test_artist_carries_musicbrainz_id():
    sv, _ = make_client(make_response(body={
        "id": 1, "name": "Daft Punk", "country": "France",
        "wikidata_id": "Q185828",
        "musicbrainz_id": "056e4f3e-d505-4dad-8ec1-d04f521cbb56",
        "release_count": 42,
    }))

    artist = sv.artists.get(1)

    assert artist["musicbrainz_id"] == "056e4f3e-d505-4dad-8ec1-d04f521cbb56"
    assert artist["wikidata_id"] == "Q185828"


def test_artist_without_a_musicbrainz_mapping_is_none():
    sv, _ = make_client(make_response(body={
        "id": 2, "name": "Unmapped", "musicbrainz_id": None, "release_count": 0,
    }))

    artist = sv.artists.get(2)

    assert artist["musicbrainz_id"] is None


def test_release_by_upc_puts_the_barcode_in_the_path():
    sv, session = make_client(make_response(body={
        "upc": "724384960650",
        "results": [{
            "id": 1384, "title": "Discovery", "artist": {"id": 1, "name": "Daft Punk"},
            "label": {"id": 10, "name": "Virgin Records"}, "release_date": "2001-03-12",
            "digital_upc": "724384960650", "formats": ["digital"],
        }],
    }))

    res = sv.releases.by_upc("724384960650")

    assert session.request.call_args[0][1].endswith("/v1/releases/upc/724384960650")
    assert res["upc"] == "724384960650"
    assert res["results"][0]["title"] == "Discovery"
    assert res["results"][0]["formats"] == ["digital"]


def test_release_by_upc_raises_404_for_an_unknown_barcode():
    sv, _ = make_client(make_response(status=404, body={"error": "No release found for that UPC"}))

    with pytest.raises(SonoVaultError) as err:
        sv.releases.by_upc("012345678905")

    assert err.value.status == 404


def test_release_carries_musicbrainz_id_lists():
    sv, _ = make_client(make_response(body={
        "id": 7, "title": "Discovery",
        "musicbrainz_release_ids": ["bd3bb36e-16c8-438f-850e-dfbf4d1478f0"],
        "musicbrainz_release_group_ids": ["48117b90-a16e-34ca-a514-19c702df1158"],
        "tracks": [],
    }))

    release = sv.releases.get(7)

    assert release["musicbrainz_release_ids"] == ["bd3bb36e-16c8-438f-850e-dfbf4d1478f0"]
    assert release["musicbrainz_release_group_ids"] == ["48117b90-a16e-34ca-a514-19c702df1158"]


def test_unmapped_release_returns_empty_lists_not_none():
    sv, _ = make_client(make_response(body={
        "id": 8, "title": "Unmapped",
        "musicbrainz_release_ids": [], "musicbrainz_release_group_ids": [], "tracks": [],
    }))

    release = sv.releases.get(8)

    assert release["musicbrainz_release_ids"] == []
    assert release["musicbrainz_release_group_ids"] == []


# --- BPM and musical key -----------------------------------------------------

def test_track_carries_bpm_and_key():
    sv, _ = make_client(make_response(body=TRACK))

    track = sv.tracks.get(123)

    assert track["bpm"] == 123
    assert track["key_alphanumeric"] == "10B"
    assert track["key_musical"] == "D"
    assert track["key_open"] == "3d"
    assert track["keys"] == [
        {"key_alphanumeric": "10B", "key_musical": "D", "key_open": "3d", "source": "openkeyscan"},
    ]


def test_unanalysed_track_has_none_and_empty_keys():
    sv, _ = make_client(make_response(body={"results": [{**TRACK, **UNANALYSED}], "next_cursor": None}))

    track = sv.tracks.search(artist="Daft Punk", title="One More Time")["results"][0]

    assert track["bpm"] is None
    assert track["key_alphanumeric"] is None
    assert track["keys"] == []


def test_release_tracklist_carries_bpm_and_key():
    sv, _ = make_client(make_response(body=RELEASE_WITH_POSITIONS))

    release = sv.releases.get(7)

    assert release["tracks"][0]["bpm"] == 123
    assert release["tracks"][0]["keys"][0]["source"] == "openkeyscan"
    assert release["tracks"][1]["bpm"] is None


REMOVED = {"seq": 41, "entity_type": "track", "entity_id": 48213377, "kind": "removed",
           "merged_into": None, "reason": "takedown", "created_at": "2026-12-11T09:14:02.000Z"}
MERGED = {"seq": 42, "entity_type": "track", "entity_id": 51007231, "kind": "merged",
          "merged_into": 17725318, "reason": "duplicate", "created_at": "2026-12-11T09:20:45.000Z"}


def test_changes_list_sends_cursor_and_limit():
    sv, session = make_client(make_response(body={"changes": [REMOVED], "next_cursor": "41", "has_more": False}))

    page = sv.changes.list(cursor="40", limit=10)

    assert session.request.call_args[0][1].endswith("/v1/changes")
    assert session.request.call_args[1]["params"] == {"cursor": "40", "limit": 10}
    assert page["changes"][0]["kind"] == "removed"
    assert page["next_cursor"] == "41"


def test_changes_sync_applies_every_page_with_its_cursor():
    sv, session = make_client(
        make_response(body={"changes": [REMOVED], "next_cursor": "41", "has_more": True}),
        make_response(body={"changes": [MERGED], "next_cursor": "42", "has_more": False}),
    )
    seen = []

    nxt = sv.changes.sync("40", lambda changes, cursor: seen.append(([c["seq"] for c in changes], cursor)))

    assert nxt == "42"
    assert seen == [([41], "41"), ([42], "42")]
    assert session.request.call_args_list[0][1]["params"]["cursor"] == "40"
    assert session.request.call_args_list[1][1]["params"]["cursor"] == "41"


def test_changes_sync_on_an_empty_feed_keeps_the_cursor():
    sv, _ = make_client(make_response(body={"changes": [], "next_cursor": "40", "has_more": False}))
    calls = []

    assert sv.changes.sync("40", lambda changes, cursor: calls.append(cursor)) == "40"
    assert calls == []


def test_changes_sync_stops_when_apply_raises():
    sv, session = make_client(make_response(body={"changes": [REMOVED], "next_cursor": "41", "has_more": True}))

    def apply(changes, cursor):
        raise RuntimeError("db down")

    with pytest.raises(RuntimeError):
        sv.changes.sync(None, apply)
    assert session.request.call_count == 1


def test_tracks_get_merged_and_removed():
    sv, _ = make_client(
        make_response(body={"id": 17725318, "title": "One More Time", "merged_into": 17725318}),
        make_response(status=410, body={"error": "Track removed from the catalog"}),
    )

    assert sv.tracks.get(51007231)["merged_into"] == 17725318
    with pytest.raises(SonoVaultError) as err:
        sv.tracks.get(48213377)
    assert err.value.status == 410
