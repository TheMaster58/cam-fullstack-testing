"""Write the API description that the frontend's types are generated from.

Run it as `npm run api` in the frontend folder, which also generates the types.
"""

import json
from pathlib import Path

from cryptography.fernet import Fernet

from app.config import Settings
from app.main import create_app

TARGET = Path(__file__).parents[3] / "frontend" / "src" / "api" / "openapi.json"


def render() -> str:
    """Needs no .env: these values are never used."""
    settings = Settings(
        _env_file=None,
        database_url="postgresql+asyncpg://unused",
        redis_url="redis://unused",
        cam_secret_key=Fernet.generate_key().decode(),
        github_client_id="unused",
        github_client_secret="unused",
        github_oauth_callback_url="http://unused",
        frontend_origin="http://unused",
        admin_github_logins="unused",
    )
    return json.dumps(create_app(settings).openapi(), indent=2) + "\n"


if __name__ == "__main__":
    TARGET.write_text(render(), encoding="utf-8", newline="\n")
    print(f"wrote {TARGET}")
