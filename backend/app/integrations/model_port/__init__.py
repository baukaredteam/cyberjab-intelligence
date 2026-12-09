"""Provider-neutral model port (M7-C); only the mock adapter is shipped."""

from __future__ import annotations

from app.integrations.model_port.mock_adapter import MockModelPort
from app.integrations.model_port.port import MAX_COMPLETION, ModelPort, ModelPortError

__all__ = ["MAX_COMPLETION", "MockModelPort", "ModelPort", "ModelPortError"]
