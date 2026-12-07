"""Export docs/openapi.json from the application factory (no database connection is needed)."""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.config import Settings  # noqa: E402
from app.main import create_app  # noqa: E402


def main() -> int:
    out = Path(os.environ.get("OPENAPI_OUT", ROOT / "docs" / "openapi.json"))
    out.parent.mkdir(parents=True, exist_ok=True)
    app = create_app(Settings(database_url="", iam_mode="stub"))
    spec = app.openapi()
    out.write_text(json.dumps(spec, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {out} paths={len(spec['paths'])} schemas={len(spec['components']['schemas'])} bytes={out.stat().st_size}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())