"""Headless tool service for desk booking; see docs/tool-service.md."""

from .app import create_app

__all__ = ["create_app"]
