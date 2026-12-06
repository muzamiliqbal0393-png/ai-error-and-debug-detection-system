"""Uvicorn entry point: uvicorn main:app --app-dir backend --reload"""
from app.main import app

__all__ = ["app"]
