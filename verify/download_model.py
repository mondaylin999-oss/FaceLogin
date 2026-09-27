#!/usr/bin/env python
"""
FaceLogin -- fetch an InsightFace model pack into the project folder.

Why bother
----------
By default InsightFace downloads its model pack into ``~/.insightface`` the
first time a face is processed -- 326 MB, in the middle of somebody's first
sign-in attempt, and it fails outright on a machine with no internet access.

Running this once puts the pack in ``insightface_model/models/<name>/`` inside
the project. ``FaceService`` finds it there automatically (see
``_resolve_model_root``), so the app never downloads anything, starts fast, and
works completely offline. You can also copy that folder to another machine.

    python verify/download_model.py                 # buffalo_l (326 MB)
    python verify/download_model.py buffalo_sc      # 16 MB, much lighter
    python verify/download_model.py --list

Model packs
-----------
======================================================================
 buffalo_l   326 MB  SCRFD-10GF detector + ResNet50@WebFace600K
                     + 2d106 and 3d68 landmarks + gender/age
                     Most accurate. 3D landmarks give a direct head-pose
                     reading, which the liveness check prefers.
 buffalo_sc   16 MB  SCRFD-500MF detector + MBF@WebFace600K
                     Detection and recognition only -- no landmark or
                     attribute models.
======================================================================

Both produce 512-dimension embeddings, so the database format, the distance
maths and every stored embedding stay compatible between them. Only accuracy
differs -- re-measure your threshold after switching (verify/tune_threshold.py).

LICENCE: the InsightFace pretrained models are published for non-commercial
research purposes only. Check the upstream terms before shipping this
commercially.
"""

from __future__ import annotations

import argparse
import shutil
import sys
import tempfile
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
MODEL_DIR = PROJECT_ROOT / "insightface_model" / "models"

#: Official release assets, with a mirror as a fallback.
SOURCES: dict[str, tuple[str, ...]] = {
    "buffalo_l": (
        "https://github.com/deepinsight/insightface/releases/download/v0.7/buffalo_l.zip",
        "https://huggingface.co/public-data/insightface/resolve/main/models/buffalo_l.zip",
    ),
    "buffalo_sc": (
        "https://github.com/deepinsight/insightface/releases/download/v0.7/buffalo_sc.zip",
        "https://huggingface.co/public-data/insightface/resolve/main/models/buffalo_sc.zip",
    ),
    "buffalo_m": (
        "https://github.com/deepinsight/insightface/releases/download/v0.7/buffalo_m.zip",
    ),
    "buffalo_s": (
        "https://github.com/deepinsight/insightface/releases/download/v0.7/buffalo_s.zip",
    ),
}

APPROX_SIZE = {
    "buffalo_l": "326 MB",
    "buffalo_m": "313 MB",
    "buffalo_s": "159 MB",
    "buffalo_sc": "16 MB",
}


def _progress(done: int, total: int) -> None:
    if total <= 0:
        sys.stdout.write(f"\r  {done / 1_048_576:.1f} MB")
    else:
        pct = done * 100 // total
        bar = "#" * (pct // 3) + "." * (33 - pct // 3)
        sys.stdout.write(f"\r  [{bar}] {pct:3d}%  {done / 1_048_576:.1f} MB")
    sys.stdout.flush()


def download(url: str, target: Path) -> None:
    """Stream *url* to *target*, printing a progress bar."""
    request = urllib.request.Request(url, headers={"User-Agent": "FaceLogin/1.0"})
    with urllib.request.urlopen(request, timeout=60) as response:
        total = int(response.headers.get("Content-Length") or 0)
        done = 0
        with open(target, "wb") as handle:
            while True:
                chunk = response.read(262_144)
                if not chunk:
                    break
                handle.write(chunk)
                done += len(chunk)
                _progress(done, total)
    print()


def install(name: str, force: bool = False) -> int:
    if name not in SOURCES:
        print(f"Unknown model pack {name!r}. Known packs: {', '.join(sorted(SOURCES))}")
        return 1

    destination = MODEL_DIR / name
    if destination.is_dir() and any(destination.glob("*.onnx")) and not force:
        files = sorted(p.name for p in destination.glob("*.onnx"))
        print(f"{name} is already installed at {destination}")
        print("  " + ", ".join(files))
        print("Use --force to download it again.")
        return 0

    MODEL_DIR.mkdir(parents=True, exist_ok=True)
    print(f"Downloading {name} (~{APPROX_SIZE.get(name, 'unknown size')})")

    with tempfile.TemporaryDirectory() as tmp:
        archive = Path(tmp) / f"{name}.zip"
        last_error: Exception | None = None
        for url in SOURCES[name]:
            print(f"  from {url}")
            try:
                download(url, archive)
                last_error = None
                break
            except (urllib.error.URLError, urllib.error.HTTPError, OSError) as exc:
                print(f"  failed: {exc}")
                last_error = exc
        if last_error is not None:
            print("\nCould not download the model pack.")
            print("Check your internet connection or any proxy, or download the zip")
            print("by hand and unzip it into:")
            print(f"  {destination}")
            return 1

        print("Extracting...")
        if destination.is_dir():
            shutil.rmtree(destination)
        destination.mkdir(parents=True)
        with zipfile.ZipFile(archive) as zf:
            # The archives are inconsistent: some contain a top-level folder,
            # some are flat. Normalise to <models>/<name>/*.onnx either way.
            names = zf.namelist()
            prefix = f"{name}/"
            nested = all(n.startswith(prefix) for n in names if not n.endswith("/"))
            for member in names:
                if member.endswith("/"):
                    continue
                relative = member[len(prefix) :] if nested else member
                if not relative or ".." in relative or Path(relative).is_absolute():
                    continue  # never trust a path out of an archive
                out = destination / Path(relative).name
                with zf.open(member) as src, open(out, "wb") as dst:
                    shutil.copyfileobj(src, dst)

    installed = sorted(p.name for p in destination.glob("*.onnx"))
    if not installed:
        print(f"The archive contained no .onnx files. Check {destination}")
        return 1

    total_mb = sum(p.stat().st_size for p in destination.glob("*")) / 1_048_576
    print(f"\nInstalled {name} -> {destination}  ({total_mb:.1f} MB)")
    for filename in installed:
        print(f"  {filename}")
    print("\nThe app finds this automatically. To be explicit, put this in .env:")
    print(f"  INSIGHTFACE_MODEL={name}")
    if name == "buffalo_sc":
        print("\nNOTE: buffalo_sc has no landmark model, so head pose is estimated")
        print("from the five detector keypoints instead. Liveness still works.")
        print("Re-measure your threshold:  python verify/tune_threshold.py samples/")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Download an InsightFace model pack into insightface_model/models/."
    )
    parser.add_argument(
        "model", nargs="?", default="buffalo_l", help="pack name (default: buffalo_l)"
    )
    parser.add_argument(
        "--force", action="store_true", help="re-download even if present"
    )
    parser.add_argument("--list", action="store_true", help="list known packs and exit")
    args = parser.parse_args()

    if args.list:
        print(f"{'pack':<12} {'size':>8}   installed")
        for name in sorted(SOURCES):
            here = MODEL_DIR / name
            state = "yes" if here.is_dir() and any(here.glob("*.onnx")) else "no"
            print(f"{name:<12} {APPROX_SIZE.get(name, '?'):>8}   {state}")
        return 0

    return install(args.model, force=args.force)


if __name__ == "__main__":
    raise SystemExit(main())
