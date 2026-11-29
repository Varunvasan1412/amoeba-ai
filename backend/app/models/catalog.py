"""Entity catalog: the single source of truth for what screens and data a client's app has.

Built automatically by scripts/trace_mapper (crawl the running app, then AI labels),
then reviewed by an admin. Navigation, CRUD and reports read from here.
"""
from datetime import datetime, timezone
from typing import List, Optional

from sqlalchemy import Column, DateTime, JSON, UniqueConstraint, text
from sqlmodel import Field, SQLModel


def _now():
    return datetime.now(timezone.utc)


class CatalogEntity(SQLModel, table=True):
    """One screen of the client app, in the users' own words."""
    __tablename__ = "catalog_entity"
    __table_args__ = (UniqueConstraint("client_id", "url", name="uix_catalog_entity_client_url"),)

    id: Optional[int] = Field(default=None, primary_key=True)
    client_id: int = Field(index=True)

    name: str                                   # "Quotation"
    description: Optional[str] = None
    synonyms: List[str] = Field(default=[], sa_column=Column(JSON))   # ["QT", "quotes", ...]
    menu_path: Optional[str] = None             # "Sales > Quotation"

    url: str                                    # app-relative: "quotation/quotationlist"
    kind: str = Field(default="transaction")    # transaction | master | report | form
    actions: List[str] = Field(default=[], sa_column=Column(JSON))    # navigate, list, create, ...

    primary_table: Optional[str] = None         # "enquiry_header"
    related_tables: List[str] = Field(default=[], sa_column=Column(JSON))
    filters: List[str] = Field(default=[], sa_column=Column(JSON))    # SQL conditions the page applies
    stage: Optional[str] = None                 # "enquiry_status_id = 0 (Pending Quotation)"

    confidence: str = Field(default="medium")   # high | medium | low (from the trace)
    status: str = Field(default="draft", index=True)  # draft | approved | rejected
    source: str = Field(default="trace")        # trace | manual

    created_at: datetime = Field(default_factory=_now, sa_column=Column(DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP")))
    updated_at: datetime = Field(default_factory=_now, sa_column=Column(DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP")))


class CatalogLink(SQLModel, table=True):
    """A verified link between two client tables (the client DB usually has no foreign keys),
    or a fixed list of choices for a column (e.g. salary_type: 1=Monthly, 2=Weekly)."""
    __tablename__ = "catalog_link"
    __table_args__ = (UniqueConstraint("client_id", "child_table", "column", name="uix_catalog_link_client_col"),)

    id: Optional[int] = Field(default=None, primary_key=True)
    client_id: int = Field(index=True)

    child_table: str                            # "employee"
    column: str                                 # "city_id"
    parent_table: Optional[str] = None          # "city" (None for fixed choices)
    parent_key: Optional[str] = None            # "id"
    display_column: Optional[str] = None        # "name": what users type and see
    choices: Optional[dict] = Field(default=None, sa_column=Column(JSON))  # {"1": "Monthly", ...}

    evidence: Optional[str] = None              # "used by the app (join seen at runtime)"
    confidence: str = Field(default="medium")
    status: str = Field(default="draft", index=True)  # draft | approved | rejected


class AnswerFeedback(SQLModel, table=True):
    """A user's thumbs up/down on an assistant answer, kept for review: real questions that went wrong."""
    __tablename__ = "answer_feedback"

    id: Optional[int] = Field(default=None, primary_key=True)
    client_id: int = Field(index=True)
    session_id: Optional[str] = Field(default=None, index=True)
    question: str
    answer: str
    actions: Optional[list] = Field(default=None, sa_column=Column(JSON))  # what the answer did (navigate, table...)
    rating: str = Field(default="down", index=True)                         # up | down
    comment: Optional[str] = None
    status: str = Field(default="new", index=True)                          # new | reviewed
    created_at: datetime = Field(default_factory=_now, sa_column=Column(DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP")))


class MeaningChoice(SQLModel, table=True):
    """A user picked which screen a phrase meant ("pending invoices" -> Invoice Ageing) from the "Did you mean"
    buttons. After the same pick LEARN_AFTER times in a row, that screen becomes this client's default."""
    __tablename__ = "meaning_choice"

    id: Optional[int] = Field(default=None, primary_key=True)
    client_id: int = Field(index=True)
    phrase: str = Field(index=True)          # normalised: "pending invoice"
    entity_id: int                            # the CatalogEntity the user chose
    created_at: datetime = Field(default_factory=_now, sa_column=Column(DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP")))
