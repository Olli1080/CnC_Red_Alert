#!/usr/bin/env python3
"""Extract RULES.INI from LOCAL.MIX (REDALERT.MIX[1]) and dump [MEDI], [Heal], and weapon/infantry sanity."""
import os, sys, struct, math, re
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

raw = open(os.path.join(CD1, "REDALERT.MIX"), "rb").read()
ents, ods = parse_index(raw)
# entry [1] = LOCAL.MIX
c, o, s = ents[1]
local = raw[ods+o : ods+o+s]
nents, nds = parse_index(local)
rules_crc = M.calc_crc(b"RULES.INI")
rc, ro, rs = next(e for e in nents if e[0] == rules_crc)
rules = local[nds+ro : nds+ro+rs]
print("RULES.INI: %d bytes" % len(rules))
text = rules.decode("latin1").replace("\r\n", "\n")

def section(name):
    m = re.search(r"^\[%s\]\n(.*?)(?=^\[|\Z)" % re.escape(name), text, re.M | re.S)
    return m.group(1).strip() if m else None

for sec in ["MEDI", "Heal", "E1", "E2", "JEEP", "TRUK", "MCV"]:
    body = section(sec)
    print("\n=== [%s] ===" % sec)
    print(body if body else "(not present)")