# Movies (briefings, intro, cutscenes) - plan and findings

Status: **in-game backend implemented and headlessly verified (2026-12-12).** `CODE/VQANEW.CPP`
(replaces `VQASTUB.CPP` in the build) plays the offline-transcoded `.RAV` cache behind the unchanged
`VQA_*` API. The permanent `RA_MOVIE_TEST` self-test passes on FROZEN/SIZZLE/AAGUN/ALLY1 (90 frames
each, audio requested, exit 0). Remaining: owner playtest (intro + M2 briefing) - audible audio,
palette look, ESC/pause behavior.
Originally written 2026-11-07; options analysis kept below for history.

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