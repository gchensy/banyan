"""FastAPI dependencies."""

from fastapi import Request

from .db.base import Database


def get_database(request: Request) -> Database:
    db: Database = request.app.state.db
    return db
