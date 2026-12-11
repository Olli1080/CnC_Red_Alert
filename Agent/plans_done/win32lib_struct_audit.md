# WIN32LIB on-disk struct audit — DONE 2026-12-11

**Task:** the `/zp1`-packing + pointer-size bug class audit applied to `WIN32LIB/`
(the phase-2 sibling of the CODE save-game persistence audit,
[../knowledge_base/save_game_persistence.md](../knowledge_base/save_game_persistence.md)).
Backlog item: "WIN32LIB on-disk structs vs Watcom's default 2-byte packing — go
through `IControl_Type`, font headers, PCX/IFF headers, `.AUD` headers, palette/CPS
loaders; add `static_assert`s."

**Method:** WIN32LIB's CMake sets no global pack flag (correct — global `/Zp1` would
corrupt OS/DirectX headers; see [../knowledge_base/pragma_pack_leak_odr.md](../knowledge_base/pragma_pack_leak_odr.md)),
so every on-disk struct had to be checked individually. Grepped all
`Read_File`/`Read_Iff_Chunk`/`Load_Data` sites (excluding OLD/SRCDEBUG/EXAMPLE) for
struct or `sizeof` arguments and classified each struct by its widest member.

**Result: no unfixed packing bugs remain.**

- **Already fixed in earlier passes (verified):** `AUDHeaderType` (.AUD, `pack(1)`
  12 B), `CompHeaderType` (.CPS, instance 4), `Shape_Type`/`ShapeBlock_Type` (.SHP,
  instance 3), `WSA_FileHeaderType` (22 B + `WSA_HEADER_GROWTH` for the in-memory
  pointer growth), `_SOS_COMPRESS_INFO` (`pack(8)` + `static_assert(==72)`, the
  "all effects silent" ODR bug).
- **Verified safe this pass (pack-independent — all members <= 2 bytes, so identical
  under MSVC default, `/zp1` and `/zp2`):** `BitMapHeader_Type` (ILBM BMHD, 20 B,
  read live by `Load_Picture` for PROLOG/TITLE/PALETTE.CPS + EGOS slides),
  `KeyFrameHeaderType` (CODE/2KEYFRAM.CPP, 14 B on-disk overlay), the icon-set `SINF`
  chunk (4x char), `IControl_Type` (in-memory overlay only — never read from disk;
  both live definitions field-identical, 40 B under any packing).
- **No structs at all (byte blobs / 4-byte literals):** IFF form/chunk IDs, font files
  (2-byte size + raw blob), palettes (`Load_Data(...,768/2048)`), CMAP/BODY bodies,
  CPS decompression (literal sizes).
- **Dead:** `_SOS_COMPRESS_HEADER` (type defined, never used), `Write_LBM_File`/
  `LocalHeader` (no callers).

**Corrections recorded:** the "/zp2" premise (backlog + old pitfalls #25 lesson) is
wrong — the verified 26-byte `.SHP` layout and the 43-byte WSA header size only match
under `/zp1` (under `/zp2`/default `Shape_Type` is 28 B; the WSA 44-vs-43 one-byte-short
attempt is documented in pitfalls #25). `WIN32LIB/PROJECT.CFG` shows no `/zp` flag, so
the shipped build's byte-packing mechanism is not visible in the repo;
`WWFLAT32/PROJECT.CFG` states `/zp1` explicitly, consistent with `CODE/MAKEFILE`.

**Code changes:** two pinning `static_assert`s following the established convention —
`BitMapHeader_Type == 20` (WIN32LIB/IFF/LOADPICT.CPP) and `KeyFrameHeaderType == 14`
(CODE/2KEYFRAM.CPP). Build verified (`redalert.exe` links).

**Docs updated:** pragma_pack_leak_odr.md (WIN32LIB section + audit list CLOSED),
x64_porting_pitfalls.md #25 lesson, knowledge_base/summary.md index,
Analysis/summary.md (item struck through).

**Left open (not this audit):** network packet structs (WOL excluded from the port);
VQ/WINVQ header drift (separate Analysis item); WWFLAT32 structs (separate module).