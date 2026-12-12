#!/usr/bin/env python3
"""Extract the AV1 video stream out of each .RAV cache file into a playable
.mkv (stream copy, no re-encode) so the transcode chain output can be inspected
in a normal video player, separate from the in-game playback path.

The .RAV container layout (see Agent/plans_wip/movies.md):
  36-byte header: 'RAV1' + 8 x u32 LE
    video_off, video_size, audio_off, audio_size, pal_off, pal_size, 2 reserved
  video blob = standard IVF (DKIF / AV01).

Audio is deliberately NOT muxed here: the .RAV stores raw Opus packets
(u32 rate/channels/count + length-prefixed packets), not an Ogg container, so
ffmpeg cannot read them directly. Video is what the picture-quality check needs.

Usage: python scripts/extract_rav_video.py [--src build/runtest/movies] [--out build/runtest/movies_view]
"""
import argparse
import os
import struct
import subprocess
import sys

DEFAULT_FFMPEG = r"C:\Users\olive\Downloads\ffmpeg-7.1.1-full_build\ffmpeg-7.1.1-full_build\bin\ffmpeg.exe"
RAV_MAGIC = b"RAV1"


def rav_video_blob(path):
    with open(path, "rb") as f:
        d = f.read()
    if d[:4] != RAV_MAGIC:
        raise ValueError("%s: bad magic %r" % (path, d[:4]))
    video_off, video_size = struct.unpack_from("<II", d, 4)
    if video_off + video_size > len(d):
        raise ValueError("%s: video blob out of range" % path)
    blob = d[video_off:video_off + video_size]
    if blob[:4] != b"DKIF":
        raise ValueError("%s: video blob is not IVF" % path)
    return blob


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", default=r"build/runtest/movies")
    ap.add_argument("--out", default=r"build/runtest/movies_view")
    ap.add_argument("--ffmpeg", default=DEFAULT_FFMPEG)
    args = ap.parse_args()

    os.makedirs(args.out, exist_ok=True)
    rav_files = sorted(f for f in os.listdir(args.src) if f.upper().endswith(".RAV"))
    if not rav_files:
        print("no .RAV files in %s" % args.src)
        return 1

    for rav in rav_files:
        name = os.path.splitext(rav)[0]
        ivf_path = os.path.join(args.out, name + ".ivf")
        mkv_path = os.path.join(args.out, name + ".mkv")
        blob = rav_video_blob(os.path.join(args.src, rav))
        with open(ivf_path, "wb") as f:
            f.write(blob)
        # header info
        hdr = struct.unpack_from("<H", blob, 6)[0]
        w, h = struct.unpack_from("<HH", blob, 12)
        rn, rd = struct.unpack_from("<II", blob, 16)
        nf = struct.unpack_from("<I", blob, 24)[0]
        print("[%s] %dx%d %.2ffps %d frames -> remuxing" % (name, w, h, (rn / rd) if rd else 0, nf))
        r = subprocess.run(
            [args.ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
             "-i", ivf_path, "-c", "copy", mkv_path],
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        if r.returncode != 0:
            sys.stderr.write(r.stdout.decode("utf-8", "replace"))
            print("  FAILED %s" % name)
            continue
        # keep the .ivf too (some players prefer it); it's the exact stream
        print("  ok -> %s (%d KB)" % (mkv_path, os.path.getsize(mkv_path) // 1024))
    return 0


if __name__ == "__main__":
    sys.exit(main())