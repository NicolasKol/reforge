# Field descriptor tables for catalogue records

A museum keeps three kinds of fixed-size records. Every record type is described by a table of field descriptors, and all generic operations (printing, comparing, serialising, parsing) work only through those tables, never through hand-written per-type code.

## Record types

Members are listed in declaration order; keep exactly this order and these types.

**Specimen** (normal alignment)

| Field text name | C++ type | Kind |
|---|---|---|
| id | `std::uint32_t` | u32 |
| collected | `std::uint16_t` | u16 (a year) |
| mass_mg | `std::int64_t` | i64 |
| grade | `std::uint8_t` | u8 |
| label | `char[20]` | text (NUL-terminated, at most 19 characters) |
| where | a nested **Location** record | record |
| fragile | `bool` | bool |

**Location** (normal alignment; also usable on its own)

| Field text name | C++ type | Kind |
|---|---|---|
| room | `std::uint16_t` | u16 |
| cabinet | `std::uint8_t` | u8 |
| drawer | `std::uint8_t` | u8 |
| depth_mm | `std::int32_t` | i32 |

**LoanSlip** (packed: `#pragma pack(push, 1)` … `#pragma pack(pop)`, so no padding)

| Field text name | C++ type | Kind |
|---|---|---|
| slip | `std::uint16_t` | u16 |
| specimen | `std::uint32_t` | u32 |
| days | `std::uint8_t` | u8 |
| borrower | `char[12]` | text (at most 11 characters) |
| deposit | `std::int32_t` | i32 |
| returned | `bool` | bool |

## Descriptors

Each field descriptor holds at least: the text name, the byte offset of the member (computed by the compiler, e.g. `offsetof`), the size in bytes, the kind, and for a nested record a reference to that record's descriptor table. Each record type's table also knows the record's type name (`Specimen`, `Location`, `LoanSlip`) and `sizeof`.

## Generic operations (all driven by the descriptors)

- **format**: `name=value` pairs in table order separated by `;`; integers in decimal, bool as `true`/`false`, text verbatim, a nested record as `{...}` containing its own pairs. Example shape: `room=3;cabinet=1;drawer=4;depth_mm=-20`.
- **parse**: the inverse for a flat list of `name=value` pairs separated by `;`, where a nested field is addressed with a dot (`where.room=12`). Pairs may come in any order; fields not mentioned keep their current value. Unknown names, values out of the type's range, and text that is too long are errors; on any error the whole record stays unchanged.
- **diff**: list of the names of fields that differ between two records of the same type, in table order, nested names with a dot (`where.drawer`), comma-separated; `-` if none.
- **serialise**: append every field in table order to a byte buffer, little-endian, integers at their own size, bool as one byte (0/1), text as the full fixed-size array including the bytes after the terminator (which must be zero), nested records inline by the same rules. No padding bytes are written.

## Program

1. For each type in the order Location, Specimen, LoanSlip print its layout: `RESULT layout <Type> size=<sizeof> fields=<number of direct fields>`, then for each direct field `RESULT field <Type>.<name> offset=<offset> size=<size> kind=<kind>` (kinds spelled `u8 u16 u32 i32 i64 bool text record`).
2. Create a zero-initialised Specimen A (all bytes zero) and parse into it:
   `id=4711;collected=1897;mass_mg=1250000;grade=3;label=Trilobite;where.room=12;where.cabinet=7;where.drawer=2;where.depth_mm=-35;fragile=true`.
   Print `RESULT A <format of A>`.
3. Copy A to B, then parse into B: `grade=4;where.drawer=5;label=Trilobite (cast)`. Print `RESULT B <format of B>` and `RESULT diff A B <diff>`.
4. Parse each of these into B, one at a time, printing `RESULT parse <ok|error>` for each and leaving B unchanged on error:
   `grade=256`, `label=This label is far too long`, `where.shelf=1`, `collected=2024;fragile=false`, `mass_mg=-9`.
   Then print `RESULT B <format of B>` and `RESULT diff A B <diff>`.
5. Create a zero-initialised LoanSlip L and parse `slip=17;specimen=4711;days=30;borrower=K. Moreau;deposit=150000;returned=false`; print `RESULT L <format of L>`.
6. Serialise A, B and L into one buffer (in that order), print `RESULT bytes <buffer length> fnv=<FNV-1a of the buffer, 8 hex digits>`.
7. Create zero-initialised Specimen C and LoanSlip M, read them back from the buffer (deserialise, driven by the descriptors, the inverse of serialise) starting at the offsets where B and L begin, and print `RESULT roundtrip B=<equal|different> L=<equal|different>` where equality is by the diff operation.
