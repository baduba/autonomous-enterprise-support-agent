# Contracts

Snapshot of both HTTP contracts, generated from the applications themselves:

- `openapi.json` — AESA API (`/api/v1`)
- `openapi-sandbox.json` — simulated corporate systems (`/v1`)

Regenerate:

```bash
python - <<'PY'
import json, pathlib
from aesa_api.main import create_app
from aesa_sandbox.main import create_app as sandbox_app
from aesa_core.config import Settings

settings = Settings(env="test", jwt_secret="x" * 40)
api = create_app(settings).openapi()
sandbox = sandbox_app(settings).openapi()
pathlib.Path("packages/contracts/openapi.json").write_text(json.dumps(api, indent=2))
pathlib.Path("packages/contracts/openapi-sandbox.json").write_text(json.dumps(sandbox, indent=2))
PY
```

The `tests/contract` suite asserts the live apps still expose the documented paths, so a
breaking change fails CI instead of silently updating a snapshot.
