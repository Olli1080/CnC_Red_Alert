#!/usr/bin/env python3
"""Find RULES.INI in any owner MIX (outer or nested) and dump the [MEDI] section."""
import os, sys, struct, math
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import mixdump as M

CD1 = r"C:\Program Files (x86)\Steam\steamapps\common\CnCRemastered\Data\CNCDATA\RED_ALERT\CD1"
n, _ = M.embedded_modulus()

def unwrap(blob):
    padded = M.rsa_unwrap(blob[4:84], n)
    return M.Blowfish(padded[:56])

def parse_index(blob, pos=84):
    bf = unwrap(blob)
    count, datasize = struct.unpack("<hi", bf.decrypt(blob[pos:pos+8])[:6])
    il = 6 + count * 12
    blocks = math.ceil(il / 8)
    stream = bf.decrypt(blob[pos:pos+blocks*8])
    ents = [(c & 0xFFFFFFFF, o, s) for c, o, s in
            (struct.unpack("<iii", stream[6+i*12:6+i*12+12]) for i in range(count))]
    return ents, pos + blocks * 8

def is_mix(blob):
    return len(blob) > 88 and blob[0:2] == b"\x00\x00" and blob[2:4] == b"\x02\x00"

rules_crc = M.calc_crc(b"RULES.INI")
result = None  # (label, data)

for mixname in ["MAIN.MIX", "REDALERT.MIX", "EXPAND.MIX", "EXPAND2.MIX", "HIRES1.MIX", "LORES1.MIX"]:
    path = os.path.join(CD1, mixname)
    if not os.path.exists(path):
        continue
    raw = open(path, "rb").read()
    try:
        ents, ods = parse_index(raw)
    except Exception:
        continue
    for i, (c, o, s) in enumerate(ents):
        if c == rules_crc:
            result = ("%s outer[%d]" % (mixname, i), raw[ods+o : ods+o+s])
            break
        blob = raw[ods+o : ods+o+s]
        if not is_mix(blob):
            continue
        try:
            nents, nds = parse_index(blob)
        except Exception:
            continue
        for j, (nc, no, ns) in enumerate(nents):
            if nc == rules_crc:
                result = ("%s nested[%d][%d]" % (mixname, i, j), blob[nds+no : nds+no+ns])
                break
        if result:
            break
    if result:
        break

if not result:
    print("RULES.INI NOT FOUND")
    sys.exit(1)

label, data = result
print("RULES.INI: %s, %d bytes" % (label, len(data)))
text = data.decode("latin1")

# dump [MEDI] section and the weapon section it references
import re
m = re.search(r"^\[MEDI\]\r?\n(.*?)(?=^\[|\Z)", text, re.M | re.S)
print("\n[MEDI] section:\n" + (m.group(1) if m else "NOT FOUND"))