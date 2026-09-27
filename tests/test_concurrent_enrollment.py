"""Deterministic PostgreSQL enrollment overlaps with real independent sessions.

Only inference and scheduling boundaries are replaced. Database reads, writes,
transactions and index invalidation remain real. No sleeps or real biometrics.
"""

from concurrent.futures import ThreadPoolExecutor
from contextvars import ContextVar
from dataclasses import dataclass
import threading
from types import SimpleNamespace

import numpy as np
import pytest
from sqlalchemy import text
from sqlalchemy.orm.exc import StaleDataError

from extensions import db
from models.face_data import FaceData
from models.user import User
from services import identity_service as identity
from services.face_service import FaceError, FaceSample, FaceService

pytestmark = pytest.mark.postgres
ACTOR = ContextVar("enrollment_test_actor", default="observer")
WAIT_SECONDS = 8


class EnrollmentRaceAssertion(AssertionError):
    """Only a violated enrollment invariant qualifies as a known failure."""


def require_safe(condition, message):
    if not condition:
        raise EnrollmentRaceAssertion(message)


def known_race(identifier, description):
    return pytest.mark.xfail(
        strict=True,
        raises=EnrollmentRaceAssertion,
        reason=f"{identifier}: {description}; see docs/concurrent-enrollment.md",
    )


def wait(event, label):
    if not event.wait(WAIT_SECONDS):
        raise RuntimeError(f"Concurrency schedule timed out: {label}")


@dataclass(frozen=True)
class Outcome:
    code: str
    value: object
    backend_pid: int


@pytest.fixture
def synthetic_service(app, monkeypatch):
    vectors = {}
    for position, label in enumerate((b"first", b"second")):
        vector = np.zeros(512, dtype=np.float32)
        vector[position] = 1.0
        vectors[label] = vector

    def analyse(payload):
        return FaceSample(
            vectors[payload].copy(), 0.95, (1.0, 1.0, 3.0, 3.0), 0.0, 0.0, 0.4, 100.0
        )

    fake = SimpleNamespace(
        decode_frame=lambda payload: payload,
        analyse=analyse,
        cosine_distance=FaceService.cosine_distance,
    )
    monkeypatch.setattr(identity, "get_face_service", lambda config: fake)
    app.config.update(STORE_FACE_IMAGES=False, FACE_REJECT_DUPLICATE_IDENTITY=False)
    return vectors


@pytest.fixture
def seed_rows(synthetic_service):
    def seed(user, *, active=0, pending=0):
        rows = []
        for usable, count, vector in (
            (True, active, synthetic_service[b"first"]),
            (False, pending, synthetic_service[b"second"]),
        ):
            for number in range(count):
                row = FaceData(user_id=user.id, is_active=usable, sample_index=number)
                row.set_embedding(vector)
                db.session.add(row)
                rows.append(row)
        db.session.commit()
        return rows

    return seed


@pytest.fixture
def workers(app):
    def run(jobs, *, finished=None):
        """Each actor gets its own Flask context, scoped session and PG backend."""
        start = threading.Barrier(len(jobs), timeout=WAIT_SECONDS)
        finished = finished or {name: threading.Event() for name in jobs}

        def invoke(name, user_id, operation):
            token = ACTOR.set(name)
            with app.app_context():
                try:
                    # Bound database blocking independently of Python waits.
                    db.session.execute(text("SET LOCAL statement_timeout='5s'"))
                    db.session.execute(text("SET LOCAL lock_timeout='3s'"))
                    pid = db.session.execute(
                        text("SELECT pg_backend_pid()")
                    ).scalar_one()
                    user = db.session.get(User, user_id)
                    if user is None:
                        raise RuntimeError("Concurrency fixture user disappeared")
                    start.wait()
                    try:
                        return Outcome("ok", operation(user), pid)
                    except FaceError as error:
                        return Outcome(error.code, None, pid)
                    except StaleDataError:
                        # This is an observed persistence fault, not a safe
                        # domain rejection. Tests must reject it explicitly.
                        return Outcome("stale_write", None, pid)
                finally:
                    db.session.remove()
                    finished[name].set()
                    ACTOR.reset(token)

        with ThreadPoolExecutor(
            max_workers=len(jobs), thread_name_prefix="enrollment-test"
        ) as pool:
            futures = {
                name: pool.submit(invoke, name, *job) for name, job in jobs.items()
            }
            results = {
                name: future.result(timeout=25) for name, future in futures.items()
            }
        if len({item.backend_pid for item in results.values()}) != len(jobs):
            raise RuntimeError("Workers did not use independent PostgreSQL connections")
        db.session.expire_all()
        return results

    return run


def after_read(monkeypatch, function, callback):
    """Pause only after the actual rows have been read from PostgreSQL."""
    original = getattr(identity, function)

    class ScheduledQuery:
        def __init__(self, query):
            self.query = query

        def all(self):
            rows = self.query.all()
            callback(ACTOR.get())
            return rows

        def __getattr__(self, name):
            return getattr(self.query, name)

    monkeypatch.setattr(
        identity, function, lambda user_id: ScheduledQuery(original(user_id))
    )


def snapshot(user_id):
    return (
        FaceData.query.filter_by(user_id=user_id)
        .order_by(FaceData.sample_index, FaceData.id)
        .all()
    )


def test_parallel_captures_for_different_accounts_are_isolated(
    make_user, synthetic_service, workers
):
    first, second = make_user(), make_user("other")
    results = workers(
        {
            "first": (first.id, lambda user: identity.add_sample(user, b"first")),
            "second": (second.id, lambda user: identity.add_sample(user, b"second")),
        }
    )
    assert all(result.code == "ok" for result in results.values())
    for user, payload in ((first, b"first"), (second, b"second")):
        rows = snapshot(user.id)
        assert len(rows) == 1 and not rows[0].is_active and rows[0].sample_index == 0
        assert np.allclose(rows[0].get_embedding(), synthetic_service[payload])


def test_sequential_capture_cap_and_consistency_are_enforced(
    make_user, synthetic_service
):
    user = make_user()
    identity.add_sample(user, b"first")
    with pytest.raises(FaceError) as error:
        identity.add_sample(user, b"second")
    assert error.value.code == "inconsistent_face"
    identity.add_sample(user, b"first")
    identity.add_sample(user, b"first")
    with pytest.raises(FaceError) as error:
        identity.add_sample(user, b"first")
    assert error.value.code == "enough_samples"
    assert [row.sample_index for row in snapshot(user.id)] == [0, 1, 2]


def test_sequential_reenrollment_preserves_old_until_complete_then_deletes(
    make_user, seed_rows, synthetic_service
):
    user = make_user()
    old_ids = {row.id for row in seed_rows(user, active=2)}
    identity.start_enrollment(user)
    identity.add_sample(user, b"second")
    assert {row.id for row in snapshot(user.id) if row.is_active} == old_ids
    identity.add_sample(user, b"second")
    assert identity.finalise_enrollment(user) == 2
    rows = snapshot(user.id)
    assert len(rows) == 2 and all(row.is_active for row in rows)
    assert not old_ids.intersection(row.id for row in rows)
    assert identity.delete_face_data(user) == 2
    assert snapshot(user.id) == []


@known_race("ENROLL-RACE-01", "same-user capture cap/position race")
def test_simultaneous_captures_must_not_exceed_cap_or_duplicate_positions(
    make_user, seed_rows, workers, monkeypatch, app
):
    user = make_user()
    seed_rows(user, pending=2)
    barrier = threading.Barrier(2, timeout=WAIT_SECONDS)
    after_read(monkeypatch, "_pending_query", lambda actor: barrier.wait())
    results = workers(
        {
            name: (user.id, lambda user: identity.add_sample(user, b"second"))
            for name in ("first", "second")
        }
    )
    rows = snapshot(user.id)
    assert all(result.code in {"ok", "enough_samples"} for result in results.values())
    require_safe(
        len(rows) <= app.config["MAX_FACE_SAMPLES"],
        "Concurrent captures exceeded the staging cap",
    )
    require_safe(
        len({row.sample_index for row in rows}) == len(rows),
        "Concurrent captures reused a sample position",
    )


@known_race("ENROLL-RACE-02", "same-user first samples bypass identity consistency")
def test_simultaneous_first_samples_must_not_mix_identities(
    make_user, synthetic_service, workers, monkeypatch, app
):
    user = make_user()
    barrier = threading.Barrier(2, timeout=WAIT_SECONDS)
    after_read(monkeypatch, "_pending_query", lambda actor: barrier.wait())
    results = workers(
        {
            "first": (user.id, lambda user: identity.add_sample(user, b"first")),
            "second": (user.id, lambda user: identity.add_sample(user, b"second")),
        }
    )
    assert all(
        result.code in {"ok", "inconsistent_face"} for result in results.values()
    )
    rows = snapshot(user.id)
    assert rows
    require_safe(
        all(
            FaceService.cosine_distance(rows[0].get_embedding(), row.get_embedding())
            <= app.config["FACE_ENROLL_CONSISTENCY_MAX"]
            for row in rows
        ),
        "Concurrent first samples bypassed same-person consistency",
    )


@known_race("ENROLL-RACE-03", "stale finalizers both report success")
def test_simultaneous_finalization_must_not_replay_a_completed_run(
    make_user, seed_rows, workers, monkeypatch
):
    user = make_user()
    seed_rows(user, active=1, pending=2)
    both_read = threading.Barrier(2, timeout=WAIT_SECONDS)
    finished = {name: threading.Event() for name in ("first", "second")}

    def schedule(actor):
        both_read.wait()
        if actor == "second":
            wait(finished["first"], "first finalization commit")

    after_read(monkeypatch, "_active_query", schedule)
    results = workers(
        {name: (user.id, identity.finalise_enrollment) for name in finished},
        finished=finished,
    )
    rows = snapshot(user.id)
    assert len(rows) == 2 and all(row.is_active for row in rows)
    require_safe(
        sorted(result.code for result in results.values())
        == ["not_enough_samples", "ok"],
        "Both stale finalizers claimed success",
    )


def delayed_capture(monkeypatch, workers, user_id, other_operation):
    """Capture reads its old run; a competing operation finishes before save."""
    captured = threading.Event()
    finished = {name: threading.Event() for name in ("capture", "other")}

    def schedule(actor):
        if actor == "capture":
            captured.set()
            wait(finished["other"], "competing operation commit")

    after_read(monkeypatch, "_pending_query", schedule)

    def competing(user):
        wait(captured, "capture staging read")
        return other_operation(user)

    return workers(
        {
            "capture": (user_id, lambda user: identity.add_sample(user, b"second")),
            "other": (user_id, competing),
        },
        finished=finished,
    )


@known_race("ENROLL-RACE-04", "in-flight capture recreates staging after deletion")
def test_inflight_capture_must_not_reappear_after_deletion(
    make_user, seed_rows, workers, monkeypatch
):
    user = make_user()
    seed_rows(user, active=1, pending=1)
    results = delayed_capture(monkeypatch, workers, user.id, identity.delete_face_data)
    assert results["other"].code == "ok"
    require_safe(
        snapshot(user.id) == [],
        "An in-flight pre-deletion capture recreated biometric data",
    )


@known_race("ENROLL-RACE-05", "in-flight capture enters a restarted run")
def test_restarting_run_must_discard_inflight_old_capture(
    make_user, seed_rows, workers, monkeypatch
):
    user = make_user()
    seed_rows(user, active=1, pending=1)
    results = delayed_capture(monkeypatch, workers, user.id, identity.start_enrollment)
    assert results["other"].code == "ok" and results["other"].value.captured == 0
    rows = snapshot(user.id)
    assert sum(row.is_active for row in rows) == 1
    require_safe(
        all(row.is_active for row in rows),
        "A stale capture entered a freshly restarted enrollment",
    )


@known_race("ENROLL-RACE-06", "late capture creates staging after completion")
def test_completing_run_must_not_leave_inflight_capture_in_new_staging(
    make_user, seed_rows, workers, monkeypatch
):
    user = make_user()
    seed_rows(user, active=1, pending=2)
    results = delayed_capture(
        monkeypatch, workers, user.id, identity.finalise_enrollment
    )
    assert results["other"].code == "ok" and results["other"].value == 2
    rows = snapshot(user.id)
    assert sum(row.is_active for row in rows) == 2
    require_safe(
        all(row.is_active for row in rows),
        "Late capture created staging after enrollment completion",
    )


@known_race(
    "ENROLL-RACE-07", "finalization after deletion produces a persistence fault"
)
def test_finalization_after_concurrent_delete_must_fail_safely(
    make_user, seed_rows, workers, monkeypatch
):
    user = make_user()
    seed_rows(user, active=1, pending=2)
    ready = threading.Event()
    finished = {name: threading.Event() for name in ("finalize", "delete")}

    def schedule(actor):
        if actor == "finalize":
            ready.set()
            wait(finished["delete"], "deletion commit")

    after_read(monkeypatch, "_active_query", schedule)

    def delete(user):
        wait(ready, "finalization read")
        return identity.delete_face_data(user)

    results = workers(
        {
            "finalize": (user.id, identity.finalise_enrollment),
            "delete": (user.id, delete),
        },
        finished=finished,
    )
    assert results["delete"].code == "ok" and snapshot(user.id) == []
    require_safe(
        results["finalize"].code == "not_enough_samples",
        "Finalization exposed a stale-row persistence failure instead of a safe rejection",
    )
