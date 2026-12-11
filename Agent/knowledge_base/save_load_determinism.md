---
description: Why the simulation diverges after a save/load round-trip - root-caused to Map.Overpass() consuming the sync RNG on single-player loads. Verdict: faithful original behavior, not a port bug.
---

# Save/load determinism — why the simulation diverges after a round-trip

**Status: RESOLVED 2026-12-11. Verdict: faithful original behavior — not an x64 port bug. Do not "fix" the game code.**

## The question
After `Save_Game` → `Load_Game`, the post-load simulation no longer matches the trajectory
it would have followed without the save/load. Is that a port (x64) bug, or original behavior?

## Root cause
`Post_Load_Game` ([CODE/SCENARIO.CPP](../../CODE/SCENARIO.CPP) ~line 677) calls `Map.Overpass()`
for every **single-player** load (`if (!load_multi)`). `MapClass::Overpass`
([CODE/MAP.CPP](../../CODE/MAP.CPP):863) walks all 16,384 cells calling
`Tiberium_Adjust(true)` ([CODE/CELL.CPP](../../CODE/CELL.CPP):2018) + `Recalc_Attributes()`
(no RNG — pure terrain/overlay attribute recompute, CELL.CPP:532-569).

For each cell whose overlay is gold/gems, `Tiberium_Adjust(pregame=true)` calls
`Random_Pick(OVERLAY_GOLD1..GOLD4)` / `Random_Pick(OVERLAY_GEMS1..GEMS4)`
(CELL.CPP:2041/2050). Each of those consumes **exactly one** draw from the sync RNG
`Scen.RandomNumber`: the rejection loop in `RandomClass::operator()(min,max)`
([CODE/RANDOM.CPP](../../CODE/RANDOM.CPP):128) always succeeds on the first draw for a
4-value range (magnitude=3 → mask=`0b11`, so `operator()() & 3` is always ≤ magnitude).

SCG01EA has **60 gold/gems overlay cells**. They are placed at scenario start from the
scenario INI's **`[OverlayPack]`** binary block (LCW-compressed per-cell overlay ids) via
`OverlayClass::Read_INI` ([CODE/OVERLAY.CPP](../../CODE/OVERLAY.CPP):269-290) — **not** the
legacy `[Overlay]` text section, which is empty in this INI (a self-test that only counted
`Entry_Count("OVERLAY")` reports 0 and is misleading). By elimination `[OverlayPack]` is the
only scenario-start source of gold (`Spread_Tiberium` needs existing ore; crates/walls are not
gold; `OverlayClass::Mark` sets `cell.Overlay` then deletes the object, so `Overlays.Count()==0`
does **not** mean "no gold cells").

So a single-player load consumes **exactly 60 sync-RNG draws** and re-randomizes the 60
overlay visual variants.

### Measured (headless self-test, `RA_SAVETEST=1`)
- Pre-save `Scen.RandomNumber.Seed` = `0x41589194`; post-load = `0x76ba43a8` = exactly
  **60 LCG steps** forward (MULT `0x41C64E6D`, ADD `0x3039`, mod 2³²).
- `cellhash` (covers `Overlay`/`OverlayData`/…) changes `e758fa09` → `4ce27da5` across
  Overpass — cosmetic gold-variant shuffle.
- The shifted RNG desyncs every downstream RNG-driven decision. First observable at
  post-load frame 44: loaner infantry I16 flips `MISSION_RETREAT`→`MISSION_MOVE`/`DO_PRONE`,
  wanders, and returns to retreat at a different coordinate by frame 63.

## Proof it is the *only* cause
`RA_SAVETEST_RNGFIX=1` (a TEMP experiment) copies `Scen.RandomNumber`, runs `Overpass()`, then
restores it. With that rewind the round-trip is **bit-exact**:
- post-load frame-60 object digest `d791660e` == pre-load frame-60 digest `d791660e`
  (the self-test's "must equal" line now matches);
- I16 stable at `32804a80` through frame 90 (previously diverged at frame 44);
- `scnRng` sequence identical (`41589194` → `c9c2b8f0`).

This isolates the 60-draw RNG shift as the **sole** divergence source — the save/restore path
itself (objects, cells, misc values) is perfect. Object-state restore was already confirmed
exact earlier (post-load digest == save-point digest `15aeadf9`).

## Verdict: faithful original behavior — do NOT "fix"
- This is EA's original 1996 source. `Overpass` / `Tiberium_Adjust` / `RandomClass` /
  `Random_Pick` are unmodified by the port: git history for `CODE/MAP.CPP`, `CODE/CELL.CPP`,
  `CODE/RANDOM.*`, `CODE/INLINE.H` shows only the initial commit, the compile/link milestone,
  and the pointer-truncation audit — and the compiled draw count matches the original LCG
  orbit exactly (60 steps), which would not happen if the port had changed the draw logic.
- Westwood **documented** this exact behavior at the call site:
  > *"Do NOT call Overpass if we're loading a multiplayer game; it calls the random #
  > generator, which throws the games out of sync if they were saved on different frame #'s."*

  They deliberately accept the RNG drift for single-player (there is no sync partner to
  desync) and only guard the multiplayer case.
- `Overpass` also runs at scenario **start** ([CODE/SCENARIO.CPP](../../CODE/SCENARIO.CPP):2379,
  "Perform a final overpass of the map") — the gold re-randomization + RNG consumption at start
  is likewise by design.
- Per the project rule ("the bar for *correct* is matching original-game behavior, not perfect
  determinism"), the port is **correct as-is**. The original game drifts the sync RNG by
  (number of gold/gems cells) draws on every single-player load; SCG01EA drifts by 60.

## Implications
- **Self-test**: the assertion "30 frames after load == 30 frames later" is too strict for
  original behavior. The real save/load contract is *object-state restore correctness* (digest
  match after load — passes). The post-load simulation drift is expected. Open decision: keep
  `RA_SAVETEST_RNGFIX` as a test-only diagnostic that proves the restore path is otherwise
  perfect, or re-assert on the restore invariant + document the drift. (See HANDOFF.)
- **Multiplayer**: the existing `!load_multi` guard is correct and must stay — Overpass's RNG
  consumption would desync networked games (exactly what the comment warns about).
- **Residual (benign) differences even with RNGFIX**: `cellhash` still differs (gold-variant
  re-randomization is cosmetic and did not affect the object digest in the observed window);
  `NonCriticalRandomNumber` advanced by one draw (cosmetic effects such as the smoke
  `Sim_Random_Pick` at CELL.CPP:993; it is not saved in single-player and is not sync-relevant).

## Methodology (reusable for the next "why does it diverge" question)
- Per-phase tracing (PL0–PL3 inside `Post_Load_Game`) isolated the mutation to Overpass
  (`Intact_Bridge_Count` and `Zone_Reset` were ruled out the same way).
- LCG orbit forensics (forward-walk the seed with the known constants) distinguishes
  "re-seed" from "draw consumption." Here it was exactly 60 draws. **Beware hex-vs-decimal**
  when reading `%08x` logs — an early misread sent this investigation chasing a phantom
  "re-seed onto the seed-0 orbit" (`fwd(0,312)`) that was pure coincidence.
- An env-gated RNG-rewind experiment proved sole causation by making the round-trip bit-exact.
- Ruled out along the way: `NonCriticalRandomNumber`, `RandNumb`, the `Map.Load`/`Should_Save`/
  `Init_Cells` cell skip/restore path (L2 cellhash matched the save exactly), object-heap restore.

## Related save-format fix found during the investigation

`MouseClass::Save` ([CODE/IOMAP.CPP](../../CODE/IOMAP.CPP):353) wrote the per-cell index with
`file.Put(&cell, sizeof(cell))`, but the port's compile fix had made that loop variable an `int`
(4 bytes) while `MouseClass::Load` reads it as `CELL` (`typedef signed short`, 2 bytes) — a
save-format regression that went unnoticed because save/load was unverified. (EA's original source
used a bare `cell` there that was only in scope via the count loop's declaration — a latent scope
bug in the released source; the on-disk format was always 2 bytes, matching Load.) The loop is now
explicitly `CELL` in both loops, restoring the 2-byte format; the bit-exact self-test above ran
with this fix in place.