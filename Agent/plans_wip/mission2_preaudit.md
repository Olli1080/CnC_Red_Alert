# Mission 2+ static pre-audit — COMPLETE (code + data)

Status: **fully complete** (2026-12-11, data pass added same day): the code paths were
audited statically, and mission 2's scenario INI (`SCG02EA.INI`) was extracted from the
owner's `MAIN.MIX` (nested `GENERAL.MIX` layer) and audited against the bug-class
checklist. **No code changes were needed; no landmine found.** Remaining risk is
playtest-only (see the shrunken watch list at the bottom). Headless throughout; the
owner is needed only for the final mission-2 playtest.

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
- **Theater init**: TEMPERATE vs SNOW vs INTERIOR (DEFINES.H:2908). ~~Mission 1 is
  temperate~~ **CORRECTED 2026-12-11: mission 1 (`SCG01EA`) is `Theater=SNOW` too** —
  read directly from the extracted INI. The snow theater path (terrain shapes `*.SNO`,
  `SNOW.PAL`, snow color/shadow/fading tables) was therefore already exercised by the
  owner-verified mission-1 run, and mission 2 uses the *same* theater.
- **Object types the self-test didn't touch**: naval / aircraft / Soviet technos, and
  any object class mission 1 never spawned. Shape-load + spawn paths.
- **Campaign transition**: `Map_Selection` selection logic (the WSA animation works;
  the *selection -> load mission 2* half is unverified).
- **Trigger types** mission 1 never fired.

## Findings (2026-12-11)

**Bottom line: the mission-2 risk surface is small and mostly verified. No
bug-class landmine found in the transition / theater / state-reset paths. The
residual risk is data-driven (mission 2's specific triggers/objects/theater);
its scenario INI is extractable (the MIX *data* is plaintext, only the index is
encrypted), so it can be read statically once identified — see below.**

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
  event/action handlers were NOT audited here — *(superseded same day: the
  mission-2-relevant handlers are audited in the data-audit section below)*.
- **Scenario-data extraction — possible by scanning (corrected).** The MIX *index* is
  encrypted but the *data* is plaintext, so scenario INIs can be recovered by scanning
  the data region (66 found in `MAIN.MIX`). Mapping a specific mission (SCG02EA) to its
  INI still needs the CRC index decrypted or content matching.
  *(Superseded same day: the index was decrypted — full recipe in the KB — and
  `SCG02EA.INI` extracted by CRC lookup; see below.)* See KB.

### New finding: the owner's MIX *index* is encrypted, but the *data* is plaintext (KB correction)
The owner's Remastered `.MIX` files are NOT the plain layout `file_formats.md`
documented. The game's reader (`CODE/MIXFILE.CPP:199-231`) first reads a 4-byte
`{short First; short Second}` flag header. `First==0` => extended format;
`Second` bit0 = digest, **bit1 = index encrypted**. All six owner MIXes have
`First=0, Second=2` => encrypted index, no digest. In that mode the constructor
reads the `FileHeader` + `SubBlock` CRC/offset/size table through a `PKStraw`
(Blowfish, session key wrapped by a public-key cipher, `CODE/PKSTRAW.CPP`), so the
plain `Count/TotalSize/CRC-table` parse returns garbage. **But the embedded file
data is plaintext**: `MixFileClass::Cache` (`:398-433`) fills the data buffer with a
*raw* `FileStraw` read (no decryption straw), and `Offset` (`:567`) returns pointers
straight into it — the game working at all proves this. Verified 2026-12-11:
`MAIN.MIX` holds **66 readable scenario INIs** (`[Basic]`+`[Waypoints]`, plaintext
`Theater=`: SNOW=36 / TEMPERATE=27 / INTERIOR=3). **So scenario INIs are NOT blocked
— they are extractable by scanning the plaintext data region**; only the name→offset
CRC lookup needs the index decrypted. (An earlier version of this note wrongly said
the data was ciphertext / extraction disproportionate; corrected in
[../knowledge_base/file_formats.md](../knowledge_base/file_formats.md).) This also
means future MIX-extraction tooling has two options: scan the plaintext data, or
replicate the index decryption.

### Mission-2 data audit (2026-12-11, data pass) — `SCG02EA.INI` extracted and audited
The owner's `MAIN.MIX` nests the logical MIX files as its 12 outer entries (see
[../knowledge_base/file_formats.md](../knowledge_base/file_formats.md) §MIX for the full
recipe); `SCG02EA.INI` (12 012 bytes) sits in nested `GENERAL.MIX` and was extracted by
direct byte-copy. Mission 2 = **"Five to one"**: Greece (player) vs USSR/BadGuy with
England+France allies; clear Soviet roadblocks so a supply convoy (`trks` team, 3×TRUK)
can leave the map (`win` trigger = `LEAVES_MAP`). **`Theater=SNOW` — same theater as the
owner-verified mission 1**, so the theater-branch risk flagged above is moot.

- **Types**: every unit/structure/infantry/smudge/terrain code in the INI exists in the
  code tables. Only **one** object class is new vs mission 1: **MEDI** (medic infantry;
  shape `MEDI.SHP` verified present in nested `HIRES.MIX`, registered+cached at
  `INIT.CPP:3000`). Terrain `T03/T06/T10/T12/T15` (new vs M1) verified present in
  `TDATA.CPP` **and** as `*.SNO` shapes in the owner's actual nested `SNOW.MIX` (CRC-checked
  against the archive). Team-member types `TRUK`/`MCV` (new teams) verified in nested
  `CONQUER.MIX` (registered `INIT.CPP:3074`). No naval/aircraft units in this mission.
- **Movies/VQ**: `Win=MONTPASS`, `Lose=FROZEN`, `Action=MCV`, `Brief=ALLY2` are all valid
  `VQName` entries (`CONST.CPP:228/246/247/269`); movies are stubbed (`VQASTUB.CPP`) —
  the same path mission 1's `SNOWBOMB`/`BMAP`/`LANDING` already proved safe.
  `Action` is read as `Scen.ActionMovie` (`SCENARIO.CPP:2224`), i.e. a start movie, not a
  placement action. `[Digest]` present (distinct SHA-1 from M1's) — digest verification
  ran fine in M1.
- **Triggers**: 27 triggers decoded against `TriggerTypeClass::Fill_In` +
  `TEventClass/TActionClass::Read_INI` (`NewINIFormat=3` => numeric default branch).
  All enum values in range. New vs M1 — actions `FIRE_SALE`/`SET_TIMER`/`STOP_TIMER`,
  events `BUILD`/`LEAVES_MAP`/`ALL_DESTROYED`/`BUILDINGS_DESTROYED`/
  `MISSION_TIMER_EXPIRED` — each handler audited x64-safe:
  - `FIRE_SALE` (`TACTION.CPP:642`): `Data.House` is a 1-byte union alias of `Data.Value`;
    `HousesType : signed char` (`DEFINES.H:1148`) matches Watcom's smallest-fit size
    (pitfalls §20, applied systemically), so the port reads the same byte the original
    did. M2's values `-254`/`-247` resolve to `HOUSE_USSR`/`HOUSE_BAD` — both valid
    scenario houses, so `As_Pointer` (scan, `HOUSE.CPP:227`) returns non-NULL. No
    truncation/pointer exposure.
  - `SET_TIMER`/`STOP_TIMER` (`TACTION.CPP:488/518`): `Scen.MissionTimer` +
    `Map.Redraw_Tab()` only — int/timer mechanics already exercised.
  - `BUILD` (`TEVENT.CPP:369`): `JustBuiltStructure != Data.Structure`,
    `StructType : signed char` (`DEFINES.H:1349`). `LEAVES_MAP` (`:318`): `Teams`
    iteration with `CCPtr` pointer comparison. `ALL_DESTROYED`/`BUILDINGS_DESTROYED`
    (`:442/457`): `ActiveBScan/UScan/IScan/VScan` masks. `MISSION_TIMER_EXPIRED`
    (`:246`): timer check. All plain int/mask/pointer-compare code.
  - Team/trigger refs (`CCPtr` = `int` ID into `FixedIHeap`, `CCPTR.H:83`): on a fresh
    scenario load (`Free_All` then sequential allocate, no holes) heap slot ==
    `Logical_ID` that the editor wrote, so refs are consistent. M2 uses teams 0–8 (9
    teams exist) and trigger refs 8/19 (27 exist; the `trip`/`trp2` tripwire chains point
    at the `det`/`det2` `DESTROY_OBJECT` triggers — coherent).
- **Map bounds**: `[Map] X=43 Y=44 Width=50 Height=42` — inside the 128×128-cell world
  (`MAP_CELL_W/H`, `DEFINES.H:497`); same parser as M1's 49/45/30/36.

### Medic (MEDI) deep-dive (2026-12-12, point-3 follow-up) — fully verified, no landmine
The medic is the only object class mission 1 never spawned, so its whole path got a
dedicated pass. **Verdict: data, types, shape and code are all present and x64-safe.**

- **The game-rules file exists.** `RuleINI.Load(CCFileClass("RULES.INI"), false)`
  (`INIT.CPP:278`) is *optional*, and an early CRC scan wrongly reported it missing —
  the scan's nested-MIX test only accepted `Second==2` and skipped `LOCAL.MIX`
  (`Second==3`, digest+encrypted index). **RULES.INI (59 867 bytes) is present**, nested
  in `LOCAL.MIX` = `REDALERT.MIX[1]`. It drives `RulesClass::Objects` (`RULES.CPP:972`),
  which fills every weapon/infantry/unit stat — so combat and healing are fully configured.
- **Heal data** (extracted from the owner's RULES.INI): `[MEDI] Primary=Heal,
  Strength=80, Sight=3, Speed=4, Owner=allies, Cost=800`; `[Heal] Damage=-50, ROF=80,
  Range=1.83, Projectile=Invisible, Speed=100, Warhead=Organic, Report=HEAL2`. Negative
  `Damage` is the heal. `[E1] Primary=M1Carbine`, `[JEEP] Primary=M60mg` confirm normal
  combat stats load too; `[TRUK]` is unarmed (the M2 convoy truck).
- **All referenced types are instantiated in code**: `"Heal"` weapon (`RULES.CPP:683`),
  `"Organic"` warhead (`RULES.CPP:645`), `"Invisible"` bullet (`BULLET.CPP:170`),
  `INFANTRY_MEDIC`/`"MEDI"` (`IDATA.CPP:549`, registered `:1032`).
- **Heal code path is x64-safe** (all int/enum/pointer, no packing/truncation/literal):
  `What_Action` returns `ACTION_HEAL` when `Combat_Damage() < 0` over an allied infantry
  below `ConditionGreen` (`INFANTRY.CPP:2787-2797`); `Active_Click_With` maps
  `ACTION_HEAL→ACTION_ATTACK` (`:2981`); `Firing_AI` drops the target once
  `Health_Ratio() >= ConditionGreen` (`:3572`); then `Fire_At` launches the Invisible
  bullet → `Take_Damage(-50, WARHEAD_ORGANIC)` heals. `WeaponTypeClass::Attack` is a plain
  `int` (`WEAPON.H:123`) read via `Get_Int` (`WEAPON.CPP:209`) — 32-bit on both Watcom and
  MSVC-x64, `-50` stored verbatim. The medic-specific threat-scan case is commented out
  (`TECHNO.CPP:2103`) and the pip hack is a plain enum assign (`TECHNO.CPP:5394`).
- **Shape**: `MEDI.SHP` present in nested `HIRES.MIX` (24 833 bytes), same `.SHP`
  format family as the E1/E2/JEEP shapes M1 already rendered; the loader is the generic,
  owner-verified path. The medic is `is_theater=false`, so it loads `MEDI.SHP` unsuffixed.
- **Mission 2 places exactly one medic** (`42=Greece,MEDI,256,6232,1,Guard,…`) — a static
  guard, not a team reinforcement.
- **Audio** (playtest-only): `Report=HEAL2` → `VOC_HEAL`/`"HEAL2"` (`AUDIO.CPP:120`) and
  the medic voice lines `MRESPON1/MYESSIR1/MAFFIRM1/MMOVOUT1` (`AUDIO.CPP:194-197`) ride
  the sound system fixed in #26; audibility is a playtest item, not a crash risk.

### Convoy win condition (2026-12-12, point-4 follow-up) — fully traced, x64-safe, no engine change
Mission 2 is won by walking the supply convoy off the map edge. **Verdict: the whole
`LEAVES_MAP → WIN` chain is original, unmodified code and x64-safe; the one x64-critical
detail (`HousesType : signed char`) is already in place and is what makes the win read the
correct house.**

- **Win design + team decode** (`SCG02EA.INI`): the `trks` team = house ENGLAND, `IsSuicide`
  (code=2), 3×TRUK, mission list `MOVE wp1→wp2→wp3→wp4→wp25`. The `win` trigger =
  `LEAVES_MAP(team raw 0 = trks)` → `WIN`. `trks` is the only team the `win` trigger watches.
- **The `trks` team OBJECT is autocreated by the house AI, not by the scenario load** (confirmed
  empirically 2026-12-12 by the `RA_WINTEST` self-test, see below): `Read_Scenario` loads the team
  *type*, but no `TeamClass` instance exists yet. `HouseClass::AI` autocreates it via
  `Suggested_New_Team()`→`TeamTypeClass::Create_One_Of()` once the per-house `TeamTime` timer
  expires (`HOUSE.CPP:1052-1060`; initialized to `Rule.TeamDelay` = 0.6 minutes, `HOUSE.CPP:636`,
  `RULES.CPP:130`). Observed: convoy spawned at logic frame ~22500 of an unpaced headless run.
  Anything testing the convoy must wait for the team to appear instead of assuming it at load.
- **wp25 is genuinely off-radar**: cell encoding `X = cell & 0x7F`, `Y = (cell>>7) & 0x7F`
  (`DEFINES.H:540-560`/`INLINE.H`) → wp25 = 11472 = **(80, 89)**. The map radar is
  `X=43 Y=44 Width=50 Height=42` → in-radar Y ∈ [44, 86). wp25's Y=89 is 3 cells below the
  bottom edge, so `Map.In_Radar(wp25)` is false and `Is_Leaving_Map` will be true on this
  mission. (X=80 is inside [43, 93); it is the Y that puts it off-map.)
- **Exit chain — every step is original code**:
  1. Team advances `MOVE(wp4)`→`MOVE(wp25)`; `TeamClass::Is_Leaving_Map` (`TEAM.CPP:2385-2398`)
     returns true (current mission `TMISSION_MOVE` + waypoint not `In_Radar`).
  2. That grants members leave permission: `FootClass::Is_Allowed_To_Leave_Map`
     (`FOOT.CPP:2352-2366`) is true via `Team->Is_Leaving_Map()` (`:2363`).
  3. `UnitClass::Can_Enter_Cell` (`UNIT.CPP:3084`) therefore allows off-radar entry (the
     `!Is_Allowed_To_Leave_Map()` guard passes).
  4. Mission-advance (`TEAM.CPP:718-729`) calls `Assign_Mission_Target(wp25)`; because
     `Is_Leaving_Map()`, `movecell` stays wp25 (no `Nearby_Location` snap). `Coordinate_Move`
     (`TEAM.CPP:1938`) orders each truck `MISSION_MOVE` toward wp25. (The GUARD flip in
     `Assign_Mission_Target` at `:417` only re-tasks units that were on the *old* target at
     wp4 — on-map, so it is not the deletion.)
  5. Trucks drive off-radar; on reaching wp25, `Coordinate_Move` (`TEAM.CPP:1967-1969`)
     clears the destination and calls `Enter_Idle_Mode()`.
  6. `UnitClass::Enter_Idle_Mode` (`UNIT.CPP:1291`): TRUK is unarmed (RULES.INI `[TRUK]`),
     not a harvester, not a loaner-with-cargo → `order = MISSION_GUARD` (`:1338`).
  7. Now GUARD + off-radar + `IsLocked` → `UnitClass::Edge_Of_World_AI` (`UNIT.CPP:584-593`):
     `Team->IsLeaveMap = true` + `delete this`. (This is the *only* unit-level `IsLeaveMap`
     setter; infantry/vessel/aircraft have their own variants, but TRUK go through this one.)
  8. All 3 trucks deleted → team empty. `TEVENT_LEAVES_MAP` (`TEVENT.CPP:318-328`) trips on
     `ptr->Is_Empty() && ptr->IsLeaveMap`; the house check at `:322` is commented out, so it
     fires regardless of the convoy's house.
  9. `win` springs → `TACTION_WIN` (`TACTION.CPP:608-614`): `Data.House == PlayerPtr->Class->House`
     → `PlayerPtr->Flag_To_Win()`.
- **House semantics — the x64-critical piece**: `TActionClass::Data` is a union and
  `Data.House` is `HousesType : signed char` (`DEFINES.H:1148`), a 1-byte alias over the low
  byte of the 4-byte `Data.Value` (`TACTION.H:109-119`). The `win` WIN action's data field is
  `-255` (0xFFFFFF01) → low byte `0x01` = `HOUSE_GREECE` = the player (`[Basic] Player=Greece`;
  `PlayerPtr = HouseClass::As_Pointer(Scen.PlayerHouse)`, `INICODE.CPP:238`). So `1 == 1` →
  `Flag_To_Win()`. This is the same low-byte pattern as FIRE_SALE's `-254`/`-247`
  (→USSR/BAD) resolved above. **If `HousesType` were not pinned to 1 byte, `-255` would
  compare as a full int and the player would be flagged to LOSE instead of WIN.** `win` and
  `lose` both carry `-255`; `lose` (`ALL_DESTROYED`→`LOSE`, `TACTION.CPP:620-626`) with
  `Data.House`=GREECE=player takes the `else` → `Flag_To_Lose()` — the correct "all Greek
  forces destroyed = defeat".
- **ENGLAND house on convoy/trigger is design, not a bug**: `trks` and `win` are house
  ENGLAND(3) in a Greece-player mission — the allied-convoy framing. LEAVES_MAP ignores house
  (commented check) and WIN explicitly targets the player's house, so the allied convoy
  escaping = player victory. `IsSuicide` makes the trucks ignore nearby threats and keep
  driving (`FOOT.CPP:501`) — correct for a run-for-the-edge.
- **x64 safety**: `git diff 5e733d5..HEAD` shows `TEAM.CPP` / `DRIVE.CPP` / `TEVENT.CPP` /
  `TRIGGER.CPP` are **unchanged (0 lines)**; the only diffs in `UNIT.CPP`/`FOOT.CPP`/
  `TACTION.CPP`/`TRIGTYPE.CPP` are x64 casts/comments in unrelated functions (`Take_Damage`
  signatures, `Read_INI` warnings) — **zero changed lines name any exit-chain function**. The
  single x64-relevant change is `HousesType : signed char`, which is exactly what keeps the
  WIN house comparison reading the byte the original did. Movement/pathfinding (`DRIVE.CPP`)
  is untouched original code, and this is a shipped mission, so the off-map route is expected
  to work; the residual is playtest confirmation only.

### Residual risk — now playtest-only
The data-driven unknowns listed here earlier are resolved: mission 2's theater, objects,
triggers and map are all known and statically clean, and the convoy win-condition (point 4)
is now fully traced through original, x64-safe code (see above) **and empirically verified
headlessly**: the permanent `RA_WINTEST` self-test (`WinTest_Mission2` in `CODE/CONQUER.CPP`,
run 2026-12-12) loaded `SCG02EA.INI`, let the game run its own logic loop, and reached
`PlayerWins` — convoy autocreated at frame ~22500, trucks left the map one by one
(`IsLeaveMap`, members 3→2→1→0, frames 24430-24569), team disband sprung `LEAVES_MAP`,
`TACTION_WIN` → `IsToWin` at frame 24570, `PlayerWins` at 24595 (`WINTEST.LOG`). What
remains unverified is *interactive* behavior only (first snow-theater gameplay with M2's
object mix as seen/rendered by a player, the tripwire chains, mid-mission save/load flow) —
i.e. what the owner's playtest will cover. The watch list below is reduced accordingly.

## Playtest watch list (for the owner's mission-2 run)
1. **Mission load** (briefing -> first gameplay frame): a crash here points at
   scenario load / theater init, not gameplay. (Static audit says this is clean.)
2. ~~**Theater**~~ **Resolved statically**: mission 2 is SNOW, the same theater as the
   verified mission 1 — no new theater risk. (If anything looks wrong visually, it is a
   regression, not a new path.)
3. **New object: the medic (MEDI)** — the only object class mission 1 never spawned.
   `SCG02EA` places **exactly one** medic (`42=Greece,MEDI,…,Guard`), statically as a
   guard unit (no team spawns one). Fully pre-verified statically (see the medic
   deep-dive below): data, types, shape and the whole heal code path are present and
   x64-safe. Watch only whether it renders/heals/voices correctly in play. Everything
   else M2 spawns was already on the map in M1.
4. **Convoy win condition** — **resolved statically (point 4) AND empirically**: the full
   `LEAVES_MAP → WIN` chain is traced, x64-safe, and the headless `RA_WINTEST` self-test
   reproduced it end-to-end (convoy out, team disband, `TACTION_WIN`, `PlayerWins` — see the
   residual-risk section above). Note the convoy team is autocreated by the house AI ~12 min
   of logic frames after load, not at scenario load. Playtest watch is now only the visual
   side (convoy driving off-map as rendered) plus the `amcv` MCV team + `Action=MCV` start
   movie (stubbed). If the mission can't be won in play, re-run `RA_WINTEST` first to split
   engine-vs-playtest.
5. **Tripwire chains**: destroying the `trip`/`trp2`-tagged structures force-fires the
   `det`/`det2` `DESTROY_OBJECT` triggers (V19 demolition). Note if a chain misfires.
6. **Triggers / mission scripting**: the 25-minute countdown (`ctdn` SET_TIMER 250),
   `hunt` FIRE_SALE berserk state when 2 Soviet buildings die, timed jeep
   reinforcements (`jep0..4`). Note *which* trigger fires if something misbehaves.
7. **Speech/EVA**: unverified; silence is expected, garbled audio is not.
8. **Save/load mid-mission**: the round-trip mechanism is bit-exact-verified, but the
   full menu-driven save/load *flow* is still unverified — a good moment to try it.
9. **Movies**: skipped (stubbed) — known, not a crash.