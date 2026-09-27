"""Clock/RNG injection with event-controlled schedules; no timing sleeps."""

from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import random
import threading
from types import SimpleNamespace

import numpy as np
import pytest

from routes import face as face_routes
from services import liveness
from services.face_service import get_face_service
from utils.responses import ok


class Clock:
    def __init__(self, now=1000.0):
        self.now = now

    def __call__(self):
        return self.now

    def __bool__(self):
        return False  # Injection must use None checks, not truthiness.


class ReverseRandom:
    def shuffle(self, values):
        values.reverse()

    def __bool__(self):
        return False


def test_seeded_sequences_are_repeatable_and_end_at_center():
    first = liveness.ChallengeStore(rng=random.Random(17), clock=Clock())
    second = liveness.ChallengeStore(rng=random.Random(17), clock=Clock())
    sequences = [first.create_random(4, 10).sequence for _ in range(12)]
    assert sequences == [second.create_random(4, 10).sequence for _ in range(12)]
    assert all(
        sequence[-1] == "center" and len(sequence) == 4 for sequence in sequences
    )
    assert first.create_random(0, 10).sequence == ["center"]


def test_injected_falsey_random_is_not_replaced():
    assert liveness.build_sequence(3, ReverseRandom()) == ["right", "left", "center"]
    assert liveness.ChallengeStore(clock=Clock(), rng=ReverseRandom()).create_random(
        3, 10
    ).sequence == ["right", "left", "center"]


@pytest.mark.parametrize(
    "delta,expired,seconds",
    [(0.0, False, 10), (9.5, False, 0), (10.0, False, 0), (10.001, True, 0)],
)
def test_creation_public_countdown_and_expiry_share_one_clock(delta, expired, seconds):
    clock = Clock()
    store = liveness.ChallengeStore(clock=clock)
    attempt = store.create(["left", "center"], 10)
    assert attempt.created_at == 1000.0 and attempt.expires_at == 1010.0
    attempt.embeddings.append(np.array([1.0, 0.0]))
    clock.now += delta
    assert attempt.expired is expired
    assert attempt.public_state()["seconds_left"] == seconds
    assert "embeddings" not in attempt.public_state()
    assert (store.get(attempt.challenge_id) is None) is expired
    if expired:
        assert attempt.embeddings == [] and store.size == 0


def test_capacity_and_ttl_floor_are_clock_controlled():
    clock = Clock()
    store = liveness.ChallengeStore(max_sessions=2, clock=clock)
    first = store.create(["center"], -10)
    assert first.expires_at == 1005.0
    clock.now += 1
    second = store.create(["center"], 10)
    clock.now += 1
    third = store.create(["center"], 10)
    assert store.get(first.challenge_id) is None
    assert store.get(second.challenge_id) is second
    assert store.get(third.challenge_id) is third
    clock.now = 1012.001
    assert store.get(third.challenge_id) is None and store.size == 0


def test_clock_crosses_deadline_between_purge_and_lookup():
    readings = iter([1000.0, 1000.0, 1010.0, 1010.001])
    store = liveness.ChallengeStore(clock=lambda: next(readings))
    attempt = store.create(["center"], 10)
    # Purge sees the exact deadline (still live); lookup sees just after it.
    assert store.get(attempt.challenge_id) is None and store.size == 0


def test_concurrent_create_preserves_capacity_and_serialized_random_draws():
    clock = Clock()
    store = liveness.ChallengeStore(max_sessions=3, clock=clock, rng=random.Random(17))
    gate = threading.Barrier(8)

    def create():
        gate.wait(timeout=5)
        return store.create_random(3, 10)

    with ThreadPoolExecutor(max_workers=8) as pool:
        futures = [pool.submit(create) for _ in range(8)]
        attempts = [future.result(timeout=10) for future in futures]
    assert len({attempt.challenge_id for attempt in attempts}) == 8
    assert all(
        attempt.created_at == 1000.0 and attempt.expires_at == 1010.0
        for attempt in attempts
    )
    assert store.size == 3
    assert sum(store.get(attempt.challenge_id) is not None for attempt in attempts) == 3
    control = random.Random(17)
    assert Counter(tuple(attempt.sequence) for attempt in attempts) == Counter(
        tuple(liveness.build_sequence(3, control)) for _ in range(8)
    )


def test_concurrent_discard_is_idempotent_and_blocks_replay():
    store = liveness.ChallengeStore(clock=Clock())
    attempt = store.create(["center"], 10)
    attempt.embeddings.append(np.array([1.0, 0.0]))
    gate = threading.Barrier(4)

    def discard():
        gate.wait(timeout=5)
        store.discard(attempt.challenge_id)

    with ThreadPoolExecutor(max_workers=4) as pool:
        futures = [pool.submit(discard) for _ in range(4)]
        for future in futures:
            future.result(timeout=10)
    assert attempt.embeddings == [] and store.size == 0
    assert store.get(attempt.challenge_id) is None


@pytest.fixture
def controlled_liveness(liveness_app, monkeypatch):
    app = liveness_app
    app.config.update(LIVENESS_CHALLENGE_COUNT=3, LIVENESS_TIMEOUT_SECONDS=10)
    clock = Clock()
    store = liveness.ChallengeStore(clock=clock, rng=ReverseRandom())
    monkeypatch.setattr(liveness, "challenge_store", store)
    monkeypatch.setattr(face_routes, "challenge_store", store)
    embedding = np.array([1.0, 0.0], dtype=np.float32)
    sample = SimpleNamespace(yaw=0.0, embedding=embedding)
    # Pose/identity are controlled here; existing face tests cover decoding and
    # real service persistence. This suite tests challenge state transitions.
    monkeypatch.setattr(
        get_face_service(app.config), "analyse_payload", lambda payload: sample
    )
    finishes = []

    def finish(probes, final):
        finishes.append((list(probes), final))
        return ok("Synthetic identity boundary", redirect="/dashboard")

    monkeypatch.setattr(face_routes, "_finish_face_login", finish)
    return app, clock, store, sample, finishes


def post(app, client, path, **kwargs):
    # The app fixture has a long-lived app context; use a fresh g per request.
    with app.app_context():
        return client.post(path, **kwargs)


def test_http_order_pose_progress_and_completed_cookie_replay(controlled_liveness):
    app, clock, store, sample, finishes = controlled_liveness
    client = app.test_client()
    response = post(app, client, "/api/face/login/challenge")
    assert response.status_code == 200
    state = response.get_json()["state"]
    assert state["action"] == "right" and state["seconds_left"] == 10
    old_cookie = client.get_cookie(app.config["SESSION_COOKIE_NAME"]).value
    rejected = post(app, client, "/api/face/login", json={"image": "synthetic"})
    assert rejected.get_json()["passed"] is False
    assert store.get(state["challenge_id"]).step == 0 and finishes == []
    for yaw, next_action in [(-20.0, "left"), (20.0, "center"), (0.0, None)]:
        sample.yaw = yaw
        result = post(app, client, "/api/face/login", json={"image": "synthetic"})
        assert result.status_code == 200
        if next_action:
            assert result.get_json()["state"]["action"] == next_action
            assert finishes == []
    assert len(finishes) == 1 and len(finishes[0][0]) == 3
    assert store.size == 0
    replay = app.test_client()
    replay.set_cookie(app.config["SESSION_COOKIE_NAME"], old_cookie)
    result = post(app, replay, "/api/face/login", json={"image": "synthetic"})
    assert (
        result.status_code == 409 and result.get_json()["code"] == "challenge_expired"
    )
    assert len(finishes) == 1


def test_http_expired_cookie_is_rejected_without_waiting(controlled_liveness):
    app, clock, store, sample, finishes = controlled_liveness
    client = app.test_client()
    started = post(app, client, "/api/face/login/challenge")
    assert started.status_code == 200
    attempt = store.get(started.get_json()["state"]["challenge_id"])
    attempt.embeddings.append(sample.embedding)
    clock.now = attempt.expires_at + 0.001
    result = post(app, client, "/api/face/login", json={"image": "synthetic"})
    assert (
        result.status_code == 409 and result.get_json()["code"] == "challenge_expired"
    )
    assert finishes == [] and attempt.embeddings == [] and store.size == 0


def test_http_restart_invalidates_previous_signed_cookie(controlled_liveness):
    app, clock, store, sample, finishes = controlled_liveness
    client = app.test_client()
    first = post(app, client, "/api/face/login/challenge").get_json()["state"]
    old_cookie = client.get_cookie(app.config["SESSION_COOKIE_NAME"]).value
    second = post(app, client, "/api/face/login/challenge").get_json()["state"]
    assert first["challenge_id"] != second["challenge_id"]
    assert store.get(first["challenge_id"]) is None
    replay = app.test_client()
    replay.set_cookie(app.config["SESSION_COOKIE_NAME"], old_cookie)
    result = post(app, replay, "/api/face/login", json={"image": "synthetic"})
    assert result.status_code == 409 and finishes == []
    assert store.get(second["challenge_id"]) is not None


class LivenessReplayViolation(AssertionError):
    """Only a duplicate identity-boundary call is an expected failure."""


@pytest.mark.xfail(
    strict=True,
    raises=LivenessReplayViolation,
    reason="LIVE-RACE-01: concurrent requests can consume one challenge twice",
)
def test_concurrent_final_frame_reaches_identity_at_most_once(
    controlled_liveness, monkeypatch
):
    app, clock, store, sample, finishes = controlled_liveness
    app.config["LIVENESS_CHALLENGE_COUNT"] = 1
    browser = app.test_client()
    assert post(app, browser, "/api/face/login/challenge").status_code == 200
    cookie = browser.get_cookie(app.config["SESSION_COOKIE_NAME"]).value
    both_loaded = threading.Barrier(2)
    second_completed = threading.Event()
    finish_lock = threading.Lock()
    original_get = store.get

    def synchronized_get(challenge_id):
        attempt = original_get(challenge_id)
        assert attempt is not None
        both_loaded.wait(timeout=5)
        return attempt

    monkeypatch.setattr(store, "get", synchronized_get)

    def finish(probes, final):
        assert len(probes) == 1 and np.array_equal(final, sample.embedding)
        with finish_lock:
            finishes.append((probes, final))
            first = len(finishes) == 1
        if first:
            assert second_completed.wait(timeout=5)
        return ok("Synthetic identity boundary", redirect="/dashboard")

    monkeypatch.setattr(face_routes, "_finish_face_login", finish)

    def submit():
        client = app.test_client()
        client.set_cookie(app.config["SESSION_COOKIE_NAME"], cookie)
        try:
            return post(app, client, "/api/face/login", json={"image": "synthetic"})
        finally:
            second_completed.set()

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(submit) for _ in range(2)]
        results = [future.result(timeout=10) for future in futures]
    assert all(result.status_code in {200, 409} for result in results)
    assert len(finishes) >= 1
    assert store.size == 0
    if len(finishes) > 1:
        raise LivenessReplayViolation(
            "The same challenge reached identity processing twice"
        )
