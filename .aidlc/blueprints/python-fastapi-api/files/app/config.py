import os


class Settings:
    """All configuration comes from environment variables (see .env.example)."""
    app_name: str = os.environ.get("APP_NAME", "{{name}}")
    port: int = int(os.environ.get("PORT", "8000"))


settings = Settings()
