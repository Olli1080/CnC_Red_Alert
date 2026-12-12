# mixtools — offline `.MIX` inspection tools (Python, stdlib only)

Diagnostic tools for the owner's Red Alert game data (read-only; they never write
into the Steam install). Written during the port; the on-disk format they decode
is documented in [Agent/knowledge_base/file_formats.md](../../Agent/knowledge_base/file_formats.md) §MIX:
the owner's Remastered `.MIX` files have an **encrypted index** (RSA-wrapped
Blowfish key, PKCS#7-style 40-byte RSA blocks) but **plaintext file data**.
Filenames are not stored — the index maps the game's custom CRC32 of the
uppercase filename to offset/size, so lookups are "compute CRC, search index".

`mixdump.py` is the shared library (Blowfish tables parsed from `CODE/BLOWFISH.CPP`,
RSA unwrap via the `[PublicKey]` modulus from `CODE/CONST.CPP`, `Calculate_CRC`
replica, index parser). Every other script imports it; keep the folder together.

Default data path is the owner's CD1 folder
(`…\CnCRemastered\Data\CNCDATA\RED_ALERT\CD1`); most scripts accept a path arg.

| Script | Purpose |
|---|---|
| `mixdump.py` | library + one-shot MAIN.MIX dump (header, index, scenario-INI search) |
| `mixscan.py` | early standalone scenario-INI locator (superseded by the others) |
| `mapall.py` | decrypt + list the index of every CD1 MIX |
| `listall.py` | list outer entries of every MIX, labelling known nested-MIX blobs |
| `scan_assets.py` | **asset presence check**: CRC-search a name list across all MIXes incl. nested layers (used for the win/score/campaign-map flow, 2026-12-12) |
| `collect_movies.py` | **movie coverage list**: every movie referenced by the scenario INIs in nested `GENERAL.MIX`, cross-checked against the `.RAV` cache and `.BK2` sources in `MOVIES_RA.MEG` (2026-12-12; result: 83 missing, all transcodable — [movies.md](../../Agent/plans_wip/movies.md)) |
| `extract_scg02.py` | extract scenario INIs from nested GENERAL.MIX inside MAIN.MIX |
| `findrules.py` / `getrules.py` | find / dump RULES.INI (nested LOCAL.MIX in REDALERT.MIX) |
| `findshapes.py` | which nested MIX holds a given shape (MEDI.SHP, SNOW.PAL, …) |
| `snowmix.py` | parse nested SNOW.MIX; verify theater shape files |
| `dumploose.py` | dump first bytes of every non-MIX outer entry (finds loose INIs) |
| `checks_hp.py`, `crcmatch.py`, `probe.py`, `probe2.py` | one-off probes from the 2026-12-11 MIX-encryption investigation |

Usage: `python scripts/mixtools/<script>.py [mixfile]` from anywhere; they need
only the Python standard library (no pip installs).