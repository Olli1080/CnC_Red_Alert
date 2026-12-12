#!/usr/bin/env python3
"""Check which win/score/campaign-map assets exist in the owner's MIX data.
Replicates the game's lookup: CRC32(custom) of the UPPERCASE filename vs. the
(Blowfish-decrypted) index of every MIX, outer + recursively nested."""
import os, sys, struct, math
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import mixdump as M

CD1 = r"C:\Program Files (x86)\Steam\steamapps\common\CnCRemastered\Data\CNCDATA\RED_ALERT\CD1"
n, _ = M.embedded_modulus()

TARGETS = [
    # win voice + score-screen sounds (Do_Win / Score.Presentation)
    "MISNWON1.AUD", "COUNTRY4.AUD", "SFX4.AUD", "BEEPY6.AUD",
    # campaign-map intro (Map_Selection)
    "MAPWIPE2.AUD", "MAPWIPE5.AUD", "BLEEP11.AUD", "BLEEP17.AUD",
    "TONEY7.AUD", "TONEY4.AUD", "TONEY10.AUD",
    # score-screen shapes/font/title
    "BAR3BHR.SHP", "BAR3RHR.SHP", "TIMEHR.SHP", "HISC1-HR.SHP", "HISC2-HR.SHP",
    "SCOREFNT.FNT", "ALI-TRAN.WSA", "SOV-TRAN.WSA", "ALIBACKH.PCX", "SOVBACKH.PCX",
    "POWR.SHP", "E7.SHP", "FBALL1.SHP",
    # win/lose/intro movies (classic .VQA names; .RAV cache handled separately)
    "SNOWBOMB.VQA", "MONTPASS.VQA", "TOOFAR.VQA", "BRDGTILT.VQA", "SOVTSTAR.VQA",
]
# campaign-map animations MS<house><scenario>.WSA (all houses x scenarios A..L)
for h in "AS":
    for c in "ABCDEFGHIJKL":
        TARGETS.append("MS%s%s.WSA" % (h, c))

target_crc = {M.calc_crc(t.encode()): t for t in TARGETS}

def unwrap(blob):
    return M.Blowfish(M.rsa_unwrap(blob[4:84], n)[:56])

def parse_index(blob, pos=84):
    bf = unwrap(blob)
    count, datasize = struct.unpack("<hi", bf.decrypt(blob[pos:pos+8])[:6])
    if count <= 0 or count > 100000:
        raise ValueError("bad count %d" % count)
    il = 6 + count * 12
    blocks = math.ceil(il / 8)
    stream = bf.decrypt(blob[pos:pos+blocks*8])
    ents = [(c & 0xFFFFFFFF, o, s) for c, o, s in
            (struct.unpack("<iii", stream[6+i*12:6+i*12+12]) for i in range(count))]
    return ents, pos + blocks * 8

def looks_like_mix(blob):
    return len(blob) > 88 and blob[0:2] == b"\x00\x00" and (blob[2] & 0x02)

found = {}   # name -> list of (layer, off, size)
nested_seen = []

def scan(blob, base, label, depth):
    try:
        ents, ods = parse_index(blob)
    except Exception as e:
        nested_seen.append("%s: parse fail (%s)" % (label, e))
        return
    for c, o, s in ents:
        t = target_crc.get(c)
        if t:
            found.setdefault(t, []).append((label, o, s))
        if depth < 4:
            data = blob[ods+o: ods+o+s]
            if looks_like_mix(data):
                scan(data, base, label + ">" + "?%08x" % c, depth + 1)

for mixname in ["MAIN.MIX", "REDALERT.MIX", "EXPAND.MIX", "EXPAND2.MIX", "HIRES1.MIX", "LORES1.MIX"]:
    path = os.path.join(CD1, mixname)
    if not os.path.exists(path):
        print("%s: MISSING on disk" % mixname); continue
    raw = open(path, "rb").read()
    scan(raw, 0, mixname, 0)

print("=== FOUND (%d/%d) ===" % (len(found), len(TARGETS)))
for t in TARGETS:
    if t in found:
        locs = "; ".join("%s@%d(%dB)" % (l, o, s) for l, o, s in found[t])
        print("  OK   %-16s %s" % (t, locs))
    else:
        print("  MISS %-16s" % t)
if nested_seen:
    print("=== nested parse notes ===")
    for x in nested_seen[:20]:
        print(" ", x)