# Telescope control protocol: one handler per message

A program encodes a list of control messages for an observatory into a byte stream, then decodes the stream and dispatches each message to its handler, which updates the observatory state.

## Wire format

Each message: type (1 byte), payload length (2 bytes, little-endian), payload. Integers in payloads are little-endian; `i16` is two's complement. A string is a 1-byte length followed by that many ASCII bytes.

| Type | Name | Payload |
|---|---|---|
| 0x01 | HELLO | version u8, client string |
| 0x02 | BYE | (empty) |
| 0x10 | SLEW | ra u16 (arc-minutes, 0..21599), dec i16 (arc-minutes, -5400..5400) |
| 0x11 | TRACK | on u8 (0 or 1) |
| 0x20 | FILTER | slot u8 |
| 0x21 | FOCUS | delta i16 |
| 0x30 | EXPOSE | seconds u16, frames u8 |
| 0x31 | ABORT | (empty) |
| 0x40 | DOME | open u8 (0 or 1) |
| 0x41 | WEATHER | wind u8 (km/h), humidity u8 (percent) |
| 0x50 | NOTE | text string |
| 0x7f | PING | sequence u32 |

## State

Session closed, no client; dome closed; tracking off; pointing ra 0, dec 0; filter slot 0; focus 5000; no exposures; integration seconds 0; total slew 0; notes empty; ping count 0; last ping sequence 0; unknown message count 0. Filters by slot: 0 `L`, 1 `R`, 2 `G`, 3 `B`, 4 `Ha`, 5 `OIII`.

## Handling (checks in the order listed; the first failing check gives the error)

- HELLO: version must be 3 (else `bad version`); opens the session and stores the client name.
- BYE: needs an open session (else `no session`); closes it, closes the dome, turns tracking off.
- Every message below except WEATHER, NOTE and PING needs an open session (else `no session`).
- SLEW: dome must be open (else `dome closed`); ra and dec must be in range (else `out of range`). Adds to total slew `min(|dra|, 21600 - |dra|) + |ddec|` and sets the pointing.
- TRACK: dome must be open when turning on (else `dome closed`); sets tracking.
- FILTER: slot must be 0..5 (else `bad slot`); sets the filter.
- FOCUS: adds delta and clamps to 0..10000.
- EXPOSE: dome open (else `dome closed`), tracking on (else `not tracking`), frames 1..50 and seconds 1..3600 (else `out of range`). Records one exposure entry: filter name, seconds, frames. Integration seconds increase by seconds × frames.
- ABORT: there must be at least one exposure entry (else `nothing to abort`); removes the most recent entry and subtracts its seconds × frames.
- DOME: sets the dome; closing it also turns tracking off.
- WEATHER: if wind > 40 or humidity > 85, the dome is closed and tracking turned off, and the result is `ok closed`; otherwise `ok`.
- NOTE: appends the text to the notes.
- PING: increments the ping count and stores the sequence.
- A type not in the table: counted as unknown and skipped using its length; result `skipped`.

## Messages to encode, in order

```
HELLO version=2 client="eyepiece"
SLEW ra=300 dec=1200
HELLO version=3 client="eyepiece"
SLEW ra=300 dec=1200
DOME open=1
SLEW ra=21500 dec=1200
TRACK on=1
FILTER slot=4
EXPOSE seconds=300 frames=10
FILTER slot=7
FOCUS delta=-1200
EXPOSE seconds=120 frames=60
raw type=0x66 payload=de ad be
FILTER slot=5
EXPOSE seconds=300 frames=6
ABORT
PING sequence=305419896
WEATHER wind=22 humidity=60
SLEW ra=900 dec=-5401
SLEW ra=10800 dec=-300
NOTE text="M42 drifted"
EXPOSE seconds=60 frames=20
WEATHER wind=55 humidity=40
EXPOSE seconds=60 frames=5
FOCUS delta=30000
BYE
ABORT
NOTE text="closing up"
PING sequence=7
```

The `raw` line is a message of type 0x66 with the three payload bytes shown; it is encoded like any other message.

## Program and output

1. Encode the whole list into one byte buffer. Print `RESULT stream bytes=<length> fnv=<FNV-1a of the buffer, 8 hex>`.
2. Decode the buffer message by message and dispatch. For message number i (starting at 1): `RESULT <i> <NAME> <result>` where NAME is the name from the table (or `0x66` style, i.e. `0x` plus two hex digits, for an unknown type) and result is `ok`, `ok closed`, `skipped`, or `error <reason>`.
3. At the end print:
   - `RESULT state session=<open|closed> dome=<open|closed> tracking=<on|off> ra=<ra> dec=<dec> filter=<name> focus=<focus>`
   - `RESULT log exposures=<number of entries> seconds=<integration seconds> slew=<total slew> pings=<count> lastping=<sequence> unknown=<count>`
   - one line per exposure entry in order: `RESULT exposure <filter> <seconds>x<frames>`
   - `RESULT notes <notes joined with " | ">` (or `RESULT notes -` if none)

## Structure required

- One handler class per message type (twelve classes), all deriving from a common abstract handler interface with a virtual function that decodes the payload and applies it.
- A dispatch table that maps the type byte to its handler object, filled by registering each handler; dispatching is a table lookup followed by a virtual call (no switch over message types in the dispatcher).
- Encoding and decoding of the payload primitives (u8, u16, i16, u32, string) are separate reusable functions or classes.
