# ARES-01 Audio Buffer Manager v1

Design proposal for the host. One bounded FIFO per stream decouples the microphone array callback from a direction-of-arrival worker, or a voice producer from playback. Never share a reader between analysis and recording: fan out after reading. Device selection, mixing, resampling, persistence and motor control stay outside this module.

## Interface

A frame is one simultaneous sample per channel. Blocks carry their rate and channel count and a contiguous interleaved float32 span in fixed device channel order. Counts are frames, not samples or bytes. The caller owns spans; the module copies and retains no references.

```text
open(rateHz=48000, channels=1, capacityFrames=4800) -> Result<Buffer>
Buffer.write(src: Block) -> Result<{accepted, dropped}>
Buffer.read(dst: MutableBlock) -> Result<{copied, padded, gapBefore}>
Buffer.snapshot() -> {state, queued, accepted, copied, dropped, padded, discarded}
Buffer.flush() -> Result<discardedFrames>
Buffer.close() -> void
```

The proposed default holds 100 ms (19,200 bytes mono; 76,800 bytes for four channels). Set channels to the array width before opening. A 480-frame callback at 48 kHz spans 10 ms. Capacity bounds stored audio, not its wall-clock age.

## State and behavior

- `open` allocates an empty ring and a gap bit per slot, clears counters and enters `OPEN`. Immutable format. Monotonic write and read positions select slots modulo capacity. `queued = writePosition - readPosition` is always in `[0, capacity]`; equal slot indices can mean empty or full.
- `write` accepts the largest prefix that fits, preserving whole frames and channel order. Drop the newest suffix, count it and set a pending gap. Mark the first frame of the next successful write and clear the pending gap. A full ring accepts zero. Do not retry dropped frames. This keeps the producer from moving the reader's position.
- `read` copies the oldest available prefix, stopping **before** any marked frame after the first. If the first frame is marked, consume its mark and report `gapBefore=true`; otherwise false. Zero every remaining destination sample and count those frames as padded, never consumed. Empty reads return silence. Analysis resets on a gap and excludes padding; playback submits the entire destination. No read joins audio across a known loss.
- `flush` in `OPEN` discards queued frames, adds their count to `discarded`, clears marks and sets a pending gap even when empty. Return the number discarded. Use on seek, interruption or stale backlog. Stop callbacks first. For device loss or format change close and reopen instead.
- `close` discards and accounts for remaining frames, releases ring storage and enters `CLOSED`. Repeated close is harmless. Keep final counters readable until the handle is destroyed. No automatic drain: stop writing and read until empty before closing if the tail matters.

## Concurrency and observability

Exactly one producer and one consumer may overlap. Each takes one peer position snapshot with acquire ordering, copies at most two ring spans, and publishes its own position with release ordering after data and marks are ready or consumed. Use lock-free unsigned 64-bit positions with modular subtraction. No allocation, waiting, logging, I/O or exceptions on the callback path. Work is linear in the block sample count. The owner must quiesce both sides for snapshot, flush and close; simultaneous same-side calls or racing lifecycle operations violate the contract.

Counters are cumulative frame counts since open, modulo 2^64. At rest `accepted = copied + queued + discarded` modulo 2^64. Only successful transfers affect accepted, copied, dropped and padded. Track drops and padding separately: padding can indicate either an empty queue or a deliberate split at a gap.

## Error handling and edge cases

`Result<T>` is either a value or one error. Validate before mutation, in this order:

1. Open requires integer rate 8000–192000 Hz, 1–16 channels and capacity 1–192000 frames. Reject invalid values or checked size overflow as `InvalidConfig`; on allocation failure release partial storage and return `NoMemory` without a handle.
2. After close, read, write and flush return `Closed` even for zero frames.
3. Wrong rate, channel count or encoding returns `FormatMismatch`. Invalid span, incomplete frame or unwritable destination returns `InvalidBlock`. Errors leave state and destination unchanged; the playback adapter must silence its device output on error. Samples are copied verbatim; validate signal levels upstream.
4. Valid zero-length transfers succeed with zero counts and false gap, preserving pending marks. Oversized blocks follow ordinary drop or padding rules. Underflow and overflow are reported counts, not errors.

## Acceptance checks through the interface

Use capacity four, mono unless noted. Letters denote distinct nonzero frames.

| Sequence | Expected observation |
| --- | --- |
| Write ABCD, read 3, write EFG, read 4 | ABC then DEFG; queued 0, copied 7 |
| Write ABCDE, read 2, write FG, read 4, read 2 | E dropped; AB then CD00 then FG with gap; padded 2 |
| Read 6 from empty stereo | All 12 samples zero; copied 0, padded 6 |
| Write AB, flush twice, write C, read 1 | Flush returns 2 then 0; C has gap; discarded 2 |
| Write AB, close twice, read 0 | Closed error; snapshot queued 0, discarded 2 |
| Write three samples to stereo, then inspect | InvalidBlock; all counters unchanged |
| Stress two threads with numbered stereo pairs and variable blocks | No torn pairs or reordered accepted frames; after drain, accepted equals copied |
