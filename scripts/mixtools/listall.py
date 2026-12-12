#!/usr/bin/env python3
"""List every filename in every owner MIX (outer + one level nested) to find RULES.INI or equivalent."""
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

# Build reverse CRC->name map for known logical MIX names so we can label outer entries.
known = {}
for nm in ["CONQUER.MIX","SNOW.MIX","TEMPERAT.MIX","INTERIOR.MIX","GENERAL.MIX","SCORES.MIX",
           "MOVIES1.MIX","MOVIES2.MIX","EDHI.MIX","EDLO.MIX","SOUNDS.MIX","RUSSIAN.MIX",
           "ALLIES.MIX","LOCAL.MIX","HIRES.MIX","LORES.MIX","NCHIRES.MIX","SPEECH.MIX",
           "EXPAND.MIX","EXPAND2.MIX","HIRES1.MIX","LORES1.MIX"]:
    known[M.calc_crc(nm.encode())] = nm

allnames = set()
for mixname in ["MAIN.MIX","REDALERT.MIX","EXPAND.MIX","EXPAND2.MIX","HIRES1.MIX","LORES1.MIX"]:
    path = os.path.join(CD1, mixname)
    if not os.path.exists(path):
        continue
    raw = open(path, "rb").read()
    try:
        ents, ods = parse_index(raw)
    except Exception as e:
        print("%s: outer parse fail %s" % (mixname, e)); continue
    for i, (c, o, s) in enumerate(ents):
        label = known.get(c, "?%08x" % c)
        blob = raw[ods+o : ods+o+s]
        if is_mix(blob):
            try:
                nents, nds = parse_index(blob)
            except Exception:
                allnames.add(label + " (nested, unparsed)")
                continue
            # nested MIX: we don't know inner names (CRC-only), just count
            allnames.add("%s [nested MIX, %d files]" % (label, len(nents)))
        else:
            allnames.add("%s (loose file)" % label)

for nm in sorted(allnames):
    print(nm)