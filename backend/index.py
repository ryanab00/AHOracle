"""Vercel entrypoint: exposes the FastAPI app for serverless deployment.

Locally, keep using:  uvicorn ahoracle.api.main:app --reload
"""
from ahoracle.api.main import app  # noqa: F401
