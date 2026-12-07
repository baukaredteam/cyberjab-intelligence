"""Write the frozen operator OpenAPI snapshot consumed by operator clients."""

from __future__ import annotations

import json
from pathlib import Path

from app.core.config import AppEnv, AuthMode, Settings
from app.operator_main import create_operator_app


def main() -> None:
    settings = Settings(
        app_env=AppEnv.TEST,
        auth_mode=AuthMode.MOCK,
        enable_operator_api=True,
        _env_file=None,  # type: ignore[call-arg]
    )
    snapshot = create_operator_app(settings).openapi()
    target = (
        Path(__file__).resolve().parents[1] / "contracts" / "operator" / "openapi.json"
    )
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        json.dumps(snapshot, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    print(f"wrote {target}")


if __name__ == "__main__":
    main()
