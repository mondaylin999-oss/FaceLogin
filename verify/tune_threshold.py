#!/usr/bin/env python
"""
FaceLogin -- measure the right FACE_DISTANCE_THRESHOLD for *your* setup.

The default of 0.50 is a reasonable starting point for InsightFace buffalo_l,
but the correct value depends on your camera, your lighting and the people who
will actually use the system.  Guessing it is the single most common reason a
face-login project either rejects its own users or lets strangers in.

How to use it
-------------
1. Collect photos into one folder per person::

       samples/
         alice/  a1.jpg a2.jpg a3.jpg ...
         bob/    b1.jpg b2.jpg ...
         carol/  c1.jpg ...

   Take them the way people will really sign in: same webcam, same room,
   different days, glasses on and off, a few different expressions.
   Five to ten photos per person, at least three people.

2. Run::

       python verify/tune_threshold.py samples/

3. The script prints two distributions:

   * **genuine**  -- distances between two photos of the SAME person
   * **impostor** -- distances between photos of DIFFERENT people

   A usable system has a clear gap between them.  Put your threshold in that
   gap, closer to the genuine side if you care more about keeping strangers
   out, closer to the impostor side if you care more about not annoying your
   own users.  The script suggests a value and reports the error rates you
   would get at several candidate thresholds.

Nothing is written to the database and nothing is uploaded anywhere.
"""

from __future__ import annotations

import argparse
import sys
from itertools import combinations
from pathlib import Path

import numpy as np

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".bmp", ".webp"}


def load_embeddings(folder: Path, service) -> dict[str, list[np.ndarray]]:
    """Return {person: [embedding, ...]} for every readable photo."""
    import cv2

    people: dict[str, list[np.ndarray]] = {}
    for person_dir in sorted(p for p in folder.iterdir() if p.is_dir()):
        vectors: list[np.ndarray] = []
        for image_path in sorted(person_dir.iterdir()):
            if image_path.suffix.lower() not in IMAGE_SUFFIXES:
                continue
            image = cv2.imread(str(image_path))
            if image is None:
                print(f"  ! could not read {image_path.name}")
                continue
            try:
                # Quality gates are relaxed here: these are stills, not a live
                # camera, and we want the measurement, not an enrolment.
                sample = service.analyse(image, enforce_quality=False)
            except Exception as exc:
                print(f"  ! {person_dir.name}/{image_path.name}: {exc}")
                continue
            vectors.append(sample.embedding)
        if vectors:
            people[person_dir.name] = vectors
            print(f"  {person_dir.name}: {len(vectors)} usable photo(s)")
        else:
            print(f"  {person_dir.name}: no usable photos, skipped")
    return people


def describe(name: str, values: list[float]) -> None:
    if not values:
        print(f"{name:10s} no pairs")
        return
    array = np.asarray(values)
    print(
        f"{name:10s} n={array.size:5d}  "
        f"min={array.min():.3f}  p05={np.percentile(array, 5):.3f}  "
        f"median={np.median(array):.3f}  "
        f"p95={np.percentile(array, 95):.3f}  max={array.max():.3f}"
    )


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__.split("How to use it")[0].strip()
    )
    parser.add_argument(
        "folder", type=Path, help="folder containing one sub-folder per person"
    )
    args = parser.parse_args()

    if not args.folder.is_dir():
        print(f"No such folder: {args.folder}")
        return 1

    from app import create_app
    from services.face_service import get_face_service

    app = create_app()
    with app.app_context():
        service = get_face_service(app.config)
        print("Loading the face model (the first run downloads it)...")
        service.load()

        print(f"\nReading photos from {args.folder}/")
        people = load_embeddings(args.folder, service)

    if len(people) < 2:
        print(
            "\nNeed at least two people with usable photos to measure impostor distances."
        )
        return 1

    genuine: list[float] = []
    impostor: list[float] = []

    for vectors in people.values():
        for a, b in combinations(vectors, 2):
            genuine.append(service.cosine_distance(a, b))

    names = list(people)
    for i, first in enumerate(names):
        for second in names[i + 1 :]:
            for a in people[first]:
                for b in people[second]:
                    impostor.append(service.cosine_distance(a, b))

    print("\nCosine distance distributions (0 = identical, 1 = unrelated)")
    print("-" * 72)
    describe("genuine", genuine)
    describe("impostor", impostor)

    if not genuine:
        print("\nEvery person needs at least two photos to measure genuine distances.")
        return 1

    genuine_arr = np.asarray(genuine)
    impostor_arr = np.asarray(impostor)

    print("\nError rates at candidate thresholds")
    print("-" * 72)
    print(f"{'threshold':>10}  {'false rejects':>14}  {'false accepts':>14}")
    best_threshold, best_cost = None, None
    for threshold in np.arange(0.20, 1.05, 0.05):
        far = float((impostor_arr <= threshold).mean())
        frr = float((genuine_arr > threshold).mean())
        # A false accept (a stranger gets in) is far worse than a false reject
        # (a user falls back to their password), so weight it heavily.
        cost = far * 10 + frr
        if best_cost is None or cost < best_cost:
            best_cost, best_threshold = cost, float(threshold)
        print(f"{threshold:>10.2f}  {frr * 100:>13.1f}%  {far * 100:>13.1f}%")

    gap_low = float(np.percentile(genuine_arr, 95))
    gap_high = float(np.percentile(impostor_arr, 5))

    print("\nSuggestion")
    print("-" * 72)
    if gap_high > gap_low:
        midpoint = (gap_low + gap_high) / 2
        print(f"  Genuine pairs stay below {gap_low:.3f} (95% of them).")
        print(f"  Impostor pairs stay above {gap_high:.3f} (95% of them).")
        print("  There is a clean gap -- put the threshold in the middle of it:\n")
        print(f"      FACE_DISTANCE_THRESHOLD={midpoint:.2f}")
    else:
        print("  The two distributions OVERLAP, which means some photos of different")
        print("  people look closer than some photos of the same person.")
        print("  Improve the photos (better light, face the camera, no heavy shadows)")
        print("  before trusting this. The least-bad value measured here is:\n")
        print(f"      FACE_DISTANCE_THRESHOLD={best_threshold:.2f}")

    print("\n  Put that line in .env and restart the app.")
    print("  Then test it for real: sign in as yourself, and try to sign in as")
    print("  somebody else. Adjust by 0.05 at a time.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
