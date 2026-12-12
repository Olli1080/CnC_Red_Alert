#!/usr/bin/env python3
# Decrypt the Red Alert MAIN.MIX index (Blowfish/PKStraw + RSA-wrapped key) and
# locate scenario INIs by the game's custom Calculate_CRC. Replicates:
#   CODE/MIXFILE.CPP (header/index layout), CODE/PKSTRAW.CPP + CODE/PK.CPP (RSA key unwrap),
#   CODE/BLOWFISH.CPP (ECB blowfish), CODE/CRC.CPP (Calculate_CRC), CODE/CONST.CPP (embedded key).
import re, os, sys, struct, base64, math

M32 = 0xFFFFFFFF
def rotl32(x, n):
    n &= 31
    return ((x << n) | (x >> (32 - n))) & M32

SRC = r"C:\Code\CnC_Red_Alert\CODE"

# ---------------- Blowfish tables parsed from source ----------------
def parse_tables():
    text = open(os.path.join(SRC, "BLOWFISH.CPP"), "r", errors="ignore").read()
    m = re.search(r"P_Init\s*\[.*?\]\s*=\s*\{(.*?)\}\s*;", text, re.S)
    P_Init = [int(x, 16) for x in re.findall(r"0x([0-9A-Fa-f]+)", m.group(1))]
    idx = text.index("S_Init[")
    hexes = re.findall(r"0x([0-9A-Fa-f]+)", text[idx:])
    if len(hexes) < 1024:
        raise SystemExit("could not find 1024 S_Init values")
    S_Init = [[int(hexes[r*256 + c], 16) for c in range(256)] for r in range(4)]
    assert len(P_Init) == 18, len(P_Init)
    return P_Init, S_Init

P_INIT, S_INIT = parse_tables()

class Blowfish:
    def __init__(self, key):
        P = list(P_INIT)
        S = [list(row) for row in S_INIT]
        keylen = len(key)
        j = 0
        for i in range(18):
            data = 0
            for _ in range(4):
                data = ((data << 8) | key[j % keylen]) & M32
                j += 1
            P[i] ^= data
        self.S = S
        left = right = 0
        def F(x):
            a = (x >> 24) & 0xFF; b = (x >> 16) & 0xFF
            c = (x >> 8) & 0xFF;  d = x & 0xFF
            return ((((S[0][a] + S[1][b]) & M32) ^ S[2][c]) + S[3][d]) & M32
        def ske(l, r):
            for i in range(0, 16, 2):
                l ^= P[i];     r ^= F(l)
                r ^= P[i+1];   l ^= F(r)
                l &= M32; r &= M32
            return (r ^ P[17]) & M32, (l ^ P[16]) & M32
        for i in range(0, 18, 2):
            left, right = ske(left, right)
            P[i] = left; P[i+1] = right
        for sbox in range(4):
            for ss in range(0, 256, 2):
                left, right = ske(left, right)
                S[sbox][ss] = left; S[sbox][ss+1] = right
        self.P_dec = P[::-1]
    def _block(self, blk, P):
        S = self.S
        def F(x):
            a = (x >> 24) & 0xFF; b = (x >> 16) & 0xFF
            c = (x >> 8) & 0xFF;  d = x & 0xFF
            return ((((S[0][a] + S[1][b]) & M32) ^ S[2][c]) + S[3][d]) & M32
        left = int.from_bytes(blk[0:4], "big")
        right = int.from_bytes(blk[4:8], "big")
        for i in range(8):
            left ^= P[2*i];   right ^= F(left)
            right ^= P[2*i+1]; left ^= F(right)
            left &= M32; right &= M32
        left ^= P[16]; right ^= P[17]
        return right.to_bytes(4, "big") + left.to_bytes(4, "big")
    def decrypt(self, data):
        out = bytearray()
        for i in range(0, len(data) - (len(data) % 8), 8):
            out += self._block(data[i:i+8], self.P_dec)
        return bytes(out)

# ---------------- RSA key unwrap ----------------
def embedded_modulus():
    text = open(os.path.join(SRC, "CONST.CPP"), "r", errors="ignore").read()
    # strip full-line comments so we don't grab the commented-out legacy key
    lines = [ln for ln in text.splitlines() if not ln.lstrip().startswith("//")]
    text = "\n".join(lines)
    pk = text.index("[PublicKey]")
    m = re.search(r"1=([A-Za-z0-9+/]+={0,2})", text[pk:])
    b64 = m.group(1)
    print("  captured b64:", b64)
    der = base64.b64decode(b64)
    print("  der (%d bytes): %s" % (len(der), der.hex()))
    # parse DER INTEGER
    assert der[0] == 0x02, der[0]
    lb = der[1]
    if lb & 0x80:
        nbytes = lb & 0x7F
        ln = int.from_bytes(der[2:2+nbytes], "big")
        payload = der[2+nbytes:2+nbytes+ln]
    else:
        payload = der[2:2+lb]
    return int.from_bytes(payload, "big"), payload

def rsa_unwrap(keyblock, n, e=65537):
    out = bytearray()
    for i in range(0, len(keyblock) - (len(keyblock) % 40), 40):
        c = int.from_bytes(keyblock[i:i+40], "little")
        m = pow(c, e, n)
        out += m.to_bytes(39, "little")
    return bytes(out)

# ---------------- Game CRC ----------------
def calc_crc(data):
    crc = 0
    i = 0
    n = len(data)
    while i + 4 <= n:
        crc = (rotl32(crc, 1) + int.from_bytes(data[i:i+4], "little")) & M32
        i += 4
    rem = n - i
    if rem:
        crc = (rotl32(crc, 1) + int.from_bytes(data[i:i+rem], "little")) & M32
    return crc

# ---------------- main ----------------
def main():
    mix = sys.argv[1] if len(sys.argv) > 1 else None
    if not mix:
        # try the known owner path
        cand = r"C:\Program Files (x86)\Steam\steamapps\common\CnCRemastered\Data\CNCDATA\RED_ALERT\CD1\MAIN.MIX"
        mix = cand if os.path.exists(cand) else None
    if not mix or not os.path.exists(mix):
        raise SystemExit("MAIN.MIX not found; pass path as arg1")
    print("MIX:", mix, os.path.getsize(mix), "bytes")
    raw = open(mix, "rb").read()

    first, second = struct.unpack("<HH", raw[0:4])
    print("alternate: First=%d Second=0x%02x (digest=%s encrypted=%s)" %
          (first, second, bool(second & 1), bool(second & 2)))
    if first != 0:
        print("WARNING: not extended format"); 
    keyblock = raw[4:84]
    n, payload = embedded_modulus()
    print("modulus n bit_length=%d payload=%s" % (n.bit_length(), payload.hex()))
    padded = rsa_unwrap(keyblock, n)
    print("rsa_unwrap -> %d bytes; first56=%s" % (len(padded), padded[:56].hex()))
    bfkey = padded[:56]
    bf = Blowfish(bfkey)

    # decrypt first block to get FileHeader
    hdr_stream = bf.decrypt(raw[84:92])
    count, datasize = struct.unpack("<hi", hdr_stream[0:6])
    print("FileHeader: count=%d datasize=%d  (first8=%s)" % (count, datasize, hdr_stream.hex()))
    if count <= 0 or count > 100000:
        print("!! count looks wrong - decryption likely failed"); 
        return
    index_len = 6 + count * 12
    blocks = math.ceil(index_len / 8)
    stream = bf.decrypt(raw[84:84 + blocks*8])
    datastart = 84 + blocks * 8
    print("index_len=%d blocks=%d datastart=%d" % (index_len, blocks, datastart))

    subs = []
    for i in range(count):
        crc, off, size = struct.unpack("<iii", stream[6 + i*12: 6 + i*12 + 12])
        subs.append((crc & M32, off, size))
    # sanity
    offs = [s[1] for s in subs]
    print("offset min=%d max=%d (datasize=%d)" % (min(offs), max(offs), datasize))
    print("stream[0:64] =", stream[0:64].hex())
    tot = sum(s[2] for s in subs)
    print("sum(size)=%d datasize=%d filesize=%d" % (tot, datasize, len(raw)))
    for i,(crc,off,size) in enumerate(subs):
        print("  sub[%2d] crc=%08x off=%10d size=%10d head=%r" % (i,crc,off,size,raw[datastart+off:datastart+off+32]))
    ini=[]
    i=raw.find(b"[Basic]")
    while i!=-1:
        ini.append(i); i=raw.find(b"[Basic]", i+1)
    rel=[o-datastart for o in ini]
    print("INI count=%d first_rel=%s" % (len(ini), rel[:10]))
    sboffs={s[1] for s in subs}
    print("rel matching sub offset exactly:", [o for o in rel if o in sboffs])
    def _cont(o):
        for crc,off,size in subs:
            if off<=o<off+size: return (crc,off,size)
        return None
    for o in rel[:10]:
        print("  ini_rel=%d contained_in=%s" % (o,_cont(o)))

    bycrc = {}
    for crc, off, size in subs:
        bycrc.setdefault(crc, []).append((off, size))

    # candidate scenario names: SC<char><nn><dir><var>.INI
    chars = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
    cands = []
    for ch in chars:
        for nn in range(1, 37):
            for d in "EW":
                for v in "ABCDL":
                    cands.append("SC%s%02d%s%s.INI" % (ch, nn, d, v))
    found = {}
    for name in cands:
        crc = calc_crc(name.encode())
        if crc in bycrc:
            found[name] = bycrc[crc]
    print("\nmatched scenario INIs: %d" % len(found))
    for name in sorted(found):
        for off, size in found[name]:
            print("  %-14s offset=%d size=%d" % (name, off, size))

    # Focus: SCG02EA.INI (and SCG01EA.INI sanity)
    for target in ("SCG01EA.INI", "SCG02EA.INI"):
        print("\n=== %s ===" % target)
        if target not in found:
            print("  NOT FOUND in index")
            continue
        off, size = found[target][0]
        data = raw[datastart+off: datastart+off+size]
        print("  extracted %d bytes; head=%r" % (len(data), data[:80]))
        outfile = os.path.join(r"C:\Users\olive\AppData\Local\Temp\opencode", target)
        open(outfile, "wb").write(data)
        print("  wrote", outfile)

if __name__ == "__main__":
    main()