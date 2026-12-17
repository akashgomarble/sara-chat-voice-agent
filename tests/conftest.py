from __future__ import annotations

import asyncio
from datetime import datetime
from pathlib import Path

import pytest

from sara.actor import Hub
from sara.brain import Brain
from sara.config import Settings
from sara.kb import KnowledgeBase
from sara.llm import ScriptedLLM
from sara.store import Store

ROOT = Path(__file__).resolve().parent.parent
NOW = datetime(2026, 12, 14, 11, 0)


@pytest.fixture
def kb() -> KnowledgeBase:
    return KnowledgeBase.load(ROOT / "kb" / "facts.yaml")


@pytest.fixture
def settings() -> Settings:
    return Settings(db_path=":memory:", debounce_s=0.05, debounce_max_s=0.4, llm="scripted")


class Env:
    def __init__(self, handler, json_handler=None, delay=0.0, settings=None, kb=None):
        self.settings = settings
        self.store = Store(":memory:")
        self.llm = ScriptedLLM(handler, json_handler, delay)
        self.kb = kb
        self.brain = Brain(settings, self.store, self.llm, kb, clock=lambda: NOW)
        self.hub = Hub(self.brain, self.store, settings)

    def actor(self, user="u1"):
        return self.hub.get(user)


@pytest.fixture
def make_env(settings, kb):
    def _make(handler=None, json_handler=None, delay=0.0, **over):
        handler = handler or (lambda call: "Theek hai.")
        return Env(handler, json_handler, delay, settings.with_(**over) if over else settings, kb)
    return _make
