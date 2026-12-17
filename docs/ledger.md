# Claim → evidence ledger

Every claim in the README and design note, and what backs it. "**Not tested**" means exactly that.
Run everything with `uv run pytest` (573 tests, ~30 s, no network, no keys).

## Part A: chat

| claim | evidence |
|---|---|
| EMI is exact | `test_emi.py::test_vectors[…]` (6 vectors, independently verified: ₹16,607 / 21,494 / 8,333 / 101,000 / 43,391 / 9,985), `test_last_instalment_absorbs_drift_and_total_is_consistent` |
| The model cannot state a different EMI than the tool | `test_brain.py::test_model_cannot_state_a_different_emi_than_the_tool`, `test_emi_goes_through_tool_and_reply_states_exact_figure` |
| The tool refuses numbers the user never said | `test_tool_rejects_numbers_the_user_never_said`, `test_tool_rejects_rate_the_user_never_gave` |
| "2 rupaye sekda" = 2% a month; flat rates show the real cost | `test_numbers.py::test_percent[2 rupaye sekda-2]`, `test_brain.py::test_informal_monthly_rate_is_understood`, `test_flat_rate_reports_real_yearly_cost`, `test_emi.py::test_flat_rate_is_much_more_expensive_than_it_sounds` |
| No invented rate / amount / year reaches the user | `test_guard.py::test_invented_percent_fails`, `…amount…`, `…year…`; `test_brain.py::test_invented_rate_never_reaches_the_user` |
| Numbers compared by value, in any form ("barah percent" = 12%) | `test_guard.py::test_number_words_are_compared_by_value`, `test_numbers.py::test_words_roundtrip_exhaustive_1_to_100` |
| The old GST slabs can't come back | `test_guard.py::test_old_gst_slab_fails_as_unsupported`, `test_kb.py::test_repo_rate_fact_is_current` |
| Sara never says "ask your CA", but may mention a CA legitimately | `test_guard.py::test_ca_brush_off_blocked[…]` (6 phrasings, incl. Hindi), `test_ca_mentioned_legitimately_is_allowed`, `test_brain.py::test_ca_brush_off_is_rewritten` |
| 1-3 sentences, no markdown | `test_guard.py::test_too_long`, `test_markdown`; `test_brain.py::test_too_long_reply_is_trimmed_after_second_failure` |
| Language: sticky, switches on 2 turns or on request | `test_lang.py::test_sticky_does_not_flip_on_one_english_message`, `test_switches_after_two_consecutive_turns`, `test_explicit_request_switches_immediately` |
| Replies in the user's script | `test_lang.py::test_reply_script_mirrors_user`, `test_guard.py::test_script_enforced` |
| A correction replaces the old value everywhere | `test_store.py::test_correction_supersedes_and_old_value_never_in_prompt_view`, `test_cross_channel.py::test_correction_replaces_old_value_everywhere` |
| **Forget** is complete: memory, events, any script | `test_store.py::test_forget_hard_deletes_memories_and_wipes_events_in_any_script`, `test_cross_channel.py::test_forgotten_text_not_in_any_stored_row`, `test_forget_removes_a_call_fact_from_the_next_chat_prompt` |
| Forget never calls the model; a mixed forget+question still answers the question | `test_brain.py::test_forget_is_deterministic_and_never_calls_the_model`, `test_forget_with_a_question_still_leaks_nothing_into_the_prompt` |
| Forget doesn't touch other users; short terms can't wipe everything | `test_store.py::test_forget_does_not_touch_other_users`, `test_short_terms_ignored_to_avoid_wiping_everything` |
| A background extraction can't resurrect a forgotten fact | `test_cross_channel.py::test_extraction_does_not_resurrect_a_forgotten_fact` |
| 3 messages in a row → one reply | `test_actor.py::test_three_messages_in_a_row_get_one_reply` |
| A message mid-reply cancels the draft; one reply covers both | `test_new_message_mid_reply_cancels_draft_and_one_reply_covers_both` |
| Overlap invariants hold under chaos | `test_random_interleavings_hold_the_invariants[0-24]` (25 seeded interleavings) |
| No starvation; the model failing commits an honest fallback | `test_starvation_rule_turn_eventually_commits`, `test_llm_failure_commits_honest_fallback_and_keeps_invariants` |
| Feminine Hindi; no unkeepable promises | `test_guard.py::test_masculine_self_reference_flagged[…]`, `test_feminine_forms_pass`, `test_unkeepable_promises_blocked[…]` |
| KB facts are sourced, dated, not expired; unverified topics never served | `test_kb.py::test_all_served_facts_have_source_and_as_of`, `test_unverified_status_never_served`, `test_review_dates_not_expired_today` |
| **KB facts are correct** | **Not tested.** 0 of 29 facts are human-verified; `sara doctor` says so. They were researched from primary sources, not opened one by one by a person |
| Wording quality, tone, "sounds human" | **Not tested** against a real model. See `docs/eval-report.md` |

## Part B: voice

| claim | evidence |
|---|---|
| Same Sara on both channels: shared memory, language, history, one cached prefix | `test_cross_channel.py::test_said_on_a_call_known_in_chat`, `…in_chat_known_on_the_call`, `test_language_state_is_shared_across_channels`, `test_same_system_prefix_on_both_channels_so_one_prompt_cache` |
| Call summaries reach the next chat | `test_call_summary_is_in_chat_prompt` |
| Voice: a bad sentence is replaced *before* it is spoken | `test_brain.py::test_voice_invented_number_is_replaced_by_safe_line_and_generation_stops` |
| Voice replies capped at 2 sentences, streamed | `test_voice_streams_sentences_and_stops_at_voice_limit` |
| Numbers heard through speech are read back before an EMI | `test_brain.py::test_voice_numbers_from_speech_are_read_back_before_use`, `test_typed_numbers_need_no_readback`, `test_voice_core.py::test_emi_on_a_call_reads_back_before_computing` |
| Digits are spoken as words | `test_numbers.py::test_to_hindi_words[16607-solah hazaar chhe sau saat]`, `test_verbalise_leaves_no_digits_or_symbols` |
| Only what was actually played is logged | `test_voice_core.py::test_all_spoken`, `…cut_after_first_sentence`, `…cut_mid_second_sentence…`, `test_greeting_is_logged_only_when_spoken`, `test_voice_pipeline.py::test_played_text_is_what_gets_logged`, `test_interruption_logs_only_what_played_and_keeps_user_turn_open` |
| An interrupted draft leaves the user's turn open for the restart | `test_interrupted_draft_leaves_user_turn_unanswered_for_the_restart` |
| "hello?" into silence is answered; "hello?" while thinking isn't a new question | `test_hello_into_silence_gets_an_answer`, `test_hello_while_sara_is_thinking_is_not_a_new_question` |
| Idle: check-in then polite hang-up | `test_idle_checkin_then_hangup`, `test_idle_reset_by_caller` |
| Chat typed during a call goes to the call | `test_chat_typed_during_call_is_routed_to_the_call`, `test_actor.py::test_chat_during_a_call_is_routed_to_the_call_not_answered_in_parallel` |
| Pipecat adapter works against real Pipecat frames; real Silero VAD + Smart Turn build | `test_voice_pipeline.py` (6 tests) |
| Latency math uses only measured marks | `test_stages_only_from_measured_marks`, `test_percentiles` |
| Dropped-call reconnect line | line tested (`test_resumed_call_uses_reconnect_line`); the **reconnect-within-30-s flow itself is not tested** |
| Barge-in: the caller's voice cuts Sara off after ~0.5 s, her model request and audio stop, and what she did not get to say is not logged as said | `BargeInStart` unit tests, `test_voice_pipeline.py` (barge-in section); **real audio**: `scripts/voice_loopback.py --script bargein` (3/3 runs, numbers in `docs/latency-report.md`) |
| Call works in a browser, STT/TTS quality, any real latency | **Not tested.** No Sarvam key was available. See `docs/latency-report.md` |

## Beyond the brief

Things a careful person would hit that the brief didn't mention, and what was done:

1. **"2 rupaye sekda" is 2% *per month*.** A model reading it as 2% a year halves the EMI. Handled in `numbers.py` + the tool, tested.
2. **Flat vs reducing rate.** "10% flat for 5 years" is ~17.3% effective. The tool reports the real yearly cost.
3. **Speech-to-text mishears numbers** ("pachees" ≠ "pachas", 25k vs 50k). On a call, heard numbers are read back and confirmed before any EMI. Typed numbers aren't, because they aren't misheard.
4. **Sara is a woman.** Hindi self-reference (karungi, sakti hoon) is checked; "karunga" is rejected.
5. **Unkeepable promises.** Sara can't call, message or file anything; "I'll remind you" is blocked.
6. **Relative dates rot.** "Wedding in March" is stale in April; past-dated memories prompt "how did it go?".
7. **Forget is a security property**, not a UX one: hard delete, every script, before generation, never through the model.
8. **Chat during a call** is a real situation; routing it into the call avoids two Saras answering at once.
9. **The 2025 tax law renumbering** (44AD → s.58, 43B(h) → s.37(2)(g)): the KB uses the current section numbers.
10. **The eval oracle is deliberately not the guard**, so passing the eval isn't the guard agreeing with itself.

## Not built (ideas in `DIFFERENTIATORS.md`)

Speaker-on privacy rule, automatic interruption-latency stage, synthetic-voice test callers, per-user ₹ cost tracking, a retraction case.


## Added with the resilience and live-voice work

| claim | backed by |
|---|---|
| Nothing is retried after output reached the caller (commit point) | `test_a_stream_that_dies_after_output_is_never_retried_silently` |
| A slow first request is hedged on a call and the loser's request is closed | `test_hedge_fires_when_the_first_attempt_is_slow_and_the_faster_one_wins` |
| Auth failure fails over; a 400 is not masked; all-fail raises `LLMUnavailable` | `test_auth_failure_fails_over_...`, `test_a_bug_style_400_is_not_masked`, `test_all_attempts_failing_...` |
| A reply cut by `max_tokens` is never spoken/shown mid-word | `test_voice_never_speaks_a_cut_off_sentence`, `test_chat_truncated_twice_keeps_only_complete_sentences` |
| Voice is never silent when the model is empty or dead | `test_voice_empty_reply_is_never_silence`, `test_model_outage_on_a_call_speaks_an_honest_line_and_is_traced` |
| Bad tool calls become corrective messages | `test_unknown_tool_...`, `test_calc_emi_with_missing_arguments_...`, `test_calc_emi_crash_is_contained_...` |
| Barge-in stops the model request, not just the audio | `test_cancelling_a_voice_turn_closes_the_model_request`, `test_closing_the_consumer_closes_the_model_request_barge_in` |
| Barge-in detect/stop times are recorded and reported | `test_time_to_detect_and_time_to_stop_are_measured`, `test_report_has_barge_in_and_reliability_sections` |
| Speech-to-text number words parse back to the number Sara spoke | `test_everything_sara_speaks_parses_back_to_the_same_number` (300+ random amounts, both scripts) |
| Voice transcripts never change the user's typing script or tip Hinglish into Hindi | `tests/test_lang.py` (3 new tests) |
| Real Sarvam STT/TTS/websocket work end to end; defaults chosen by measurement | `scripts/voice_loopback.py`; table in `docs/latency-report.md` (**measured, not a unit test**) |
| NOT backed: real model replies, human callers, barge-in on real audio, TTS voice quality by ear | (stated as open in the design note) |
| OpenAI adapter translates history both ways, assembles streamed tool calls, maps stops, tracks spend, stops at the budget | `tests/test_openai_llm.py` (21 tests; also `...hedging_works_across_a_provider_boundary`) |
| A real `gpt-6-luna` run passes the 15 conversations | `evals/results/openai-luna-baseline*.md`, `openai-luna-final-x2.md` (**measured, not a unit test**; see the eval report's caveats) |
| The UI works: chat, suggestions, Enter/Shift+Enter, typing indicator, memory panel + forget prefill, diagnostics, reconnect banner, dark mode, history, the call (panel, mute, captions, phases, timer, hang up, mic release), offline and voice-off states, mic-denied toast, phone layout, no console errors | `scripts/ui_check.py` (80 checks; run it against a live server; **measured in headless Chrome, not a unit test**) |
| Corrections survive a model writing the event id as "e2" | `tests/test_memory_parse.py` |
| Flat-rate EMI only when the user said "flat" | `test_model_may_not_assume_a_flat_rate`, `test_a_flat_rate_the_user_did_state_is_honoured` |
| Stray scripts are rejected | `tests/test_guard.py`, `tests/test_brain_faults.py` |
| Eval checks do not fail correct replies | `tests/test_eval_checks.py` |
| A deliberate hang-up is not answered with "the call dropped" on call-back | `test_a_drop_is_resumable_but_a_hang_up_is_not`, `test_hangup_message_over_the_websocket`, UI check |
| One reply covers everything said while she was drafting or talking (no answering turn by turn) | `test_a_new_turn_while_a_reply_is_still_being_drafted_is_merged_into_one_reply`, `test_something_said_while_she_was_talking_is_answered_once_after_she_finishes`; real audio: barge-in runs |
| A cough, "haan" or echo does not leave her silent: she resumes what the caller did not hear | `test_a_haan_over_her_does_not_stop_her_for_good_she_resumes`, `test_an_interruption_followed_by_silence_is_a_false_alarm_and_she_resumes`, `test_she_does_not_resume_while_the_caller_is_still_speaking` |
| A "haan" that answers her question is never dropped | `test_a_yes_in_her_last_sentence_is_an_answer_not_a_backchannel`, `test_a_haan_after_she_finished_asking_is_an_answer`, `test_a_haan_while_she_speaks_her_last_sentence_is_also_an_answer` |
| A half sentence ("EMI का।") waits for the rest; more speech cancels the wait | `test_a_half_sentence_waits_a_moment_for_the_rest`, `test_more_speech_during_the_wait_...`, `tests/test_voice_turns.py` |
| Her own voice coming back is not treated as the caller | `test_her_own_voice_coming_back_is_not_treated_as_the_caller` (**the guard is tested; whether real echo happens on your speakers is not**) |
| Idle check-in / hang-up never fires over a caller who is talking, and a queued goodbye is cancelled | `test_the_callers_voice_stops_the_idle_clock_and_cancels_a_queued_goodbye`, `test_the_caller_talking_resets_the_idle_clock_...` |
| NOT backed: a human on real speakers (echo, accents, true pauses), the false-barge-in rate from real noise | (open; see the design note) |
| Message ids are `<thread>:<seq>`, per thread, sequential, never reused (even after archive/redaction), malformed ids rejected | `tests/test_threads.py::test_message_ids_*`, `test_malformed_message_ids_are_rejected`, `test_ids_never_repeat_...` |
| A turn's context is this thread only, up to its own message; a fresh thread has no history but keeps memories; memory-off reads/writes none | `test_the_model_sees_only_this_threads_history`, `test_a_fresh_thread_still_knows_what_sara_learned_...`, `test_a_memory_off_thread_...`, `test_a_turn_is_assembled_up_to_its_own_message_not_later_ones` |
| `ensure_thread` rules: own / none / unused id created / someone else's refused / malformed rejected; no cross-user writes | `test_ensure_thread_rules_...`, `test_you_cannot_write_into_someone_elses_thread` |
| Edit archives from a message onward and nothing archived ever reaches a prompt or extraction; ids are not reused | `test_edited_away_messages_are_gone_...`, `test_editing_a_message_archives_it_and_everything_after` |
| A retried send is one message and one reply | `test_the_same_client_message_id_is_one_message_not_two`, `test_a_retried_message_gets_one_reply_not_two`, `test_a_message_returns_ids_and_a_retry_is_a_duplicate` |
| Forget reaches every thread | `test_forget_reaches_every_thread_not_just_the_one_it_was_said_in` |
| A call lives in its thread and sees that thread's chat | `test_a_call_logs_into_its_thread_...`; browser: "the call lives in the thread it was made in" |
| A database from before threads is migrated, not lost | `test_a_database_from_before_threads_is_migrated_not_lost` |
| Stop drops the draft and sends no reply | `test_stop_drops_the_draft_and_sends_no_reply`, `test_stop_route` |
| HTTP/WS surface: stable error codes, thread-bound sockets, client-minted ids | `tests/test_app.py` (threads section, 12 tests) |
| UI: new chat, switch, edit, archive, memory-off chat, ids on every message | `scripts/ui_check.py` (80 checks; **measured in headless Chrome**) |
| Each profile has its own Sara: asha a woman, ravi a man; new profiles a woman; it persists | `tests/test_persona_and_messages.py::test_the_demo_profiles_have_their_own_gender`, `test_a_profile_can_be_changed_and_survives_a_restart` |
| The model is told the right grammar, the guard accepts it and flags the other, every canned line has a masculine form | `test_the_prompt_tells_the_model_...`, `test_the_guard_accepts_the_right_grammar_...`, `test_every_canned_line_is_masculine_...`, `test_a_turn_for_ravi_is_told_to_speak_as_a_man_...` |
| The call voice follows the profile (priya / shubh); **measured:** a call as ravi used shubh and saved it | `test_the_call_voice_follows_the_profile`; browser-driven call as ravi (metadata `tts.voice = shubh`) |
| Every user and assistant message is saved with parts and metadata; they come back over the API and the socket | `test_user_and_assistant_messages_are_saved_with_parts_and_metadata`, `test_the_metadata_shows_up_over_the_api_and_the_socket`, `test_a_message_has_parts_and_metadata_and_a_single_message_route` |
| Chat titles come from the model, a typed title wins, a failed title call leaves a stand-in | `test_a_chat_is_named_by_the_model_...`, `test_a_failed_title_call_...` |
| `/api/chats` list envelope, search, delete, reuse of a blank chat, deep-link page | `test_chat_list_has_the_pagination_envelope_...`, `test_search_finds_chats_...`, `test_delete_archives_...`, `test_new_chat_reuses_a_blank_active_chat_...`, `test_the_page_is_served_at_chat_urls` |
| A stalled model no longer repeats one apology: lines differ, the third failure ends the call; a real backup model exists | `test_the_error_line_escalates_...`, `test_there_is_a_real_backup_model_by_default` |
| Switching "Sara speaks as" mid-chat: a reply that copies the old grammar is corrected (chat and voice), not replaced by a fallback line; **measured** with the real model (3/3 switched unaided) | `test_after_a_switch_a_chat_reply_in_the_old_grammar_is_repaired_not_replaced`, `test_after_a_switch_a_spoken_sentence_is_repaired_before_it_is_spoken`, `test_grammar_repair_works_both_ways` |
| Editing a message retracts what Sara learned from it and restores what it had corrected; a late extraction writes nothing | `test_editing_a_message_takes_back_what_sara_learned_from_it`, `test_an_extraction_that_finishes_after_the_edit_writes_nothing` |
| A sustained stall of the main model is answered by the backup every turn; **measured** with the real backup (3/3) | `test_a_sustained_stall_of_the_primary_is_answered_by_the_backup_every_turn`, `test_with_no_backup_a_stall_says_why_it_gave_up` |
| Titles: no model call for a chat without memory; one call per chat unless the opener was vague | `test_a_chat_without_memory_makes_no_title_call`, `test_one_title_call_per_chat_unless_the_opener_was_too_vague` |
| Paging is validated (page ≥ 1, limit 1-100); the `/api/threads` alias works but is listed once in `/docs` | `test_bad_paging_is_refused_and_the_alias_is_not_listed_twice` |
| A clean copy with no keys installs and passes in under a minute (what CI runs) | `.github/workflows/tests.yml`; run locally on a fresh copy: 545 passed, 54 s including install |
| Live edge-case sweep (`scripts/edge_sweep.py`, 19 hard cases against the real model) found and fixed: a 0% rate said in words, a typed Devanagari switch, "back to English", a reply asking for a photo | `test_a_zero_rate_said_in_words_is_accepted`, `test_a_typed_devanagari_sentence_switches_at_once`, `test_asking_to_go_back_to_english_is_explicit`, `test_asking_for_a_file_is_flagged` |
| Amounts at the end of a sentence ("₹10 lakh.") and ranges ("₹10-20 lakh") keep their unit; before, the guard called them invented and a correct GST answer fell back about 1 time in 4 | `test_an_amount_at_the_end_of_a_sentence_keeps_its_unit`, `test_a_range_shares_its_unit` |
| One person, one Sara (a woman): no profile or gender picker in the UI; gender stays an API-only setting | `test_sara_is_a_woman_for_everyone_by_default`; `scripts/ui_check.py` "there is no profile picker and no gender picker" |
