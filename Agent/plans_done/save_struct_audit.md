# Save / on-disk struct audit (pointer-size + packing bug class)

Status: **done** (2026-12-11, committed as `e4e756e`) — audit complete, findings
recorded in [../knowledge_base/save_game_persistence.md](../knowledge_base/save_game_persistence.md),
trigger sites flagged in-place. Follows the save/load determinism
investigation ([../knowledge_base/save_load_determinism.md](../knowledge_base/save_load_determinism.md)),
which proved the mission-1 save/load round-trip bit-exact but left the rest of this
bug class unaudited.

## Why
We just landed two save-path bugs that are the *same class*: a hard-coded work buffer
sized for 32-bit pointers (LZO, #27) and a save-format field whose width changed
(`int` vs `CELL`, IOMAP). The owner's rule: *after the first hit of a class, search for
the class*. The backlog ([../Analysis/summary.md](../Analysis/summary.md)) flags the rest
of it as **"needed before trusting save/load"**:
- save-game structs in `CODE/` that contain **pointers** (now 8 bytes) or rely on `/zp1`
  packing (HANDOFF §9, Analysis item: "save-game structs that contain pointers").
- enums that `scripts/size_enums.py` skips (`KeyNumType`, `VersionEnum`, `MapEnum`,
  macro-valued enums) and enums stored in persisted structs (pitfalls #20).
- the trigger-name pointer parked in a 32-bit `Raw` slot
  (`TACTION.CPP:267`, `TRIGTYPE.CPP:1895`; pitfalls #23 "known limits").

## Scope
**In:** `CODE/` persistence paths — the save-game format (`SAVELOAD.CPP`
`Save_Game`/`Load_Game`/`Code_All_Pointers`/`Decode_All_Pointers`, object `Save`/`Load`
methods), enums in persisted structs, the trigger-pointer slot, and any other struct
`CODE/` reads from or writes to disk.
**Out (separate backlog item, phase-2 candidate):** `WIN32LIB/` on-disk structs vs
Watcom `/zp2` (icon-set `IControl_Type`, font/PCX/IFF/`.AUD` headers, palette/CPS) —
Analysis item on WIN32LIB packing.

## Success criterion (the bar)
The port's own save files must stay **self-consistent** (bit-exact round-trip — already
proven for mission 1; this audit extends confidence to the structs/paths the self-test
did not exercise). On-disk **game-data** formats must keep matching what the original
wrote. Compatibility with 1996-era original save files is **not** a goal (document the
assumption; revisit only if the owner wants it).

## Method
1. Map the save path: enumerate every struct written/read by `Save_Game`/`Load_Game` and
   the object `Save`/`Load` methods; note pointer members, enum members, and any `sizeof`
   that depends on ambient packing.
2. For each suspect: log `sizeof`/`offsetof` from two TUs (the #26 technique) or compare
   against the known on-disk size; decide match/mismatch.
3. Fix real mismatches at the source; add `static_assert(sizeof)` guards as cheap
   regression defence (the habit from #26).
4. Verify with the env-gated startup self-test where a path is not reachable by hand;
   remove all `TEMP-` code before committing (`grep -rn "TEMP-"`).
5. Record findings in `knowledge_base/` (extend `save_load_determinism.md` or a new file)
   and commit at milestones.

## Open questions
- Does the port need to load original 1996 save files? Assumed **no**; if yes, the
  pointer-decode path (`Code_All_Pointers`/`Decode_All_Pointers`) needs a dedicated look.
- Which (if any) CODE structs are read from shipped binary game data vs. only written by
  the game itself — decides whether a mismatch is "self-consistency" or "data-format" risk.

## Findings (2026-12-11)

**Verdict: the CODE save/persistence layer is x64-safe *by design*.** Every object
reference that crosses the save boundary is an **index-based handle**, never a raw
pointer, so the bit-exact round-trip the determinism self-test measured is not luck.
One real pointer-truncation bug exists, but it is dead code for this port.

### Mechanisms verified sound (structural read + the bit-exact self-test)
| Path | Why it is x64-safe |
|---|---|
| `CCPtr<T>` (CCPTR.H) | stores `int ID` (a `FixedIHeap` index), resolves `(*Heap)[ID]`. No pointer. Used by cells/teams/actions/objects. |
| `TARGET` (DEFINES.H:570 `typedef long`, TARGET.H) | 4-byte handle = RTTI type tag + ID mantissa. Index-based, not a pointer. Used by triggers, layers, cells, `CurrentObject`. |
| `TFixedIHeap::Save` (HEAP.CPP:510) | writes object **indices**, not pointers. |
| Layers (IOOBJ.CPP:436/476) | `Code_Pointers` parks the 4-byte `TARGET` in the 8-byte slot; `Save` writes the 8-byte slot; `Load` reads it; `Decode_Pointers` restores. Self-consistent within a build. |
| `CurrentObject` (SAVELOAD.CPP:1028) | same coded-`TARGET` pattern as layers (Code_All_Pointers:1240). |
| `CarryoverClass` (CARRY.H) | a *description* (`RTTIType` + union of type enums + `CELL` + strength + house), not a live object; `Create()` respawns. `LinkClass::Next/Prev` are the only pointers — nulled by `Zap()` (LINK.CPP:118) and rebuilt by `Add_Tail` on load (SAVELOAD.CPP:745/750). |
| `BaseClass`/`BaseNodeClass` (BASE.H/BASE.CPP) | node = `StructType`+`CELL` (no pointers); the `sizeof(*this)` field is a self-consistency guard (BASE.CPP:146); the `Nodes` vector is rebuilt via `Add()`, its internal pointers never written. |
| `Scen` (SCENARIO.H:49) | no raw pointer members (enums/ints/char arrays/timers/`RandomClass`). |
| Object heaps (Units/Infantry/…) | `Code_Pointers` invoked on each (SAVELOAD.CPP:1198-1212); mission-1 objects proven bit-exact. |

### The one real bug: old-INI-format trigger name truncation
`TActionClass::Read_INI` (TACTION.CPP:245) switches on `NewINIFormat`:
- `default:` (format >= 2) — `Trigger.Set_Raw(atoi(...))`: stores a trigger **ID**. Safe.
- `case 0:/case 1:` (format < 2) — `Trigger.Set_Raw((long)strdup(...))` (TACTION.CPP:267):
  parks the **8-byte** `strdup` heap pointer in the **4-byte** `CCPtr::ID` slot,
  truncating it. The fix-up (TRIGTYPE.CPP:1895/1901, also gated `NewINIFormat < 2`)
  reconstructs `(char*)Raw()` -> an invalid pointer -> `From_Name()`/`free()` on garbage.

**Reachability: none for this port.** It needs a `NewINIFormat < 2` scenario INI or the
map editor. The owner's Remastered data is format > 1 (proven in the determinism
investigation — its `[OverlayPack]` is the format->1 path). Normal play never hits it.
Note this is a *scenario-INI load* bug, **not** a save-game bug (save-game triggers use
`TARGET`, which is safe). A clean fix means redesigning the 4-byte slot (side name table
or immediate resolve) — out of scope for a minimal-change pass on dead code.
**Action: document as a definitive known limitation; leave the code.** (Supersedes the
vague "known limits" note in pitfalls #23.)

### Enum sizes: no action
The enums `scripts/size_enums.py` skips are all **non-persisted**: `KeyNumType`
(KEY.H/KEYBOARD.H — runtime keyboard input), `VersionEnum` (VERSION.H — version-check
class), `MapEnum` (MAP.H:181 — a compile-time constant `SCAN_AMOUNT=MAP_CELL_TOTAL`).
Persisted-struct enums are self-consistent (same build); text INIs parse enums from
strings; the one binary data path (`[OverlayPack]`) empirically works. #20's audit
covered the persisted cases.

### Residual risk (not exhaustively audited)
Object classes *not* exercised by mission 1 (mission 2+ technos, vessels, aircraft
variants) rely on the same `Code_Pointers` mechanism; a per-class audit of every
`Code_Pointers` would be the next step if mission 2+ shows corruption. The mechanism is
systematic, so this is low-probability.

### Decision (owner, 2026-12-11): "document + warning comment"
Done: `x64 port WARNING` comments added at TACTION.CPP:267 and TRIGTYPE.CPP:1895;
no functional change. Findings written to
[../knowledge_base/save_game_persistence.md](../knowledge_base/save_game_persistence.md);
KB index, Analysis backlog and this plan updated. Comment-only edits — build to confirm
nothing broke, then commit.
