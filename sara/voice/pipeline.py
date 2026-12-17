"""Pipecat adapter. Deliberately thin: audio in -> VAD + Smart Turn -> STT -> SaraBrainProcessor -> TTS -> audio out.

All behaviour that matters lives in core.CallSession (pure Python, unit-tested). This file only translates
Pipecat frames into CallSession calls and CallSession output into TTS frames."""
from __future__ import annotations

import asyncio
import logging
import os
import time

from pipecat.audio.turn.smart_turn.local_smart_turn_v3 import LocalSmartTurnAnalyzerV3
from pipecat.audio.vad.silero import SileroVADAnalyzer
from pipecat.audio.vad.vad_analyzer import VADParams
from pipecat.frames.frames import (BotStartedSpeakingFrame, BotStoppedSpeakingFrame, EndFrame, Frame, InterimTranscriptionFrame,
                                   InterruptionFrame, LLMContextFrame, TranscriptionFrame, TTSSpeakFrame, TTSTextFrame,
                                   UserStoppedSpeakingFrame, VADUserStartedSpeakingFrame, VADUserStoppedSpeakingFrame)
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.runner import PipelineRunner
from pipecat.pipeline.task import PipelineParams, PipelineTask
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.aggregators.llm_response_universal import LLMContextAggregatorPair, LLMUserAggregatorParams
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor
from pipecat.transports.base_transport import TransportParams
from pipecat.transports.smallwebrtc.transport import SmallWebRTCTransport
from pipecat.turns.user_start.base_user_turn_start_strategy import BaseUserTurnStartStrategy
from pipecat.turns.user_start.transcription_user_turn_start_strategy import TranscriptionUserTurnStartStrategy
from pipecat.turns.user_stop.turn_analyzer_user_turn_stop_strategy import TurnAnalyzerUserTurnStopStrategy
from pipecat.turns.user_stop.speech_timeout_user_turn_stop_strategy import SpeechTimeoutUserTurnStopStrategy
from pipecat.turns.user_turn_strategies import UserTurnStrategies

from ..config import Settings
from .core import CallSession, unspoken
from .turns import Resume, is_backchannel, looks_like_echo, looks_unfinished

import warnings

warnings.filterwarnings("ignore", message=".*deprecated since 1\\.3\\.0.*", category=DeprecationWarning)    # Pipecat's own runner rename; harmless noise

log = logging.getLogger("sara.voice")


# ---------------------------------------------------------------------------------------------
class BargeInStart(BaseUserTurnStartStrategy):
    """The ONE strategy that starts a user turn from the caller's voice.

    * Sara is silent (or only thinking): the turn starts at once, which also cancels a draft she had not spoken yet, so one
      reply covers everything the caller says.
    * Sara is speaking: the caller's voice must last `confirm_s` more than the VAD's own start delay before she is cut off,
      so a cough or a click does not stop her.

    Why not two strategies (VAD for the turn, min-words for the interruption)? Pipecat ignores a second "start" once a turn is
    open (`if self._user_turn: return`), so the interruption NEVER fired: Sara finished her whole reply over the caller and then
    answered each of their turns one by one. A real call showed exactly that."""

    def __init__(self, *, confirm_s: float = 0.3, **kw):
        super().__init__(enable_interruptions=True, **kw)
        self._confirm_s = confirm_s
        self._bot_speaking = False
        self._timer: asyncio.Task | None = None

    def _cancel(self) -> None:
        if self._timer and not self._timer.done():
            self._timer.cancel()
        self._timer = None

    async def _confirm(self) -> None:
        await asyncio.sleep(self._confirm_s)
        self._timer = None
        await self.report_user_turn_started()

    async def process_frame(self, frame):
        if isinstance(frame, BotStartedSpeakingFrame):
            self._bot_speaking = True
        elif isinstance(frame, BotStoppedSpeakingFrame):
            self._bot_speaking = False
        elif isinstance(frame, VADUserStartedSpeakingFrame):
            if self._bot_speaking and self._confirm_s > 0:
                self._cancel()
                self._timer = asyncio.create_task(self._confirm())
            else:
                await self.report_user_turn_started()
        elif isinstance(frame, VADUserStoppedSpeakingFrame):
            self._cancel()

    async def handle_user_turn_started(self):
        self._cancel()

    async def cleanup(self):
        self._cancel()
        await super().cleanup()


class SpokenTracker(FrameProcessor):
    """Sits after the transport output, so a TTSTextFrame reaching it has been played (or is about to be)."""

    def __init__(self, bp: "SaraBrainProcessor", **kw):
        super().__init__(**kw)
        self.bp = bp

    async def process_frame(self, frame: Frame, direction: FrameDirection):
        await super().process_frame(frame, direction)
        if isinstance(frame, TTSTextFrame) and frame.text:
            self.bp.spoken.append(frame.text)
        await self.push_frame(frame, direction)


class SaraBrainProcessor(FrameProcessor):
    """Replaces the LLM service. A finished user turn arrives as an LLMContextFrame; we hand the text to
    the shared brain and push each sentence to TTS as soon as the guard has passed it."""

    WATCHDOG_S = 10.0
    GRACE_S = 1.5          # after audio stops with words still queued, wait this long for the next sentence before committing
    RESUME_WINDOW_S = 12.0

    def __init__(self, session: CallSession, on_hangup, **kw):
        super().__init__(**kw)
        self.session, self.on_hangup = session, on_hangup
        self.spoken: list[str] = []
        self.task: asyncio.Task | None = None
        self.brain_done = True
        self.bot_speaking = False
        self.hangup_pending = False
        self.context: LLMContext | None = None
        self._speech_start_t: float | None = None       # when the caller last started speaking (VAD)
        self._int_t: float | None = None                # when the last interruption fired
        self._int_detect_ms: float | None = None
        self._grace: asyncio.Task | None = None
        self.user_speaking = False
        self._resume: Resume | None = None                # what she had not finished saying when she was interrupted
        self._false_task: asyncio.Task | None = None
        self._patience: asyncio.Task | None = None
        self._recent_said: list[tuple[float, str]] = []   # (time, text) of what Sara spoke: reference for the echo guard
        self._bot_stopped_t = -1e9
        self._over_her_talk = False                       # the caller's last speech began while she still had more to say
        session.trigger_response = self._start_response

    # --- frames -------------------------------------------------------------------------
    async def process_frame(self, frame: Frame, direction: FrameDirection):
        await super().process_frame(frame, direction)
        s = self.session
        if isinstance(frame, VADUserStartedSpeakingFrame):
            self._speech_start_t = s.clock()
            self.user_speaking = True
            self._over_her_talk = self.bot_speaking and (not self.brain_done or len(unspoken(s.sentences, " ".join(self.spoken))) >= 2)
            s.idle.user_speaking()
            self.hangup_pending = False                      # they are still here: a goodbye already queued is cancelled
            self._cancel_patience()                          # they are adding to what they said: do not answer the half sentence
        elif isinstance(frame, VADUserStoppedSpeakingFrame):
            self.user_speaking = False
            s.idle.user_quiet()
            # The VAD reports "stopped" only after `stop_secs` of silence. The caller felt the wait from their LAST SOUND, so back-date
            # the mark by that long (earlier reports started the clock late and understated what the caller experienced).
            s.mark("user_stopped", s.clock() - float(getattr(frame, "stop_secs", 0.0) or 0.0), overwrite=True)
        elif isinstance(frame, UserStoppedSpeakingFrame):
            s.mark("turn_stopped", overwrite=True)
        elif isinstance(frame, (TranscriptionFrame,)):
            s.mark("stt_final", overwrite=True)
        elif isinstance(frame, InterruptionFrame):
            await self._interrupted()
        elif isinstance(frame, BotStartedSpeakingFrame):
            self.bot_speaking = True
            self._int_t = None                                # a new utterance started: any pending interruption is settled
            self._cancel_grace()                              # ...and the next queued sentence has started, so the turn is not over
            s.bot_audio_started = True
            s.mark("bot_started")
            s.idle.pause()
        elif isinstance(frame, BotStoppedSpeakingFrame):
            self.bot_speaking = False
            self._bot_stopped_t = s.clock()
            if self._int_t is not None:                       # audio stopped after a barge-in: that is the "time to shut up"
                s.record_interruption(self._int_detect_ms, (s.clock() - self._int_t) * 1000)
                self._int_t = None
            await self._maybe_commit()
        if isinstance(frame, LLMContextFrame):
            await self._on_user_turn(frame)
            return                                           # consumed: there is no LLM service downstream
        await self.push_frame(frame, direction)

    # --- a user turn ----------------------------------------------------------------------
    async def _on_user_turn(self, frame: LLMContextFrame) -> None:
        ctx = frame.context
        text = _last_user_text(ctx)
        ctx.set_messages([])                                  # the shared event log is the memory, not this context
        if not text:
            return
        s = self.session
        log.info("caller: %s", text)
        self._cancel_false()                                  # a transcript arrived: the interruption was real (or settled below)
        if self._echo(text):
            log.info("ignored what sounds like Sara's own voice coming back: %r", text)
            return
        if self._resume_ok() and is_backchannel(text):       # "haan" over her: she was not really interrupted
            log.info("false interruption (%r): resuming", text)
            await self._do_resume()
            return
        if is_backchannel(text) and self._over_her_talk and not self._resume_ok():
            # a "haan" while she was mid-reply that did not last long enough to interrupt: she was not asked anything.
            # (A "haan" AFTER she stopped, or in her last sentence, is an answer and is handled normally.)
            log.info("backchannel over her talk, ignored: %r", text)
            self._over_her_talk = False
            return
        self._over_her_talk = False
        self._resume = None
        await s.on_user_utterance(text)
        if self.task and not self.task.done() and not s.bot_audio_started:
            self.task.cancel()                                # a reply still being drafted: drop it, ONE reply will cover everything said
            try:
                await self.task
            except BaseException:
                pass
            self.brain_done = True
            s.responding = False
        if s.should_respond():
            self._schedule_response(s.s.patience_s if looks_unfinished(text) else 0.0)

    def _schedule_response(self, delay: float) -> None:
        self._cancel_patience()
        if delay <= 0:
            self._start_response()
            return

        async def later():
            await asyncio.sleep(delay)                       # more speech (VAD) cancels this: the new turn merges with the old
            self._patience = None
            self._start_response()
        self._patience = asyncio.create_task(later())

    def _cancel_patience(self) -> None:
        if self._patience and not self._patience.done():
            self._patience.cancel()
        self._patience = None

    def _start_response(self) -> None:
        if self.task and not self.task.done():
            return
        self.brain_done = False
        self.task = asyncio.create_task(self._run())
        self.session.hold_task(self.task)

    # --- false interruptions: a cough, a "haan", an echo -------------------------------------------------
    def _resume_ok(self) -> bool:
        r = self._resume
        return bool(r and r.whole_unsaid >= 1 and self.session.clock() - r.at < self.RESUME_WINDOW_S and not self.session.ended)

    def _cancel_false(self) -> None:
        if self._false_task and not self._false_task.done():
            self._false_task.cancel()
        self._false_task = None

    def _arm_false(self) -> None:
        self._cancel_false()

        async def watch():
            quiet_since = self.session.clock()
            while self._resume_ok():
                await asyncio.sleep(0.25)
                if self.user_speaking:
                    quiet_since = self.session.clock()          # they are really talking: wait for the transcript
                elif self.session.clock() - quiet_since >= self.session.s.false_interrupt_s:
                    log.info("interruption with no words after it: resuming")
                    await self._do_resume()
                    return
        self._false_task = asyncio.create_task(watch())

    async def _do_resume(self) -> None:
        r, self._resume = self._resume, None
        self._cancel_false()
        if not r or self.session.ended:
            return
        s = self.session
        s.last_result = None
        s.responding = False
        self.brain_done = True
        for snt in r.sentences:                              # tracked, so the log gets exactly what is played this time
            s.sentences.append(snt)
            await self._speak(snt.spoken)

    def _echo(self, text: str) -> bool:
        if not self.session.s.echo_guard:
            return False
        now = self.session.clock()
        if not (self.bot_speaking or now - self._bot_stopped_t < 4.0):
            return False
        self._recent_said = [(t, x) for t, x in self._recent_said if now - t < 30]
        ref = " ".join(x for _, x in self._recent_said) + " " + " ".join(x.display for x in self.session.sentences)
        return looks_like_echo(text, ref)

    async def _speak(self, spoken_text: str) -> None:
        self._recent_said.append((self.session.clock(), spoken_text))
        await self.push_frame(TTSSpeakFrame(spoken_text, append_to_context=False))

    async def _run(self) -> None:
        try:
            await self.session.respond(self._speak)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            if type(e).__name__ == "LLMUnavailable":
                log.warning("the model did not answer on a call: %s", e)         # the cause is in the message; a traceback adds nothing
            else:
                log.exception("brain failed on a call")
            self.session.note_failure("llm_unavailable" if type(e).__name__ == "LLMUnavailable" else "brain_error")
            line, give_up = self.session.failure_line()
            self.session.begin_scripted(line)
            self.hangup_pending = give_up
            await self._speak(self.session._speakable(line))
        finally:
            self.brain_done = True
        if not self.session.bot_audio_started:
            asyncio.create_task(self._watchdog())             # nothing played yet: if audio never starts, don't hang on it
        await self._maybe_commit()

    async def _watchdog(self) -> None:
        await asyncio.sleep(self.WATCHDOG_S)
        if self.brain_done and not self.session.bot_audio_started:
            self.session.commit_spoken("", True)

    # --- bookkeeping: what was actually said -------------------------------------------------
    def _words_pending(self) -> bool:
        """Sentences were handed to TTS whose words have not been played yet (a gap between sentences is not the end)."""
        expected = sum(len(x.spoken.split()) for x in self.session.sentences)
        return len(" ".join(self.spoken).split()) < expected

    def _cancel_grace(self) -> None:
        if self._grace and not self._grace.done():
            self._grace.cancel()
        self._grace = None

    async def _grace_commit(self) -> None:
        await asyncio.sleep(self.GRACE_S)
        await self._maybe_commit(force=True)

    async def _maybe_commit(self, force: bool = False) -> None:
        s = self.session
        if not self.brain_done or self.bot_speaking or not s.bot_audio_started:
            return
        if not force and self._words_pending():
            if not self._grace or self._grace.done():
                self._grace = asyncio.create_task(self._grace_commit())
            return
        self._cancel_grace()
        ev = s.commit_spoken(" ".join(self.spoken), False)
        if ev:
            log.info("sara:   %s", ev.text)
        self.spoken.clear()
        s.bot_audio_started = False
        s.idle.bot_done(keep_level=s.idle.level == 1)
        if self.hangup_pending:
            self.hangup_pending = False
            await self.on_hangup("llm_unavailable" if s.fail_streak >= 3 else "idle")
            return
        if s.unanswered and not self.user_speaking and not (self.task and not self.task.done()):
            self._schedule_response(0.0)                      # said while she was talking and not yet answered: ONE reply for all of it

    async def _interrupted(self) -> None:
        s = self.session
        self._cancel_grace()
        self._cancel_patience()
        was_speaking = self.bot_speaking
        if was_speaking:                                       # only a barge-in over live audio has a "time to stop"
            self._int_t = s.clock()
            self._int_detect_ms = (self._int_t - self._speech_start_t) * 1000 if self._speech_start_t else None
            left = unspoken(s.sentences, " ".join(self.spoken))
            self._resume = Resume(left, s.clock()) if left else None
        else:
            self._resume = None
        if self.task and not self.task.done():
            self.task.cancel()                                 # draft not yet fully spoken: drop it; unanswered ids stay for the next turn
            try:
                await self.task
            except BaseException:
                pass
        self.brain_done = True
        if s.bot_audio_started or self.spoken:
            s.commit_spoken(" ".join(self.spoken), True)
        else:
            s.sentences = []
        self.spoken.clear()
        s.bot_audio_started = False
        s.responding = False
        s.mark("interrupted_at", overwrite=True)
        self.bot_speaking = False
        if was_speaking and self._resume_ok():
            self._arm_false()                                  # if no real words follow, she picks up where she left off

    # --- idle & scripted lines ------------------------------------------------------------------
    async def say_scripted(self, text: str, *, hangup: bool = False) -> None:
        self.session.begin_scripted(text)
        self.hangup_pending = hangup
        self.brain_done = True
        await self._speak(self.session.sentences[-1].spoken)

    async def idle_loop(self) -> None:
        while not self.session.ended:
            await asyncio.sleep(0.5)
            act = self.session.idle_action()
            if act:
                kind, line = act
                await self.say_scripted(line, hangup=(kind == "hangup"))


def _last_user_text(ctx: LLMContext) -> str:
    for m in reversed(ctx.messages):
        if isinstance(m, dict) and m.get("role") == "user":
            c = m.get("content")
            if isinstance(c, str):
                return c.strip()
            if isinstance(c, list):
                return " ".join(p.get("text", "") for p in c if isinstance(p, dict)).strip()
    return ""


# ---------------------------------------------------------------------------------------------
def make_stt(s: Settings):
    if s.stt == "sarvam":
        key = os.environ["SARVAM_API_KEY"]
        if s.stt_impl == "realtime":
            from pipecat.services.sarvam.stt import SarvamRealtimeSTTService
            # endpointing="manual": OUR Silero VAD + Smart Turn decide when the caller has finished, Sarvam only transcribes.
            # (endpointing="vad" would hand turn-taking to Sarvam's VAD, which cannot tell a pause from a finished thought.)
            return SarvamRealtimeSTTService(
                api_key=key, endpointing=s.stt_endpointing, sample_rate=16000, should_interrupt=False, keyterms=list(s.stt_keyterms) or None,   # our BargeInStart decides interruptions
                settings=SarvamRealtimeSTTService.Settings(
                    model=s.stt_model, language=None, mode=s.stt_mode, stream_type=s.stt_stream,
                    **({"silence_duration_ms": s.stt_silence_ms} if s.stt_silence_ms else {})))
        from pipecat.services.sarvam.stt import SarvamSTTService
        return SarvamSTTService(api_key=key, mode=s.stt_mode, keyterms=list(s.stt_keyterms) or None,
                                settings=SarvamSTTService.Settings(model=s.stt_model))
    if s.stt == "deepgram":
        from pipecat.services.deepgram.stt import DeepgramSTTService            # needs `pipecat-ai[deepgram]`
        return DeepgramSTTService(api_key=os.environ["DEEPGRAM_API_KEY"])
    raise ValueError(f"unknown SARA_STT={s.stt}")


def make_tts(s: Settings, voice: str | None = None):
    voice = voice or s.tts_voice
    if s.tts == "sarvam":
        from pipecat.services.sarvam.tts import SarvamTTSService
        return SarvamTTSService(
            api_key=os.environ["SARVAM_API_KEY"], sample_rate=24000,
            settings=SarvamTTSService.Settings(model=s.tts_model, voice=voice, language=s.tts_language,
                                               min_buffer_size=s.tts_min_buffer))
    if s.tts == "elevenlabs":
        from pipecat.services.elevenlabs.tts import ElevenLabsTTSService         # needs `pipecat-ai[elevenlabs]`
        return ElevenLabsTTSService(api_key=os.environ["ELEVENLABS_API_KEY"], voice_id=os.environ.get("ELEVENLABS_VOICE_ID", ""))
    raise ValueError(f"unknown SARA_TTS={s.tts}")


def build_user_params(s: Settings) -> LLMUserAggregatorParams:
    stop = ([TurnAnalyzerUserTurnStopStrategy(turn_analyzer=LocalSmartTurnAnalyzerV3())] if s.smart_turn
            else [SpeechTimeoutUserTurnStopStrategy(user_speech_timeout=s.eot_silence_s)])
    strategies = UserTurnStrategies(
        start=[BargeInStart(confirm_s=s.barge_in_confirm_s),                              # the caller's voice starts the turn (and interrupts)
               TranscriptionUserTurnStartStrategy(enable_interruptions=False)],           # fallback: words VAD missed still count, without cutting her off
        stop=stop)
    return LLMUserAggregatorParams(vad_analyzer=SileroVADAnalyzer(params=VADParams(stop_secs=s.vad_stop_s)), user_turn_strategies=strategies)


async def run_call(s: Settings, session: CallSession, webrtc_connection, on_finished) -> None:
    """Build and run the pipeline for one browser call. Returns when the call ends."""
    transport = SmallWebRTCTransport(webrtc_connection, TransportParams(audio_in_enabled=True, audio_out_enabled=True))
    context = LLMContext([])
    pair = LLMContextAggregatorPair(context, user_params=build_user_params(s))
    holder: dict = {}

    async def hangup(reason: str):
        await session.end(reason)
        t = holder.get("task")
        if t:
            await t.queue_frame(EndFrame())

    bp = SaraBrainProcessor(session, hangup)
    tracker = SpokenTracker(bp)
    pipeline = Pipeline([transport.input(), make_stt(s), pair.user(), bp, make_tts(s, session.tts_voice()), transport.output(), tracker])
    task = PipelineTask(pipeline, params=PipelineParams(audio_in_sample_rate=16000, audio_out_sample_rate=24000,
                                                        enable_metrics=True), idle_timeout_secs=None)
    holder["task"] = task
    idle_task: asyncio.Task | None = None

    @transport.event_handler("on_client_connected")
    async def _connected(transport, client):
        nonlocal idle_task
        await session.start(resumed=session.resumed)           # logs call_started, queues the greeting as a tracked sentence
        bp.spoken.clear()
        await bp._speak(session.sentences[-1].spoken)
        idle_task = asyncio.create_task(bp.idle_loop())

    @transport.event_handler("on_client_disconnected")
    async def _disconnected(transport, client):
        await session.end("dropped" if not session.ended else "hangup")
        await task.cancel()

    try:
        await PipelineRunner(handle_sigint=False).run(task)
    finally:
        if idle_task:
            idle_task.cancel()
        await session.end("hangup")
        await on_finished(session)
