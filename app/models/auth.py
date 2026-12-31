from sqlalchemy import String
from sqlalchemy.orm import Mapped, mapped_column

from app.models._base import AbstractBase


class User(AbstractBase):
    __tablename__ = "users"

    email: Mapped[str] = mapped_column(String, unique=True, index=True)
    password_hash: Mapped[str]
