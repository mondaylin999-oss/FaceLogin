"""Frozen, anonymous synthetic vectors pin matching decisions, not accuracy."""

import json
import math
from pathlib import Path

import numpy as np
import pytest

from extensions import db
from models.face_data import FaceData
from models.user import User
from services import identity_service
from services.face_index import get_index
from services.face_service import FaceService

CORPUS = json.loads(
    (Path(__file__).parent / "fixtures" / "face_thresholds.json").read_text(
        encoding="utf-8"
    )
)


def vector(name):
    result = np.zeros(CORPUS["dimensions"], dtype=np.float32)
    for position, value in CORPUS["vectors"][name]:
        result[position] = value
    return result


def seed(samples):
    users = {}
    sample_counts = {}
    for owner, name, active, account_active in samples:
        if owner not in users:
            users[owner] = User(
                username="synthetic-" + owner,
                password_hash="unused-test-only",
                is_active=account_active,
            )
            db.session.add(users[owner])
            db.session.flush()
        assert users[owner].is_active is account_active
        row = FaceData(
            user_id=users[owner].id,
            model_name="synthetic-threshold-v1",
            sample_index=sample_counts.get(owner, 0),
            is_active=active,
        )
        sample_counts[owner] = row.sample_index + 1
        row.set_embedding(vector(name))
        db.session.add(row)
    db.session.commit()
    return users


def test_corpus_is_valid_anonymous_unit_vectors():
    assert CORPUS["version"] == 1 and CORPUS["dimensions"] == 512
    assert len({case["id"] for case in CORPUS["cases"]}) == len(CORPUS["cases"])
    for name, sparse in CORPUS["vectors"].items():
        assert len({position for position, _ in sparse}) == len(sparse)
        assert all(
            0 <= position < 512 and math.isfinite(value) for position, value in sparse
        )
        assert math.fsum(float(value) ** 2 for value in vector(name)) == pytest.approx(
            1.0, abs=1e-12
        )


@pytest.mark.parametrize("case", CORPUS["cases"], ids=lambda case: case["id"])
def test_frozen_identification_decisions_survive_database_and_cache(app, case):
    users = seed(case["samples"])
    app.config.update(
        FACE_DISTANCE_THRESHOLD=case["threshold"], FACE_MATCH_MARGIN=case["margin"]
    )
    probes = [vector(name) for name in case["probes"]]
    matched, owner, reason, distance, runner_up = case["expected"]

    def check():
        result = identity_service.identify(probes)
        assert result.matched is matched
        assert result.user_id == (users[owner].id if owner else None)
        assert result.reason == reason
        assert result.distance == (
            pytest.approx(distance, abs=1e-7) if distance is not None else None
        )
        assert result.runner_up_distance == (
            pytest.approx(runner_up, abs=1e-7) if runner_up is not None else None
        )

    check()  # Cold database-backed search.
    check()  # Warm cache must make the same decision.
    get_index().invalidate()
    check()  # Explicit reload must make the same decision.


@pytest.mark.parametrize(
    "name,distance",
    [("axis_0", 0.0), ("half", 0.5), ("axis_1", 1.0), ("opposite", 2.0)],
)
def test_pinned_distances_round_trip_and_ignore_positive_scale(app, name, distance):
    users = seed([["s01", name, True, True]])
    row = FaceData.query.filter_by(user_id=users["s01"].id).one()
    stored = row.get_embedding()
    assert np.array_equal(stored, vector(name))
    # Independent scalar reference calculation, not the service's helper.
    reference = 1.0 - math.fsum(
        float(a) * float(b) for a, b in zip(stored, vector("axis_0"))
    )
    assert reference == distance
    for scale in [0.25, 1.0, 7.0]:
        assert FaceService.cosine_distance(
            stored * scale, vector("axis_0") * scale
        ) == pytest.approx(distance, abs=1e-7)
        candidate = get_index().search(vector("axis_0") * scale, top_k=1)[0]
        assert candidate.user_id == users["s01"].id
        assert candidate.distance == pytest.approx(distance, abs=1e-7)


@pytest.mark.parametrize(
    "threshold,accepted", [(0.499999, False), (0.5, True), (0.500001, True)]
)
def test_final_verification_and_enrollment_conflict_share_threshold(
    app, threshold, accepted
):
    users = seed(
        [
            ["s01", "half", True, True],
            ["s01", "opposite", True, True],
            ["s01", "axis_0", False, True],
        ]
    )
    app.config["FACE_DISTANCE_THRESHOLD"] = threshold
    passed, distance = identity_service.verify_against_user(
        users["s01"], vector("axis_0")
    )
    assert passed is accepted and distance == pytest.approx(0.5, abs=1e-7)
    owner = identity_service._find_conflicting_owner(
        vector("axis_0"), exclude_user_id=users["s01"].id + 100
    )
    assert owner == (users["s01"].id if accepted else None)
    assert (
        identity_service._find_conflicting_owner(
            vector("axis_0"), exclude_user_id=users["s01"].id
        )
        is None
    )
