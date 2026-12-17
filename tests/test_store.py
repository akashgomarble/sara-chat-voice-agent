from sara.store import Store


def mk():
    s = Store(":memory:")
    return s


def test_correction_supersedes_and_old_value_never_in_prompt_view():
    s = mk()
    s.add_memory("u", "daughter_wedding", "wedding in February")
    s.add_memory("u", "daughter_wedding", "wedding in March")
    active = s.active_memories("u")
    assert [m.value for m in active] == ["wedding in March"]
    pv = s.prompt_view("u")
    assert all("February" not in m.value for m in pv.memories)
    assert len(s.all_memories("u")) == 2


def test_forget_hard_deletes_memories_and_wipes_events_in_any_script():
    s = mk()
    e1 = s.add_event("u", "chat", "user", "meri beti ki shaadi march mein hai")
    s.add_event("u", "chat", "sara", "Arre wah, shaadi ki taiyari kaisi chal rahi hai?")
    s.add_event("u", "voice", "user", "dukaan theek chal rahi hai", )
    s.add_memory("u", "daughter_wedding", "daughter's wedding (shaadi) in March", source_event_id=e1)
    out = s.forget("u", ["shaadi", "wedding", "शादी"])
    assert out["memories"] and len(out["events"]) == 2
    pv = s.prompt_view("u")
    blob = " ".join(m.key + m.value for m in pv.memories) + " ".join(e.text for e in pv.events)
    assert "shaadi" not in blob and "wedding" not in blob and "दुकान" not in blob
    assert "dukaan" in blob                                   # unrelated content survives
    assert not any("shaadi" in m.value for m in s.all_memories("u"))     # hard delete, not a flag


def test_forget_does_not_touch_other_users():
    s = mk()
    s.add_event("a", "chat", "user", "secret loan")
    s.add_event("b", "chat", "user", "secret loan")
    s.forget("a", ["secret"])
    assert s.prompt_view("b").events and not s.prompt_view("a").events


def test_short_terms_ignored_to_avoid_wiping_everything():
    s = mk()
    s.add_event("u", "chat", "user", "I am at the shop")
    s.forget("u", ["a", "at", "I"])
    assert s.prompt_view("u").events


def test_forget_log_holds_ids_not_content():
    s = mk()
    s.add_event("u", "chat", "user", "my secret number")
    s.forget("u", ["secret"])
    row = s._q("SELECT * FROM forget_log").fetchone()
    assert "secret" not in str(dict(row))


def test_prompt_view_is_last_n_in_order():
    s = mk()
    for i in range(10):
        s.add_event("u", "chat", "user", f"m{i}")
    assert [e.text for e in s.prompt_view("u", 4).events] == ["m6", "m7", "m8", "m9"]


def test_sweep_closes_crashed_calls():
    s = mk()
    s.start_call("c1", "u")
    assert s.sweep_open_calls() == 1 and s.sweep_open_calls() == 0
