"""db.py — SQLite engine partagé pour les rapports analytiques."""
import os
from sqlmodel import SQLModel, Session, create_engine

_DB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "trado_reports.db")
_engine = create_engine(
    f"sqlite:///{_DB_PATH}",
    connect_args={"check_same_thread": False},
    echo=False,
)


def init_db() -> None:
    SQLModel.metadata.create_all(_engine)


def get_session():
    with Session(_engine) as session:
        yield session
