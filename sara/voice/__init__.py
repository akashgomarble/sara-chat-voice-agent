"""Voice: the same Sara on a call. core.py is pure Python (no audio, no vendor SDK) so everything that
matters (what counts as said, idle handling, barge-in bookkeeping, latency math) is unit-tested offline;
pipeline.py is the thin Pipecat adapter on top."""
