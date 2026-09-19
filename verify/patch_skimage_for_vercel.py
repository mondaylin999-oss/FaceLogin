"""Make scikit-image's lazy imports compatible with Vercel packaging.

Vercel removes ``.pyi`` typing stubs from Python function bundles. Recent
scikit-image releases use those stubs at runtime through ``lazy_loader``, so
``from skimage import transform`` fails after deployment. InsightFace only
needs ``SimilarityTransform`` from that package; importing it directly avoids
the missing runtime stub without changing face-recognition behaviour.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path


def _replace(path: Path, old: str, new: str) -> None:
    source = path.read_text(encoding="utf-8")
    if new in source:
        return
    if old not in source:
        raise RuntimeError(f"Expected lazy-loader statement was not found in {path}")
    path.write_text(source.replace(old, new), encoding="utf-8")


def main() -> None:
    spec = importlib.util.find_spec("skimage")
    if spec is None or spec.origin is None:
        raise RuntimeError("scikit-image is not installed")

    package_dir = Path(spec.origin).parent
    _replace(
        package_dir / "transform" / "__init__.py",
        "__getattr__, __dir__, __all__ = _lazy.attach_stub(__name__, __file__)",
        "from ._geometric import SimilarityTransform\n\n__all__ = [\"SimilarityTransform\"]",
    )
    _replace(
        package_dir / "__init__.py",
        "__getattr__, *_ = _lazy.attach_stub(__name__, __file__)",
        "from . import transform",
    )
    print(f"Patched scikit-image lazy imports in {package_dir}")


if __name__ == "__main__":
    main()
