---
description: The CODE save-game / on-disk persistence layer is index-based and x64-safe by design; audit found one real pointer-truncation bug (old-INI trigger names) that is dead code for this port.
metadata:
  type: knowledge_base
---

# Save-game / on-disk persistence — x64 safety audit

**Status: audited 2026-12-11. Verdict: the persistence layer is x64-safe *by design* —
every object reference that crosses the save boundary is an index-based handle, never a
raw pointer. One real truncation bug exists (old-INI trigger names) but is unreachable
for this port; documented + flagged in-place, not fixed.**

Companion to [save_load_determinism.md](save_load_determinism.md) (which proved the
mission-1 round-trip bit-exact and root-caused the post-load divergence to Overpass RNG).
This audit answers the *other* question: **is the save path structurally sound on x64, or
did it only happen to work?** It is sound — the bit-exact result is not luck.

## Why the round-trip survives x64 (mechanisms)

Westwood's design never persists raw pointers for game objects. Every reference is a
**handle into a fixed heap**, so the 32->64-bit pointer growth is irrelevant:

| Path | Mechanism | Why x64-safe |
|---|---|---|
| `CCPtr<T>` ([CODE/CCPTR.H](../../CODE/CCPTR.H)) | `int ID` = `FixedIHeap` index; `operator T*()` does `(*Heap)[ID]` | stores an index, not a pointer |
| `TARGET` ([CODE/DEFINES.H](../../CODE/DEFINES.H):570 `typedef long`, [CODE/TARGET.H](../../CODE/TARGET.H)) | 4-byte handle = RTTI type tag (`Exponent`) + object ID (`Mantissa`) | an ID, not a pointer; `TARGET` stays 4 bytes on x64 (LLP64) |
| `TFixedIHeap::Save` ([CODE/HEAP.CPP](../../CODE/HEAP.CPP):510) | writes object **indices** | no pointers on disk |
| Layers ([CODE/IOOBJ.CPP](../../CODE/IOOBJ.CPP):436/476) | `Code_Pointers` parks the coded `TARGET` in the slot; `Save` writes the (8-byte) slot; `Load` reads it; `Decode_Pointers` restores | self-consistent within one build; the 4-byte handle is sign-extended into the 8-byte slot but truncated back on decode |
| `CurrentObject` ([CODE/SAVELOAD.CPP](../../CODE/SAVELOAD.CPP):1028, coded at :1240) | same coded-`TARGET` pattern as layers | idem |
| `CarryoverClass` ([CODE/CARRY.H](../../CODE/CARRY.H)) | stores a *description*: `RTTIType` + a union of type enums + `CELL` + strength + house; `Create()` respawns the object | no live pointer. Only pointers are `LinkClass::Next/Prev`, which the load path nulls with `Zap()` ([CODE/LINK.CPP](../../CODE/LINK.CPP):118) and rebuilds with `Add_Tail` ([CODE/SAVELOAD.CPP](../../CODE/SAVELOAD.CPP):745/750) |
| `BaseClass`/`BaseNodeClass` ([CODE/BASE.H](../../CODE/BASE.H), [CODE/BASE.CPP](../../CODE/BASE.CPP):133) | node = `StructType` + `CELL`; the `sizeof(*this)` field is a self-consistency guard; the `Nodes` vector is rebuilt via `Add()`, its internal pointers never written | no pointers on disk |
| `Scen` ([CODE/SCENARIO.H](../../CODE/SCENARIO.H):49) | enums / ints / char arrays / timers / `RandomClass` | no raw pointer members |
| Object heaps (Units/Infantry/Buildings/…) | `Code_Pointers` invoked on each ([CODE/SAVELOAD.CPP](../../CODE/SAVELOAD.CPP):1198-1212) | pointer members converted to `TARGET`/`CCPtr` before save |

So `Save_Game` -> `Code_All_Pointers` -> `Put_All` -> `Load_Game` -> `Decode_All_Pointers`
is a closed, pointer-free loop. The mission-1 bit-exact self-test is the empirical
confirmation of what the code structure already guarantees.

## The one real bug: old-INI trigger name truncation (dead code here)

`TActionClass::Read_INI` ([CODE/TACTION.CPP](../../CODE/TACTION.CPP):245) switches on
`NewINIFormat`:
- **`default:` (format >= 2)** — `Trigger.Set_Raw(atoi(...))`: stores a trigger **ID**. Safe.
- **`case 0:` / `case 1:` (format < 2)** — `Trigger.Set_Raw((long)strdup(...))`
  ([CODE/TACTION.CPP](../../CODE/TACTION.CPP):267): parks the **8-byte** `strdup` heap
  pointer in the **4-byte** `CCPtr::ID` slot, truncating it. The fix-up
  ([CODE/TRIGTYPE.CPP](../../CODE/TRIGTYPE.CPP):1895/1901, also gated `NewINIFormat < 2`)
  reconstructs `(char*)Raw()` -> an invalid pointer -> `From_Name()` / `free()` on garbage.

**Reachability: none for this port.** It requires a `NewINIFormat < 2` scenario INI or the
map editor. The owner's Remastered data is format > 1 (proven by the `[OverlayPack]` path
in the determinism investigation). Normal play never hits it. Note this is a
*scenario-INI load* bug, **not** a save-game bug (save-game triggers use `TARGET`).

**Action taken (owner: "document + warning comment"):** the two sites carry an in-place
`x64 port WARNING` comment; **no functional change**. A clean fix would mean redesigning
the 4-byte slot (a side name table, or immediate resolve if no forward references) — not
worth it on dead code. This supersedes the vague "known limits" mention in
[x64_porting_pitfalls.md](x64_porting_pitfalls.md) #23.

## Enum sizes: no action

The enums `scripts/size_enums.py` skips are all **non-persisted**:
- `KeyNumType` ([CODE/KEY.H](../../CODE/KEY.H):653 / [CODE/KEYBOARD.H](../../CODE/KEYBOARD.H):647) — runtime keyboard input (UI `Action`/`Input`/`AI`).
- `VersionEnum` ([CODE/VERSION.H](../../CODE/VERSION.H):139) — version-check class.
- `MapEnum` ([CODE/MAP.H](../../CODE/MAP.H):181) — a compile-time constant (`SCAN_AMOUNT=MAP_CELL_TOTAL`).

Persisted-struct enums (`HousesType`, `RTTIType`, `StructType`, …) are self-consistent
(same build saves and loads); text INIs parse enums from strings, so on-disk enum width
never matters; the one binary data path (`[OverlayPack]`) empirically works. #20's
`size_enums.py` audit already covered the persisted cases.

## Residual risk / next step

Object classes *not* exercised by mission 1 (mission 2+ technos, vessels, aircraft
variants) rely on the same `Code_Pointers` mechanism. A per-class audit of every
`Code_Pointers` override would be the next step **if** mission 2+ ever shows corruption —
the mechanism is systematic, so this is low-probability, not a known gap.

## Method (reusable)

- Map the save path top-down (`Put_All` -> each `Save`/`Code_Pointers`), and for every
  struct ask: *does any member hold a live pointer that reaches disk un-coded?*
- Distinguish **self-consistency** (port's own save files — same build, always fine) from
  **data-format compatibility** (reading files the *original* wrote — where pointer/enum
  width would matter). This port only needs the former for save games; game-data parsing
  is text (INI) or empirically verified.
- The `sizeof(*this)`-style guard in `BaseClass::Load` is a good pattern: it rejects a
  save whose struct size drifted. Look for (and could add) more of these.
