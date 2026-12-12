#!/usr/bin/env python3
"""Dump every non-nested-MIX outer entry's first bytes across all owner MIXes; flag INIs.
Also brute-match nested indices against a list of candidate rules-INI names."""
import os, sys, struct, math
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import mixdump as M

CD1 = r"C:\Program Files (x86)\Steam\steamapps\common\CnCRemastered\Data\CNCDATA\RED_ALERT\CD1"
n, _ = M.embedded_modulus()

def unwrap(blob):
    return M.Blowfish(M.rsa_unwrap(blob[4:84], n)[:56])

def parse_index(blob, pos=84):
    bf = unwrap(blob)
    count, datasize = struct.unpack("<hi", bf.decrypt(blob[pos:pos+8])[:6])
    il = 6 + count * 12
    blocks = math.ceil(il / 8)
    stream = bf.decrypt(blob[pos:pos+blocks*8])
    return [(c & 0xFFFFFFFF, o, s) for c, o, s in
            (struct.unpack("<iii", stream[6+i*12:6+i*12+12]) for i in range(count))], pos + blocks * 8

def is_mix(blob):
    return len(blob) > 88 and blob[0:2] == b"\x00\x00" and (blob[2] & 0x02)

# candidate names that could hold rules/weapon data
cands = ["RULES.INI","RULES1.INI","RA.INI","DATA.INI","GAME.INI","BALANCE.INI",
         "WEAPONS.INI","OBJECTS.INI","UNITS.INI","INFANTRY.INI","TECHNO.INI",
         "AFTERMATH.INI","AFTRMATH.INI","MISSION.INI","OPTIONS.INI","TUTORIAL.INI",
         "MPLAYER.INI","IP.INI","SNOW.RULE","TEMPERAT.RULE"]
candcrc = {M.calc_crc(c.encode()): c for c in cands}

for mixname in ["MAIN.MIX","REDALERT.MIX","EXPAND.MIX","EXPAND2.MIX","HIRES1.MIX","LORES1.MIX"]:
    path = os.path.join(CD1, mixname)
    if not os.path.exists(path):
        continue
    raw = open(path, "rb").read()
    try:
        ents, ods = parse_index(raw)
    except Exception as e:
        print("%s: parse fail %s" % (mixname, e)); continue
    print("\n=== %s (%d outer) ===" % (mixname, len(ents)))
    for i, (c, o, s) in enumerate(ents):
        blob = raw[ods+o : ods+o+s]
        if is_mix(blob):
            # nested MIX: check its index for candidate names
            try:
                nents, nds = parse_index(blob)
            except Exception:
                print("  [%2d] crc=%08x NESTED(unparsed) size=%d" % (i, c, s)); continue
            hits = [candcrc[e[0]] for e in nents if e[0] in candcrc]
            print("  [%2d] crc=%08x NESTED-MIX %3d files size=%9d %s" %
                  (i, c, len(nents), s, ("HITS: "+" ".join(hits)) if hits else ""))
        else:
            head = blob[:48]
            is_ini = head[:1] == b"[" or head.lstrip()[:1] == b"["
            tag = "INI?" if is_ini else ""
            print("  [%2d] crc=%08x LOOSE size=%9d %s head=%r" % (i, c, s, tag, head[:24]))