---
name: debugging-and-runtime-testing
description: How to build redalert.exe, stage the owner's game data, run it, and debug crashes with cdb - including the cdb recipes and gotchas learned the hard way
metadata:
  type: knowledge_base
---

# Building, running and debugging `redalert.exe`

Everything here is wrapped by [`scripts/runtest.ps1`](../../scripts/runtest.ps1) (Windows PowerShell 5.1). Read the script - it is short - and use it rather than retyping commands.

## Prerequisites (this machine has them; a fresh one needs them)
- Visual Studio 2026 (generator string `Visual Studio 18 2026`, MSVC 19.51, x64 only), CMake, and the vcpkg submodule: `git submodule update --init` (lives at `externals/vcpkg`; already bootstrapped on the dev machine).
- Windows SDK "Debugging Tools for Windows": `C:\Program Files (x86)\Windows Kits\10\Debuggers\x64\cdb.exe`.
- **The owner's own copy of Red Alert.** The classic game data ships inside Steam's *Command & Conquer Remastered Collection*: `C:\Program Files (x86)\Steam\steamapps\common\CnCRemastered\Data\CNCDATA\RED_ALERT\CD1\`. Needed files: `MAIN.MIX REDALERT.MIX EXPAND.MIX EXPAND2.MIX HIRES1.MIX LORES1.MIX REDALERT.INI`. Never copy game data into the repo, never commit it, never download it (see [../agent_policies/licensing.md](../agent_policies/licensing.md)).

## Quick start
```powershell
.\scripts\runtest.ps1 build      # configure (first time) + build the redalert target, Debug
.\scripts\runtest.ps1 setup      # build\runtest\ with hard-linked MIX files + a private REDALERT.INI copy
.\scripts\runtest.ps1 run        # launch; prints "EXITED ... 0xC0000005" (crash) or "STILL ALIVE"
.\scripts\runtest.ps1 run -KeepRunning -TimeoutSec 5   # plain launch for the owner to play (no debugger, never killed)
.\scripts\runtest.ps1 debug      # same, under cdb: prints the exception + symbolized stack (full log: build\runtest\cdb.log)
.\scripts\runtest.ps1 debug -CdbScript C:\path\x.cdb -TimeoutSec 1500   # your own cdb command file; run it in the background while the owner plays
```
Use **`-Config Debug`** (the default): the Release configuration produces no PDB in this project's CMake setup, so stacks aren't symbolized. Debug also links the debug CRT (`VCRUNTIME140D.dll`/`ucrtbased.dll`) - fine on a machine with Visual Studio.

`build/` is git-ignored, so `build\runtest\` is safe scratch space. Manual build equivalent: `cmake --build build/Main --target win32lib redalert_code redalert --config Debug -- -m` (a full rebuild after touching a widely-included header takes several minutes; MSBuild output is German on this machine but error lines still contain `error C####`).

### Two things that already bit us
1. **The game rewrites `REDALERT.INI` at startup.** The MIX files are only read, so they are hard-linked (no 450 MB copy), but the INI **must be a private copy** - hard-linking it once modified the file inside the owner's Steam install (restored by hand afterwards). `runtest.ps1 setup` already does this correctly.
2. **The game window is a full-screen, always-on-top popup** (`WS_POPUP|WS_EX_TOPMOST`, `CODE/WINSTUB.CPP`). If a run hangs it can cover the screen: `taskkill /F /IM redalert.exe`. It also flashes black for a moment before crashing - that is the D3D11 swapchain window appearing, not a bug in itself.

## cdb recipes
Run cdb as `cdb -G -o -y <build\Main\CODE\Debug> -cf script.cdb redalert.exe` (this is what `runtest.ps1 debug` does; `-CdbScript` lets you pass your own file). Notes that cost hours:

- **Do NOT pass `-g`** if the script must set breakpoints first: `-g` skips the initial breakpoint, so the command file only starts executing at the *first exception* (after the crash). Without `-g` it runs at process start; then `g` runs to the first stop.
- Symbols: `-y <dir containing redalert.pdb>`. The exe's embedded PDB path is the original build path, so pointing `-y` at `build\Main\CODE\Debug` always works even for a copied exe. Stale PDB = "symbols could not be loaded"; always deploy exe+pdb together.
- The stack top frame is often inside the CRT (`memmove`/`memset`) - the interesting frame is the *first* `redalert!` frame below it, with `@ file.cpp line` shown thanks to `.lines`.
- Handy one-liners at a stop: `.exr -1` (exception record; `Parameter[1]` is the faulting address), `.frame N; dv /t /v` (locals), `dt redalert!ClassName` (layout/offsets), `?? this`, `?? *this`, `u @rip-0x24 L14` (disassembly around the fault), `r`.
- **Hardware write-watchpoint = fastest way to find a memory corruptor** (this found the `#pragma pack` bug, see [pragma_pack_leak_odr.md](pragma_pack_leak_odr.md)):
  ```
  bp redalert!Init_Keys ; g                    * get to a known function first
  bp redalert!INIClass::INIClass ; g           * break at the object's constructor (rcx = this)
  r $t0 = @rcx + 0x38                          * address of the member (offset from `dt`)
  ba w8 @$t0 ".echo ==WRITE; u @rip-0x18 L8; dq @$t0 L1; g"   * address MUST be 8-aligned for w8
  g
  ```
  The trap fires *after* the store retires, so `u @rip-0x18` shows the store instruction itself.
- **C++ template symbol names are awkward in cdb**: `x` prints `IndexClass<INIClass::INISection *>::Is_Archive_Same` (with a space before `*`) but `bp`/`uf` on that text often fail with "Couldn't resolve". Break on a *non-template* function that reaches the code (e.g. `redalert!INIClass::INIClass`), or use `x redalert!IndexClass<*>::*` to list addresses and `bp <address>` (addresses move with ASLR, so re-list each run).
- Attaching to an already-running instance: `-pv` = read-only/non-invasive (can inspect, cannot resume/set breakpoints); plain `-p` = invasive (killing cdb then kills the game; use `qd` to detach). Launching under cdb from the start (above) is almost always easier.
- If Visual Studio's JIT debugger pops up on a crash and grabs the process, kill `devenv`/`msvsmon` - it blocks `cdb`.
- **Scripting gotchas found on 2026-11-10 (each cost the owner a replay - test scripts first, see below):**
  - Including a command file from a breakpoint command: write the path with **forward slashes** and no space after `<`: `$$>a<C:/Code/CnC_Red_Alert/build/runtest/hit.cdb`. With backslashes the file is "not found" (Win32 error 2) and the process then just exits.
  - `ba` data breakpoints must be **aligned** to their size (`ba w4` -> 4-byte aligned, `ba w8` -> 8-aligned): `Data breakpoint must be aligned` aborts the rest of the line. Align first: `r $t0 = (@$t0 + 3) & 0xfffffffffffffffc`.
  - `gu`/`g` inside a command file that was started from a `bp` command prints `Some commands were skipped because previous commands caused target execution inside an event handler`; the rest of that file's lines are not run reliably. Keep such scripts short and re-check the log.
  - A conditional breakpoint on the first argument that is a string: `bp redalert!Open_Animation "j (dwo(@rcx)==0x4241534d) '...'; 'g'"` (0x4241534d = "MSAB" little-endian).
  - `sxe -c "...; q" av` runs your commands at the first access violation; `.frame N; dv /t` / `?? sys_header->field` need the frame selected first; `dt` of a struct that is not in a loaded type may fail (use `?? ptr->field`).
  - **Test a script without the game**: `cdb -cf script.cdb cmd.exe /c exit` executes the commands against a throwaway process, enough to catch path/syntax/alignment errors (it cannot test symbol-dependent lines).

## Reproducing late-game code without the owner: the environment-gated self-test
The owner is the tester, but replaying a mission just to reach a crash is expensive and error-prone. For anything that can be called with data from the MIX files, add a **temporary** block in `Main_Game` (`CODE/CONQUER.CPP`) right after `Init_Game(...)`:
```cpp
if (getenv("RA_WSATEST")) {            // TEMP-WSATEST: remove before committing
    void * anim = Open_Animation(getenv("RA_WSATEST"), NULL, 0L, (WSAOpenType)(WSA_OPEN_FROM_MEM | WSA_OPEN_TO_PAGE), pal);
    FILE * lf = fopen("wsatest.log", "w");          // log every step, fflush: the crash is the interesting part
    ...call the entry points (here: Animate_Frame for frames 1..N), compare against an independent computation...
    return;
}
```
Then `$env:RA_WSATEST='MSAB.WSA'; .\scripts\runtest.ps1 debug` (run it over every sibling file, e.g. a loop over the six `MSA*/MSS*.WSA`). The log shows how far it got and cdb gives the stack. Because the data comes from the owner's own MIX files nothing is distributed. This reproduced the campaign-map crash in seconds and let two extra tracers (decode each frame twice - in place and from a separate copy - and diff them; log the LCW opcode stream near the end) pinpoint the one-byte buffer error ([x64_porting_pitfalls.md](x64_porting_pitfalls.md) #25). Always `grep -rn "TEMP-" CODE WIN32LIB` before committing. Good candidates next: `Play_Sample` of a handful of `.AUD` effects (sound-effects bug), `Load_Game`/`Save_Game`.

## Permanent env-gated self-test: `RA_WINTEST` (mission-2 win chain)
Unlike the temporary WSA test above, the mission-2 win self-test is **permanent** (committed, env-gated, inert unless the variable is set): `WinTest_Mission2()` in `CODE/CONQUER.CPP`, hooked into `Main_Game` right after `Init_Game`. With `RA_WINTEST` set it:
1. loads `SCG02EA.INI` via `Read_Scenario` **directly** - deliberately bypassing `Start_Scenario`'s briefing movies and `Restate_Mission` message box, which would both block on user input in a headless run;
2. makes the convoy (`trks`: 3x TRUK, house ENGLAND, IsSuicide, MOVE wp1->2->3->4->25) and every player (Greece) unit invulnerable via the engine's own `IronCurtainCountDown` mechanism (the field the Invulnerable team mission sets, `TEAM.CPP:2894`; while > 0 it fully blocks `Take_Damage`, `TECHNO.CPP:3807`) - so random Soviet AI attacks cannot end the run for reasons unrelated to the win chain;
3. runs the game's own logic loop (`Logic.AI` + `Session.Messages.Manage` + `Queue_AI` + `Call_Back`, the `Main_Loop` order minus input/rendering, frame-capped at 60000) until `PlayerWins`;
4. logs the full timeline (team member count, `IsLeaveMap`, `IsToWin`, `LogicTriggers` composition) to `WINTEST.LOG` in the working directory.

Exit codes: **0 = win chain verified**, 2 = `PlayerLoses`, 3 = frame cap reached, 4 = scenario load failed, 5 = `trks` team *type* not found. Note the team *instance* does not exist at scenario load: the house AI autocreates it via `Suggested_New_Team()`/`Create_One_Of()` when the per-house `TeamTime` timer expires (`HOUSE.CPP:1052-1060`, `Rule.TeamDelay` = 0.6 min) - observed at logic frame ~22500 - so the test watches for it instead of requiring it up front. Run it with:
```powershell
$env:RA_WINTEST='1'; .\scripts\runtest.ps1 run -TimeoutSec 600
Get-Content build\runtest\WINTEST.LOG
```
Note `runtest.ps1 run` prints "EXITED ... exit code 0x..." and then exits 1 itself - for this test a quick exit **is** the expected outcome; read the printed exit code and `WINTEST.LOG`. The D3D window still flashes up briefly (`Init_Game` renders the title page) - do not run it while the owner is playing. **First run 2026-12-12: PASS** - convoy autocreated frame 22500, trucks left the map one by one (frames 24430/24519/24569), team disband -> `IsToWin` frame 24570 -> `PlayerWins` frame 24595, `PlayerLoses=0`.

What it proves end-to-end on x64 (the static trace is [../plans_wip/mission2_preaudit.md](../plans_wip/mission2_preaudit.md) point 4): convoy team movement -> off-radar exit (`UnitClass::Edge_Of_World_AI` -> `IsLeaveMap` + delete) -> team disband springs `TEVENT_LEAVES_MAP` from the `LogicTriggers` list (`TEAM.CPP:551-558`/`686-694`) -> `win` trigger (`TACTION_WIN`, data `-255` -> `HOUSE_GREECE` via the 1-byte `HousesType` alias) -> `Flag_To_Win` -> `PlayerWins`. Re-run it after any change to TEAM/UNIT/TACTION/TRIGGER/TEVENT/LOGIC code as a regression check.

## More permanent probes: `RA_MOVIE_TEST` and `RA_MIXPROBE`
Same pattern (hook right after `Init_Game`, log file, exit):
- `RA_MOVIE_TEST` (+ optional `RA_MOVIE_DUMP`): `MovieTest_Run()` plays the `.RAV` cache movies through the real playback path (`VQA_*` + `VQ_Call_Back` + `Interpolate_2X_Scale`), logs `MOVIES_TEST.LOG`, exit 0 = pass. Run after touching `CODE/VQANEW.CPP`, `WINASM.CPP` or the interpolators. `RA_MOVIE_TEST=ALL` adds a **full-cache pass**: enumerates `movies\*.RAV` and plays every movie at the real 640×400 geometry (silent, capped frames); added 2026-12-12 for the 89-movie batch transcode (98/98 OK). Note: its "anything drawn" check samples the whole page (stride 61) — before 2026-12-12 it only sampled the first ~28 KB, which false-FAILed letterboxed movies like `CRONFAIL` (black top rows).
- `RA_MIXPROBE`: `MixProbe_Run()` (2026-12-12) logs `Is_Available()` + `MFCD::Offset` resolution for the movie/mix files `Play_Movie`/`VQA_Open` care about (mixfile vs. loose disk, parent + offset for nested entries) and an end-to-end `CCFileClass` read of `SNOWBOMB.VQA` (first 16 bytes), logs `MIXPROBE.LOG`, exit 0. It settled the "classic .VQA reachable at runtime via the nested `MOVIES1.MIX`, yet no crash and no `ASSERT.TXT`" mystery - `Play_Movie`'s assert turned out to be dead Westwood code (`bool error = true; assert(error);`), so missing `.RAV`s are silently skipped. See [x64_porting_pitfalls.md](x64_porting_pitfalls.md) §29. Use it whenever a file's runtime reachability (mixfile vs. disk, nested layers) is in question.

## Score-screen trace: `RA_SCORETRACE` (diagnostic, not a self-test)
Unlike the probes above it does not exit - it instruments the live score screen (`ScoreClass::Presentation`, `CODE/SCORE.CPP`) and logs to `SCORETRACE.LOG` in the working directory while the owner plays. Phase 1 (2026-12-12): phase-transition timestamps + an `Animate_Score_Objs` invocation counter - showed the post-Allied-casualties "freeze" window is exactly `Do_GDI_Graph`'s NOD-bar loop (75 iterations, ~3 s) with no logic stall. Phase 2 (same day): per-5-iteration samples inside both bar loops - palette indices read from `VisibleGraphicBuffer` (what the game drew), a `PrintWindow(PW_RENDERFULLCONTENT)` RGB probe of the same points **as the real window displays them** (`Get_Window_Game_Sample`, `WIN32LIB/MISC/PRESENT_D3D.CPP` - numeric because the owner cannot read images), and a present counter (`Get_Present_Count`). Together these separate draw-side, present-side and window-side failures in one reproduction. Arm with `scripts/runtest.ps1 run -SetEnv RA_SCORETRACE=1 -KeepRunning`. The 2026-12-12 reproduction used it to root-cause the residual post-casualties freeze: draw + present were fine (buffer pixels changed, ~60 presents/s) while the real window stayed byte-identical - message-queue starvation in `Call_Back_Delay` (pitfalls §30), fixed by pumping `Keyboard->Check()` in the delay loop - owner-confirmed 2026-12-12 (no freeze, no spinner).

## Permanent score-screen reproducer: `RA_SCORETEST`
Added 2026-12-12 at the owner's suggestion ("warum schreibst du nicht einfach ein program das den siegesscreen reproduziert?") so score-screen regressions never need an owner play-through again. `ScoreClass::ScoreTest_Run()` (`CODE/SCORE.CPP`, hooked in `Main_Game` like the other probes): `Read_Scenario("SCG02EA.INI")` (non-blocking, gives the `PlayerPtr->Class->House` that `Do_GDI_Graph` needs), sets up the score screen's WIN32 prerequisites exactly like `Presentation()` (pseudo page, `BAR3BHR`/`BAR3RHR` bar shapes, `ALIBACKH`/`SOVBACKH` background + `ScorePalette`, `SCOREFNT` font), then runs the **real** `Do_GDI_Graph` with the owner's round-3 casualty values (gkilled=1, nkilled=18 -> via the `maxval<20` path: 5- and 90-frame bars; the long NOD loop is the exact freeze window). While the bars animate, `ScoreTest_Sample` (called from both bar loops every 5 iterations, inert unless the probe runs) samples the same points as `RA_SCORETRACE` - buffer palette indices + real-window `PrintWindow` RGB - and counts how often the window's pixels actually changed. Grading is numeric (the owner cannot read images): (a) buffer pixels changed (game drew), (b) the window's NOD-bar pixel differs from the pre-graph baseline (final frame reached the window - a frozen window still shows the baseline), (c) the window changed ≥3× during the loops (live updates - message-queue starvation, pitfalls §30, freezes them while the game keeps drawing/presenting). Logs `SCORETEST.LOG`; exit 0 = pass, 1/2/3 = which check failed, 4/5 = setup/assets. First run 2026-12-12: PASS (5 live window changes incl. the bar growth edge crossing the middle pixel at i=60 and the count-up number at i=25; final NOD-bar delta 196; ~60 presents/s). Re-run after touching `SCORE.CPP`, the present path or the pump: `.\scripts\runtest.ps1 run -SetEnv RA_SCORETEST=1`.

## Getting a crash location *without* a debugger
`Get-WinEvent -FilterHashtable @{LogName='Application'; ProviderName='Application Error'} -MaxEvents 1` gives the faulting module + offset (`0xC0000005` = access violation). Useful to confirm a run crashed, useless for *where* - use `cdb`.

## Seeing what the game draws
- Screenshots taken from PowerShell (`CopyFromScreen`) frequently capture **the agent app's own window, not the game** - the game is a topmost popup that may already have exited. Do not conclude anything from such a screenshot unless the game process is verifiably alive at that moment (`Get-Process redalert`). **The user watching the screen is ground truth** ("it flashed black for a split second" was the correct observation).
- For crashes use the `cdb` stack as the progress metric; for 'looks wrong' bugs dump the game's own buffers (palette, `VisiblePage`) and compare with an independent Python decode (pitfalls #15, #21: `cdb -pv -p <pid>` + `.writemem` reads a running game read-only).
- Never start, restart or kill the game while the owner is playing it; when they report something, ask what happened first.

## What "progress" looks like (boot stages, in order)
`WinMain` -> DirectDraw/D3D11 init (`Set_Video_Mode`, `InitDDraw` path in `STARTUP.CPP`) -> `Main_Game` -> `Init_Game` -> `Init_Keys` (INI/RSA key) -> `Bootstrap` (MIX files, fonts, palette) -> `Init_One_Time_Systems` ... -> `Select_Game`/`Main_Menu` -> `Start_Scenario` -> `Main_Loop` (`Sync_Delay`, `Map.Input/Render`, `LogicClass::AI`) -> mission end (`Do_Win`: score screen, `Map_Selection` campaign map). As of 2026-11-10 all of these run; see [../HANDOFF.md](../HANDOFF.md) for what is still missing (sound effects, movies, later missions).
