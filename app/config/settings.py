"""Application settings loaded from environment."""

import os


class Settings:
    def __init__(self):
        self.database_url = os.environ.get("DATABASE_URL", "")
        self.openai_api_key = os.environ.get("OPENAI_API_KEY", "")
        self.openai_model = os.environ.get("OPENAI_MODEL", "gpt-4o-mini")
        self.dailymed_api_key = os.environ.get("DAILYMED_API_KEY", "")
        self.flask_env = os.environ.get("FLASK_ENV", "production")
        self.flask_debug = os.environ.get("FLASK_DEBUG", "0") == "1"
        self.web_concurrency = int(os.environ.get("WEB_CONCURRENCY", "2"))
        self.gunicorn_timeout = int(os.environ.get("GUNICORN_TIMEOUT", "120"))

    @property
    def has_openai(self) -> bool:
        return bool(self.openai_api_key)

    @property
    def has_dailymed(self) -> bool:
        return bool(self.dailymed_api_key)
