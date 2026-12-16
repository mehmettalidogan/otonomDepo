"""Hesaba ait depo dosyası. İş kuralı burada yok; yalnızca JSON okunur ve yazılır."""

import json
from pathlib import Path
from typing import Any


class DepotFile:
    """Bir kullanıcının depo anlığını diske yazar."""

    def __init__(self, path: Path) -> None:
        self.path = path

    def exists(self) -> bool:
        return self.path.exists()

    def read(self) -> dict[str, Any]:
        parsed = json.loads(self.path.read_text(encoding="utf-8"))
        if not isinstance(parsed, dict):
            raise ValueError("depo dosyası bozuk")
        return parsed

    def write(self, document: dict[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(".tmp")
        temporary.write_text(json.dumps(document, ensure_ascii=False, indent=2), encoding="utf-8")
        temporary.replace(self.path)
