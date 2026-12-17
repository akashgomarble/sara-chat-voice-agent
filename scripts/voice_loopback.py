"""Headless voice test with REAL speech services and the REAL Pipecat pipeline, no browser.

  Sarvam TTS speaks a "caller" -> 16 kHz audio frames (real-time paced) -> Silero VAD -> Smart Turn -> Sarvam STT
  -> SaraBrainProcessor -> brain (offline stand-in model: this tests speech, turn-taking and latency, NOT reply quality)
  -> Sarvam TTS -> a sink that plays the role of the browser (BotStarted/BotStopped) -> logged turns + latency traces.

    uv run python scripts/voice_loopback.py [--stt-impl realtime|legacy] [--script emi|short]
Needs SARVAM_API_KEY. Costs a few rupees of Sarvam credit per run.
"""
from __future__ import annotations

import argparse
import asyncio
import base64
import io
import os
import sys
import time
import wave
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from pipecat.frames.frames import (BotStartedSpeakingFrame, BotStoppedSpeakingFrame, EndFrame, Frame, InputAudioRawFrame, InterruptionFrame,
                                   StartFrame, TranscriptionFrame, TTSAudioRawFrame, TTSStoppedFrame)
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.runner import PipelineRunner
from pipecat.pipeline.task import PipelineParams, PipelineTask
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.aggregators.llm_response_universal import LLMContextAggregatorPair
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor

from sara.actor import Hub
from sara.brain import Brain
from sara.config import load_settings
from sara.kb import KnowledgeBase
from sara.llm import OfflineLLM, active_model, make_llm
from sara.store import Store
from sara.voice import latency
from sara.voice.core import CallSession
from sara.voice.pipeline import SaraBrainProcessor, SpokenTracker, build_user_params, make_stt, make_tts

SCRIPTS = {
    "emi": [
        ("Mujhe paanch lakh ka loan chahiye, barah percent pe, teen saal ke liye. EMI kitni hogi?", "shubh"),
        ("Haan ji, sahi hai.", "shubh"),
    ],
    "short": [("Namaste Sara, kaise ho?", "shubh")],
    # A person hesitating: phrases separated by pauses ("|"), like the real call that the earlier tuning never saw.
    # Barge-in: Sara starts a long answer, then the caller talks OVER her 1.8 s after her first audio ("after_sara_start").
    "bargein": [("Mujhe GST ke baare mein poora batao, saare slabs aur kab kab return bharna hota hai", "shubh"),
                ("Ruko ruko, pehle mujhe yeh batao ki paanch lakh ka loan barah percent pe teen saal ke liye ho toh EMI kitni hogi", "shubh", {"after_sara_start": 1.8})],
    "hesitant": [("Yaar | mujhe tumse poochna hai ki | mujhe thodi si help chahiye | mera ek business hai | aur abhi mere paas ek EMI chal rahi hai", "shubh")],
    # The same idea as a thinker says it: every pause comes right after an UNFINISHED phrase.
    "thinker": [("Mujhe ek loan lena hai | aur mera business | thoda chhota hai aur | mujhe samajh nahi aa raha ki | EMI kitni padegi", "shubh")],
}


PAUSE_S = 0.5


def trim_silence(pcm: bytes, thresh: int = 400) -> bytes:
    """TTS clips carry ~0.2-0.4 s of silence at both ends; strip it so a requested pause IS the pause."""
    import array
    a = array.array("h")
    a.frombytes(pcm[: len(pcm) // 2 * 2])
    lo = next((i for i, v in enumerate(a) if abs(v) > thresh), 0)
    hi = next((i for i in range(len(a) - 1, -1, -1) if abs(a[i]) > thresh), len(a) - 1)
    return a[lo:hi + 1].tobytes()


def caller_audio(text: str, speaker: str) -> bytes:
    """16 kHz mono s16 PCM of `text`, spoken by a Sarvam voice that is NOT Sara's. "a | b" = a, a pause of PAUSE_S, b."""
    if "|" in text:
        gap = b"\0" * int(16000 * 2 * PAUSE_S)
        return gap.join(trim_silence(caller_audio(part.strip(), speaker)) for part in text.split("|"))
    r = httpx.post("https://api.sarvam.ai/text-to-speech", headers={"api-subscription-key": os.environ["SARVAM_API_KEY"]}, timeout=40,
                   json={"text": text, "target_language_code": "hi-IN", "speaker": speaker, "model": "bulbul:v3", "speech_sample_rate": 16000})
    r.raise_for_status()
    with wave.open(io.BytesIO(base64.b64decode(r.json()["audios"][0]))) as w:
        assert w.getframerate() == 16000 and w.getnchannels() == 1
        return w.readframes(w.getnframes())


class CallerSource(FrameProcessor):
    """Plays the browser microphone: real-time paced 20 ms frames, silence while Sara talks and thinks."""

    def __init__(self, utterances: list, sara_quiet: asyncio.Event, log: list, idle=lambda: True):
        super().__init__()
        self.utterances, self.sara_quiet, self.log, self.idle = utterances, sara_quiet, log, idle   # idle(): Sara is not mid-turn
        self.done = asyncio.Event()

    async def process_frame(self, frame: Frame, direction: FrameDirection):
        await super().process_frame(frame, direction)
        await self.push_frame(frame, direction)
        if isinstance(frame, StartFrame):
            asyncio.create_task(self._play())

    async def _chunks(self, pcm: bytes):
        step = 640                                                  # 20 ms at 16 kHz s16
        for i in range(0, len(pcm), step):
            await self.push_frame(InputAudioRawFrame(audio=pcm[i:i + step].ljust(step, b"\0"), sample_rate=16000, num_channels=1))
            await asyncio.sleep(0.02)

    async def _silence(self, secs: float):
        await self._chunks(b"\0" * int(16000 * 2 * secs))

    async def _play(self):
        await asyncio.sleep(1.0)
        await self.sara_quiet.wait()                                # the greeting first
        for n, item in enumerate(self.utterances):
            pcm, opts = item if isinstance(item, tuple) else (item, {})
            if opts.get("after_sara_start") is not None:            # talk OVER her: wait for her first audio, then this long
                t_ref = time.monotonic()
                while not any(e[0] == "sara_audio_start" and e[1] > t_ref - 30 and e[1] > self.log_last_caller_end() for e in self.log):
                    await self._silence(0.05)
                await self._silence(opts["after_sara_start"])
            else:
                await self._silence(0.4)
                self.sara_quiet.clear()
            self.log.append(("caller_start", n, time.monotonic()))
            await self._chunks(pcm)
            self.log.append(("caller_end", n, time.monotonic()))
            nxt = self.utterances[n + 1] if n + 1 < len(self.utterances) else None
            if isinstance(nxt, tuple) and nxt[1].get("after_sara_start") is not None:
                continue                                            # the next utterance barges in: do not wait for her to finish
            waited = 0.0
            await asyncio.sleep(1.0)                                # give a turn time to start before judging "idle"
            while waited < 25 and not (self.sara_quiet.is_set() and self.idle()):    # keep the line open until Sara has finished her WHOLE answer
                await self._silence(0.1)
                waited += 0.1
            await self._silence(0.8)
        self.done.set()

    def log_last_caller_end(self) -> float:
        ends = [e[2] for e in self.log if e[0] == "caller_end"]
        return ends[-1] if ends else 0.0


class SttTap(FrameProcessor):
    """Records every transcript segment the speech-to-text produced (before the turn logic merges them)."""

    def __init__(self, out: list):
        super().__init__()
        self.out = out

    async def process_frame(self, frame: Frame, direction: FrameDirection):
        await super().process_frame(frame, direction)
        if isinstance(frame, TranscriptionFrame):
            self.out.append(frame.text)
        await self.push_frame(frame, direction)


class BrowserSink(FrameProcessor):
    """Stands in for the WebRTC transport output: reports when Sara's audio starts and stops, like the real one does."""

    def __init__(self, sara_quiet: asyncio.Event, log: list):
        super().__init__()
        self.sara_quiet, self.log, self.speaking = sara_quiet, log, False
        self.frames: list[float] = []

    async def process_frame(self, frame: Frame, direction: FrameDirection):
        await super().process_frame(frame, direction)
        if isinstance(frame, TTSAudioRawFrame):
            self.frames.append(time.monotonic())
        if isinstance(frame, TTSAudioRawFrame) and not self.speaking:
            self.speaking = True
            self.sara_quiet.clear()
            self.log.append(("sara_audio_start", time.monotonic()))
            await self.broadcast_frame(BotStartedSpeakingFrame)
        elif isinstance(frame, InterruptionFrame) and self.speaking:        # the real transport drops queued audio and reports the bot stopped
            self.speaking = False
            self.log.append(("sara_audio_stop", time.monotonic()))
            await self.broadcast_frame(BotStoppedSpeakingFrame)
            self.sara_quiet.set()
        elif isinstance(frame, TTSStoppedFrame) and self.speaking:
            self.speaking = False
            self.log.append(("sara_audio_stop", time.monotonic()))
            await self.broadcast_frame(BotStoppedSpeakingFrame)
            self.sara_quiet.set()
        await self.push_frame(frame, direction)


async def main(a) -> int:
    if not os.environ.get("SARVAM_API_KEY"):
        from sara.config import load_settings as _l
        _l()
    s = load_settings(**({"stt_impl": a.stt_impl} if a.stt_impl else {}), **({"stt_endpointing": a.endpointing} if a.endpointing else {}), stt_silence_ms=a.silence_ms, **({"stt_keyterms": ()} if a.no_keyterms else {}), eot_silence_s=a.eot_s, patience_s=a.patience, **({"vad_stop_s": a.vad_stop} if a.vad_stop is not None else {}), tts_model=a.tts_model, tts_voice=a.tts_voice,
                      **({"smart_turn": False} if a.no_smart_turn else {}))
    print(f"stt={s.stt_impl}/{s.stt_endpointing}/{s.stt_model}/{s.stt_mode}/{s.stt_stream}  tts={s.tts_model}/{s.tts_voice}  smart_turn={s.smart_turn}")
    global PAUSE_S
    PAUSE_S = a.pause
    utter = SCRIPTS[a.script]
    print("synthesising caller audio ...")
    audio = [(caller_audio(u[0], u[1]), u[2] if len(u) > 2 else {}) if len(u) > 2 else caller_audio(u[0], u[1]) for u in utter]

    store = Store(":memory:")
    llm = OfflineLLM() if a.offline else make_llm(s)
    print("model:", "offline stand-in" if a.offline else active_model(s))
    brain = Brain(s, store, llm, KnowledgeBase.load(ROOT / "kb" / "facts.yaml"))
    hub = Hub(brain, store, s)
    session = CallSession(s, brain, hub.get("loop"), store)
    quiet, log = asyncio.Event(), []
    holder = {}
    source, sink = CallerSource(audio, quiet, log, idle=lambda: holder["bp"].brain_done and not session.responding), BrowserSink(quiet, log)
    context = LLMContext([])
    pair = LLMContextAggregatorPair(context, user_params=build_user_params(s))
    holder = {}

    async def hangup(reason):
        await session.end(reason)

    bp = SaraBrainProcessor(session, hangup)
    holder["bp"] = bp
    if a.debug_spoken:
        orig = session.commit_spoken

        def spy(spoken, interrupted):
            print(f"  [commit] interrupted_flag={interrupted} played={spoken!r} expected={[x.display for x in session.sentences]}")
            return orig(spoken, interrupted)
        session.commit_spoken = spy
    segments: list[str] = []
    pipeline = Pipeline([source, make_stt(s), SttTap(segments), pair.user(), bp, make_tts(s), sink, SpokenTracker(bp)])
    task = PipelineTask(pipeline, params=PipelineParams(audio_in_sample_rate=16000, audio_out_sample_rate=24000, enable_metrics=True),
                        idle_timeout_secs=None)

    async def greet_then_finish():
        await asyncio.sleep(0.8)
        await session.start()
        bp.spoken.clear()
        await bp._speak(session.sentences[-1].spoken)
        await source.done.wait()
        await asyncio.sleep(1.0)
        for _ in range(100):                                       # let the LAST reply finish: up to 25 s
            await asyncio.sleep(0.25)
            if quiet.is_set() and holder["bp"].brain_done and not session.responding:
                break
        await asyncio.sleep(1.0)
        await task.queue_frame(EndFrame())

    runner = PipelineRunner(handle_sigint=False)
    t0 = time.monotonic()
    g = asyncio.create_task(greet_then_finish())
    try:
        await asyncio.wait_for(runner.run(task), timeout=a.timeout)
    except asyncio.TimeoutError:
        print("!! timed out")
    g.cancel()
    await session.end("hangup")

    print(f"\nran {time.monotonic() - t0:.1f}s\n--- conversation as logged (what was HEARD and what was actually PLAYED) ---")
    for e in store.events("loop"):
        if e.kind in ("utterance", "msg"):
            print(f"  {e.role:5} [{e.channel}]{' (interrupted)' if e.interrupted else ''} {e.text}")
    print(f"STT segments ({len(segments)}): {segments}")
    starts = [e[2] for e in log if e[0] == "caller_start"]
    if a.script == "bargein" and len(starts) >= 2:
        t_bi = starts[1]
        after = [f for f in sink.frames if f >= t_bi]
        gaps = [(after[i], after[i + 1] - after[i]) for i in range(len(after) - 1) if after[i + 1] - after[i] > 0.4]
        quiet_at = gaps[0][0] if gaps else (after[-1] if after else t_bi)
        print(f"BARGE-IN: caller started talking over Sara at +0.0 s; her original audio went quiet at +{quiet_at - t_bi:.2f} s"
              + ("  (NEVER stopped before the end of the call)" if not gaps else ""))
        for t in store.traces("voice_event"):
            print("   interruption row:", t["data"].get("interruption"))
    print("\n--- expected caller text ---")
    for u in utter:
        print("  ", u[0])
    print("\n--- per-turn latency stages (ms) ---")
    for t in store.traces("voice"):
        d = t["data"]
        print("  ", d.get("stages"), "tools:", d.get("tools"), "faults:", d.get("faults"))
    print()
    heard = [e.text for e in store.events("loop") if e.role == "user"]
    played = [e.text for e in store.events("loop") if e.role == "sara"]
    ok = len(heard) >= len(utter) and len(played) >= len(utter)
    tot = [t["data"]["stages"].get("user_stop_to_audio_ms") for t in store.traces("voice") if t["data"].get("stages", {}).get("user_stop_to_audio_ms")]
    print(f"SUMMARY replies_to_caller={max(0, len(played) - 1)} impl={s.stt_impl}/{s.stt_endpointing} user_turns={len(heard)} (expected {len(utter)}) interrupted_replies={sum(1 for e in store.events('loop') if e.role == 'sara' and e.interrupted)} user_stop_to_audio_ms={tot}")
    try:
        from sara.openai_llm import SPEND
        if SPEND.calls:
            print(f"OpenAI spend: ${SPEND.usd:.4f} over {SPEND.calls} calls")
    except Exception:
        pass
    print("RESULT:", "turns completed" if ok else "INCOMPLETE", f"(heard {len(heard)}/{len(utter)}, replies played {len(played)})")
    return 0 if ok else 1


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--stt-impl", default=None)
    ap.add_argument("--endpointing", default=None)
    ap.add_argument("--eot-s", type=float, default=0.5)
    ap.add_argument("--vad-stop", type=float, default=None)
    ap.add_argument("--patience", type=float, default=1.2)
    ap.add_argument("--pause", type=float, default=0.5, help="hesitation pause (s) for the 'hesitant' script")
    ap.add_argument("--no-keyterms", action="store_true")
    ap.add_argument("--silence-ms", type=int, default=0)
    ap.add_argument("--offline", action="store_true", help="use the offline stand-in model instead of the configured one")
    ap.add_argument("--debug-spoken", action="store_true")
    ap.add_argument("--no-smart-turn", action="store_true")
    ap.add_argument("--script", default="emi", choices=list(SCRIPTS))
    ap.add_argument("--tts-model", default="bulbul:v3")
    ap.add_argument("--tts-voice", default="priya")
    ap.add_argument("--timeout", type=float, default=90)
    raise SystemExit(asyncio.run(main(ap.parse_args())))
