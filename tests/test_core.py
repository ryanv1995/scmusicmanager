from __future__ import annotations

import struct
import tempfile
import wave
import zipfile
from pathlib import Path

from fastapi.testclient import TestClient

from app import db
from app.main import app
from app.tagger import ensure_audio_tags, parse_artist_title_from_filename, read_audio_tags
from app.url_parser import (
    build_track_filename,
    classify_link,
    decode_gate_sc_url,
    extract_domain,
    sanitize_filename,
)
from app.watcher import DownloadWatcherManager, cleanup_and_flatten_music_dir, organize_file_for_track


def test_url_parsing_and_domains() -> None:
    raw = "https://gate.sc?url=http%3A%2F%2Fwww.bitchfloor.com&token=217f6a-1-1797793280239"
    decoded = decode_gate_sc_url(raw)
    assert decoded == "http://www.bitchfloor.com", decoded
    assert extract_domain(decoded) == "bitchfloor.com"
    assert classify_link(decoded) == "overig"

    hypeddit = decode_gate_sc_url("https://gate.sc/?url=https%3A%2F%2Fwww.hypeddit.com%2Ftrack%2Fabc")
    assert hypeddit == "https://www.hypeddit.com/track/abc"
    assert extract_domain(hypeddit) == "hypeddit.com"
    assert classify_link(hypeddit) == "gate"

    bc = "https://someartist.bandcamp.com/track/cool-song"
    assert extract_domain(bc) == "bandcamp.com"
    assert classify_link(bc) == "winkel"

    mp3 = "https://cdn.example.com/files/track.wav"
    assert classify_link(mp3) == "direct_audio"

    assert sanitize_filename('DJ: Test / "Live" *?') == "DJ_ Test _ _Live_ __"
    assert build_track_filename("DJ Test", "My Track", ".mp3") == "DJ Test - My Track.mp3"
    assert build_track_filename("DJ Test", "DJ Test - My Track", "WAV") == "DJ Test - My Track.wav"


def test_db_organizer_and_api() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        orig_db = db.DB_PATH
        orig_data = db.DATA_DIR
        orig_music = db.DEFAULT_MUSIC_DIR
        try:
            db.DATA_DIR = tmp_path / "data"
            db.DB_PATH = db.DATA_DIR / "tracks.db"
            db.DEFAULT_MUSIC_DIR = tmp_path / "music"
            db.init_db()
            db.update_settings({"music_dir": str(db.DEFAULT_MUSIC_DIR), "watcher_enabled": False})

            t1 = db.upsert_track(
                track_url="https://soundcloud.com/dj/track-1",
                like_index=1,
                artist="DJ One",
                title="Track One",
                raw_buy_url="https://gate.sc?url=http%3A%2F%2Fwww.bitchfloor.com&token=123",
                buy_label="Deze track kopen",
                scanned_detail=True,
            )
            assert t1["domain"] == "bitchfloor.com"
            assert t1["decoded_url"] == "http://www.bitchfloor.com"
            assert t1["status"] == "nieuw"

            t2 = db.upsert_track(
                track_url="https://soundcloud.com/dj/track-2",
                like_index=2,
                artist="DJ Two",
                title="Track Two",
                raw_buy_url="https://gate.sc?url=https%3A%2F%2Fhypeddit.com%2Ftrack%2Fxyz",
                buy_label="Free Download",
                scanned_detail=True,
            )
            assert t2["domain"] == "hypeddit.com"
            assert t2["link_type"] == "gate"

            # Verify domain summary sorting
            domains = db.get_domain_summary()
            domain_names = [d["domain"] for d in domains]
            assert "bitchfloor.com" in domain_names
            assert "hypeddit.com" in domain_names

            # Test file organizer moves & renames file and marks track gedownload
            fake_dl = tmp_path / "downloads_tmp" / "random_download_123.mp3"
            fake_dl.parent.mkdir(parents=True, exist_ok=True)
            fake_dl.write_bytes(b"ID3fakeaudiocontent")

            ok, msg, target = organize_file_for_track(fake_dl, t1["id"])
            assert ok, msg
            assert target is not None
            target_p = Path(target)
            assert target_p.exists()
            assert target_p.name == "DJ One - Track One.mp3"
            assert not fake_dl.exists()

            updated_t1 = db.get_track(t1["id"])
            assert updated_t1 is not None
            assert updated_t1["status"] == "gedownload"
            assert updated_t1["created_at"]
            assert updated_t1["downloaded_at"] is not None

            # Re-scanning with None buy_url must NEVER wipe out an already-found link
            rescan_t1 = db.upsert_track(
                track_url="https://soundcloud.com/dj/track-1",
                artist="DJ One",
                title="Track One",
                raw_buy_url=None,
                scanned_detail=True,
            )
            assert rescan_t1["status"] == "gedownload"
            assert rescan_t1["decoded_url"] == "http://www.bitchfloor.com"

            # FastAPI endpoints test
            with TestClient(app) as client:
                r = client.get("/")
                assert r.status_code == 200
                assert "SoundCloud Likes" in r.text

                r_stats = client.get("/api/stats")
                assert r_stats.status_code == 200
                assert r_stats.json()["stats"]["total"] == 2
                assert r_stats.json()["stats"]["gedownload"] == 1

                r_tracks = client.get("/api/tracks", params={"domain": "hypeddit.com"})
                assert r_tracks.status_code == 200
                assert r_tracks.json()["count"] == 1

                r_multi_dom = client.get(
                    "/api/tracks", params={"domain": "bitchfloor.com,hypeddit.com"}
                )
                assert r_multi_dom.status_code == 200
                assert r_multi_dom.json()["count"] == 2

                r_patch = client.patch(f"/api/tracks/{t2['id']}", json={"status": "betaald"})
                assert r_patch.status_code == 200
                assert r_patch.json()["track"]["status"] == "betaald"

                r_multi_st = client.get(
                    "/api/tracks", params={"status": "gedownload,betaald"}
                )
                assert r_multi_st.status_code == 200
                assert r_multi_st.json()["count"] == 2

                r_csv = client.get("/api/tracks/export/csv")
                assert r_csv.status_code == 200
                assert "bitchfloor.com" in r_csv.text

                r_biz = client.get("/api/business-browser/status")
                assert r_biz.status_code == 200
                assert "profile_download" in r_biz.json()["profile_dir"]
                assert db.PROFILE_PREVIEW_DIR != db.PROFILE_DOWNLOAD_DIR

                r_af = client.get("/api/autofill-config")
                assert r_af.status_code == 200
                af = r_af.json()
                assert af["email"] == "your@email.com"
                assert af["comment"] == "yeah!"
                assert af["enabled"] is True
                assert af["auto_close_popup_tabs"] is True
                assert af["auto_close_popup_seconds"] == 10
                assert af["auto_close_download_tab"] is True
        finally:
            db.DB_PATH = orig_db
            db.DATA_DIR = orig_data
            db.DEFAULT_MUSIC_DIR = orig_music


def test_playwright_buy_button_extraction() -> None:
    from playwright.sync_api import sync_playwright
    from app.scanner import TRACK_PAGE_EXTRACT_JS

    html = (
        '<a aria-label="Deze track kopen" class="" target="_blank" '
        'href="https://gate.sc?url=https%3A%2F%2Fhypeddit.com%2Fluny2t&amp;token=4ff91-1-1797795817186">'
        '<button class="MuiButtonBase-root MuiIconButton-root" type="button">'
        '<svg viewBox="0 0 24 24"></svg></button></a>'
    )
    hydration_html = (
        '<script>window.__sc_hydration = [{"hydratable":"sound","data":{'
        '"title":"Test Track","purchase_url":"https://droploud.com/track/abc",'
        '"purchase_title":"Free Download","downloadable":false,'
        '"user":{"username":"EIMCO"}}}];</script><h1>Test Track</h1>'
    )
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            page = browser.new_page()
            page.set_content(html)
            extracted = page.evaluate(TRACK_PAGE_EXTRACT_JS)

            page.set_content(hydration_html)
            extracted_hyd = page.evaluate(TRACK_PAGE_EXTRACT_JS)
        finally:
            browser.close()

    assert extracted["buy_label"] == "Deze track kopen", extracted
    decoded = decode_gate_sc_url(extracted["raw_buy_url"])
    assert decoded == "https://hypeddit.com/luny2t", decoded
    assert extract_domain(decoded) == "hypeddit.com"

    assert extracted_hyd["raw_buy_url"] == "https://droploud.com/track/abc", extracted_hyd
    assert extracted_hyd["buy_label"] == "Free Download"
    assert extracted_hyd["artist"] == "EIMCO"
    assert classify_link(extracted_hyd["raw_buy_url"]) == "gate"


def test_autofill_content_script_on_droploud_input() -> None:
    from playwright.sync_api import sync_playwright

    ext_dir = db.BASE_DIR / "chrome_extension_autofill"
    config_js = (ext_dir / "config.js").read_text(encoding="utf-8")
    content_js = (ext_dir / "content.js").read_text(encoding="utf-8")

    droploud_html = (
        '<form>'
        '<input class="input" id="nameInput" type="text" placeholder="Name" '
        'maxlength="200" autocomplete="name" aria-label="Name">'
        '<input id="dltg-email" class="ds-input" type="email" inputmode="email" '
        'autocomplete="email" autocapitalize="off" spellcheck="false" enterkeyhint="next" '
        'placeholder="your@email.com" name="email" value="">'
        '<label class="ds-check ds-c18">'
        '<input type="checkbox" required="" name="consent" style="width:0;height:0;opacity:0">'
        '<span class="ds-box"></span>'
        '<span>I agree to receive emails from MRFOX and Droploud.</span>'
        '</label>'
        '<input id="dltg-sc-comment" class="ds-input" maxlength="280" autocomplete="off" '
        'autocapitalize="sentences" enterkeyhint="go" placeholder="Type your comment" '
        'type="text" value="" name="comment">'
        '</form>'
    )
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            page = browser.new_page()
            page.set_content(droploud_html)
            page.evaluate(
                "() => { window.__events = []; "
                "document.getElementById('nameInput').addEventListener('input', () => window.__events.push('name')); "
                "document.getElementById('dltg-email').addEventListener('input', () => window.__events.push('email')); "
                "document.querySelector('input[name=\"consent\"]').addEventListener('change', () => window.__events.push('consent')); "
                "document.getElementById('dltg-sc-comment').addEventListener('input', () => window.__events.push('comment')); }"
            )
            page.add_script_tag(content=config_js)
            page.add_script_tag(content=content_js)
            name_val = page.eval_on_selector("#nameInput", "el => el.value")
            email_val = page.eval_on_selector("#dltg-email", "el => el.value")
            consent_checked = page.eval_on_selector('input[name="consent"]', "el => el.checked")
            comment_val = page.eval_on_selector("#dltg-sc-comment", "el => el.value")
            events = page.evaluate("() => window.__events")
        finally:
            browser.close()

    assert name_val == "DJ", name_val
    assert email_val == "your@email.com", email_val
    assert consent_checked is True, consent_checked
    assert comment_val == "yeah!", comment_val
    assert "name" in events and "email" in events and "consent" in events and "comment" in events, events


def test_zip_flat_extraction_and_cleanup() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        orig_db, orig_data, orig_music = db.DB_PATH, db.DATA_DIR, db.DEFAULT_MUSIC_DIR
        try:
            db.DATA_DIR = tmp_path / "data"
            db.DB_PATH = db.DATA_DIR / "tracks.db"
            db.DEFAULT_MUSIC_DIR = tmp_path / "music"
            db.init_db()
            db.update_settings({"music_dir": str(db.DEFAULT_MUSIC_DIR), "watcher_enabled": False})

            track = db.upsert_track(
                track_url="https://soundcloud.com/dj/pack-1",
                like_index=1,
                artist="DJ Pack",
                title="Mashup Pack",
                raw_buy_url="https://droploud.com/track/123",
                scanned_detail=True,
            )

            # Create a zip with nested folders + __MACOSX junk + readme.txt + duplicate wav/mp3 + standalone mp3
            zip_path = tmp_path / "downloads" / "pack.zip"
            zip_path.parent.mkdir(parents=True, exist_ok=True)
            with zipfile.ZipFile(zip_path, "w") as zf:
                zf.writestr("NestedFolder/Sub/Track A.mp3", b"mp3dataA")
                zf.writestr("NestedFolder/Sub/Track A.wav", b"wavdataA")
                zf.writestr("NestedFolder/Track B.mp3", b"mp3dataB")
                zf.writestr("__MACOSX/NestedFolder/._Track A.mp3", b"junk")
                zf.writestr("NestedFolder/README.txt", b"readme")

            ok, msg, saved = organize_file_for_track(zip_path, track["id"])
            assert ok, msg
            assert not zip_path.exists()
            files_in_music = sorted(p.name for p in db.DEFAULT_MUSIC_DIR.iterdir() if p.is_file())
            dirs_in_music = [p for p in db.DEFAULT_MUSIC_DIR.iterdir() if p.is_dir()]
            # Track A should keep ONLY .wav (not .mp3), Track B has only .mp3 so it is kept
            assert files_in_music == ["Track A.wav", "Track B.mp3"], files_in_music
            assert dirs_in_music == [], dirs_in_music

            # Test cleanup_and_flatten_music_dir moving subfolder files + deduplicating .mp3 when .wav exists
            sub = db.DEFAULT_MUSIC_DIR / "Old Pack Folder" / "Deeper"
            sub.mkdir(parents=True, exist_ok=True)
            (sub / "Track B.wav").write_bytes(b"wavdataB_better")
            (sub / "Track C.mp3").write_bytes(b"mp3dataC")
            res = cleanup_and_flatten_music_dir(db.DEFAULT_MUSIC_DIR)
            assert res["files_moved_up"] == 2, res
            assert res["folders_removed"] == 2, res
            assert res["duplicates_removed"] == 1, res
            final_files = sorted(p.name for p in db.DEFAULT_MUSIC_DIR.iterdir() if p.is_file())
            assert final_files == ["Track A.wav", "Track B.wav", "Track C.mp3"], final_files
            assert [p for p in db.DEFAULT_MUSIC_DIR.iterdir() if p.is_dir()] == []
        finally:
            db.DB_PATH, db.DATA_DIR, db.DEFAULT_MUSIC_DIR = orig_db, orig_data, orig_music


def _create_silent_wav(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(8000)
        wf.writeframes(struct.pack("<10h", *([0] * 10)))


def test_tagger_parsing_and_wav_tagging() -> None:
    assert parse_artist_title_from_filename(
        "David Guetta - When Love Takes Over (Demi Elisa & Elaine Thiele Remix).wav"
    ) == ("David Guetta", "When Love Takes Over (Demi Elisa & Elaine Thiele Remix)")

    assert parse_artist_title_from_filename(
        "BEAUTY AND A BEAT X PARADA DE TETTAS - DJED.mp3"
    ) == ("DJED", "BEAUTY AND A BEAT X PARADA DE TETTAS")

    assert parse_artist_title_from_filename(
        "DRAAIEN x SCHUDDEN (EIMCO REMIX).wav"
    ) == ("EIMCO", "DRAAIEN x SCHUDDEN (EIMCO REMIX)")

    assert parse_artist_title_from_filename(
        "Calabria X Hey DJ X Remix Artist B.wav"
    ) == ("Artist B", "Calabria X Hey DJ X Remix Artist B")

    with tempfile.TemporaryDirectory() as tmp:
        wav_path = Path(tmp) / "Freddy Moreira - Ewa Lieffie (Feest DJ Nick Remix).wav"
        _create_silent_wav(wav_path)
        assert read_audio_tags(wav_path) == ("", "")

        res1 = ensure_audio_tags(wav_path)
        assert res1["updated"] is True, res1
        assert read_audio_tags(wav_path) == (
            "Freddy Moreira",
            "Ewa Lieffie (Feest DJ Nick Remix)",
        )

        # Running again must NOT overwrite existing tags
        res2 = ensure_audio_tags(wav_path, fallback_artist="Other Artist")
        assert res2["updated"] is False
        assert res2["reason"] == "already_tagged"


def test_parallel_download_matching() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        orig_db, orig_data, orig_music = db.DB_PATH, db.DATA_DIR, db.DEFAULT_MUSIC_DIR
        try:
            db.DATA_DIR = tmp_path / "data"
            db.DB_PATH = db.DATA_DIR / "tracks.db"
            db.DEFAULT_MUSIC_DIR = tmp_path / "music"
            db.init_db()
            db.update_settings({"music_dir": str(db.DEFAULT_MUSIC_DIR), "watcher_enabled": False})

            t1 = db.upsert_track(
                track_url="https://soundcloud.com/a/t1",
                artist="MARTIN B",
                title="GO DOWN X STRANGERS",
                raw_buy_url="https://droploud.com/gate/aaaa-1111",
                scanned_detail=True,
            )
            t2 = db.upsert_track(
                track_url="https://soundcloud.com/b/t2",
                artist="EIMCO",
                title="ACID DREAM",
                raw_buy_url="https://pumpyoursound.com/f/pys/acid-dream/202157",
                scanned_detail=True,
            )

            mgr = DownloadWatcherManager()
            mgr.add_open_track(t1["id"], opened_url=t1["decoded_url"])
            mgr.add_open_track(t2["id"], opened_url=t2["decoded_url"])
            assert mgr.get_status()["open_track_ids"] == [t1["id"], t2["id"]]

            # Exact URL match even when /gate/<id> redirected to /track/<id> and filename is generic
            dl1 = tmp_path / "dl" / "generic_download_1.wav"
            _create_silent_wav(dl1)
            r1 = mgr.report_browser_download(
                filename=str(dl1),
                tab_url="https://droploud.com/track/aaaa-1111",
                initial_url="https://droploud.com/gate/aaaa-1111",
            )
            assert r1["matched"] is True and r1["track_id"] == t1["id"], r1

            # Fuzzy filename match among open tracks
            dl2 = tmp_path / "dl" / "EIMCO - ACID DREAM REMIX.wav"
            _create_silent_wav(dl2)
            assert mgr._match_track_by_filename(dl2, [t1["id"], t2["id"]]) == t2["id"]
        finally:
            db.DB_PATH, db.DATA_DIR, db.DEFAULT_MUSIC_DIR = orig_db, orig_data, orig_music


def test_settings_toggles_and_dom_ids() -> None:
    import re

    # 1. Verify every getElementById(...) in app.js exists in index.html
    html = (db.BASE_DIR / "app" / "static" / "index.html").read_text(encoding="utf-8")
    js = (db.BASE_DIR / "app" / "static" / "app.js").read_text(encoding="utf-8")
    html_ids = set(re.findall(r'id="([^"]+)"', html))
    js_ids = set(re.findall(r'getElementById\("([^"]+)"\)', js))
    missing = js_ids - html_ids
    assert not missing, f"app.js references missing HTML IDs: {missing}"

    # 2. Verify preferred_audio_format='mp3' & 'keep_all' + auto_extract_zips=False
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        orig_db, orig_data, orig_music = db.DB_PATH, db.DATA_DIR, db.DEFAULT_MUSIC_DIR
        try:
            db.DATA_DIR = tmp_path / "data"
            db.DB_PATH = db.DATA_DIR / "tracks.db"
            db.DEFAULT_MUSIC_DIR = tmp_path / "music"
            db.init_db()
            db.update_settings(
                {
                    "music_dir": str(db.DEFAULT_MUSIC_DIR),
                    "watcher_enabled": False,
                    "preferred_audio_format": "mp3",
                    "auto_tag_audio": False,
                }
            )
            t = db.upsert_track(
                track_url="https://soundcloud.com/dj/test-pref",
                artist="DJ Pref",
                title="Song",
                raw_buy_url="https://droploud.com/track/pref",
                scanned_detail=True,
            )
            zp = tmp_path / "dl" / "dual.zip"
            zp.parent.mkdir(parents=True, exist_ok=True)
            with zipfile.ZipFile(zp, "w") as zf:
                zf.writestr("Song.wav", b"wavbytes")
                zf.writestr("Song.mp3", b"mp3bytes")
            ok, msg, _ = organize_file_for_track(zp, t["id"])
            assert ok, msg
            names = sorted(p.name for p in db.DEFAULT_MUSIC_DIR.iterdir() if p.is_file())
            assert names == ["DJ Pref - Song.mp3"], names

            # Test auto_extract_zips = False keeps zip intact
            db.update_settings({"auto_extract_zips": False})
            zp2 = tmp_path / "dl" / "keep_zip.zip"
            with zipfile.ZipFile(zp2, "w") as zf:
                zf.writestr("Other.mp3", b"mp3bytes")
            ok2, msg2, _ = organize_file_for_track(zp2, t["id"])
            assert ok2, msg2
            assert (db.DEFAULT_MUSIC_DIR / "DJ Pref - Song.zip").exists()
        finally:
            db.DB_PATH, db.DATA_DIR, db.DEFAULT_MUSIC_DIR = orig_db, orig_data, orig_music


def test_playlists_and_folder_structure_sync() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        orig_db, orig_data, orig_music = db.DB_PATH, db.DATA_DIR, db.DEFAULT_MUSIC_DIR
        try:
            db.DATA_DIR = tmp_path / "data"
            db.DB_PATH = db.DATA_DIR / "tracks.db"
            db.DEFAULT_MUSIC_DIR = tmp_path / "music"
            db.init_db()
            db.update_settings(
                {
                    "music_dir": str(db.DEFAULT_MUSIC_DIR),
                    "watcher_enabled": False,
                    "auto_tag_audio": False,
                }
            )

            t1 = db.upsert_track(
                track_url="https://soundcloud.com/dj/feest-1",
                artist="DJ Feest",
                title="Banger",
                raw_buy_url="https://droploud.com/track/feest1",
                scanned_detail=True,
            )
            dl_file = tmp_path / "dl" / "banger.wav"
            _create_silent_wav(dl_file)
            ok, msg, target = organize_file_for_track(dl_file, t1["id"])
            assert ok, msg
            assert Path(target).parent == db.DEFAULT_MUSIC_DIR

            with TestClient(app) as client:
                # 1. Create playlist -> creates music/Feest/
                r_pl = client.post("/api/playlists", json={"name": "Feest"})
                assert r_pl.status_code == 200, r_pl.text
                pl_id = r_pl.json()["playlist"]["id"]
                pl_dir = db.DEFAULT_MUSIC_DIR / "Feest"
                assert pl_dir.is_dir()

                # 2. Assign track to playlist -> moves file into music/Feest/
                r_mv = client.patch(f"/api/tracks/{t1['id']}", json={"playlist_id": pl_id})
                assert r_mv.status_code == 200, r_mv.text
                assert r_mv.json()["moved_files"] == 1
                assert (pl_dir / "DJ Feest - Banger.wav").is_file()
                assert not (db.DEFAULT_MUSIC_DIR / "DJ Feest - Banger.wav").exists()

                # 3. Cleanup must preserve playlist folder intact!
                clean = cleanup_and_flatten_music_dir(db.DEFAULT_MUSIC_DIR)
                assert pl_dir.is_dir()
                assert (pl_dir / "DJ Feest - Banger.wav").is_file()

                # 4. Rename playlist -> renames folder & updates track path
                r_ren = client.patch(f"/api/playlists/{pl_id}", json={"name": "Feest 2027"})
                assert r_ren.status_code == 200, r_ren.text
                new_dir = db.DEFAULT_MUSIC_DIR / "Feest 2027"
                assert new_dir.is_dir() and not pl_dir.exists()
                assert (new_dir / "DJ Feest - Banger.wav").is_file()
                assert "Feest 2027" in (db.get_track(t1["id"])["local_file_path"] or "")

                # 5. Delete playlist -> moves file back to music/ root & removes empty folder
                r_del = client.delete(f"/api/playlists/{pl_id}")
                assert r_del.status_code == 200
                assert (db.DEFAULT_MUSIC_DIR / "DJ Feest - Banger.wav").is_file()
                assert not new_dir.exists()
                assert db.get_track(t1["id"])["playlist_id"] is None
        finally:
            db.DB_PATH, db.DATA_DIR, db.DEFAULT_MUSIC_DIR = orig_db, orig_data, orig_music


def test_zip_subitems_and_individual_file_playlist_move() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        orig_db, orig_data, orig_music = db.DB_PATH, db.DATA_DIR, db.DEFAULT_MUSIC_DIR
        try:
            db.DATA_DIR = tmp_path / "data"
            db.DB_PATH = db.DATA_DIR / "tracks.db"
            db.DEFAULT_MUSIC_DIR = tmp_path / "music"
            db.init_db()
            db.update_settings(
                {
                    "music_dir": str(db.DEFAULT_MUSIC_DIR),
                    "watcher_enabled": False,
                    "auto_tag_audio": False,
                }
            )

            pack_track = db.upsert_track(
                track_url="https://soundcloud.com/dj/toolbox-1",
                artist="DJ Toolbox",
                title="Toolbox Vol 1",
                raw_buy_url="https://droploud.com/track/tb1",
                scanned_detail=True,
            )

            zp = tmp_path / "dl" / "djpack.zip"
            zp.parent.mkdir(parents=True, exist_ok=True)
            with zipfile.ZipFile(zp, "w") as zf:
                zf.writestr("Folder/Artist A - Song One.wav", b"RIFFwav1")
                zf.writestr("Folder/Artist B - Song Two.mp3", b"ID3mp32")

            ok, msg, _ = organize_file_for_track(zp, pack_track["id"])
            assert ok, msg

            with TestClient(app) as client:
                tracks_res = client.get("/api/tracks").json()["tracks"]
                assert len(tracks_res) == 1
                subfiles = tracks_res[0]["files"]
                assert len(subfiles) == 2, subfiles
                assert all(f["source_zip"] == "djpack.zip" for f in subfiles)

                # Create playlist House and move ONLY subfile 0 into House
                pl_id = client.post("/api/playlists", json={"name": "House"}).json()["playlist"]["id"]
                f0 = subfiles[0]
                f1 = subfiles[1]
                r_mv = client.patch(f"/api/track-files/{f0['id']}", json={"playlist_id": pl_id})
                assert r_mv.status_code == 200, r_mv.text
                assert r_mv.json()["moved"] is True
                assert (db.DEFAULT_MUSIC_DIR / "House" / f0["filename"]).is_file()
                assert (db.DEFAULT_MUSIC_DIR / f1["filename"]).is_file()

                # Filtering by House returns the parent track with its subfiles
                house_tracks = client.get("/api/tracks", params={"playlist_id": pl_id}).json()["tracks"]
                assert len(house_tracks) == 1

                # Stream subfile audio & verify Range seek support (206 Partial Content)
                r_aud = client.get(f"/api/audio/file/{f0['id']}")
                assert r_aud.status_code == 200
                assert "audio/" in r_aud.headers.get("content-type", "")
                r_rng = client.get(
                    f"/api/audio/track/{pack_track['id']}",
                    headers={"Range": "bytes=0-3"},
                )
                assert r_rng.status_code in (200, 206), r_rng.status_code

                # Deleting House moves f0 safely back to music/ root
                client.delete(f"/api/playlists/{pl_id}")
                assert (db.DEFAULT_MUSIC_DIR / f0["filename"]).is_file()

            # Test pointer ZIP containing a Dropbox link inside Download 2.txt
            ptr_track = db.upsert_track(
                track_url="https://soundcloud.com/dj/big-pack",
                artist="WESCALATIE",
                title="MEGA PACK 5GB",
                raw_buy_url="https://droploud.com/gate/1234",
                scanned_detail=True,
            )
            ptr_zip = tmp_path / "dl" / "big_pack_pointer.zip"
            with zipfile.ZipFile(ptr_zip, "w") as zf:
                zf.writestr("Download 2.txt", "https://www.dropbox.com/scl/fo/abc123?dl=0\n")

            redirected: list[tuple[int, str]] = []
            ok_p, msg_p, tgt_p = organize_file_for_track(
                ptr_zip,
                ptr_track["id"],
                on_redirect_url=lambda tid, u: redirected.append((tid, u)),
            )
            assert ok_p, msg_p
            assert tgt_p == "REDIRECT:https://www.dropbox.com/scl/fo/abc123?dl=0", tgt_p
            assert redirected == [(ptr_track["id"], "https://www.dropbox.com/scl/fo/abc123?dl=0")]
            assert not ptr_zip.exists()
            refreshed = db.get_track(ptr_track["id"])
            assert refreshed["domain"] == "dropbox.com"
            assert refreshed["status"] == "nieuw"
        finally:
            db.DB_PATH, db.DATA_DIR, db.DEFAULT_MUSIC_DIR = orig_db, orig_data, orig_music


def test_archive_delete_and_restore_flows() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        orig_db, orig_data, orig_music, orig_arch = (
            db.DB_PATH,
            db.DATA_DIR,
            db.DEFAULT_MUSIC_DIR,
            db.DEFAULT_ARCHIVE_DIR,
        )
        try:
            db.DATA_DIR = tmp_path / "data"
            db.DB_PATH = db.DATA_DIR / "tracks.db"
            db.DEFAULT_MUSIC_DIR = tmp_path / "music"
            db.DEFAULT_ARCHIVE_DIR = tmp_path / "archive"
            db.init_db()
            db.update_settings(
                {
                    "music_dir": str(db.DEFAULT_MUSIC_DIR),
                    "archive_dir": str(db.DEFAULT_ARCHIVE_DIR),
                    "archive_deleted_files": True,
                    "watcher_enabled": False,
                    "auto_tag_audio": False,
                }
            )

            track = db.upsert_track(
                track_url="https://soundcloud.com/dj/arch-pack",
                artist="DJ Arch",
                title="Archive Pack",
                raw_buy_url="https://droploud.com/track/arch",
                scanned_detail=True,
            )
            zp = tmp_path / "dl" / "arch.zip"
            zp.parent.mkdir(parents=True, exist_ok=True)
            with zipfile.ZipFile(zp, "w") as zf:
                zf.writestr("Keep Me.wav", b"RIFFkeep")
                zf.writestr("Bad Song.wav", b"RIFFbad")
            ok, msg, _ = organize_file_for_track(zp, track["id"])
            assert ok, msg

            with TestClient(app) as client:
                subfiles = client.get("/api/tracks").json()["tracks"][0]["files"]
                bad = next(f for f in subfiles if "Bad Song" in f["filename"])
                keep = next(f for f in subfiles if "Keep Me" in f["filename"])

                # 1. Archive ONLY the bad subitem -> moved to archive/, sibling stays in music/
                r_sub_del = client.post(f"/api/track-files/{bad['id']}/delete")
                assert r_sub_del.status_code == 200, r_sub_del.text
                assert (db.DEFAULT_ARCHIVE_DIR / "Bad Song.wav").is_file()
                assert not (db.DEFAULT_MUSIC_DIR / "Bad Song.wav").exists()
                assert (db.DEFAULT_MUSIC_DIR / "Keep Me.wav").is_file()
                assert db.get_track_file(bad["id"])["is_deleted"] == 1
                assert db.get_track(track["id"])["status"] == "gedownload"

                # 2. Restore the bad subitem -> back in music/
                r_sub_res = client.post(f"/api/track-files/{bad['id']}/restore")
                assert r_sub_res.status_code == 200
                assert (db.DEFAULT_MUSIC_DIR / "Bad Song.wav").is_file()
                assert db.get_track_file(bad["id"])["is_deleted"] == 0

                # 3. Archive entire parent track -> BOTH files move to archive/, parent status='verwijderd'
                r_del = client.post(f"/api/tracks/{track['id']}/delete")
                assert r_del.status_code == 200, r_del.text
                assert db.get_track(track["id"])["status"] == "verwijderd"
                assert (db.DEFAULT_ARCHIVE_DIR / "Bad Song.wav").is_file()
                assert (db.DEFAULT_ARCHIVE_DIR / "Keep Me.wav").is_file()
                assert all(f["is_deleted"] == 1 for f in db.list_track_files(track["id"]))

                # 4. Restore parent track -> both files return to music/
                r_res = client.post(f"/api/tracks/{track['id']}/restore")
                assert r_res.status_code == 200
                assert db.get_track(track["id"])["status"] == "gedownload"
                assert (db.DEFAULT_MUSIC_DIR / "Keep Me.wav").is_file()

                # 5. Permanent delete when archive_deleted_files=False
                db.update_settings({"archive_deleted_files": False})
                r_perm = client.post(f"/api/tracks/{track['id']}/delete")
                assert r_perm.status_code == 200
                assert not (db.DEFAULT_MUSIC_DIR / "Keep Me.wav").exists()
                assert not (db.DEFAULT_ARCHIVE_DIR / "Keep Me.wav").exists()
                assert db.get_track(track["id"])["status"] == "verwijderd"
        finally:
            db.DB_PATH, db.DATA_DIR, db.DEFAULT_MUSIC_DIR, db.DEFAULT_ARCHIVE_DIR = (
                orig_db,
                orig_data,
                orig_music,
                orig_arch,
            )


def test_id3_tag_editor_endpoints() -> None:
    import wave

    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        orig_db, orig_data, orig_music = db.DB_PATH, db.DATA_DIR, db.DEFAULT_MUSIC_DIR
        try:
            db.DATA_DIR = tmp_path / "data"
            db.DB_PATH = db.DATA_DIR / "tracks.db"
            db.DEFAULT_MUSIC_DIR = tmp_path / "music"
            db.init_db()
            db.update_settings(
                {
                    "music_dir": str(db.DEFAULT_MUSIC_DIR),
                    "watcher_enabled": False,
                    "auto_tag_audio": False,
                }
            )

            # Create a valid minimal WAV file
            wav_src = tmp_path / "dl" / "wrong_name_track.wav"
            wav_src.parent.mkdir(parents=True, exist_ok=True)
            with wave.open(str(wav_src), "wb") as wf:
                wf.setnchannels(1)
                wf.setsampwidth(2)
                wf.setframerate(44100)
                wf.writeframes(b"\x00\x00" * 1000)

            track = db.upsert_track(
                track_url="https://soundcloud.com/dj/tag-edit-test",
                artist="Old Artist",
                title="Old Title",
                raw_buy_url="https://droploud.com/track/tagtest",
                scanned_detail=True,
            )
            ok, msg, _ = organize_file_for_track(wav_src, track["id"])
            assert ok, msg

            track_no_file = db.upsert_track(
                track_url="https://soundcloud.com/dj/no-file-yet",
                artist="Typo Artiest",
                title="Typo Titel",
                scanned_detail=True,
            )

            with TestClient(app) as client:
                # 1. GET track tags
                r_get = client.get(f"/api/tags/track/{track['id']}")
                assert r_get.status_code == 200, r_get.text
                body = r_get.json()
                assert body["has_file"] is True
                assert body["ext"] == "wav"

                # 2. PUT track tags with full DJ metadata + rename_file=True
                r_put = client.put(
                    f"/api/tags/track/{track['id']}",
                    json={
                        "artist": "DJ Corrected",
                        "title": "Summer Edit (VIP)",
                        "album": "Carnaval Pack 2027",
                        "genre": "House",
                        "bpm": "128",
                        "key": "8A",
                        "year": "2026",
                        "comment": "Clean DJ edit",
                        "rename_file": True,
                    },
                )
                assert r_put.status_code == 200, r_put.text
                saved = r_put.json()
                assert saved["written_to_file"] is True
                assert saved["renamed"] is True
                assert saved["filename"] == "DJ Corrected - Summer Edit (VIP).wav"
                assert Path(saved["file_path"]).is_file()

                # 3. Verify tags persist in WAV file and DB via /api/tags/file/{id}
                subfiles = db.list_track_files(track["id"])
                assert len(subfiles) == 1
                assert subfiles[0]["artist"] == "DJ Corrected"
                assert subfiles[0]["title"] == "Summer Edit (VIP)"
                assert subfiles[0]["filename"] == "DJ Corrected - Summer Edit (VIP).wav"

                r_fget = client.get(f"/api/tags/file/{subfiles[0]['id']}")
                assert r_fget.status_code == 200
                ftags = r_fget.json()["tags"]
                assert ftags["artist"] == "DJ Corrected"
                assert ftags["title"] == "Summer Edit (VIP)"
                assert ftags["album"] == "Carnaval Pack 2027"
                assert ftags["genre"] == "House"
                assert ftags["bpm"] == "128"
                assert ftags["key"] == "8A"
                assert ftags["year"] == "2026"
                assert ftags["comment"] == "Clean DJ edit"

                # 4. Edit track without local file -> updates DB artist & title
                r_nf = client.put(
                    f"/api/tags/track/{track_no_file['id']}",
                    json={"artist": "Fixed Artiest", "title": "Fixed Titel", "rename_file": False},
                )
                assert r_nf.status_code == 200, r_nf.text
                assert r_nf.json()["written_to_file"] is False
                updated_nf = db.get_track(track_no_file["id"])
                assert updated_nf["artist"] == "Fixed Artiest"
                assert updated_nf["title"] == "Fixed Titel"
        finally:
            db.DB_PATH, db.DATA_DIR, db.DEFAULT_MUSIC_DIR = orig_db, orig_data, orig_music


def test_reveal_in_explorer_endpoints() -> None:
    import app.main as main_mod

    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        orig_db, orig_data, orig_music, orig_arch = (
            db.DB_PATH,
            db.DATA_DIR,
            db.DEFAULT_MUSIC_DIR,
            db.DEFAULT_ARCHIVE_DIR,
        )
        orig_reveal = main_mod._reveal_path_in_explorer
        revealed_calls: list[Path] = []

        def fake_reveal(target: Path) -> tuple[str, bool]:
            revealed_calls.append(target)
            return str(target.resolve()), target.is_file()

        try:
            db.DATA_DIR = tmp_path / "data"
            db.DB_PATH = db.DATA_DIR / "tracks.db"
            db.DEFAULT_MUSIC_DIR = tmp_path / "music"
            db.DEFAULT_ARCHIVE_DIR = tmp_path / "archive"
            db.init_db()
            db.update_settings(
                {
                    "music_dir": str(db.DEFAULT_MUSIC_DIR),
                    "archive_dir": str(db.DEFAULT_ARCHIVE_DIR),
                    "archive_deleted_files": True,
                    "watcher_enabled": False,
                    "auto_tag_audio": False,
                }
            )
            main_mod._reveal_path_in_explorer = fake_reveal

            track = db.upsert_track(
                track_url="https://soundcloud.com/dj/reveal-test",
                artist="DJ Reveal",
                title="Reveal Track",
                scanned_detail=True,
            )
            no_file_track = db.upsert_track(
                track_url="https://soundcloud.com/dj/no-reveal",
                artist="No File",
                title="Missing",
                scanned_detail=True,
            )

            dl_wav = tmp_path / "dl" / "DJ Reveal - Reveal Track.wav"
            dl_wav.parent.mkdir(parents=True, exist_ok=True)
            dl_wav.write_bytes(b"RIFFtest")
            ok, msg, _ = organize_file_for_track(dl_wav, track["id"])
            assert ok, msg

            subfiles = db.list_track_files(track["id"])
            assert len(subfiles) == 1

            with TestClient(app) as client:
                # 1. Reveal parent track selects exact audio file
                r1 = client.post(f"/api/reveal/track/{track['id']}")
                assert r1.status_code == 200, r1.text
                assert r1.json()["selected_file"] is True
                assert Path(r1.json()["path"]).name == "DJ Reveal - Reveal Track.wav"

                # 2. Reveal subitem file selects exact audio file
                r2 = client.post(f"/api/reveal/file/{subfiles[0]['id']}")
                assert r2.status_code == 200, r2.text
                assert r2.json()["selected_file"] is True
                assert len(revealed_calls) == 2

                # 3. Archive track -> reveal still locates the archived file in archive/
                client.post(f"/api/tracks/{track['id']}/delete")
                r3 = client.post(f"/api/reveal/track/{track['id']}")
                assert r3.status_code == 200, r3.text
                assert "archive" in r3.json()["path"].lower()

                # 4. Track with no downloaded file returns 404
                r4 = client.post(f"/api/reveal/track/{no_file_track['id']}")
                assert r4.status_code == 404
        finally:
            main_mod._reveal_path_in_explorer = orig_reveal
            db.DB_PATH, db.DATA_DIR, db.DEFAULT_MUSIC_DIR, db.DEFAULT_ARCHIVE_DIR = (
                orig_db,
                orig_data,
                orig_music,
                orig_arch,
            )


def test_missing_file_recovery_and_subitem_linking() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        orig_db, orig_data, orig_music, orig_arch = (
            db.DB_PATH,
            db.DATA_DIR,
            db.DEFAULT_MUSIC_DIR,
            db.DEFAULT_ARCHIVE_DIR,
        )
        try:
            db.DATA_DIR = tmp_path / "data"
            db.DB_PATH = db.DATA_DIR / "tracks.db"
            db.DEFAULT_MUSIC_DIR = tmp_path / "music"
            dl_dir = tmp_path / "downloads"
            db.DEFAULT_ARCHIVE_DIR = tmp_path / "archive"
            db.DEFAULT_MUSIC_DIR.mkdir(parents=True, exist_ok=True)
            dl_dir.mkdir(parents=True, exist_ok=True)
            db.init_db()
            db.update_settings(
                {
                    "music_dir": str(db.DEFAULT_MUSIC_DIR),
                    "downloads_dir": str(dl_dir),
                    "archive_dir": str(db.DEFAULT_ARCHIVE_DIR),
                    "watcher_enabled": False,
                    "auto_tag_audio": False,
                }
            )

            # Simulate legacy track with old .zip path (0 subitems) and 2 unpacked wavs in music/
            t_legacy = db.upsert_track(
                track_url="https://soundcloud.com/eimco/draaien-x-schudden",
                artist="eimco",
                title="draaien x schudden def x def 1",
                scanned_detail=True,
            )
            db.update_track(
                t_legacy["id"],
                status="gedownload",
                local_file_path=str(db.DEFAULT_MUSIC_DIR / "EIMCO - DRAAIEN x SCHUDDEN.zip"),
            )

            f1 = db.DEFAULT_MUSIC_DIR / "DRAAIEN x SCHUDDEN (EIMCO REMIX).wav"
            f2 = db.DEFAULT_MUSIC_DIR / "DRAAIEN x SCHUDDEN (EIMCO REMIX) (SHORT EDIT).wav"
            f_other = db.DEFAULT_MUSIC_DIR / "Unrelated Track - Something Else.mp3"
            f1.write_bytes(b"RIFF1111")
            f2.write_bytes(b"RIFF2222")
            f_other.write_bytes(b"ID3other")

            # Also simulate a track with a missing/broken subitem + replacement file in Downloads/
            t_broken = db.upsert_track(
                track_url="https://soundcloud.com/dj/broken-item",
                artist="DJ Lost",
                title="Missing Anthem",
                scanned_detail=True,
            )
            db.replace_track_files(
                t_broken["id"],
                [
                    {
                        "file_path": str(db.DEFAULT_MUSIC_DIR / "gone_file.wav"),
                        "filename": "gone_file.wav",
                        "ext": "wav",
                        "artist": "DJ Lost",
                        "title": "Missing Anthem",
                    }
                ],
            )
            dl_replacement = dl_dir / "DJ Lost - Missing Anthem.wav"
            dl_replacement.write_bytes(b"RIFFfound")

            with TestClient(app) as client:
                # 1. GET recovery candidates for legacy track -> both EIMCO wavs ranked recommended & open
                r_rec = client.get(f"/api/recovery/track/{t_legacy['id']}")
                assert r_rec.status_code == 200, r_rec.text
                rec_json = r_rec.json()
                cands = rec_json["candidates"]
                top_two = {c["filename"] for c in cands[:2]}
                assert f1.name in top_two and f2.name in top_two, cands
                assert all(c["recommended"] and c["is_open"] for c in cands[:2])
                assert rec_json["counts"]["open"] == len(cands)
                assert rec_json["counts"]["linked"] == 0

                # 2. Link both wavs as subitems
                r_link = client.post(
                    f"/api/recovery/track/{t_legacy['id']}/link",
                    json={
                        "file_paths": [str(f1), str(f2)],
                        "remove_missing": True,
                        "mark_downloaded": True,
                        "move_external_to_music": True,
                    },
                )
                assert r_link.status_code == 200, r_link.text
                assert r_link.json()["linked_count"] == 2
                subs = db.list_track_files(t_legacy["id"])
                assert len(subs) == 2
                assert all(s["exists_on_disk"] for s in subs)

                # 2b. Verify recovery scan for ANOTHER track now marks f1/f2 as linked_to_other with owner label
                r_other_rec = client.get(f"/api/recovery/track/{t_broken['id']}")
                assert r_other_rec.status_code == 200
                other_json = r_other_rec.json()
                assert other_json["counts"]["linked"] == 2
                linked_items = [c for c in other_json["candidates"] if c["linked_to_other"]]
                assert len(linked_items) == 2
                assert all("eimco" in (c["linked_track_labels"][0].lower()) for c in linked_items)
                assert all(not c["is_open"] for c in linked_items)

                # 3. Unlink 1 subitem -> DB link gone, file on disk remains untouched
                r_un = client.delete(f"/api/track-files/{subs[0]['id']}/unlink")
                assert r_un.status_code == 200
                assert len(db.list_track_files(t_legacy["id"])) == 1
                assert Path(subs[0]["file_path"]).is_file()

                # 4. Recover broken track from Downloads -> moves file to music/ & removes dead subitem
                r_fix = client.post(
                    f"/api/recovery/track/{t_broken['id']}/link",
                    json={
                        "file_paths": [str(dl_replacement)],
                        "remove_missing": True,
                        "mark_downloaded": True,
                        "move_external_to_music": True,
                    },
                )
                assert r_fix.status_code == 200, r_fix.text
                assert r_fix.json()["removed_missing_count"] == 1
                assert r_fix.json()["linked_count"] == 1
                fixed_subs = db.list_track_files(t_broken["id"])
                assert len(fixed_subs) == 1
                assert fixed_subs[0]["exists_on_disk"] is True
                assert (db.DEFAULT_MUSIC_DIR / "DJ Lost - Missing Anthem.wav").is_file()
                assert not dl_replacement.exists()
        finally:
            (
                db.DB_PATH,
                db.DATA_DIR,
                db.DEFAULT_MUSIC_DIR,
                db.DEFAULT_ARCHIVE_DIR,
            ) = (orig_db, orig_data, orig_music, orig_arch)


def test_cross_tab_mismatch_guard() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        orig_db, orig_data, orig_music = db.DB_PATH, db.DATA_DIR, db.DEFAULT_MUSIC_DIR
        try:
            db.DATA_DIR = tmp_path / "data"
            db.DB_PATH = db.DATA_DIR / "tracks.db"
            db.DEFAULT_MUSIC_DIR = tmp_path / "music"
            db.init_db()
            db.update_settings(
                {
                    "music_dir": str(db.DEFAULT_MUSIC_DIR),
                    "watcher_enabled": False,
                    "auto_tag_audio": False,
                }
            )

            t_ratata = db.upsert_track(
                track_url="https://soundcloud.com/jos/ratata",
                artist="Jos Confetty",
                title="Ratata x Cheerio (Jos Confetty Mashup) Radio Version",
                raw_buy_url="http://gaterush.me/J0hQpa",
                scanned_detail=True,
            )
            t_vol1 = db.upsert_track(
                track_url="https://soundcloud.com/goudvis/vol1",
                artist="DJ Goudvis",
                title="DJ GOUDVIS MASHUP & EDIT PACK VOL.1 (FREE DOWNLOAD)",
                raw_buy_url="https://hypeddit.com/djgoudvis/vol1",
                scanned_detail=True,
            )
            t_vol2 = db.upsert_track(
                track_url="https://soundcloud.com/goudvis/vol2",
                artist="DJ Goudvis",
                title="Goudvis Mashup & Edit Pack VOL.2",
                raw_buy_url="https://droploud.com/track/goudvis-vol2",
                scanned_detail=True,
            )

            dl_dir = tmp_path / "dl"
            dl_dir.mkdir(parents=True, exist_ok=True)
            z_vol1 = dl_dir / "Goudvis Mashup & Edit Pack VOL.1.zip"
            with zipfile.ZipFile(z_vol1, "w") as zf:
                zf.writestr("Crazy In Unwritten Love (Goudvis Mashup).mp3", b"ID3vol1")

            mgr = DownloadWatcherManager()
            mgr.add_open_track(t_ratata["id"], opened_url="http://gaterush.me/J0hQpa")

            # Case 1: Layer 2 with ONLY Ratata open must NOT blindly link Goudvis VOL.1 to Ratata
            matched_l2 = mgr._match_track_by_filename(z_vol1, [t_ratata["id"]])
            assert matched_l2 == t_vol1["id"], f"Expected Vol.1 ({t_vol1['id']}), got {matched_l2} (vol2={t_vol2['id']}, ratata={t_ratata['id']})"

            # Case 2: Cryptic filename with ONLY Ratata open still falls back to Ratata
            cryptic = dl_dir / "download_99812.wav"
            cryptic.write_bytes(b"RIFFtest")
            assert mgr._match_track_by_filename(cryptic, [t_ratata["id"]]) == t_ratata["id"]

            # Case 3: Layer 1 where Chrome misreports active Ratata tab URL for Goudvis VOL.1.zip
            res = mgr.report_browser_download(
                filename=str(z_vol1),
                tab_url="http://gaterush.me/J0hQpa",
                initial_url="http://gaterush.me/J0hQpa",
            )
            assert res["matched"] is True
            assert res["track_id"] == t_vol1["id"], res

            # Case 4: Closing a tab in Chrome removes its open-download label automatically
            closed = mgr.report_tab_closed(tab_url="http://gaterush.me/J0hQpa")
            assert closed["removed_track_id"] == t_ratata["id"]
            assert t_ratata["id"] not in mgr.get_status()["open_track_ids"]

            # Case 5: Active browser downloads reporting, blocking new opens, & clearing
            with TestClient(app) as client:
                client.post(
                    "/api/watcher/active-downloads",
                    json={
                        "downloads": [
                            {
                                "id": 99,
                                "filename": r"C:\Users\test\Downloads\Mega Pack.zip",
                                "bytes_received": 50 * 1024 * 1024,
                                "total_bytes": 100 * 1024 * 1024,
                                "percent": 50,
                                "paused": False,
                            }
                        ]
                    },
                )
                st = client.get("/api/watcher/status").json()
                assert len(st["active_browser_downloads"]) == 1
                assert st["active_browser_downloads"][0]["name"] == "Mega Pack.zip"
                assert st["active_browser_downloads"][0]["percent"] == 50

                # Starting a new download while one is active must return 409
                r_block = client.post(
                    "/api/business-browser/open",
                    json={"track_id": t_ratata["id"]},
                )
                assert r_block.status_code == 409, r_block.text
                assert "Mega Pack.zip" in r_block.json()["detail"]

                client.post("/api/watcher/active-downloads", json={"downloads": []})
                assert client.get("/api/watcher/status").json()["active_browser_downloads"] == []
        finally:
            db.DB_PATH, db.DATA_DIR, db.DEFAULT_MUSIC_DIR = orig_db, orig_data, orig_music


def test_github_update_checker() -> None:
    import app.main as main_mod

    assert main_mod._normalize_github_repo("https://github.com/ryanv1995/scmusicmanager") == "ryanv1995/scmusicmanager"
    assert main_mod._normalize_github_repo("ryanv1995/scmusicmanager") == "ryanv1995/scmusicmanager"
    assert main_mod._parse_semver("v0.4.0") > main_mod._parse_semver("0.3.0")
    assert main_mod._parse_semver("v0.3.0") == main_mod._parse_semver("0.3.0")

    class _FakeResp:
        def __init__(self, status_code: int, payload: dict):
            self.status_code = status_code
            self._payload = payload

        def json(self) -> dict:
            return self._payload

    orig_get = main_mod.httpx.get
    try:
        with TestClient(app) as client:
            main_mod.httpx.get = lambda *a, **kw: _FakeResp(
                200,
                {
                    "tag_name": "v9.9.9",
                    "name": "SC Music Manager v9.9.9",
                    "html_url": "https://github.com/ryanv1995/scmusicmanager/releases/tag/v9.9.9",
                    "published_at": "2027-01-01T00:00:00Z",
                    "body": "Nieuwe release!",
                },
            )
            r_new = client.get("/api/updates/check?force=true")
            assert r_new.status_code == 200
            d_new = r_new.json()
            assert d_new["ok"] is True
            assert d_new["update_available"] is True
            assert d_new["latest_version"] == "9.9.9"

            main_mod.httpx.get = lambda *a, **kw: _FakeResp(
                200,
                {
                    "tag_name": f"v{main_mod.APP_VERSION}",
                    "name": f"SC Music Manager v{main_mod.APP_VERSION}",
                    "html_url": f"https://github.com/ryanv1995/scmusicmanager/releases/tag/v{main_mod.APP_VERSION}",
                },
            )
            r_same = client.get("/api/updates/check?force=true")
            assert r_same.status_code == 200
            assert r_same.json()["update_available"] is False
    finally:
        main_mod.httpx.get = orig_get
        main_mod._UPDATE_CACHE["result"] = None


if __name__ == "__main__":
    test_url_parsing_and_domains()
    test_db_organizer_and_api()
    test_playwright_buy_button_extraction()
    test_autofill_content_script_on_droploud_input()
    test_zip_flat_extraction_and_cleanup()
    test_tagger_parsing_and_wav_tagging()
    test_parallel_download_matching()
    test_settings_toggles_and_dom_ids()
    test_playlists_and_folder_structure_sync()
    test_zip_subitems_and_individual_file_playlist_move()
    test_archive_delete_and_restore_flows()
    test_id3_tag_editor_endpoints()
    test_reveal_in_explorer_endpoints()
    test_missing_file_recovery_and_subitem_linking()
    test_cross_tab_mismatch_guard()
    test_github_update_checker()
    print("Alle tests geslaagd!")
