"""Models copy the "[e12]" label from the prompt into the JSON they return. That must not lose a memory."""
import pytest

from sara import memory as M
from sara.memory import _event_id

from .helpers import json_router


@pytest.mark.parametrize("raw,expected", [(2, 2), ("2", 2), ("e2", 2), ("E2", 2), ("[e2]", 2), (" e 12 ", 12), (3.0, 3)])
def test_event_ids_in_every_shape_models_produce(raw, expected):
    assert _event_id(raw) == expected


@pytest.mark.parametrize("raw", ["", "abc", "e", None, True, "e2x"])
def test_unreadable_event_ids_are_rejected(raw):
    with pytest.raises((ValueError, TypeError)):
        _event_id(raw)


async def test_a_correction_whose_source_id_is_labelled_e2_still_replaces_the_old_value(make_env):
    def extract(system, user):
        if "Existing memories:\n(none)" in user:
            return {"ops": [{"op": "add", "key": "shop_location", "value": "Saree shop in Pune.", "source_event_id": "e1", "event_date": None}]}
        return {"ops": [{"op": "update", "key": "shop_location", "value": "Saree shop in Nashik.", "source_event_id": "e2", "event_date": None}]}
    env = make_env(lambda c: "Theek hai.", json_handler=json_router(extract=extract))
    env.store.add_event("u1", "chat", "user", "meri dukaan Pune mein hai, sarees ki")
    await M.extract_memories(env.llm, env.store, "u1")
    env.store.add_event("u1", "chat", "user", "arre sorry, Pune nahi, Nashik mein hai")
    await M.extract_memories(env.llm, env.store, "u1")
    assert [m.value for m in env.store.active_memories("u1")] == ["Saree shop in Nashik."]
