"""Read-only source audit probes. Passing assertions reproduce current defects.

All external effects use test-owned loopback fixtures and temporary BATLLM_HOME.
No production source is modified, and no real Ollama operation is performed.
"""

# Fixture imports are intentional; pytest injects names into probe parameters.
# ruff: noqa: F401,F811

from copy import deepcopy
import json
from types import MethodType, SimpleNamespace

import pytest
import yaml
import modelito

from configs.app_config import config
from game.ollama_connector import LLMRequestError, OllamaConnector
from llm import service
from tests.test_modelito_download_candidate import (
    _wire, _panel, editor,
)
from tests.test_adversarial_audit import wire_server
from tests.test_gameplay_deterministic import _build_board, _complete_scheduled_turn
from tests.test_typed_modelito_integration import _completed, _desktop_config


def _load_editor(editor, path):
    def panel():
        return SimpleNamespace(load_from_config=lambda cfg: None)
    app = SimpleNamespace(
        cfg_path=SimpleNamespace(text=str(path)),
        llm_panel=panel(), raw_panel=panel(), other_panel=panel(),
        snap_panel=SimpleNamespace(refresh=lambda: None),
        status=SimpleNamespace(text=""),
    )
    for name in ("_ensure_config_file", "_read_cfg", "_mgr", "_update_ollama_from_cfg", "load_config"):
        setattr(app, name, MethodType(getattr(editor.BatLLMConfigApp, name), app))
    app.load_config()
    assert app.status.text.startswith("Loaded ")
    return app


def test_loaded_fractional_port_reaches_real_candidate_download(editor, monkeypatch, tmp_path):
    """The actual Load -> Remote Models -> Pull route silently truncates a port."""
    monkeypatch.setenv("BATLLM_DOWNLOAD_BACKEND", "modelito")
    monkeypatch.setattr(service, "_management_client", lambda **kw: pytest.fail("legacy SDK fallback"))
    monkeypatch.setattr(editor.Clock, "schedule_once", lambda cb, *args: cb(0))
    confirmations, workers, errors = [], [], []
    monkeypatch.setattr(editor, "show_confirmation_dialog", lambda title, message, confirmed:
                        confirmations.append((message, confirmed)))
    monkeypatch.setattr(editor, "info_popup", lambda *args: errors.append(args))
    monkeypatch.setattr(editor, "threading", SimpleNamespace(Thread=lambda *, target, **kw:
                        SimpleNamespace(start=lambda: workers.append(target))))
    with _wire() as peer:
        raw_port = peer.port + 0.5
        path = tmp_path / "fractional-config.yaml"
        path.write_text(yaml.safe_dump({"llm": {"url": peer.url, "port": raw_port}}))
        before = path.read_bytes()
        app = _load_editor(editor, path)
        with pytest.raises(ValueError):
            app.ollama.readiness_target()
        panel = _panel(editor, peer)
        panel.pull_fn = MethodType(editor.BatLLMConfigApp._pull_model, app)
        panel.prepare_download_fn = MethodType(editor.BatLLMConfigApp._prepare_download, app)
        panel.pull()
        assert len(confirmations) == 1
        assert f"{peer.url}:{peer.port}" in confirmations[0][0]
        confirmations[0][1]()
        assert len(workers) == 1
        workers[0]()
        assert peer.requests == [
            ("POST", "/api/pull", {"model": "tiny", "stream": True}),
            ("GET", "/api/tags", None),
        ]
        assert "Done:" in panel.output.text
        assert not errors and path.read_bytes() == before
        print(json.dumps({"probe": "editor_fractional_download_port", "raw_port": raw_port,
                          "confirmation": confirmations[0][0], "requests": peer.requests,
                          "readiness_rejects_raw": True, "download_reported_complete": True}))


@pytest.mark.parametrize("raw_port", [False, 0, "11434"])
def test_loaded_invalid_port_accepts_candidate_download_target(editor, monkeypatch, tmp_path, raw_port):
    """No request is sent; contrast the two candidate preflights after real Load."""
    monkeypatch.setenv("BATLLM_DOWNLOAD_BACKEND", "modelito")
    path = tmp_path / "invalid-config.yaml"
    path.write_text(yaml.safe_dump({"llm": {"url": "http://127.0.0.1", "port": raw_port}}))
    app = _load_editor(editor, path)
    with pytest.raises(ValueError):
        app.ollama.readiness_target()
    target = app.ollama.prepare_download()
    assert target.endpoint == "http://127.0.0.1:11434"
    print(json.dumps({"probe": "editor_invalid_download_port", "raw_port": raw_port,
                      "candidate_download_target": target.endpoint, "readiness_rejects_raw": True}))


@pytest.mark.parametrize("raw_url", [
    "http://127.0.0.1:/proxy",
    "http://127.0.0.1/pro\nxy",
])
def test_typed_desktop_normalises_endpoint_rejected_by_upstream(wire_server, raw_url):
    port, requests, behaviour = wire_server
    behaviour["body"] = _completed("M")
    direct = modelito.Client(provider=modelito.OllamaProvider(host=raw_url, port=port, model="test"))
    with pytest.raises(ValueError, match="endpoint"):
        direct.chat([modelito.Message(role="user", content="act")], options=modelito.ChatOptions())
    assert requests == []
    _desktop_config(port)
    config.set_temporary("llm", "url", raw_url)
    connector = OllamaConnector(typed_inference=True)
    result = connector.send_prompt_to_llm_sync(1, user_text="act", game_state={})
    assert result == "M"
    assert len(requests) == 1 and requests[0][0] == "/proxy/api/chat"
    print(json.dumps({"probe": "typed_desktop_endpoint_normalisation", "raw_url": raw_url,
                      "upstream_rejects_raw": True, "batllm_received_answer": result,
                      "actual_path": requests[0][0]}))


def test_new_game_replaces_explicit_typed_connector_with_legacy(wire_server, monkeypatch):
    port, requests, behaviour = wire_server
    behaviour["body"] = _completed("M", done_reason="length")
    _desktop_config(port)
    board, callbacks, _history = _build_board(monkeypatch, overrides={("game", "turns_per_round"): 1})
    board.ollama_connector = OllamaConnector(typed_inference=True, capture_diagnostics=True)
    assert board.ollama_connector.client.typed_inference
    with pytest.raises(LLMRequestError, match="status=incomplete"):
        board.ollama_connector.send_prompt_to_llm_sync(1, user_text="first game", game_state={})
    board.start_new_game()
    assert board.ollama_connector.typed_inference is False
    assert board.ollama_connector.capture_diagnostics is False
    board.submit_prompt_to_bot(1, "second game player one")
    board.submit_prompt_to_bot(2, "second game player two")
    _complete_scheduled_turn(callbacks, finalize_round=True)
    plays = board.history_manager.games[-1]["rounds"][0]["turns"][0]["plays"]
    assert [play["cmd"] for play in plays] == ["M", "M"]
    assert len(requests) == 3
    print(json.dumps({"probe": "explicit_typed_selection_new_game", "games_started": board.games_started,
                      "typed_after_restart": board.ollama_connector.client.typed_inference,
                      "diagnostics_after_restart": board.ollama_connector.capture_diagnostics,
                      "incomplete_response_before_restart": "LLMRequestError(status=incomplete)",
                      "incomplete_response_commands_after_restart": [play["cmd"] for play in plays]}))


def test_failed_typed_request_at_cap_trims_prior_successful_history(wire_server):
    port, requests, behaviour = wire_server
    _desktop_config(port)
    config.set_temporary("llm", "max_history_messages", 4)
    behaviour["body"] = _completed("M")
    connector = OllamaConnector(typed_inference=True)
    connector.send_prompt_to_llm_sync(1, user_text="first", game_state={})
    connector.send_prompt_to_llm_sync(1, user_text="second", game_state={})
    before = deepcopy(connector._get_history_ref(1))
    behaviour["body"] = _completed("M", done_reason="length")
    with pytest.raises(LLMRequestError):
        connector.send_prompt_to_llm_sync(1, user_text="failed", game_state={})
    after = deepcopy(connector._get_history_ref(1))
    assert len(before) == 4 and after == before[2:]
    print(json.dumps({"probe": "failed_request_history_at_cap", "before": before,
                      "after": after, "wire_attempts": len(requests)}))
