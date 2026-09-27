from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from random import Random
from typing import Any, Mapping, MutableMapping


class SystemClock:
    """Clock implementation used when the app is running normally."""

    def now(self):
        return datetime.now(timezone.utc)

    def utcnow(self):
        return datetime.now(timezone.utc)


class SystemRandomGenerator:
    """Thin wrapper around Python's random generator."""

    def __init__(self, generator: Random | None = None) -> None:
        self._generator = generator or Random()

    def random(self) -> float:
        return self._generator.random()

    def randint(self, a: int, b: int) -> int:
        return self._generator.randint(a, b)

    def choice(self, seq):
        return self._generator.choice(seq)

    def shuffle(self, seq):
        self._generator.shuffle(seq)
        return seq


class FilesystemStorage:
    """Default storage strategy for generated artifacts."""

    def save(self, path: str, payload: Any, *, overwrite: bool = True) -> str:
        from pathlib import Path

        target = Path(path)
        if target.parent and not target.parent.exists():
            target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("wb") as handle:
            if hasattr(payload, "read"):
                payload = payload.read()
            if isinstance(payload, str):
                handle.write(payload.encode())
            else:
                handle.write(payload)
        return str(target)

    def delete(self, path: str) -> bool:
        from pathlib import Path

        target = Path(path)
        if not target.exists():
            return False
        target.unlink()
        return True

    def exists(self, path: str) -> bool:
        from pathlib import Path

        return Path(path).exists()


@dataclass
class AppDependencies:
    """Concrete dependency set used by the Flask app and its services."""

    face_recognition: Any = None
    database: Any = None
    clock: Any = SystemClock()
    random: Any = field(default_factory=SystemRandomGenerator)
    storage: Any = field(default_factory=FilesystemStorage)

    @classmethod
    def from_mapping(cls, value: Any | None) -> "AppDependencies":
        if value is None:
            return cls()
        if isinstance(value, cls):
            return value
        if hasattr(value, "__dict__") and not isinstance(value, Mapping):
            value = vars(value)
        if not isinstance(value, Mapping):
            raise TypeError(
                "dependencies must be a mapping-like object or AppDependencies"
            )

        data = dict(value)
        return cls(
            face_recognition=data.get("face_recognition", data.get("face_service")),
            database=data.get("database"),
            clock=data.get("clock"),
            random=data.get("random"),
            storage=data.get("storage"),
        )

    def apply_to_config(
        self, config: MutableMapping[str, Any]
    ) -> MutableMapping[str, Any]:
        config["APP_DEPENDENCIES"] = self
        if self.face_recognition is not None:
            config["FACE_RECOGNITION_SERVICE"] = self.face_recognition
            config["FACE_RECOGNITION"] = self.face_recognition
        if self.database is not None:
            config["DATABASE_SERVICE"] = self.database
            config["DATABASE"] = self.database
            config["DB"] = self.database
        if self.clock is not None:
            config["CLOCK_SERVICE"] = self.clock
            config["CLOCK"] = self.clock
        if self.random is not None:
            config["RANDOM_SERVICE"] = self.random
            config["RANDOM"] = self.random
        if self.storage is not None:
            config["STORAGE_SERVICE"] = self.storage
            config["STORAGE"] = self.storage
        return config

    def resolve_face_recognition(self, fallback: Any = None) -> Any:
        return self.face_recognition if self.face_recognition is not None else fallback

    def resolve_database(self, fallback: Any = None) -> Any:
        return self.database if self.database is not None else fallback

    def resolve_clock(self, fallback: Any = None) -> Any:
        return self.clock if self.clock is not None else fallback

    def resolve_random(self, fallback: Any = None) -> Any:
        return self.random if self.random is not None else fallback

    def resolve_storage(self, fallback: Any = None) -> Any:
        return self.storage if self.storage is not None else fallback
