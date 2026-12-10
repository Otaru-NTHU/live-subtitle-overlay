"""Hub / protocol tests through the real FastAPI app with mock engines."""

import json
import wave

import pytest
from fastapi.testclient import TestClient

from core.app import Runtime
from core.config import Config
from core.hub.server import create_app


@pytest.fixture
def client(tmp_path):
    # Short silent WAV, fed as fast as possible: drives MockASR through the script.
    wav = tmp_path / "silence.wav"
    with wave.open(str(wav), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(bytes(16000 * 2 * 3))
    config = Config(user_dir=tmp_path / "user")
    runtime = Runtime(config, mock=True, audio_file=None, store_path=tmp_path / "s.db")
    app = create_app(runtime)
    with TestClient(app) as c:
        c.runtime = runtime
        yield c


def recv_until(ws, type_, limit=50):
    for _ in range(limit):
        msg = json.loads(ws.receive_text())
        if msg["type"] == type_:
            return msg
    raise AssertionError(f"no {type_} message")


def test_health(client):
    r = client.get("/api/health")
    assert r.status_code == 200 and r.json()["ok"]


def test_overlay_greeting_and_segments(client):
    with client.websocket_connect("/ws/overlay") as ws:
        hello = json.loads(ws.receive_text())
        assert hello == {"type": "hello", "v": 1, "role": "overlay", "session_id": client.runtime.session_id}
        assert recv_until(ws, "state")["state"]["projection_lang"] == "en"
        assert "position" in recv_until(ws, "style")["style"]
        assert recv_until(ws, "snapshot")["lines"] == []
        seg = recv_until(ws, "segment", limit=200)
        assert seg["line"]["lang"] == "en" and seg["line"]["text"]
        assert "src_text" not in seg["line"]  # projection shows translation only


def test_control_commands_change_state(client):
    with client.websocket_connect("/ws/control") as ws:
        recv_until(ws, "snapshot")
        ws.send_text(json.dumps({"type": "set_projection_lang", "lang": "ja"}))
        assert recv_until(ws, "state")["state"]["projection_lang"] == "ja"
        ws.send_text(json.dumps({"type": "toggle_paused"}))
        assert recv_until(ws, "state", limit=200)["state"]["paused"] is True
        ws.send_text(json.dumps({"type": "font_step", "delta": 1}))
        style = recv_until(ws, "style", limit=200)
        assert style["style"]["text"]["font_size_px"] == 52
        ws.send_text(json.dumps({"type": "bogus"}))
        assert recv_until(ws, "error", limit=200)


def test_style_saved_to_user_config(client, tmp_path):
    with client.websocket_connect("/ws/control") as ws:
        recv_until(ws, "snapshot")
        ws.send_text(json.dumps({"type": "update_style", "patch": {"text": {"color": "#ffff00"}}}))
        recv_until(ws, "style", limit=200)
        ws.send_text(json.dumps({"type": "update_style", "patch": {"text": {"font_size_px": 5}}}))
        assert recv_until(ws, "error", limit=200)  # out of range is rejected
        ws.send_text(json.dumps({"type": "save_style"}))
        ws.send_text(json.dumps({"type": "toggle_visible"}))
        recv_until(ws, "state", limit=200)
    saved = json.loads((tmp_path / "user" / "config.json").read_text(encoding="utf-8"))
    assert saved["profiles"]["default"]["text"]["color"] == "#ffff00"


def test_overlay_cannot_edit_outside_edit_mode(client):
    with client.websocket_connect("/ws/overlay") as ws:
        recv_until(ws, "snapshot")
        ws.send_text(json.dumps({"type": "update_style", "patch": {"position": {"width_pct": 50}}}))
        assert recv_until(ws, "error", limit=200)


def test_audience_language_joins_fan_out(client):
    rt = client.runtime
    with client.websocket_connect("/ws/audience") as ws:
        json.loads(ws.receive_text())  # hello
        ws.send_text(json.dumps({"type": "set_lang", "lang": "ja"}))
        recv_until(ws, "snapshot")
        assert "ja" in rt.pipeline.target_langs
        line = recv_until(ws, "segment", limit=200)["line"]
        assert line["lang"] == "ja" and "src_text" in line
    assert "ja" not in rt.pipeline.target_langs


def test_store_is_append_only(client):
    with client.websocket_connect("/ws/control") as ws:
        for _ in range(30):
            msg = recv_until(ws, "segment", limit=200)
            if msg["segment"]["status"] == "final":
                break
    rows = client.runtime.store.query(
        "SELECT seg_id, rev, status FROM segment_revisions WHERE seg_id=1 ORDER BY row_id"
    )
    revs = [r["rev"] for r in rows]
    assert revs == list(range(1, len(revs) + 1))
    assert rows[-1]["status"] == "final"


def test_api_key_goes_to_keychain_and_is_never_echoed(client, monkeypatch):
    from core import secrets as secret_store

    stored = {}
    monkeypatch.setattr(secret_store, "set_key", lambda engine, value: stored.__setitem__(engine, value))
    fake = "fake-test-value-0001:fx"
    with client.websocket_connect("/ws/control") as ws:
        recv_until(ws, "snapshot")
        ws.send_text(json.dumps({"type": "set_api_key", "engine": "deepl", "key": fake}))
        for _ in range(20):
            raw = ws.receive_text()
            assert fake not in raw
            if json.loads(raw)["type"] == "state":
                break
        # Rejected value (too short) must not appear in the error either.
        ws.send_text(json.dumps({"type": "set_api_key", "engine": "deepl", "key": "short1"}))
        err = recv_until(ws, "error")
        assert "short1" not in err["message"]
    assert stored == {"deepl": fake}
