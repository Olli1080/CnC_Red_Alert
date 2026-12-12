# Movies (briefings, intro, cutscenes) - plan and findings

Status: **backend implemented, three owner-playtest picture bugs root-caused, fixed and numerically
verified (2026-12-12).** `CODE/VQANEW.CPP` (replaces `VQASTUB.CPP` in the build) plays the
offline-transcoded `.RAV` cache behind the unchanged `VQA_*` API. **Batch transcode done 2026-12-12:
89 new movies, 0 failures; cache now 98 `.RAV` (267 MB) covering every campaign-referenced movie;
full-cache playback verified (`RA_MOVIE_TEST=ALL`: 98/98 OK at the real 640×400 geometry).**
Remaining: owner playtest (audible audio, ESC/pause, real briefing flow in-game).
Originally written 2026-11-07; options analysis kept below for history.

## Assert mystery resolved + campaign movie coverage (2026-12-12)

**Why the owner reached the score screen although mission movies are unreachable:** the classic
mission movies (`SNOWBOMB.VQA`, `TOOFAR.VQA`, ... ) ARE reachable at runtime - the owner's
Remastered `MAIN.MIX` still nests the original `MOVIES1.MIX` (52 entries) - so `Play_Movie`'s
availability gate passes, our RAV-only `VQA_Open` rejects the classic `FORM...VQAVQHD` container,
and control reaches the `assert` at the end of `Play_Movie` (`CODE/CONQUER.CPP` ~:3380). The
assert reads `bool error = true; assert(error);` - **always true, never fires** (dead code in the
Westwood original; they meant `assert(!error)`). Effect: silent graceful movie skip, no
`ASSERT.TXT`, no crash. Verified with the new permanent probe `RA_MIXPROBE` (`MixProbe_Run`,
`CODE/CONQUER.CPP`, logs `MIXPROBE.LOG`): all 8 classic mission movies `available=1` inside the
registered `MOVIES1.MIX` blob; end-to-end read of `SNOWBOMB.VQA` returns classic-header bytes.
Details: [x64_porting_pitfalls.md](../knowledge_base/x64_porting_pitfalls.md) §29.

**Coverage, measured with `scripts/mixtools/collect_movies.py`** (scenario INIs from the nested
`GENERAL.MIX` x `.RAV` present x `.BK2` sources in the owner's `MOVIES_RA.MEG`):
- 90 distinct movie names referenced by 66 scenario INIs (Allied `SCG*`, Soviet `SCU*`, challenge
  `SCH*`; one entry is a data oddity - `SCG03EB.INI` carries a second, bogus
  `Win=0,1,0,0,31,...` line from the original data; harmless, no movie resolves from it).
- **6 have a `.RAV` and play**: AAGUN, ALLY1, ALLY2, FROZEN, MCV, MONTPASS. (REDINTRO/SIZZLE/
  SIZZLE2 exist as `.RAV` too but are not referenced by scenario INIs - intro/attract movies.)
- **83 are missing a `.RAV` - and ALL 83 have a `.BK2` source in `MOVIES_RA.MEG`**, i.e. all are
  transcodable with the proven pipeline (`scripts/transcode_movies.py`). This includes every
  mission the owner can currently reach: M1 win `SNOWBOMB`, M3 intro `BRDGTILT` / win `TOOFAR` /
  lose `SOVTSTAR`, plus all briefings (`ALLY4`-`ALLY14`, `SOVIET1`-`SOVIET14`) and most win/lose/
  action cutscenes.
- Only `ALLYEND`, `SHIPYARD`, `ENGLISH` (VQName entries, not referenced by any scenario INI) have
  neither `.BK2` nor `.RAV` - no campaign impact.

**Batch transcode DONE (2026-12-12, owner-invoked):** `scripts/transcode_movies.py --all` ran
~30 min, **89 new movies, 0 errors**; cache now **98 `.RAV` (267 MB)** — every campaign-referenced
movie is covered (the 83 + ANTEND/ANTINTRO extras; the 4K `SNSTRAFE` transcodes to 32 MB in ~5
min). `collect_movies.py` re-run afterwards: 0 referenced movies missing (only the known
`SCG03EB.INI` bogus-line artifact). The script now deletes each movie's intermediates (the .y4m
dump alone is 0.4–1.5 MB/frame; SNSTRAFE's was 56 GB) — required for a 100+ GB-free batch run.

**Full-cache playback verified** with the new `RA_MOVIE_TEST=ALL` mode (2026-12-12): enumerates
`movies\*.RAV` and plays each at the real in-game 640×400 geometry (silent, 90 frames) —
**98/98 OK**. One test-harness false positive found and fixed along the way: the "anything drawn"
check only sampled the first ~28 KB of the page, so `CRONFAIL` (black letterbox in its top rows,
YAVG 0.04 vs 68.4 below) false-FAILed although it decodes fine; the check now samples the whole
page with a stride coprime to the buffer size.

## Owner playtest round 1 (2026-12-12): picture bugs, all root-caused and fixed

Owner reports after the first playable build: (1) "verpixelt, es fehlt sehr viel" (dark/patchy),
(2) "es fehlen viele Zeilen" (every other row black), (3) "echt viele Artefakte ... bis hin zu
falschen Farben" (artifacts incl. wrong colors). Three independent root causes, all fixed
(uncommitted at time of writing):

1. **Dark/patchy picture** - `Movie_BuildPalette` used a plain rgb555-key->index map, so every
   15-bit key that was not exactly one of the 256 palette colors fell to index 0. Fixed: true
   32768x256 nearest-color LUT built once at open. Verified corr 0.992-0.998, MAD 0.8-2.1 vs
   ffmpeg for ALLY2/REDINTRO at 320x200 and 640x400 (`RA_MOVIE_DUMP`).
2. **Every other row black** - `VQ_Call_Back` used the `CopyType=0` default (`Asm_Interpolate`),
   which writes 640 bytes/row but steps dest by the full 1280-byte stride (confirmed in the
   original `WINASM.ASM`), leaving skipped rows black. Fixed: `CopyType=1`
   (`Asm_Interpolate_Line_Double`, duplicates each row; the same path MAPSEL/SCORE use). The
   wrong "harmless in practice" comment in `WINASM.CPP` was corrected.
3. **Wrong colors/artifacts** - the `PaletteInterpolationTable` (256x256, read by
   `Interpolate_Row` for the blended pixel between adjacent source pixels) was NEVER populated:
   the original loaded a precomputed table per movie from a `.VQP` file (`SetPalette`'s memcpy,
   gated on `PalettesRead`), but no `.VQP` exists anywhere (our movies are transcoded, and
   `AAGUN.VQP` fallback is absent too), and the game never builds the table itself
   (`InterpolationPaletteChanged` is never set TRUE; `InterpolationPalette` had no assignment
   site in CODE/). Result: table zeroed -> every blended pixel = palette index 0 (measured:
   19.05% of pixels wrong on ALLY2 frame 29 - the "wrong colors"); after MAPSEL/SCORE had run
   their identity-table hack (`memset(&Table[x][0],x,256)`) -> blocky nearest-neighbor (12.05%
   wrong). Fixed: `Movie_BuildPalette` now also builds `lum_pal` = pal6 + the exact
   `Increase_Palette_Luminance(15,15,15,63)` boost `SetPalette` applies (verified: `Set_Palette`
   is a pure copy path, no further transform), assigns `InterpolationPalette = lum_pal` and calls
   `Create_Palette_Interpolation_Table()` once per movie at open. Nothing overwrites it during
   playback (`PalettesRead` stays FALSE; MAPSEL/SCORE don't run mid-movie).

**Numerical verification of the whole upscale stage** (previously only inspection): the
`RA_MOVIE_DUMP` self-test now additionally runs the real `Interpolate_2X_Scale(&SysMemPage,
&SeenBuff, NULL)` with `CopyType=1` per frame (exactly like `VQ_Call_Back`) and dumps the
SeenBuff 640x400 region (`<NAME>_320x200SEEN_<nn>.RAW`, 12-byte {Width,XAdd,Pitch} header +
400x640 rows; live geometry came out packed (640,0,0) as the WIN32 `SeenBuff` viewport over the
system-memory `VisiblePage` implies). `build/runtest/verify_interp.py` rebuilds lum_pal ->
nearest-color midpoint table -> `Interpolate_Row`/`Line_Double` in Python and compares:
**0/256000 mismatches, MAD=0.00000, all 4 dumped frames of ALLY2 and REDINTRO.** The old
behaviours measure 19.05% (zero table) / 12.05% (identity table) wrong pixels on the same
frame - the check is not vacuous.

Unverified remaining: audible audio, ESC/pause/focus behavior, real briefing/intro flow - owner
playtest (game relaunched with the fixes).

## Current state (2026-12-12)

- **Container `.RAV`** (final, implemented; the `.MV2` idea below is obsolete): 36-byte header =
  `RAV1` magic + 8×u32 LE (video_off, video_size, audio_off, audio_size, pal_off, pal_size, 2×reserved).
  Video blob = **standard IVF** (`DKIF`, fourcc `AV01`, layout verified on FFmpeg 7.1 output:
  version@4, hdr_size@6=32, width@12, height@14, timebase@16/@20, frame count@24; frames from @32 as
  u32 size + u64 timestamp). Audio blob = u32 rate (always 48000), u32 channels, u32 packet_count, then
  packet_count × [u32 len + opus packet]. Palette = 768 bytes rgb24 at the end.
- **Backend** (`CODE/VQANEW.CPP`, ~1160 lines): whole-file load via `CCFileClass` (mixfile-aware);
  dav1d feed/drain loop per its send/get contract (frames wrapped zero-copy from the in-memory file,
  EAGAIN backpressure, fifo of decoded pictures); BT.601 YUV→RGB with range auto-detected from the
  sequence header (`seq_hdr->color_range`); separable box-downscale/bilinear-upscale scaler into the
  caller's `ImageBuf` (pitch = width, tight); 5+5+5→8bpp nearest-palette LUT built once at open;
  palette upload via `Flag_To_Set_Palette(pal6, 768, slowpal)` (the game's `Check_VQ_Palette_Set`
  applies it; pal6 is a dedicated 6-bit copy because `SetPalette` masks in place).
- **Audio**: all opus packets decoded at `VQA_Play` time → downmix + linear resample to the primary
  buffer's format (read from WIN32LIB's `PrimaryBuffFormat` global - NOT via `IDirectSoundBuffer::
  GetFormat`, whose signature the Win10 SDK redefined to 3 args, an ABI hazard) → own DirectSound
  secondary buffer; volume via `Convert_HMI_To_Direct_Sound_Volume((int)Options.Volume)` (the game's
  `LockedData.SoundVolume` is never changed from its 255 default, the slider is applied per-sample,
  so the 0..255 mapping is the faithful one). Pacing: audio play cursor drives the frame index;
  pause-aware wall clock as fallback (audio off/finished); `VQA_PauseAudio`/`VQA_ResumeAudio` operate
  on one global "currently playing" pointer and are idempotent (focus-regain calls pause twice).
- **File name resolution** (`VQA_Open`): `NAME.VQA` → try `movies\NAME.RAV` first, else the original
  name as-is. Note `_makepath(path, drive, dir, fname, ext)` - the directory is the THIRD argument
  (passing "movies" as drive produced `m:NAME.RAV` - cost one debug cycle).
- **`Play_Movie` gate** (CONQUER.CPP): accepts `.VQA` OR `movies\NAME.RAV`. `RA_MOVIE_TEST` hook in
  `Main_Game` right after the `RA_WINTEST` hook; `MovieTest_Run` plays 4 representative movies capped
  at 90 frames through the real playback path, logs `MOVIES_TEST.LOG`, exit 0 = pass.
- **Build/run**: `dav1d::dav1d` + `Opus::opus` linked into `redalert_code` (PUBLIC); MSBuild copies
  `dav1d.dll`/`opus.dll` next to the exe; `scripts/runtest.ps1` Do-Deploy now also copies the vcpkg
  runtime DLLs into the test dir (the game had no DLL deps before this).
- **Verified test data** (`build/runtest/movies/`, git-ignored): ALLY1 (1920×1080, 171 fr, silent),
  FROZEN (720×396@30, 367 fr), SIZZLE (320×156@15, 451 fr), AAGUN (720×396@30, 5709 fr, stereo,
  ~190 s). All decode cleanly; all four pass RA_MOVIE_TEST.
- **Unverified**: audible audio sync/quality, palette look, ESC stop, focus-loss pause/resume,
  640×400 VQ640 path (`IsVQ640` intro), and the real briefing/intro flow - owner playtest.

## PROVEN offline pipeline (2026-12-12)

1. **MEG v2 extraction** (owner's `Data\MOVIES_RA.MEG`, 4 GB): format reverse-engineered -
   header: u32 magic `FFFFFFFF`, u32 `3F7D70A4`, u32 field, u32 count (151), u32 count, u32 nameblock size;
   then 151 × (u16 len + ASCII path); then 151 × 20-byte file entries
   (`u16 flag=0, u32 ?, u32 index, u32 size, u32 offset` - entries contiguous, `offset[i+1] = offset[i]+size[i]`,
   every offset points at a `KB2j` signature). ~30 lines of Python; verified on all 151 entries.
2. **Bink 2 decode**: **NihAV FAILS on real files** - its 2019 "semi-working" bink2 decoder decodes only the
   first ~29-54 frames, then `InvalidData` on every remaining frame (tested AAGUN.BK2, ALLIEND.BK2; the
   September-2026 bundle is current - bink2.rs had no functional change since 2025-10).
   **Winner: [codingkoala/bink2-decoder](https://github.com/codingkoala/bink2-decoder)** - Rust, **Apache-2.0,
   clean-room** (spec written from studying an unmerged LGPL decoder, no code copied), supports integer
   variants `g`+ (our files are KB2j). Verified: **AAGUN.BK2 5709/5709 frames, 0 failed** (1.4 ms/frame),
   ALLIEND.BK2 261/261 (2.1 ms/frame); frame stats sane (fade-in black, YAVG~76 mid-movie, fade-out);
   audio decodes too (`bk2wav`; the audio code was checked against RAD's own output by its author).
   Cloned from source to `C:\Code\bink2-decoder` (external tool, NOT linked into the game).
   FFmpeg itself: still no Bink 2 video as of 7.1.1 ("Bink 2 video is not implemented"; the 2026-09-30
   ffmpeg-devel news is Bink *Audio* 2 only) - dead end unless patched.
3. **Transcode**: `ffmpeg -i out.y4m -i out.wav -c:v libsvtav1 -crf 40 -preset 8 -g 240 -c:a libopus -b:a 96k`
   - proven: 8.7 s movie → 2.0 MB WebM, 1.4 s encode. (Final container will be custom, see architecture.)
4. **Coverage**: 96 of the 101 `VQName` entries exist in `MOVIES_RA.MEG`. Missing: `ALLYEND`, `SHIPYARD`,
   `ENGLISH` (check `MOVIES_BONUS_CD*.MEG`/`MOVIES.MEG` later; the game skips missing movies gracefully).
   `SIZZLE`/`SIZZLE2` are classic VQA in `COUNTERSTRIKE\` - ffmpeg decodes those natively (`vqa` demuxer).
   Bink audio: 1-3 tracks per file (language variants); use track 0.

## Architecture (decided)

**Container: custom, length-prefixed - no third-party demuxer in the game.**
Per movie, one file (`movies/NAME.RAV` in the runtest dir; the original `.MV2` naming idea is obsolete,
see "Current state" above for the final layout):
- header: magic, width, height, fps, frame count, audio rate/channels, 768-byte RGB palette (one per movie,
  generated offline via `ffmpeg palettegen` - rawvideo rgb24 16x16 tile), data offsets;
- video: AV1 temporal units, each `u32 length`-prefixed → fed to **dav1d** (BSD-2, vcpkg port present in
  `externals/vcpkg/ports/`) one packet at a time;
- audio: Opus packets, `u32 length`-prefixed → decoded with **libopus** (BSD-3, port present) → 16-bit PCM.
**No PIL/numpy on this machine** - palette generation stays in ffmpeg; no per-frame palettes in v1
(one palette/movie, like the original's `.VQP` approach; container can grow per-keyframe palettes later).

**In-game playback** replaces `VQASTUB.CPP` behind the *unchanged* `VQA_*` API
(`VQAPLAY.H`: Alloc/Init/Open/Play/Close/Free + `VQAConfig` with `DrawerCallback`, `ImageBuf`,
`ImageWidth/Height`, `VQAOPTF_AUDIO`), so all call sites (CONQUER.CPP `Play_Movie`, INTRO.CPP
`Open_Movie`) keep working:
- decode YUV420p (tv range) → BT.601 fixed-point → scale 720x396 → `ImageWidth×ImageHeight`
  (320x200, or 640x400 via `IsVQ640`/MOVIE640) → **quantize to the movie palette via a 15-bit
  5+5+5→8 LUT built once at open** (32768 × 256 distance checks, trivial cost) → write 8bpp indices
  into `ImageBuf` → call `DrawerCallback` (`VQ_Call_Back`: blits to SeenBuff, handles ESC/focus loss).
  The page system stays 8bpp-palettized - **zero presenter changes**; palette upload via the existing
  `PaletteEntries[]`/`Set_DD_Palette` path once per movie.
- pacing: 30 fps constant (all RA movies are 30); audio drives long-run sync (video follows audio clock,
  drop/duplicate a frame if needed).
- one small edit in `Play_Movie`: the `CCFileClass(NAME.VQA).Is_Available()` gate must also accept the
  cache file (`movies/NAME.RAV`), else movies are skipped before `VQA_Open` is reached. **(done)**

**Dependencies (need owner OK, per rules):** `dav1d` + `opus` added to `vcpkg.json` (both already exist as
ports in `externals/vcpkg/ports/`). The bink2-decoder (Apache-2.0) and ffmpeg stay **external offline
tools** - nothing AGPL/proprietary is linked into or shipped with the game; the transcode script never
downloads binaries itself (owner installs/points to them), per the plan rules from 2026-11-07.

**Transcode script** (`scripts/transcode_movies.py`, owner-invoked): MEG extract → bink2-decoder →
palettegen → pack custom container into `build/runtest/movies/` (git-ignored). SIZZLE*.VQA via ffmpeg
direct decode into the same format. Fallback unchanged: empty cache dir = movies skipped (current behavior).

## Implementation order
1. ~~Owner OK on dependencies → add `dav1d`, `opus` to `vcpkg.json`, verify the build still configures.~~ **(done)**
2. ~~`scripts/transcode_movies.py` + transcode a few test movies (ALLY1/ALLY2/FROZEN/AAGUN + SIZZLE).~~ **(done; ALLY1/FROZEN/SIZZLE/AAGUN verified)**
3. ~~In-game backend (`CODE/VQANEW.CPP`, replaces VQASTUB.CPP in the CODE target):
   container reader, dav1d+opus wiring, scaler/quantizer, VQA_* implementation, Play_Movie gate edit.~~ **(done)**
4. ~~Verify headlessly via the `RA_MOVIE_TEST` env-gated test (RA_WINTEST precedent).~~ **(PASS 2026-12-12)**
   → then owner playtest (intro + M2 briefing): **open**.

---

## History: original options analysis (2026-11-07, kept for reference)

### What the owner's game data actually contains
Steam "CnC Remastered Collection", `Data\CNCDATA\RED_ALERT\`:
- `CD1\`, `AFTERMATH\` hold only `MAIN.MIX`, `REDALERT.MIX`, `EXPAND*.MIX`, `HIRES1.MIX`, `LORES1.MIX`, `REDALERT.INI` - **no `MOVIES*.MIX`, no `.VQA`**.
- `COUNTERSTRIKE\` additionally has `SIZZLE.VQA` (4.4 MB) and `SIZZLE2.VQA` (4.7 MB): classic VQA ("FORM....WVQA", `VQHD` header). Only these two are used by `CODE/INIT.CPP:1350` (attract/idle intro `Play_Movie(VQ_SIZZLE...)`).
- All other Red Alert movies were replaced by the Remastered HD videos: `Data\MOVIES_RA.MEG` (4.2 GB, MEG v2 archive, ~147 files such as `ALLY1.BK2`, `ALLIESMAP_01.BK2`). The `.BK2` files start with `KB2j` = **Bink 2, revision j**. (`Data\MOVIES.MEG` is 44 MB, `MOVIES_TD.MEG`, `MOVIES_BONUS_CD*.MEG` are the other games/bonus material.) The Steam install also ships `bink2w32.dll`/`binkw32.dll` - 32-bit, proprietary (Epic/RAD), unusable from our x64 exe and not to be loaded.

### Options
1. **Own small VQA decoder (not a port of `VQ/VQA32`)** - implement `VQA_*` in `VQASTUB.CPP`'s place: parse the FORM/WVQA chunks (`VQHD`, `FINF`, `VQFR` with `CBF*/CBP*/VPT*/CPL*`, `SND*`), LCW (already in `CODE/LCWUNCMP.CPP`) and IMA-ADPCM (`SOSCODEC.CPP`) exist; the block drawing in `VQ/VQA32/UNVQ*.ASM` must be rewritten in C++. Plays only the two Sizzle movies with the owner's data (small payoff), but would also play briefings if the owner ever supplies classic `MOVIES*.MIX`/VQA files (e.g. from another legally owned copy). Do NOT port the old multi-threaded engine (`TASK.CPP`, `DSTREAM.CPP`, DOS timers).
2. **Bink 2 playback of the Remastered `.BK2` files** - superseded by the proven pipeline above (NihAV evaluated and rejected: fails on real files; codingkoala/bink2-decoder wins as external tool).
3. **Offline transcode to AV1 (owner's idea)** - CHOSEN, see architecture above.
4. **Leave movies skipped** (current state). The game is playable; briefings fall back to text.

### References
- Call sites: `CODE/CONQUER.CPP` (Play_Movie ~3141), `CODE/INTRO.CPP` (Open_Movie ~42), `CODE/INIT.CPP:1350`, `CODE/VQASTUB.CPP`.
- Old player sources: `VQ/VQA32/` (`VQAPLAY.H` API, `LOADER.CPP`, `DRAWER.CPP`, `UNVQ*.ASM`, `AUDIO.CPP`).
- Format notes: [../knowledge_base/file_formats.md](../knowledge_base/file_formats.md).