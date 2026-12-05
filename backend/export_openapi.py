"""Write the frozen OpenAPI snapshot consumed by the analyst frontend."""

from __future__ import annotations

import json
from pathlib import Path

from app.core.config import AppEnv, AuthMode, Settings
from app.main import create_app


def main() -> None:
    settings = Settings(app_env=AppEnv.TEST, auth_mode=AuthMode.MOCK, _env_file=None)  # type: ignore[call-arg]
    snapshot = create_app(settings).openapi()
    target = Path(__file__).resolve().parents[1] / "contracts" / "analyst" / "openapi.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        json.dumps(snapshot, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    print(f"wrote {target}")


if __name__ == "__main__":
    main()
