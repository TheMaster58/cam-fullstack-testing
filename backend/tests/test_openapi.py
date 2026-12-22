from app.scripts.openapi import TARGET, render


def test_the_frontend_has_the_current_api_description() -> None:
    assert TARGET.read_text(encoding="utf-8") == render(), "run `npm run api` in the frontend folder"
