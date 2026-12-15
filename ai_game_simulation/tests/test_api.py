"""Boundary tests for FastAPI endpoints: validation, rate limiting, SSE lifecycle, and SQLite history."""

import json
import pytest
from fastapi.testclient import TestClient

from src.api import main as api_main
from src.game_engine.history import init_database
from tests.test_engine_and_decisions import FakeDecisionsClient, FakeNanoBananaArtist, FakeOpenRouterClient


@pytest.fixture
def test_client(tmp_path, monkeypatch):
    db_path = str(tmp_path / "api_test.db")
    art_dir = str(tmp_path / "art")
    monkeypatch.setenv("DATABASE_PATH", db_path)
    monkeypatch.setenv("ART_DIR", art_dir)
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    init_database(db_path)

    api_main.game_sessions.clear()
    api_main.ip_request_timestamps.clear()

    with TestClient(api_main.app) as client:
        api_main.app.state.openrouter_client = FakeOpenRouterClient()
        api_main.app.state.decisions_client = FakeDecisionsClient()
        api_main.app.state.artist = FakeNanoBananaArtist()
        yield client

    api_main.game_sessions.clear()
    api_main.ip_request_timestamps.clear()


def test_api_status_exposes_system1_metadata(test_client):
    res = test_client.get("/api/status")
    assert res.status_code == 200
    body = res.json()
    assert body["system1_enabled"] is True
    assert body["system1_model"] == "gemini-decision-1"
    assert "haiku" in body["available_models"]


def test_create_game_rejects_unbounded_and_unallowed_inputs(test_client):
    # Unbounded player count (previously allowed num_players=500)
    r1 = test_client.post(
        "/api/game/create",
        json={"word": "beach", "category": "nature", "num_players": 500, "num_imposters": 2},
    )
    assert r1.status_code == 422

    # Unallowed arbitrary OpenRouter model ID
    r2 = test_client.post(
        "/api/game/create",
        json={
            "word": "beach",
            "category": "nature",
            "num_players": 4,
            "num_imposters": 1,
            "model_distribution": {"anthropic/claude-opus-4.5": 4},
        },
    )
    assert r2.status_code == 422

    # Too many imposters for player count
    r3 = test_client.post(
        "/api/game/create",
        json={"word": "beach", "category": "nature", "num_players": 4, "num_imposters": 3},
    )
    assert r3.status_code == 422

    # Blank word
    r4 = test_client.post(
        "/api/game/create",
        json={"word": "   ", "category": "nature", "num_players": 4, "num_imposters": 1},
    )
    assert r4.status_code == 422


def test_stream_game_end_to_end_persists_and_evicts_session(test_client):
    create_res = test_client.post(
        "/api/game/create",
        json={
            "word": "beach",
            "category": "nature",
            "num_players": 4,
            "num_imposters": 1,
            "num_rounds": 1,
            "num_voting_rounds": 1,
            "enable_system1": True,
        },
    )
    assert create_res.status_code == 200
    payload = create_res.json()
    game_id = payload["game_id"]
    assert payload["system1_enabled"] is True

    # Stream full SSE game
    stream_res = test_client.get(payload["stream_url"])
    assert stream_res.status_code == 200

    sse_events = [
        json.loads(line[6:])
        for line in stream_res.text.splitlines()
        if line.startswith("data: ")
    ]
    types = [e["type"] for e in sse_events]
    assert types[0] == "game_start"
    assert "system1_analysis" in types
    assert types[-1] == "game_complete"

    # Session is evicted after completion so memory cannot leak
    assert game_id not in api_main.game_sessions
    # Re-streaming completed/evicted game returns 404 (cannot re-run on same state)
    assert test_client.get(payload["stream_url"]).status_code == 404

    # Persisted game is readable from /history and /list
    hist_res = test_client.get(f"/api/game/{game_id}/history")
    assert hist_res.status_code == 200
    hist = hist_res.json()
    assert hist["game"]["id"] == game_id
    assert hist["game"]["result"]["system1_summary"]["total_output_tokens"] == 0

    list_res = test_client.get("/api/games/list?limit=5")
    assert list_res.status_code == 200
    assert any(g["id"] == game_id for g in list_res.json()["games"])


def test_duplicate_stream_rejected_while_running(test_client):
    create_res = test_client.post(
        "/api/game/create",
        json={"word": "beach", "category": "nature", "num_players": 4, "num_imposters": 1, "num_rounds": 1},
    )
    game_id = create_res.json()["game_id"]
    # Simulate an already-running session
    api_main.game_sessions[game_id].status = "running"

    dup_res = test_client.get(f"/api/game/{game_id}/stream")
    assert dup_res.status_code == 409


def test_rate_limiter_enforces_per_ip_cap(test_client, monkeypatch):
    monkeypatch.setattr(api_main, "MAX_GAMES_PER_IP_PER_HOUR", 2)
    req = {"word": "beach", "category": "nature", "num_players": 4, "num_imposters": 1, "num_rounds": 1}

    assert test_client.post("/api/game/create", json=req).status_code == 200
    assert test_client.post("/api/game/create", json=req).status_code == 200
    assert test_client.post("/api/game/create", json=req).status_code == 429


def test_static_routes_serve_spa_and_simulator(test_client):
    root_res = test_client.get("/")
    assert root_res.status_code == 200
    assert "The Imposter Experiment" in root_res.text

    sim_res = test_client.get("/simulator")
    assert sim_res.status_code == 200
    assert "Imposter Selection Experiments" in sim_res.text

    missing_api = test_client.get("/api/does-not-exist")
    assert missing_api.status_code == 404

    # Artwork route blocks unsafe/traversal filenames
    assert test_client.get("/api/art/..%2Fsecret.png").status_code in (400, 404)
    assert test_client.get("/api/art/not-valid-name.txt").status_code == 400


def test_create_game_supports_mystery_word_and_seat_overrides(test_client):
    res = test_client.post(
        "/api/game/create",
        json={
            "mystery_word": True,
            "num_players": 6,
            "num_imposters": 1,
            "num_rounds": 1,
            "enable_cross_exam": True,
            "seat_overrides": [
                {"model": "haiku", "archetype": "sharp"},
                {"model": "gemini-3", "archetype": "wildcard"},
            ],
        },
    )
    assert res.status_code == 200
    body = res.json()
    assert body["mystery_word"] is True
    assert body["category"] != ""
    assert "word" not in body

    # Reject unknown archetype in seat_overrides
    bad = test_client.post(
        "/api/game/create",
        json={
            "mystery_word": True,
            "num_players": 5,
            "num_imposters": 1,
            "seat_overrides": [{"archetype": "genius"}],
        },
    )
    assert bad.status_code == 422
