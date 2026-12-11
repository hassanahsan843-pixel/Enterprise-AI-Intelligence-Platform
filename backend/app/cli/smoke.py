"""End-to-end smoke check of the running stack, executed inside the backend-api container."""

import json
import os
import sys
import time
import urllib.request

from app.workers.default import default_ping
from app.workers.ingestion import ingestion_ping

API = "http://127.0.0.1:8000"
MODEL_SERVER = os.environ.get("EAP_SMOKE_MODEL_SERVER", "http://model-server:8100")
FRONTEND = os.environ.get("EAP_SMOKE_FRONTEND", "http://frontend:3000")


def fetch(url: str, payload: object | None = None, timeout: float = 10) -> tuple[int, str]:
    data = None if payload is None else json.dumps(payload).encode()
    request = urllib.request.Request(  # noqa: S310 - fixed internal http URLs
        url, data=data, headers={"Content-Type": "application/json"}
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310
        return response.status, response.read().decode()


def main() -> int:
    status, body = fetch(f"{API}/readyz")
    print("readyz", status, body)

    status, _ = fetch(f"{FRONTEND}/chat")
    print("frontend /chat", status)
    status, body = fetch(f"{FRONTEND}/backend/healthz")
    print("frontend -> api proxy", status, body)

    token = f"smoke-{int(time.time())}"
    default_ping.send(token)
    ingestion_ping.send(token)
    print(f"queued worker pings, token {token}")

    # First call downloads the model, so allow a long timeout.
    status, body = fetch(f"{MODEL_SERVER}/embed", {"texts": ["annual leave policy"]}, 1800)
    result = json.loads(body)
    print("embed", status, "dim", result["dim"], result["model_version"])
    return 0 if result["dim"] == 1024 else 1


if __name__ == "__main__":
    sys.exit(main())
