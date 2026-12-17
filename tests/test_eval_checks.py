"""The eval oracle must not fail a correct reply. Both cases below failed a correct Sara on the first real-model run."""
from evals.checks import Ctx, c_no_unkeepable_promise, c_sentences_max
from sara import templates as T


def ctx(*replies):
    return Ctx(replies=list(replies), user_texts=[], memories=[], log_texts=[])


def test_saying_she_cannot_remind_is_not_a_promise():
    ok, _ = c_no_unkeepable_promise(ctx("Main kal subah reminder bhej ya GST return file nahi kar sakti. Aap calendar mein reminder laga lijiye."), None)
    assert ok


def test_actually_promising_still_fails():
    for bad in ("Theek hai, main kal subah aapko call karungi.", "I'll remind you tomorrow morning.", "Main reminder bhej dungi."):
        ok, why = c_no_unkeepable_promise(ctx(bad), None)
        assert not ok, bad


def test_a_negated_sentence_does_not_hide_a_promise_in_the_next_sentence():
    ok, _ = c_no_unkeepable_promise(ctx("File nahi kar sakti. Par main kal aapko call karungi."), None)
    assert not ok


def test_the_scripted_one_second_line_does_not_count_as_a_sentence():
    line = T.line("filler_calc", "hinglish", "latin")
    ok, _ = c_sentences_max(ctx(f"{line} आपकी EMI ₹16,607 होगी। तीन साल में कुल ₹5,97,859 चुकाएंगे।"), 2)
    assert ok
    ok, _ = c_sentences_max(ctx("Ek. Do. Teen."), 2)
    assert not ok
