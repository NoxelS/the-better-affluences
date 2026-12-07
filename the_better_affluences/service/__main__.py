"""Run the headless tool service. Configuration comes from the environment."""

import os

import uvicorn

from .app import DEFAULT_DATA_DIR, DEFAULT_PLAN_TTL_SECONDS, create_app


def main() -> None:
    uvicorn.run(
        create_app(
            data_dir=os.environ.get("AFFLUENCES_DATA_DIR", DEFAULT_DATA_DIR),
            plan_ttl_seconds=int(
                os.environ.get("AFFLUENCES_PLAN_TTL_SECONDS", DEFAULT_PLAN_TTL_SECONDS)
            ),
        ),
        host=os.environ.get("HOST", "0.0.0.0"),
        port=int(os.environ.get("PORT", "8080")),
    )


if __name__ == "__main__":
    main()
