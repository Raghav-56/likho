from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from likho import api, cli
from likho.api import create_app
from likho.config import Config, RunRequest
from likho.roman import romanize, spell
from likho.store import Store, validate_choices
from likho.worker import Worker
from tests.test_core import sample, upload


@pytest.fixture
def config(tmp_path):
    return Config(directory=tmp_path, fake=True, poll_seconds=0.02)


@pytest.mark.parametrize("hindi, typed", [
    ("मेरा ऑनलाइन बैंकिंग पासवर्ड भूल गई।", "mera online banking password bhul gai."),
    ("मेन मेन्यू से फॉर्मेट पर क्लिक करें", "men menyoo se format par click karen"),
    ("व्हाट्सएप में meeting का link भेजो, १० बजे", "whatsapp mein meeting ka link bhejo, 10 baje"),
    ("Already in English. 50% off!", "Already in English. 50% off!"),
])
def test_hinglish_is_spelled_the_way_people_type(hindi, typed):
    assert romanize(hindi) == typed


@pytest.mark.parametrize("word", ["ऑटोमैटिकली", "क़िला", "ऋतु", "दुःख", "ँ", "्", "ॐ", "अन्य", "क्ष"])
def test_rule_spelling_never_leaves_hindi_letters(word):
    assert spell(word).isascii()
    assert romanize(word).isascii()


def test_changing_only_the_script_reuses_the_saved_recognition(config):
    store = Store(config)
    worker = Worker(store)
    note_id, _, first = upload(store, sample(30), engine="fake", language="hi", quality="quick")
    assert worker.tick()
    store.edit(note_id, first, "My own words")

    def rerun(**options):
        return store.rerun(note_id, validate_choices(config, store.defaults(), RunRequest(
            engine="fake", language="hi", quality="quick", **options)))

    roman = store.run(rerun(script="roman"))
    assert roman["status"] == "done" and roman["script"] == "roman" and "parikshan" in roman["text"]
    assert roman["edited_text"] is None and roman["segments"] and not worker.tick()
    back = store.run(rerun(script="devanagari"))
    assert back["status"] == "done" and "परीक्षण" in back["text"]
    assert store.run(first)["edited_text"] == "My own words"
    # Asking again for the same choices still means a fresh recognition.
    assert store.run(rerun(script="devanagari"))["status"] == "queued"
    worker.close()


def test_failed_spelling_keeps_the_hindi_transcript(config, monkeypatch):
    def broken(text):
        raise OSError("missing list")

    monkeypatch.setattr("likho.audio.romanize", broken)
    store = Store(config)
    worker = Worker(store)
    _, _, run_id = upload(store, sample(), engine="fake", language="hinglish", quality="quick", script="roman")
    assert worker.tick()
    run = store.run(run_id)
    assert run["status"] == "done" and run["script"] == "devanagari" and run["requested_script"] == "roman"
    worker.close()


def test_web_app_files_and_short_list(config, tmp_path, monkeypatch):
    web = tmp_path / "web"
    (web / "assets").mkdir(parents=True)
    (web / "index.html").write_text("<title>Likho</title>")
    (web / "sw.js").write_text("//")
    (web / "manifest.webmanifest").write_text("{}")
    (web / "assets/app.js").write_text("//")
    (tmp_path / "secret").write_text("no")
    monkeypatch.setattr(api, "WEB", web.resolve())
    store = Store(config)
    upload(store, sample(30), engine="fake", language="hi", quality="quick")
    worker = Worker(store)
    assert worker.tick()
    with TestClient(create_app(config)) as client:
        for path in ("/", "/n/abc", "/settings"):
            page = client.get(path)
            assert "Likho" in page.text and page.headers["cache-control"] == "no-cache"
            assert "default-src 'self'" in page.headers["content-security-policy"]
        assert "immutable" in client.get("/assets/app.js").headers["cache-control"]
        assert client.get("/sw.js").headers["cache-control"] == "no-cache"
        assert client.get("/manifest.webmanifest").headers["content-type"] == "application/manifest+json"
        assert client.get("/assets/missing.js").status_code == 404
        assert client.get("/api/missing").status_code == 401
        assert "no" != client.get("/%2e%2e/secret").text
        shared = client.post("/share", files={"files": ("a.wav", b"x")}, follow_redirects=False)
        assert shared.status_code == 303 and shared.headers["location"] == "/send?share=missed"
        token = {"Authorization": f"Bearer {config.token()}"}
        assert client.get("/api/missing", headers=token).status_code == 404
        [note] = client.get("/api/notes?view=summary", headers=token).json()["items"]
        assert note["transcripts"][0]["segments"] == [] and note["transcripts"][0]["text"]
        cli.print_queue(client.get("/api/queue", headers=token).json())
    worker.close()


def test_cli_takes_urgency():
    assert cli.parser().parse_args(["send", "a.ogg", "--urgency", "day", "--quality", "best"]).urgency == "day"


@pytest.mark.parametrize("heard, expected", [
    (["en", "en", "en"], "en"), (["en", "hi", "en"], "en"), (["en", "hi"], "hi"), (["hi"], "hi"),
    ([None, None], "auto"),
])
def test_unset_language_is_decided_from_the_opening(config, tmp_path, heard, expected):
    from likho.audio import decode
    from likho.recognition import EngineError, Result

    source = tmp_path / "source.wav"
    source.write_bytes(sample(24 * len(heard)))
    audio = decode(source, tmp_path / "audio.wav", 10_800)
    worker = Worker(Store(config))
    answers = iter(heard)
    worker.detector.transcribe = lambda samples, job, model: Result(next(answers))
    assert worker._language(audio, {"id": "x", "language": "auto"}) == expected

    def broken(samples, job, model):
        raise EngineError("stopped")

    worker.detector.transcribe = broken
    assert worker._language(audio, {"id": "x", "language": "auto"}) == "auto"
    worker.close()
