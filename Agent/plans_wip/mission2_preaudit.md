# Mission 2+ static pre-audit — complete (static portion)

Status: **static audit complete** (2026-12-11); no code changes were needed. The
remaining risk is data-driven and deferred to the owner's mission-2 playtest (watch
list below). Goal: statically audit the code paths
mission 2+ exercises that the mission-1 playthrough + save/load self-test never
touched, and defuse likely crashes *before* asking the owner to playtest. Headless;
no owner input needed until the final playtest.

## Why
The owner has verified mission 1 end-to-end (play -> mission end -> score screen ->
campaign-map animation). Mission 2+, save/load *flow*, skirmish, EVA speech are
unverified (HANDOFF §2). The port's crashes have almost all been a handful of
*structural* bug classes (x64 pointer size, struct packing `/zp1`, enum size, string
literals, 32-bit truncation, ASM->C++ semantics) — see
[../knowledge_base/x64_porting_pitfalls.md](../knowledge_base/x64_porting_pitfalls.md).
Mission 2 uses the same core systems as mission 1, so the risk is in the *deltas*:
theater-specific init, object/techno classes mission 1 never spawned, trigger types
mission 1 never fired, and the campaign-map -> next-mission transition.

## Method
1. **Identify what mission 2 actually is** (theater, side, units, triggers) by reading
   the scenario INI out of the owner's MIX archives (read-only; never committed). MIX
   layout + CRC algorithm are in
   [../knowledge_base/file_formats.md](../knowledge_base/file_formats.md) and
   `TOOLS/MIX/MIXFILE.CPP` (`Calc_CRC`: rol-1 + add over 32-bit LE words, tail
   zero-padded; header = `short Count; long TotalSize; Count x {CRC,Offset,Size}`).
2. **Trace the mission-2 start path** end-to-end:
   `Map_Selection()` (CODE/MAPSEL.CPP:111) -> `Set_Scenario_Name` ->
   `Read_Scenario_INI` / scenario parse -> theater init -> first `Main_Loop` frame.
3. **Audit each delta path for the known bug classes** (pointer-in-struct, packing,
   truncation, literal->`char*`, stub/ASM-semantics). Grep-driven, following the
   "search for the class after the first hit" rule.
4. **Fix what is clearly a real x64/packing bug** with the smallest change; verify the
   build (`scripts/runtest.ps1 build`). Remove any `TEMP-` instrumentation before
   committing.
5. **Record findings** here + in the KB; produce a "playtest watch list" for the owner.

## Focus areas (from the request)
- **Theater init**: TEMPERATE vs SNOW vs INTERIOR (DEFINES.H:2908). Mission 1 is
  temperate; if mission 2+ uses snow/interior, that init + terrain/weather path is new.
- **Object types the self-test didn't touch**: naval / aircraft / Soviet technos, and
  any object class mission 1 never spawned. Shape-load + spawn paths.
- **Campaign transition**: `Map_Selection` selection logic (the WSA animation works;
  the *selection -> load mission 2* half is unverified).
- **Trigger types** mission 1 never fired.

## Findings (2026-12-11)

**Bottom line: the mission-2 risk surface is small and mostly verified. No
bug-class landmine found in the transition / theater / state-reset paths. The
residual risk is data-driven (mission 2's specific triggers/objects/theater) and
cannot be fully defused statically without the scenario data — which the MIX
encryption now blocks (below).**

### What was audited (static, no run)
- **Theater init — LOW risk.** Only ~7 theater branches exist: `CELL.CPP:164`
  (snow color table), `CELL.CPP:540` (interior -> rock), `DISPLAY.CPP:424/430`
  (snow shadow/fading tables), `SIDEBAR.CPP:1248` (sidebar reload on theater
  change), and `TerrainTypeClass::Init(theater)` (`TDATA.CPP:673`, loads terrain
  shapes via the verified generic loader). `Scen.Theater` is read from the scenario
  INI at `DISPLAY.CPP:4259` (`Get_TheaterType(name,"Theater",THEATER_TEMPERATE)`).
  Theater is data-driven, not a code-path delta.
- **Cross-mission state reset — LOW risk.** `Read_Scenario` calls `Clear_Scenario()`
  (`SCENARIO.CPP:695`), which resets every `Scen` field, clears Map/Logic/House
  trigger lists, `Map.Init_Clear()`, and re-inits all 18 object classes + `Base` +
  `CurrentObject` through the same `FixedIHeap` mechanism the save/load self-test
  verified. Mission 2 loads from a fully cleared state, like mission 1's cold start.
- **Campaign -> mission-2 transition — built from verified parts.**
  `Do_Win()` (`SCENARIO.CPP:799`) -> `Map_Selection()` (campaign-map WSA, owner-
  confirmed) -> `Set_Scenario_Name` -> `Start_Scenario()` (`:308`) ->
  `Read_Scenario()` -> `Clear_Scenario()`. Movies are stubbed (`VQASTUB.CPP`) and
  already proven safe in mission 1; `Speak()` (EVA) is unverified but expected to be
  silent, not a crash.
- **Campaign-map selection -> next-scenario name — x64-safe (the unverified half).**
  `Map_Selection()` (`MAPSEL.CPP:296-320`) builds the next mission's filename by
  copying `Scen.ScenarioName` and overwriting the mission-number digits
  (`memcpy(&scenarioname[3], buf, 2)`) and the variation char
  (`scenarioname[6] = 'A' + selection`). Verified safe: `Scen.ScenarioName` is a
  fixed `char[_MAX_FNAME+_MAX_EXT]` (`SCENARIO.H:116`), always in the standard
  `SC%c%02d%c%c.INI` form (`SCENARIO.CPP:1894/1908`), so the fixed offsets are
  correct; `selection` comes from `Mouse_Over_Spot` (`MAPSEL.CPP:323`, bounded
  0..2); the spot table `MapCoords[2][14][3]` (`MAPSEL.CPP:54`) is indexed by
  house (0/1), scenario (0..13) and selection (0..2) — all in range, and it is
  original 1996 int-based indexing (x64-identical). No pointer/truncation/packing
  exposure on this path.
- **Trigger system — data-driven, x64-safe mechanism.** Triggers carry
  `Event1/Event2/Action1/Action2` (`TRIGTYPE.H`) loaded from the INI; the save
  audit established triggers use `TARGET` handles (x64-safe). The individual
  event/action handlers were NOT audited — they need mission 2's INI to know which
  fire.
- **Scenario-data extraction — BLOCKED by MIX encryption (new finding).** See KB.

### New finding: the owner's MIX archives are encrypted (KB correction)
The owner's Remastered `.MIX` files are NOT the plain layout `file_formats.md`
documented. The game's reader (`CODE/MIXFILE.CPP:199-231`) first reads a 4-byte
`{short First; short Second}` flag header. `First==0` => extended format;
`Second` bit0 = digest, **bit1 = encrypted**. All six owner MIXes have
`First=0, Second=2` => **Blowfish-encrypted**, with the Blowfish session key itself
wrapped by a public-key cipher (`CODE/PKSTRAW.CPP` `CipherKey->Decrypt` -> `BF.Key`).
So the FileHeader + SubBlock table (and the data) are ciphertext; the plain
`Count/TotalSize/CRC-table` parse returns garbage. Extracting a scenario INI would
require replicating Blowfish + the public-key step — disproportionate effort for this
audit. Recorded in [../knowledge_base/file_formats.md](../knowledge_base/file_formats.md).
This also means a future MIX-extraction tool (for save-editors / asset tooling) must
handle the encrypted extended format, not just the plain packer output.

### Residual risk (not defusable statically)
Mission 2's specific trigger types, object classes (naval/aircraft/Soviet if present)
and theater are defined in its encrypted INI. The generic systems are verified, but a
data-driven edge case (an unusual trigger config, a new unit's shape) can only be
ruled out by playing or by decrypting the INI. See the watch list.

## Playtest watch list (for the owner's mission-2 run)
1. **Mission load** (briefing -> first gameplay frame): a crash here points at
   scenario load / theater init, not gameplay.
2. **Theater**: if mission 2 is snow or interior (mission 1 is temperate), watch
   terrain rendering, unit shadows and the palette/fading tables.
3. **New units**: naval / aircraft / Soviet types mission 1 never spawned — watch
   spawn, shape display and AI behavior.
4. **Triggers / mission scripting**: reinforcements, win/lose conditions, EVA events —
   note *which* trigger fires if something misbehaves.
5. **Speech/EVA**: unverified; silence is expected, garbled audio is not.
6. **Save/load mid-mission**: the round-trip mechanism is bit-exact-verified, but the
   full menu-driven save/load *flow* is still unverified — a good moment to try it.
7. **Movies**: skipped (stubbed) — known, not a crash.