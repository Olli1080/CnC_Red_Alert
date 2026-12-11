---
name: struct-packing-zp1-and-pragma-pack
description: The single most important systemic porting bug - Westwood built CODE/ with /zp1 (byte-packed structs); MSVC defaults to 8. Covers the verified pragma-pack ODR crash, the verified MIX header bug, the predicted .SHP header bug, and the audit method
metadata:
  type: knowledge_base
---

# Struct packing: the original build used `/zp1`, MSVC does not

> File name kept as `pragma_pack_leak_odr.md` because source-header comments already point here.

**Root fact:** `CODE/MAKEFILE:113` says `CC_CFG += /zp1   # Pack structures on byte boundary.` - the shipped game compiled **every struct in `CODE/` byte-packed**. The modern build uses MSVC's default (`/Zp8`, natural alignment). Every struct that is (a) read/written to disk, (b) sent over the network, or (c) shared with ASM/other TUs that assumed packing is now **the wrong size** unless packed explicitly. This is one *class* of bug with (so far) three instances, two verified and one predicted. Expect more.

**Why not just add `/Zp1` to the CMake targets?** Because `CODE/` and `WIN32LIB/` translation units include `<windows.h>`, `<ddraw.h>`, `<dsound.h>` and our own `<d3d11.h>` code; modern Windows/DirectX headers assume default packing (and some `static_assert` on it - that is what broke two audio files in sub-milestone 1a). Byte-packing pointer-bearing OS structs (`DDSURFACEDESC`, `D3D11_*_DESC`) silently corrupts API calls. The workable approach is **explicit `#pragma pack(push,1)` ... `pop` around the specific game structs that need it**, plus a `static_assert(sizeof(...) == N)` for each.

---
## Instance 1 (VERIFIED): leaked `#pragma pack` -> `IndexClass` crash in `Init_Keys`
Symptom: `Is_Archive_Same` (`CODE/search.h:455`) dereferenced `Archive == 0xCCCCCCCCCCCCCC00`.

Finding technique (reusable): `dt redalert!INIClass` -> `SectionIndex` at `+0x20`, so `Archive` is at `INIClass+0x38`; break in the constructor, `ba w8 <addr> "u @rip-0x18 L8; dq <addr> L1; g"`. The store instructions were
```
mov byte  ptr [rax+10h],0       ; IsSorted = false
mov qword ptr [rax+11h],0       ; Archive  = 0     <- +0x11: packed layout
```
but the reader was `cmp qword ptr [rax+18h],0` (natural layout, `Archive` at +0x18). Constructor and reader had been compiled in different translation units with **different layouts of the same template** - an ODR violation the linker merges silently.

Cause: `WIN32LIB/INCLUDE/AUDIO.H:48` `#pragma pack(1);` **never restored**; `SOUNDINT.H:75` `pack(1);` and `:273` bare `pack(4);`. `CODE/FUNCTION.H:193` -> `<wwlib32.h>` -> `<audio.h>`, so everything included *after* that in a TU was packed, and whether `search.h`/`ini.h` came before or after depended on each `.CPP`'s include order.

Fix (verified: crash gone, boot advanced): scope with `push, 1` / `pop` in **both copies** (`WIN32LIB/INCLUDE/` and `WIN32LIB/AUDIO/`) of `AUDIO.H` and `SOUNDINT.H` (`SOUNDINT.H`'s trailing `pack(4)` becomes `pack(pop)`). Committed as `e75d5bf`.

Caveat worth knowing: that leak had been *accidentally* byte-packing (part of) many CODE TUs - i.e. accidentally imitating `/zp1`. Removing it is correct, but it means structs that "worked by accident" in some TUs can now break - which is exactly what Instance 2 turned out to be.

## Instance 2 (VERIFIED): `MixFileClass::FileHeader` - MIX archives parsed as garbage
`CODE/MIXFILE.H`: `struct { short count; long size; }` is the on-disk header (2+4 = **6 bytes**). Compiled unpacked it is **8** (`dt` showed `size` at `+0x004`). The constructor (`MIXFILE.CPP:226-230`) read `sizeof(fileheader)` bytes, so `DataSize` and the `SubBlock` table were misaligned; `Retrieve("TEMPERAT.PAL")` returned NULL and `Bootstrap` crashed in `memmove`. Observable symptom before the fix (via a `CreateFileA` logging breakpoint): `REDALERT.MIX` opened, but `LOCAL.MIX`/`HIRES.MIX`/`NCHIRES.MIX` (which live *inside* it) were then requested **from disk** - i.e. the in-archive lookup failed.

Fix (verified: `Bootstrap` passes, `TEMPERAT.PAL` found, boot advances to `Init_Mouse`): `#pragma pack(push,1)` around the struct + `static_assert(sizeof(FileHeader) == 6)`. Committed as `d1db96f` (`CODE/MIXFILE.H`).
(`SubBlock` is three `long`s = 12 bytes either way; the `alternate` struct is two `short`s = 4 bytes either way.)

## Instance 3 (VERIFIED, fixed): `.SHP` headers -> crash in `Init_Mouse`
Crash was `Init_Game` -> `Init_Mouse` -> `Set_Mouse_Cursor` -> `WWMouseClass::Set_Cursor` -> `ASM_Set_Mouse_Cursor` -> `Get_Shape_Uncomp_Size` reading `shp->DataLength` from a wild address. `WIN32LIB/INCLUDE/SHAPE.H` (and the identical `WIN32LIB/SHAPE/SHAPE.H`): `Shape_Type` (26 bytes packed) and `ShapeBlock_Type` (`Offsets[]` at +2 packed, +4 unpacked) were compiled unpacked, so `Extract_Shape` indexed `Offsets[]` from the wrong place.
Fix: `#pragma pack(push,1)`/`pop` around both + `static_assert(sizeof(Shape_Type)==26)` and `sizeof(ShapeBlock_Type)==2`. **Verified by re-running: the crash moved past `Init_Mouse`.** (`VQ/INCLUDE/WWLIB32/SHAPE.H`, `WWFLAT32/**/SHAPE.H` are other copies that are not part of this build.)

## Instance 4 (VERIFIED, fixed): `CompHeaderType` -> `LCW_Uncompress` wrote past the buffer
`WIN32LIB/INCLUDE/IFF.H` (+ `WIN32LIB/IFF/IFF.H`): `struct { char Method; char pad; long Size; short Skip; }` is the 8-byte header in front of every compressed block (`.CPS`, loaded via `Load_Uncompress`/`Uncompress_Data`). Unpacked it is 12 bytes with `Size` at +4 instead of +2, so the "uncompressed size", skip count and the in-place source position were all wrong; `LCW_Uncompress` crashed in `Init_Color_Remaps` -> `Load_Picture("PALETTE.CPS")`. Fix: pack + `static_assert(sizeof == 8)`. After the fix `PALETTE.CPS` decodes **bit-identically** to an independent Python reference decoder (only the last byte differs: harmless in-place overlap with the end marker).

---
## WIN32LIB on-disk struct audit — CLOSED (2026-12-11)

Proactive sweep of every WIN32LIB disk-read path (the backlog item, pitfalls #25).
**Result: no unfixed packing bugs remain.** Every live on-disk struct is now either
explicitly `pack(1)`-pinned with a `static_assert`, or provably pack-independent
(all members <= 2 bytes, so no padding under MSVC default, `/zp1` or `/zp2`).

Method: grep all `Read_File`/`Read_Iff_Chunk`/`Load_Data` sites in WIN32LIB
(excluding OLD/SRCDEBUG/EXAMPLE) for struct or `sizeof` arguments, then classify each
struct by its widest member.

| Disk path | Struct | Verdict |
|---|---|---|
| `.AUD` header (`SOUNDIO.CPP:848`, live via `Load_Sample` in ENDING.CPP) | `AUDHeaderType` | Fixed earlier — `pack(1)`, 12 bytes (AUDIO.H:51) |
| `.CPS` compressed blocks (`LOAD.CPP`) | `CompHeaderType` | Fixed — instance 4 above (`pack(1)` + `static_assert(==8)`) |
| `.SHP` shapes | `Shape_Type` / `ShapeBlock_Type` | Fixed — instance 3 above (26 / 2 bytes) |
| ILBM `BMHD` chunk (`LOADPICT.CPP:371`, live via `Load_Picture`: PROLOG/TITLE/PALETTE.CPS, EGOS slides) | `BitMapHeader_Type` | Safe — all members <= 2 bytes -> 20 bytes under any packing; **new `static_assert(==20)`** |
| Icon-set `SINF` chunk (`ICONSET.CPP:151`) | anon 4x `char` | Safe — 4 bytes, padding impossible |
| IFF form/chunk IDs, font size prefix, CMAP/BODY bodies | — | Safe — 4-byte literals or raw byte blobs, no typed structs |
| Fonts (`LOADFONT.CPP`) | — | Safe — 2-byte size + raw blob; layout offsets live inside the .pcf data |
| Palettes (`LOADPAL.CPP`) | — | Safe — `Load_Data(..., 768/2048)` byte blob |
| WSA (`WSA.CPP`) | `WSA_FileHeaderType` + `SysAnimHeaderType` | Fixed earlier — `static_assert(==22)` + `WSA_HEADER_GROWTH` covers the in-memory pointer growth (pitfalls #25) |
| `IControl_Type` (`TILE.H`/`COMPAT.H`) | in-memory overlay only | Safe — never read from disk (`Load_Icon_Set` builds it; icon sets are IFF, read field-by-field via `Read_Iff_Chunk`). Both live definitions (TILE.H:74, COMPAT.H:155; TILE.H:59 is `#if(0)` dead) are field-identical; 40 bytes under default *and* `/zp2` |
| `_SOS_COMPRESS_INFO` (`SOSCOMP.H`) | in-memory | Fixed earlier — `pack(8)` + `static_assert(==72)` (the "all effects silent" ODR bug) |
| `_SOS_COMPRESS_HEADER` (`SOSCOMP.H:74`) | dead type — no users anywhere | 12 bytes under any packing anyway |
| `Write_LBM_File` / `LocalHeader` (`WRITELBM.CPP`) | dead — no callers | n/a |
| `KeyFrameHeaderType` (`CODE/2KEYFRAM.CPP:57`, on the audit list; on-disk overlay on animation data, `sizeof` used in frame-offset arithmetic) | | Safe — 7x 2-byte members -> 14 bytes under any packing; **new `static_assert(==14)`** |

Network packets remain out of scope (WOL excluded from the port).

**The "/zp2" premise was wrong.** The backlog and the old pitfalls #25 lesson said
WIN32LIB was built with "Watcom's default 2-byte packing (`/zp2`)". The verified
layouts require **`/zp1`**: `Shape_Type` is 26 bytes on disk, but under `/zp2` (or
MSVC default) `Width` pads to offset 4 -> 28 bytes; the WSA header size came out 43
under `/zp1` and 44 under `/zp2` (one byte short — pitfalls #25 records the failed
attempt). `WIN32LIB/PROJECT.CFG:18` (the only visible config) carries no `/zp` flag,
so how the shipped build byte-packed those TUs is not visible in the repo (makefile
variant, environment flag, or a Watcom default different from assumed). Trust the
verified layouts, not makefile archaeology; `WWFLAT32/PROJECT.CFG` does state `/zp1`
explicitly, consistent with CODE/MAKEFILE.

**Why WIN32LIB's CMake correctly sets no global pack flag:** see the top of this doc —
global `/Zp1` would corrupt the OS/DirectX headers. The per-struct approach above is
the same one that fixed instances 1-4.

---
## Audit method - find every struct that needs packing
**Audit status (2026-12-11): CLOSED** — every item on the old proactive list is done: `IControl_Type` (in-memory overlay, never on disk), font headers (blob-based), `.WSA` (fixed earlier), `KeyFrameHeaderType` (pack-independent, now pinned), `.AUD` (fixed), save-game structs (index-based — [save_game_persistence.md](save_game_persistence.md)); network packets out of scope (WOL excluded). Full results in the WIN32LIB section above. The four instances below were each found only after crashing — the audit is what prevents the next one.
1. `grep -rnE "(Read|Get|Write|Put|fread|fwrite)\s*\([^;]*sizeof" CODE WIN32LIB --include=*.CPP --include=*.H` - structs passed to file/stream I/O with `sizeof`.
2. `grep -rn "typedef struct" WIN32LIB/INCLUDE/*.H CODE/*.H` in format-related headers: `SHAPE.H` (.SHP), `MIXFILE.H`, `ICONCACH.H`/`TILE` (`IControl_Type`, `.TMP` icon sets), `FONT.H` (`.FNT`), `WSA.H` (`.WSA` animation headers), `AUDIO.H` (`AUDHeaderType` - already packed), `CODE/2KEYFRAM.CPP`/`2KEYFRAM.H` (`KeyFrameHeaderType`), `CODE/CDATA`/`SAVELOAD.CPP` (save games; also contain pointers - see [x64_porting_pitfalls.md](x64_porting_pitfalls.md) #1), `CODE/EVENT.H`/`PACKET`-style network structs (multiplayer; out of scope for now).
3. For each: find the real on-disk size (from the original tools in `TOOLS/`, the ASM that read it, or the field-by-field comment), then `#pragma pack(push,1)`/`pop` + `static_assert(sizeof(T) == N, ...)`. The `static_assert` is what makes the next agent's life easy - a wrong size becomes a compile error instead of a runtime crash three call layers away.
4. `grep -rn "pragma pack" CODE WIN32LIB/INCLUDE WIN32LIB/*/` and make sure every `pack(N)` has a matching `pop`. Known balanced: `CODE/MEMCHECK.H` (`pack(1)`..`pack()`), `SOS.H`/`SOSDATA.H`/`SOSFNCT.H` (`pack(4)`..`pack()`).
5. Symptom fingerprints: a field read at an offset off by 1-2 bytes; sizes off by the padding; counts/lengths that look byte-swapped or shifted; `dt` in cdb showing padding you don't expect; the same function touching one field at two different offsets.
6. `#pragma option -a1` (Borland) and `#pragma warn` are ignored by MSVC (C4068) - they do **not** pack.
