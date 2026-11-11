"""Run the development API using validated local settings."""

import uvicorn

from soundhub_api.config import get_settings


def main() -> None:
    settings = get_settings()
    uvicorn.run(
        "soundhub_api.main:app",
        host=settings.host,
        port=settings.port,
        log_level=settings.log_level,
        reload=settings.environment == "development",
    )


if __name__ == "__main__":
    main()
