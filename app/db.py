from datetime import datetime, timezone
from sqlalchemy import Column, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint, create_engine
from sqlalchemy.orm import declarative_base, relationship, sessionmaker
import os

DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///./ndr_rescue.db")
connect_args = {"check_same_thread": False} if DATABASE_URL.startswith("sqlite") else {}

engine = create_engine(DATABASE_URL, connect_args=connect_args)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()


def utc_now():
    return datetime.now(timezone.utc)


class Shipment(Base):
    __tablename__ = "shipments"

    id = Column(Integer, primary_key=True, index=True)
    awb = Column(String(64), unique=True, nullable=False, index=True)
    brand_id = Column(String(64), nullable=True)
    failure_reason = Column(String(64), nullable=True)
    language = Column(String(16), default="en")
    status = Column(String(32), default="ndr_open")
    opted_out = Column(Integer, default=0)
    human_takeover = Column(Integer, default=0)
    updated_at = Column(DateTime, default=utc_now, onupdate=utc_now)

    conversations = relationship("Conversation", back_populates="shipment")


class Conversation(Base):
    __tablename__ = "conversations"

    id = Column(String(64), primary_key=True)
    shipment_id = Column(Integer, ForeignKey("shipments.id"), nullable=False)
    channel = Column(String(32), default="whatsapp_web")
    status = Column(String(32), default="active")
    reminder_sent = Column(Integer, default=0)
    structured_outcome_json = Column(Text, nullable=True)
    created_at = Column(DateTime, default=utc_now)

    shipment = relationship("Shipment", back_populates="conversations")
    messages = relationship("Message", back_populates="conversation")


class Message(Base):
    __tablename__ = "messages"

    id = Column(Integer, primary_key=True, index=True)
    conversation_id = Column(String(64), ForeignKey("conversations.id"), nullable=False)
    sender = Column(String(16), nullable=False)  # customer | agent | ops
    text_masked = Column(Text, nullable=False)
    created_at = Column(DateTime, default=utc_now)

    conversation = relationship("Conversation", back_populates="messages")


class WritebackAttempt(Base):
    __tablename__ = "writeback_attempts"
    __table_args__ = (UniqueConstraint("idempotency_key", name="uq_writeback_idempotency"),)

    id = Column(Integer, primary_key=True, index=True)
    awb = Column(String(64), nullable=False, index=True)
    idempotency_key = Column(String(128), nullable=False)
    action_type = Column(String(32), nullable=False)
    payload_hash = Column(String(64), nullable=False)
    status = Column(String(32), default="attempted")  # attempted | confirmed | needs_reconcile | failed
    tms_response_json = Column(Text, nullable=True)
    created_at = Column(DateTime, default=utc_now)
    updated_at = Column(DateTime, default=utc_now, onupdate=utc_now)


class TimelineEvent(Base):
    __tablename__ = "timeline_events"

    id = Column(Integer, primary_key=True, index=True)
    awb = Column(String(64), nullable=False, index=True)
    event_type = Column(String(64), nullable=False)
    details_json = Column(Text, nullable=True)
    created_at = Column(DateTime, default=utc_now)


def init_db():
    Base.metadata.create_all(bind=engine)
