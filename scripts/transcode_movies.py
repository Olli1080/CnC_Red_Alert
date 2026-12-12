#!/usr/bin/env python3
"""
Transcode the owner's own Red Alert movie files into the game's .RAV movie cache.

Pipeline (all external tools, nothing is downloaded by this script):
  1. extract the .BK2 (Bink 2) files from the Remastered MEG v2 archive
     (or take classic .VQA files as-is),
  2. decode with codingkoala/bink2-decoder (Apache-2.0, external tool) -> Y4M + WAV,
     classic VQA is decoded by ffmpeg directly,
  3. generate one 256-color palette per movie (ffmpeg palettegen),
  4. encode video to AV1 in a standard IVF container (ffmpeg/libsvtav1),
  5. encode audio to Opus (ffmpeg/libopus) and extract the raw packets from the OGG,
  6. pack everything into one .RAV file per movie.

.RAV container layout (all integers little-endian, header is 36 bytes):
  offset 0   : "RAV1" magic
  offset 4   : u32 video_offset   (points at a standard IVF/AV01 file, parsed by the game)
  offset 8   : u32 video_size
  offset 12  : u32 audio_offset   (u32 sample_rate, u32 channels, u32 packet_count,
                                   then packet_count x [u32 length + opus packet bytes])
  offset 16  : u32 audio_size
  offset 20  : u32 palette_offset (768 bytes: 256 x RGB, the single movie palette)
  offset 24  : u32 palette_size   (always 768)
  offset 28  : u32 reserved (0)
  offset 32  : u32 reserved (0)

The audio sample_rate is always 48000: libopus decodes at 48 kHz natively (and
that is the rate the game plays the movie audio at), regardless of the source
WAV's rate.

Usage:
  py scripts/transcode_movies.py --only ALLY1,ALLY2,FROZEN,AAGUN,SIZZLE
  py scripts/transcode_movies.py --all
Options --meg, --bink2-tools, --ffmpeg, --out override the defaults below.

Defaults assume this machine's layout; adjust for another machine.
The script never fetches or installs anything: point --bink2-tools at a built
codingkoala/bink2-decoder (cargo build --release --example bk2dump --example bk2wav)
and --ffmpeg at an ffmpeg with libsvtav1 + libopus.
"""

import argparse
import os
import re
import struct
import subprocess
import sys
import tempfile

# ---------------------------------------------------------------------------
# defaults (this machine)
# ---------------------------------------------------------------------------
DEFAULT_MEG = r"C:\Program Files (x86)\Steam\steamapps\common\CnCRemastered\Data\MOVIES_RA.MEG"
DEFAULT_VQA_DIR = r"C:\Program Files (x86)\Steam\steamapps\common\CnCRemastered\Data\CNCDATA\RED_ALERT\COUNTERSTRIKE"
DEFAULT_BINK2_TOOLS = r"C:\Code\bink2-decoder\target\release\examples"
DEFAULT_FFMPEG = r"C:\Users\olive\Downloads\ffmpeg-7.1.1-full_build\ffmpeg-7.1.1-full_build\bin\ffmpeg.exe"
DEFAULT_OUT = r"C:\Code\CnC_Red_Alert\build\runtest\movies"
REPO = r"C:\Code\CnC_Red_Alert"

# ---------------------------------------------------------------------------
# MEG v2 reader (format reverse-engineered 2026-12-12, see Agent/plans_wip/movies.md)
# ---------------------------------------------------------------------------
def meg_read_index(meg_path):
    """Return {BASENAME_UPPER: (offset, size)} for every file in a MEG v2 archive."""
    with open(meg_path, "rb") as f:
        hdr = f.read(24)
        magic = struct.unpack_from("<II", hdr, 0)
        if magic != (0xFFFFFFFF, 0x3F7D70A4):
            raise ValueError("not a MEG v2 archive: %r" % (hdr[:8],))
        count = struct.unpack_from("<I", hdr, 12)[0]
        names = []
        for _ in range(count):
            ln = struct.unpack("<H", f.read(2))[0]
            names.append(f.read(ln).decode("ascii"))
        entries = []
        for _ in range(count):
            e = f.read(20)
            _flag, _a, idx, size, off = struct.unpack("<HIIII", e[:18])
            entries.append((names[idx], size, off))
    out = {}
    for name, size, off in entries:
        base = os.path.basename(name)
        out[base.upper()] = (off, size)
    return out


def meg_extract(meg_path, key, dest):
    """Extract one MEG entry to dest. key is the upper-case base name (e.g. ALLY1.BK2)."""
    index = meg_read_index(meg_path)
    if key not in index:
        raise KeyError(key)
    off, size = index[key]
    with open(meg_path, "rb") as src, open(dest, "wb") as dst:
        src.seek(off)
        remaining = size
        while remaining > 0:
            chunk = src.read(min(1 << 22, remaining))
            if not chunk:
                raise IOError("short read extracting %s" % key)
            dst.write(chunk)
            remaining -= len(chunk)


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------
def run(cmd, **kw):
    print("  +", " ".join('"%s"' % c if " " in str(c) else str(c) for c in cmd))
    r = subprocess.run([str(c) for c in cmd], stdout=subprocess.PIPE,
                       stderr=subprocess.STDOUT, **kw)
    if r.returncode != 0:
        sys.stderr.write(r.stdout.decode("utf-8", "replace"))
        raise RuntimeError("command failed (%d): %s" % (r.returncode, cmd[0]))
    return r.stdout


def vq_names():
    """The game's VQName[] table from CODE/CONST.CPP (the movies the game can ask for)."""
    with open(os.path.join(REPO, "CODE", "CONST.CPP"), encoding="utf-8", errors="replace") as f:
        cpp = f.read()
    m = re.search(r"VQName\[VQ_COUNT\]\s*=\s*\{(.*?)\};", cpp, re.S)
    if not m:
        raise RuntimeError("VQName table not found in CONST.CPP")
    return re.findall(r'"([A-Za-z0-9_]+)"', m.group(1))


def parse_ivf_frames(ivf_path):
    """Sanity-check an IVF/AV01 file and return (w, h, fps, frame_count)."""
    with open(ivf_path, "rb") as f:
        d = f.read()
    if d[:4] != b"DKIF" or d[8:12] != b"AV01":
        raise ValueError("not an AV1 IVF file: %s" % ivf_path)
    hdr = struct.unpack_from("<H", d, 6)[0]
    w, h = struct.unpack_from("<HH", d, 12)
    rn, rd = struct.unpack_from("<II", d, 16)
    n = struct.unpack_from("<I", d, 24)[0]
    pos = hdr
    count = 0
    while pos + 12 <= len(d):
        fs, = struct.unpack_from("<I", d, pos)
        pos += 12 + fs
        count += 1
    if count != n:
        raise ValueError("IVF frame index says %d but %d frames parsed" % (n, count))
    return w, h, rn / rd, n


def ogg_opus_packets(ogg_path):
    """Extract the audio packets from an Opus-in-OGG file, skipping OpusHead/OpusTags.

    OGG lacing rule: a packet is a run of segments; a segment with value < 255
    terminates the packet it belongs to. Packets may span page boundaries, so
    the accumulator carries over between pages.
    """
    with open(ogg_path, "rb") as f:
        data = f.read()
    packets = []
    cur = bytearray()
    pos = 0
    n = len(data)
    while pos < n:
        if data[pos:pos + 4] != b"OggS":
            pos += 1
            continue
        seg_count = data[pos + 26]
        lacing = data[pos + 27:pos + 27 + seg_count]
        body_start = pos + 27 + seg_count
        body = data[body_start:body_start + sum(lacing)]
        pos = body_start + len(body)
        off = 0
        for seg in lacing:
            cur += body[off:off + seg]
            off += seg
            if seg < 255:
                if cur:
                    packets.append(bytes(cur))
                cur = bytearray()
    if cur:
        packets.append(bytes(cur))
    # drop the identification header and the comment header
    return [p for p in packets
            if p[:8] != b"OpusHead" and p[:8] != b"OpusTags"]


def wav_info(wav_path):
    """Return (sample_rate, channels, bits) from a RIFF/WAVE file (fmt chunk)."""
    with open(wav_path, "rb") as f:
        d = f.read(64)
    if d[:4] != b"RIFF" or d[8:12] != b"WAVE":
        raise ValueError("not a WAV file: %s" % wav_path)
    pos = 12
    while pos + 8 <= len(d):
        cid = d[pos:pos + 4]
        csz = struct.unpack_from("<I", d, pos + 4)[0]
        if cid == b"fmt ":
            channels = struct.unpack_from("<H", d, pos + 10)[0]
            rate = struct.unpack_from("<I", d, pos + 12)[0]
            bits = struct.unpack_from("<H", d, pos + 22)[0]
            return rate, channels, bits
        pos += 8 + csz + (csz & 1)
    raise ValueError("no fmt chunk in %s" % wav_path)


# ---------------------------------------------------------------------------
# per-movie transcode
# ---------------------------------------------------------------------------
def transcode_one(name, args, tmpdir):
    """Transcode one movie (VQName base, no extension) into out/NAME.RAV."""
    out_path = os.path.join(args.out, name + ".RAV")
    if os.path.exists(out_path) and not args.force:
        print("[%s] exists, skip (--force to redo)" % name)
        return "skip"

    bk2 = os.path.join(tmpdir, name + ".BK2")
    vqa = os.path.join(args.vqa_dir, name + ".VQA")
    y4m = os.path.join(tmpdir, name + ".y4m")
    wav = os.path.join(tmpdir, name + ".wav")
    pal = os.path.join(tmpdir, name + ".pal")
    ivf = os.path.join(tmpdir, name + ".ivf")
    ogg = os.path.join(tmpdir, name + ".opus")

    # --- 1+2: get Y4M + WAV -------------------------------------------------
    audio_rate, audio_channels = 0, 0
    if os.path.exists(vqa):
        print("[%s] classic VQA, ffmpeg decode" % name)
        run([args.ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
             "-i", vqa, "-f", "yuv4mpegpipe", "-pix_fmt", "yuv420p", y4m])
        try:
            run([args.ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
                 "-i", vqa, "-vn", wav])
        except RuntimeError:
            print("[%s] no audio track, movie will be silent" % name)
            wav = None
    else:
        meg_extract(args.meg, name + ".BK2", bk2)
        # one fast 1-frame dump for the header (audio track list), then the full video dump
        head = run([os.path.join(args.bink2_tools, "bk2dump.exe"), bk2, os.devnull, "1"])
        run([os.path.join(args.bink2_tools, "bk2dump.exe"), bk2, y4m])
        tracks = []
        for line in head.decode("utf-8", "replace").splitlines():
            m = re.match(r"\s*#(\d+):\s*id\s+(\d+)", line)
            if m:
                tracks.append(int(m.group(2)))
        got_audio = False
        for tid in tracks:
            try:
                run([os.path.join(args.bink2_tools, "bk2wav.exe"), bk2, wav, str(tid)])
                if os.path.exists(wav):
                    got_audio = True
                    break
            except RuntimeError:
                pass
        if not got_audio:
            wav = None
            print("[%s] no usable audio track, movie will be silent" % name)

    # --- 3: palette (one 256-color palette per movie) -----------------------
    run([args.ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
         "-i", y4m, "-vf", "palettegen=max_colors=256",
         "-f", "rawvideo", "-pix_fmt", "rgb24", pal])
    with open(pal, "rb") as f:
        palette = f.read()
    if len(palette) != 768:
        raise ValueError("palettegen gave %d bytes, expected 768" % len(palette))

    # --- 4: AV1 video in IVF -------------------------------------------------
    run([args.ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
         "-i", y4m, "-c:v", "libsvtav1", "-crf", str(args.crf),
         "-preset", str(args.preset), "-g", "240", "-f", "ivf", ivf])
    w, h, fps, nframes = parse_ivf_frames(ivf)
    print("[%s] %dx%d %.1ffps %d frames" % (name, w, h, fps, nframes))

    # --- 5: Opus audio -------------------------------------------------------
    if wav is not None:
        src_rate, channels, bits = wav_info(wav)
        if bits != 16:
            raise ValueError("expected 16-bit WAV, got %d" % bits)
        run([args.ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
             "-i", wav, "-c:a", "libopus", "-b:a", str(args.bitrate), ogg])
        packets = ogg_opus_packets(ogg)
        # libopus decodes at 48 kHz natively; the game plays movie audio at
        # that rate, so that is what the container records (not the WAV's rate).
        rate = 48000
    else:
        src_rate, rate, channels, packets = 0, 0, 0, []
    print("[%s] audio source %d Hz, %d ch, %d opus packets (container rate %d)"
          % (name, src_rate, channels, len(packets), rate))

    # --- 6: pack -------------------------------------------------------------
    with open(ivf, "rb") as f:
        video = f.read()
    audio_blob = struct.pack("<III", rate, channels, len(packets))
    for p in packets:
        audio_blob += struct.pack("<I", len(p)) + p

    header_len = 36      # "RAV1" + 8 x u32 (see the layout in the module docstring)
    video_off = header_len
    audio_off = video_off + len(video)
    pal_off = audio_off + len(audio_blob)
    header = b"RAV1" + struct.pack("<IIIIIIII",
                                   video_off, len(video),
                                   audio_off, len(audio_blob),
                                   pal_off, len(palette), 0, 0)
    with open(out_path, "wb") as f:
        f.write(header + video + audio_blob + palette)
    print("[%s] -> %s (%.1f MB)" % (name, out_path, os.path.getsize(out_path) / 1e6))
    # free this movie's intermediates before the next one: the .y4m dump is
    # uncompressed (~0.4-1.5 MB per frame) and a batch of ~85 movies would
    # otherwise pile up 100+ GB in the temp dir (and leave it behind if the
    # run is killed).
    for tmp in (bk2, y4m, wav, pal, ivf, ogg):
        if tmp and os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass
    return "ok"


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--meg", default=DEFAULT_MEG)
    ap.add_argument("--vqa-dir", default=DEFAULT_VQA_DIR)
    ap.add_argument("--bink2-tools", default=DEFAULT_BINK2_TOOLS)
    ap.add_argument("--ffmpeg", default=DEFAULT_FFMPEG)
    ap.add_argument("--out", default=DEFAULT_OUT)
    ap.add_argument("--only", default="", help="comma-separated VQName bases (e.g. ALLY1,ALLY2)")
    ap.add_argument("--all", action="store_true", help="every VQName with a .BK2 in the MEG + SIZZLE*")
    ap.add_argument("--crf", type=int, default=40)
    ap.add_argument("--preset", type=int, default=8)
    ap.add_argument("--bitrate", default="96k")
    ap.add_argument("--force", action="store_true", help="re-transcode existing .RAV files")
    args = ap.parse_args()

    os.makedirs(args.out, exist_ok=True)
    names = [n.strip().upper() for n in args.only.split(",") if n.strip()]
    if args.all:
        index = meg_read_index(args.meg)
        names = [n for n in vq_names() if (n + ".BK2") in index]
        for extra in ("SIZZLE", "SIZZLE2"):
            if extra not in names:
                names.append(extra)
    if not names:
        ap.error("give --only NAME,... or --all")

    results = {}
    with tempfile.TemporaryDirectory(prefix="ravtrans_") as tmpdir:
        for name in names:
            try:
                results[name] = transcode_one(name, args, tmpdir)
            except Exception as e:
                print("[%s] FAILED: %s" % (name, e))
                results[name] = "fail"
    ok = sum(1 for v in results.values() if v == "ok")
    skip = sum(1 for v in results.values() if v == "skip")
    fail = sum(1 for v in results.values() if v == "fail")
    print("done: %d ok, %d skipped, %d failed" % (ok, skip, fail))
    return 1 if fail else 0


if __name__ == "__main__":
    sys.exit(main())