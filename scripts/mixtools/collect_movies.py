#!/usr/bin/env python3
"""Collect every movie name referenced by the scenario INIs in the nested
GENERAL.MIX inside the owner's MAIN.MIX, and flag which of them have no
.RAV in the game's movies\\ cache. For every movie without a .RAV, cross-check
whether a .BK2 source exists in the owner's MOVIES_RA.MEG (transcodable with
scripts/transcode_movies.py) - the definitive coverage list for the movie
backlog.

Usage:  python collect_movies.py [path-to-MAIN.MIX] [--meg path-to-MOVIES_RA.MEG]
"""
import os, sys, struct, math, re, string
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import mixdump as M

DEFAULT_MIX = r"C:\Program Files (x86)\Steam\steamapps\common\CnCRemastered\Data\CNCDATA\RED_ALERT\CD1\MAIN.MIX"
DEFAULT_MEG = r"C:\Program Files (x86)\Steam\steamapps\common\CnCRemastered\Data\MOVIES_RA.MEG"
MOVIES_DIR = r"C:\Code\CnC_Red_Alert\build\runtest\movies"


def meg_names(meg_path):
    """Return {BASENAME_UPPER: size} for every file in a MEG v2 archive
    (same format as scripts/transcode_movies.py meg_read_index)."""
    with open(meg_path, "rb") as f:
        hdr = f.read(24)
        if struct.unpack_from("<II", hdr, 0) != (0xFFFFFFFF, 0x3F7D70A4):
            raise ValueError("not a MEG v2 archive")
        count = struct.unpack_from("<I", hdr, 12)[0]
        names = []
        for _ in range(count):
            ln = struct.unpack("<H", f.read(2))[0]
            names.append(f.read(ln).decode("ascii"))
        out = {}
        for _ in range(count):
            e = f.read(20)
            _flag, _a, idx, size, _off = struct.unpack("<HIIII", e[:18])
            out[os.path.basename(names[idx]).upper()] = size
    return out


def unwrap(b):
    padded = M.rsa_unwrap(b[4:84], M.embedded_modulus()[0])
    return M.Blowfish(padded[:56]), 84


def index_of(b):
    bf, pos = unwrap(b)
    count, datasize = struct.unpack("<hi", bf.decrypt(b[pos:pos + 8])[:6])
    il = 6 + count * 12
    blocks = math.ceil(il / 8)
    stream = bf.decrypt(b[pos:pos + blocks * 8])
    ents = [struct.unpack("<iii", stream[6 + i * 12:6 + i * 12 + 12]) for i in range(count)]
    return ents, pos + blocks * 8


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    meg = DEFAULT_MEG
    for a in sys.argv[1:]:
        if a.startswith("--meg="):
            meg = a.split("=", 1)[1]
    mix_path = args[0] if args else DEFAULT_MIX
    raw = open(mix_path, "rb").read()

    # locate the GENERAL.MIX blob inside MAIN.MIX
    ents, ods = index_of(raw)
    gen_crc = M.calc_crc(b"GENERAL.MIX")
    gc, goff, gsize = next(e for e in ents if (e[0] & 0xFFFFFFFF) == gen_crc)
    nest = raw[ods + goff: ods + goff + gsize]
    nents, nds = index_of(nest)

    # name the INI entries by brute-forcing SC<camp><num><var>.INI
    crcset = {e[0] & 0xFFFFFFFF for e in nents}
    found = {}
    for p in string.ascii_uppercase:
        for num in range(1, 100):
            for d in string.ascii_uppercase:
                for v in string.ascii_uppercase:
                    nm = "SC%s%02d%s%s.INI" % (p, num, d, v)
                    c = M.calc_crc(nm.encode())
                    if c in crcset:
                        found[c] = nm

    movies = {}  # movie name -> set of "SCENARIO:field"
    for i, (c, o, s) in enumerate(nents):
        c &= 0xFFFFFFFF
        nm = found.get(c)
        if not nm:
            continue
        blob = nest[nds + o: nds + o + s]
        text = blob.decode("latin1", errors="replace")
        for m in re.finditer(r"^(Intro|Brief|Win|Lose|Action)\s*=\s*(\S+)\s*$", text, re.M):
            field, val = m.group(1), m.group(2)
            if val == "<none>":
                continue
            movies.setdefault(val, set()).add("%s:%s" % (nm[:8], field))

    have_rav = set(f[:-4] for f in os.listdir(MOVIES_DIR) if f.upper().endswith(".RAV"))
    have_rav_u = {h.upper() for h in have_rav}
    meg_idx = meg_names(meg) if (meg and os.path.exists(meg)) else None
    if meg_idx is None:
        print("(no MEG given / not found - skipping .BK2 source cross-check)")
    print("%d distinct movie names referenced by %d scenario INIs:" % (len(movies), len(found)))
    missing = []
    for name in sorted(movies):
        ok = name.upper() in have_rav_u
        if not ok:
            missing.append(name)
        if ok:
            src = "RAV ok"
        elif meg_idx is not None:
            src = "BK2 in MEG" if (name.upper() + ".BK2") in meg_idx else "NO SOURCE"
        else:
            src = "MISSING RAV"
        print("  %-12s %-12s  %s" % (name, src, ", ".join(sorted(movies[name]))))
    print("\nMissing RAV (%d): %s" % (len(missing), " ".join(missing)))
    if meg_idx is not None:
        nosrc = [n for n in missing if (n.upper() + ".BK2") not in meg_idx]
        print("Of those, no .BK2 in MEG (%d): %s" % (len(nosrc), " ".join(nosrc)))


if __name__ == "__main__":
    main()