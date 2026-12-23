/*
**	Command & Conquer Red Alert(tm)
**	Copyright 2025 Electronic Arts Inc.
**
**	This program is free software: you can redistribute it and/or modify
**	it under the terms of the GNU General Public License as published by
**	the Free Software Foundation, either version 3 of the License, or
**	(at your option) any later version.
**
**	This program is distributed in the hope that it will be useful,
**	but WITHOUT ANY WARRANTY; without even the implied warranty of
**	MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
**	GNU General Public License for more details.
**
**	You should have received a copy of the GNU General Public License
**	along with this program.  If not, see <http://www.gnu.org/licenses/>.
*/

/***************************************************************************
 **      C O N F I D E N T I A L --- W E S T W O O D   S T U D I O S      **
 ***************************************************************************
 *                                                                         *
 *                 Project Name : Command & Conquer - Red Alert            *
 *                                                                         *
 *                    File Name : VQANEW.CPP                              *
 *                                                                         *
 *-------------------------* * *--------------------------------------------
 * Movie playback backend (replaces VQASTUB.CPP), see Agent/plans_wip/     *
 * movies.md. Plays the offline-transcoded .RAV movie cache (built by      *
 * scripts/transcode_movies.py from the owner's own game data) behind the  *
 * unchanged VQA_* API, so every call site (CONQUER.CPP Play_Movie,        *
 * INTRO.CPP Open_Movie) keeps working without modification:               *
 *                                                                         *
 *   - video: AV1 inside a standard IVF container, decoded with dav1d      *
 *     (BSD-2), converted to RGB (BT.601, range auto-detected from the     *
 *     sequence header), scaled to the caller's ImageBuf (box-filter        *
 *     downscale / bilinear upscale) and quantized to the movie's 256-color *
 *     palette through a 32768-entry 5+5+5 LUT. Zero presenter changes:    *
 *     the page system stays 8bpp-palettized and VQ_Call_Back does the     *
 *     blitting.                                                           *
 *   - audio: Opus packets decoded with libopus (BSD-3) to 16-bit PCM at   *
 *     48 kHz, downmixed/resampled to the primary buffer's format, played  *
 *     through our own DirectSound secondary buffer (config->SoundObject / *
 *     config->PrimaryBufferPtr, which INIT.CPP's Anim_Init fills in).     *
 *     The primary buffer format is NOT touched.                          *
 *   - pacing: the audio play cursor drives the frame index; the wall      *
 *     clock is the fallback (audio off / audio finished) and stays        *
 *     pause-aware through VQA_PauseAudio/VQA_ResumeAudio.                 *
 *                                                                         *
 * No Bink 2 / Remastered-proprietary code is linked into or shipped with  *
 * the game; all transcoding happens offline in scripts/transcode_movies.py*
 * from the owner's own files.                                             *
 ***************************************************************************/

#include <vqa32/vqaplay.h>		// pulls in windows.h, windowsx.h, dsound.h + the VQA_* API
#include <mmsystem.h>			// timeGetTime
#include <dav1d/dav1d.h>
#include <opus/opus.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <direct.h>			// _mkdir (RA_MOVIE_DUMP)

#include "function.h"			// CODE globals (Options, SoundObject, ...); also pulls in ccfile.h

// WINSTUB.CPP defines Flag_To_Set_Palette without a declaring header (same
// ad-hoc-declaration pattern VQASTUB.CPP used for VQA_PauseAudio).
void Flag_To_Set_Palette(unsigned char *palette, long numbytes, unsigned long slowpal);

// INTERPAL.CPP defines the 2x-scale copy mode; VQ_Call_Back (CONQUER.CPP) selects
// 1 (Line_Double, full 640x400 coverage) for movie frames. The RA_MOVIE_DUMP
// interpolation-stage check below uses it the same way.
extern int CopyType;

// WIN32LIB/AUDIO/SOUNDIO.CPP defines it (extern-declared there in SOUNDINT.CPP):
// exponential 0..255 -> DirectSound 0..-10000 volume mapping used for all game audio.
extern int Convert_HMI_To_Direct_Sound_Volume(int volume);

// INTERPAL.CPP (the InterpolationPalette pointer it reads is declared in FUNCTION.H).
// Builds the 256x256 PaletteInterpolationTable that Interpolate_Row uses for the
// 320x200->640x400 movie upscale; called here once per movie at open.
void Create_Palette_Interpolation_Table(void);

/*---------------------------------------------------------------------------
 * Internal constants
 *-------------------------------------------------------------------------*/

// The .RAV container (layout documented in scripts/transcode_movies.py):
//   "RAV1" + 8 x u32 (video_off/size, audio_off/size, palette_off/size, 2 reserved)
// The video blob is a standard IVF/AV01 file; the audio blob is
// u32 rate (always 48000), u32 channels, u32 packet_count, then the packets
// (each u32 length + opus packet bytes).
#define RAV_MAGIC			"RAV1"
#define RAV_HEADER_LEN		36
#define IVF_MAGIC			"DKIF"
#define IVF_FOURCC			"AV01"
#define OPUS_RATE			48000

/*---------------------------------------------------------------------------
 * Per-movie player state
 *-------------------------------------------------------------------------*/

struct MoviePlayer {
	VQAHandle handle;					// first member: (MoviePlayer *)vqa cast trick

	// --- open state ---
	bool opened;
	VQAConfig cfg;						// copy of the config passed to VQA_Open

	unsigned char *file;					// the whole .RAV in memory
	long file_size;
	long video_off, video_size;
	long audio_off, audio_size;

	// --- video (parsed from the IVF blob) ---
	int vid_w, vid_h;
	long fps_num, fps_den;				// IVF rate fields; fps = fps_num / fps_den
	double fps;
	long n_frames;
	long *frame_off;					// [n_frames] absolute file offsets of frame payloads
	long *frame_size;					// [n_frames] payload byte sizes (frame_size = frame_off + n_frames)

	// --- dav1d decode state ---
	Dav1dContext *dav1d;
	long fed;							// IVF frames handed to the decoder so far
	long drawn;							// pictures rendered so far
	bool drained_all;					// decoder fully drained (end of stream reached)
	bool failed;						// decode error / truncated stream
	bool stop_requested;				// DrawerCallback asked to stop (ESC)

	Dav1dPicture *fifo;					// decoded pictures waiting to be drawn (display order)
	long fifo_n, fifo_cap;

	// --- palette ---
	unsigned char lut[32768];			// rgb555 -> palette index (built once at open)
	unsigned char pal6[768];			// 6-bit copy for Flag_To_Set_Palette (SetPalette masks in place)
	unsigned char lum_pal[768];		// pal6 + SetPalette's luminance boost = the exact DAC palette
	unsigned char *pal8;				// the 8-bit palette (points into file)

	unsigned char *rgb;					// renderer scratch: vid_w x ImageHeight x 3

	// --- audio ---
	bool audio_on;						// secondary buffer created and playing
	bool audio_paused;
	bool audio_finished;				// one-shot PCM track reached its end
	IDirectSoundBuffer *sec;
	WAVEFORMATEX dstfmt;				// format the PCM was converted to (== primary format)
	long dst_bytes_per_frame;			// PCM bytes per video frame at dstfmt
	short *pcm;							// whole track, converted PCM
	long pcm_bytes;
	long saved_pos;						// secondary-buffer position at pause (bytes)
	long audio_rate;					// always 48000 (validated at open)
	long audio_channels;
	long audio_packets;
	long *pkt_off;						// [audio_packets] file offsets of each packet's u32 length

	// --- pacing ---
	unsigned long clock_ms;				// wall-clock anchor (pause-adjusted)
	unsigned long pause_ms;				// wall time of the current pause
	long clock_frame;					// frame count the wall-clock anchor refers to
};

// The player currently inside VQA_Play - VQA_PauseAudio/VQA_ResumeAudio are
// handle-less (WINSTUB.CPP/CONQUER.CPP call them without arguments), exactly
// like WINVQ's global "currently playing" pointer. Only one movie plays at a
// time, so a single global is correct.
static MoviePlayer *g_playing = NULL;

/*---------------------------------------------------------------------------
 * Small helpers
 *-------------------------------------------------------------------------*/

static int Movie_LE16(const unsigned char *p)
{
	return p[0] | (p[1] << 8);
}

static long Movie_LE32(const unsigned char *p)
{
	return (long)p[0] | ((long)p[1] << 8) | ((long)p[2] << 16) | ((long)p[3] << 24);
}

// "AAGUN.VQA" / "movies\AAGUN.RAV" / "movies/AAGUN.RAV" -> "AAGUN" (upper).
static void Movie_BaseName(char const *filename, char *base, long baselen)
{
	char const *s = filename ? filename : "";
	char const *slash = strrchr(s, '\\');
	char const *slash2 = strrchr(s, '/');
	if (slash2 && (!slash || slash2 > slash)) {
		s = slash2 + 1;
	} else if (slash) {
		s = slash + 1;
	}
	long i = 0;
	while (s[i] && s[i] != '.' && i < baselen - 1) {
		base[i] = s[i];
		i++;
	}
	base[i] = 0;
	for (i = 0; base[i]; i++) {
		if (base[i] >= 'a' && base[i] <= 'z') {
			base[i] = (char)(base[i] - 32);
		}
	}
}

// dav1d_data_wrap free callback: the frame bytes live in the still-mapped .RAV
// file buffer, so there is nothing to free.
static void Movie_NoopFree(const uint8_t *, void *)
{
}

static void Movie_FifoPush(MoviePlayer *p, const Dav1dPicture *pic)
{
	if (p->fifo_n == p->fifo_cap) {
		long cap = p->fifo_cap ? p->fifo_cap * 2 : 16;
		Dav1dPicture *n = (Dav1dPicture *)realloc(p->fifo, (size_t)cap * sizeof(Dav1dPicture));
		if (n == NULL) {
			p->failed = true;
			return;
		}
		p->fifo = n;
		p->fifo_cap = cap;
	}
	p->fifo[p->fifo_n++] = *pic;
}

static void Movie_FifoPop(MoviePlayer *p, Dav1dPicture *out)
{
	*out = p->fifo[0];
	p->fifo_n--;
	if (p->fifo_n > 0) {
		memmove(&p->fifo[0], &p->fifo[1], (size_t)p->fifo_n * sizeof(Dav1dPicture));
	}
}

/*---------------------------------------------------------------------------
 * Container parsing (called from VQA_Open)
 *-------------------------------------------------------------------------*/

// Parse the IVF/AV01 video blob into frame_off/frame_size/n_frames + geometry.
static int Movie_ParseIVF(MoviePlayer *p)
{
	const unsigned char *ivf = p->file + p->video_off;
	if (p->video_size < 32) return -1;
	if (memcmp(ivf, IVF_MAGIC, 4) != 0) return -1;
	long hdr = Movie_LE16(ivf + 6);
	if (hdr < 32 || hdr > p->video_size) return -1;
	if (memcmp(ivf + 8, IVF_FOURCC, 4) != 0) return -1;	// AV1 fourcc (FFmpeg's IVF muxer)
	p->vid_w = Movie_LE16(ivf + 12);
	p->vid_h = Movie_LE16(ivf + 14);
	p->fps_num = Movie_LE32(ivf + 16);
	p->fps_den = Movie_LE32(ivf + 20);
	p->n_frames = Movie_LE32(ivf + 24);
	if (p->vid_w <= 0 || p->vid_h <= 0 || p->n_frames <= 0) return -1;
	if (p->fps_den <= 0) return -1;
	p->fps = (double)p->fps_num / (double)p->fps_den;
	if (p->fps < 1.0 || p->fps > 120.0) return -1;

	p->frame_off = (long *)malloc((size_t)p->n_frames * 2 * sizeof(long));
	if (p->frame_off == NULL) return -1;
	p->frame_size = p->frame_off + p->n_frames;

	long pos = hdr;
	for (long i = 0; i < p->n_frames; i++) {
		if (pos + 12 > p->video_size) return -1;
		long sz = Movie_LE32(ivf + pos);
		if (sz < 0 || pos + 12 + sz > p->video_size) return -1;
		p->frame_off[i] = p->video_off + pos + 12;		// absolute file offset of the payload
		p->frame_size[i] = sz;
		pos += 12 + sz;
	}
	return 0;
}

// Parse the audio blob (u32 rate, u32 channels, u32 packet_count, packets).
static int Movie_ParseAudio(MoviePlayer *p)
{
	p->audio_rate = 0;
	p->audio_channels = 0;
	p->audio_packets = 0;
	p->pkt_off = NULL;
	if (p->audio_size < 12) return 0;					// silent movie
	const unsigned char *a = p->file + p->audio_off;
	p->audio_rate = Movie_LE32(a);
	p->audio_channels = Movie_LE32(a + 4);
	p->audio_packets = Movie_LE32(a + 8);
	if (p->audio_packets <= 0) {
		p->audio_packets = 0;
		return 0;
	}
	if (p->audio_rate != OPUS_RATE || p->audio_channels < 1 || p->audio_channels > 2) return -1;
	p->pkt_off = (long *)malloc((size_t)p->audio_packets * sizeof(long));
	if (p->pkt_off == NULL) return -1;
	long pos = 12;
	for (long i = 0; i < p->audio_packets; i++) {
		if (pos + 4 > p->audio_size) return -1;
		long len = Movie_LE32(a + pos);
		if (len <= 0 || pos + 4 + len > p->audio_size) return -1;
		p->pkt_off[i] = p->audio_off + pos;			// offset of the u32 length field
		pos += 4 + len;
	}
	return 0;
}

// Build the rgb555 -> palette-index LUT and the 6-bit palette copy.
// The LUT must be a NEAREST-colour search: a plain key->index map (the first
// implementation) leaves every 555 key that is not exactly one of the 256
// palette colours at index 0, so midtones collapsed to palette entry 0 and
// the picture rendered dark/patchy ("verpixelt, es fehlt sehr viel").
static void Movie_BuildPalette(MoviePlayer *p)
{
	for (int key = 0; key < 32768; key++) {
		const int r5 = (key >> 10) & 31, g5 = (key >> 5) & 31, b5 = key & 31;
		const int r = (r5 << 3) | (r5 >> 2);			// 5-bit -> 8-bit
		const int g = (g5 << 3) | (g5 >> 2);
		const int b = (b5 << 3) | (b5 >> 2);
		int best = 0, best_d = 0x7fffffff;
		for (int c = 0; c < 256; c++) {
			const int dr = r - p->pal8[c * 3];
			const int dg = g - p->pal8[c * 3 + 1];
			const int db = b - p->pal8[c * 3 + 2];
			const int d = dr * dr + dg * dg + db * db;
			if (d < best_d) { best_d = d; best = c; }
		}
		p->lut[key] = (unsigned char)best;
	}
	for (int i = 0; i < 768; i++) {
		p->pal6[i] = (unsigned char)(p->pal8[i] >> 2);
	}

	// Build the game's 256x256 palette-interpolation table for THIS movie.
	// Interpolate_Row -- VQ_Call_Back's 320x200->640x400 movie upscale -- reads
	// PaletteInterpolationTable[a][b] for the blended pixel between adjacent
	// source pixels a and b. The original loaded a precomputed table per movie
	// from a .VQP file (SetPalette's memcpy); we ship no .VQP files and the game
	// never builds the table itself (InterpolationPaletteChanged is never TRUE),
	// so it stayed zeroed and every blended pixel collapsed to palette index 0
	// -- the "wrong colours / artifacts" of the owner playtest. Build it here
	// from the exact DAC palette (pal6 + SetPalette's luminance boost) so the
	// upscale blends correctly.
	memcpy(p->lum_pal, p->pal6, sizeof p->lum_pal);
	Increase_Palette_Luminance(p->lum_pal, 15, 15, 15, 63);
	InterpolationPalette = p->lum_pal;
	Create_Palette_Interpolation_Table();
}

/*---------------------------------------------------------------------------
 * Renderer: dav1d YUV420p picture -> palettized ImageBuf
 *-------------------------------------------------------------------------*/

// BT.601 coefficients, 14-bit fixed point. Limited ("MPEG"/tv) range:
//   R = 1.164383*(Y-16) + 1.596027*(V-128)  etc.  (same as ffmpeg's yuv2rgb)
#define C_Y		(19077)	// 1.164383 * 16384
#define C_RV	(26150)	// 1.596027 * 16384
#define C_GV	(13320)	// 0.812968 * 16384
#define C_GU	(6419)		// 0.391762 * 16384
#define C_BU	(33050)	// 2.017232 * 16384
// Full ("JPEG"/pc) range BT.601:
//   R = Y + 1.402*(V-128) etc.
#define F_RV	(5743)		// 1.402 * 4096
#define F_GU	(1409)		// 0.344 * 4096
#define F_GV	(2925)		// 0.714 * 4096
#define F_BU	(7258)		// 1.772 * 4096

static void Movie_YUVtoRGB(int y, int u, int v, bool limited, int *r, int *g, int *b)
{
	int rr, gg, bb;
	if (limited) {
		int yy = y - 16;
		int rv = v - 128;
		int ub = u - 128;
		rr = (C_Y * yy + C_RV * rv) >> 14;
		gg = (C_Y * yy - C_GV * rv - C_GU * ub) >> 14;
		bb = (C_Y * yy + C_BU * ub) >> 14;
	} else {
		rr = y + (F_RV * (v - 128)) >> 12;
		gg = y + ((-F_GU * (u - 128) - F_GV * (v - 128))) >> 12;
		bb = y + (F_BU * (u - 128)) >> 12;
	}
	*r = rr < 0 ? 0 : (rr > 255 ? 255 : rr);
	*g = gg < 0 ? 0 : (gg > 255 ? 255 : gg);
	*b = bb < 0 ? 0 : (bb > 255 ? 255 : bb);
}

static void Movie_RenderPicture(MoviePlayer *p, const Dav1dPicture *pic)
{
	unsigned char *dst = p->cfg.ImageBuf;
	if (dst == NULL) return;
	int dw = (int)p->cfg.ImageWidth;
	int dh = (int)p->cfg.ImageHeight;
	if (dw <= 0 || dh <= 0) return;

	// The transcode always produces 8-bit I420; anything else is drawn as black.
	if (pic->p.layout != DAV1D_PIXEL_LAYOUT_I420 || pic->p.bpc != 8
			|| pic->p.w <= 0 || pic->p.h <= 0) {
		memset(dst, 0, (size_t)dw * dh);
		return;
	}

	const int sw = pic->p.w, sh = pic->p.h;
	const int ys = (int)pic->stride[0];
	const int cs = (int)pic->stride[1];
	const unsigned char *Yp = (const unsigned char *)pic->data[0];
	const unsigned char *Up = (const unsigned char *)pic->data[1];
	const unsigned char *Vp = (const unsigned char *)pic->data[2];
	const bool limited = (pic->seq_hdr == NULL || pic->seq_hdr->color_range == 0);

	const bool box_x = (sw > dw);			// horizontal downscale -> box filter
	const bool box_y = (sh > dh);			// vertical downscale -> box filter

	// --- pass 1: vertical scale (+ YUV->RGB) into the rgb scratch (sw x dh) ---
	unsigned char *rgb = p->rgb;
	for (int dy = 0; dy < dh; dy++) {
		unsigned char *row = rgb + (size_t)dy * sw * 3;
		if (box_y) {
			int y0 = (int)((long)dy * sh / dh);
			int y1 = (int)((long)(dy + 1) * sh / dh);
			if (y1 <= y0) y1 = y0 + 1;
			if (y1 > sh) { y1 = sh; y0 = y1 - 1; }
			const int n = y1 - y0;
			for (int x = 0; x < sw; x++) {
				int ay = 0, au = 0, av = 0;
				for (int yy = y0; yy < y1; yy++) {
					ay += Yp[(size_t)yy * ys + x];
					au += Up[(size_t)(yy >> 1) * cs + (x >> 1)];
					av += Vp[(size_t)(yy >> 1) * cs + (x >> 1)];
				}
				int r, g, b;
				Movie_YUVtoRGB(ay / n, au / n, av / n, limited, &r, &g, &b);
				row[x * 3] = (unsigned char)r;
				row[x * 3 + 1] = (unsigned char)g;
				row[x * 3 + 2] = (unsigned char)b;
			}
		} else {
			// bilinear vertical upscale
			double sy = ((double)dy + 0.5) * sh / dh - 0.5;
			if (sy < 0) sy = 0;
			if (sy > sh - 1) sy = sh - 1;
			const int y0 = (int)sy;
			const int y1 = (y0 + 1 < sh) ? y0 + 1 : y0;
			const double f = sy - y0;
			const int cy0 = y0 >> 1, cy1 = y1 >> 1;
			for (int x = 0; x < sw; x++) {
				int Y0 = Yp[(size_t)y0 * ys + x], Y1 = Yp[(size_t)y1 * ys + x];
				int U0 = Up[(size_t)cy0 * cs + (x >> 1)], U1 = Up[(size_t)cy1 * cs + (x >> 1)];
				int V0 = Vp[(size_t)cy0 * cs + (x >> 1)], V1 = Vp[(size_t)cy1 * cs + (x >> 1)];
				int Y = (int)(Y0 + (Y1 - Y0) * f + 0.5);
				int U = (int)(U0 + (U1 - U0) * f + 0.5);
				int V = (int)(V0 + (V1 - V0) * f + 0.5);
				int r, g, b;
				Movie_YUVtoRGB(Y, U, V, limited, &r, &g, &b);
				row[x * 3] = (unsigned char)r;
				row[x * 3 + 1] = (unsigned char)g;
				row[x * 3 + 2] = (unsigned char)b;
			}
		}
	}

	// --- pass 2: horizontal scale + 555-LUT quantize into the page ---
	for (int dy = 0; dy < dh; dy++) {
		const unsigned char *row = rgb + (size_t)dy * sw * 3;
		unsigned char *drow = dst + (size_t)dy * dw;
		if (box_x) {
			for (int dx = 0; dx < dw; dx++) {
				int x0 = (int)((long)dx * sw / dw);
				int x1 = (int)((long)(dx + 1) * sw / dw);
				if (x1 <= x0) x1 = x0 + 1;
				if (x1 > sw) { x1 = sw; x0 = x1 - 1; }
				const int n = x1 - x0;
				int ar = 0, ag = 0, ab = 0;
				for (int x = x0; x < x1; x++) {
					ar += row[x * 3];
					ag += row[x * 3 + 1];
					ab += row[x * 3 + 2];
				}
				int r = ar / n, g = ag / n, b = ab / n;
				drow[dx] = p->lut[((r >> 3) << 10) | ((g >> 3) << 5) | (b >> 3)];
			}
		} else {
			// bilinear horizontal upscale
			for (int dx = 0; dx < dw; dx++) {
				double sx = ((double)dx + 0.5) * sw / dw - 0.5;
				if (sx < 0) sx = 0;
				if (sx > sw - 1) sx = sw - 1;
				const int x0 = (int)sx;
				const int x1 = (x0 + 1 < sw) ? x0 + 1 : x0;
				const double f = sx - x0;
				const unsigned char *a = row + x0 * 3;
				const unsigned char *b = row + x1 * 3;
				int r = (int)(a[0] + (b[0] - a[0]) * f + 0.5);
				int g = (int)(a[1] + (b[1] - a[1]) * f + 0.5);
				int bl = (int)(a[2] + (b[2] - a[2]) * f + 0.5);
				r = r < 0 ? 0 : (r > 255 ? 255 : r);
				g = g < 0 ? 0 : (g > 255 ? 255 : g);
				bl = bl < 0 ? 0 : (bl > 255 ? 255 : bl);
				drow[dx] = p->lut[((r >> 3) << 10) | ((g >> 3) << 5) | (bl >> 3)];
			}
		}
	}
}

/*---------------------------------------------------------------------------
 * Decoder feeding
 *-------------------------------------------------------------------------*/

// Make one decoded picture available in the fifo. Returns true on success.
// Feeding follows dav1d's documented send/get loop: on EAGAIN from
// dav1d_send_data, drain a picture and retry. Frames are wrapped (not copied)
// from the in-memory .RAV, so feeding is cheap; the fifo only ever holds what
// dav1d forced out while accepting our frames (bounded by its internal delay).
static bool Movie_EnsurePicture(MoviePlayer *p)
{
	if (p->fifo_n > 0) return true;
	for (;;) {
		if (p->fed < p->n_frames) {
			Dav1dData data;
			memset(&data, 0, sizeof data);
			if (dav1d_data_wrap(&data, p->file + p->frame_off[p->fed],
					(size_t)p->frame_size[p->fed], Movie_NoopFree, NULL) != 0) {
				p->failed = true;
				return false;
			}
			bool sent = false;
			int empty_drains = 0;
			for (;;) {
				int rc = dav1d_send_data(p->dav1d, &data);
				if (rc == 0) {
					sent = true;		// ownership passed to the library (no-op free cb)
					break;
				}
				if (rc != DAV1D_ERR(EAGAIN)) {
					dav1d_data_unref(&data);
					p->failed = true;
					return false;
				}
				Dav1dPicture pic;
				memset(&pic, 0, sizeof pic);
				int g = dav1d_get_picture(p->dav1d, &pic);
				if (g == 0) {
					Movie_FifoPush(p, &pic);
					empty_drains = 0;
					continue;
				}
				if (g != DAV1D_ERR(EAGAIN)) {
					dav1d_data_unref(&data);
					p->failed = true;
					return false;
				}
				if (++empty_drains > 64) {
					dav1d_data_unref(&data);
					p->failed = true;
					return false;
				}
				// send said EAGAIN, get said EAGAIN: retry the send
			}
			if (!sent) {
				p->failed = true;		// unreachable (loop only exits via sent/error)
				return false;
			}
			p->fed++;
			if (p->fifo_n > 0) return true;
			continue;					// need more frames to get a picture out
		}
		// end of stream: drain the remaining buffered pictures one at a time
		Dav1dPicture pic;
		memset(&pic, 0, sizeof pic);
		int g = dav1d_get_picture(p->dav1d, &pic);
		if (g == 0) {
			Movie_FifoPush(p, &pic);
			return p->fifo_n > 0 && !p->failed;
		}
		if (g == DAV1D_ERR(EAGAIN)) {
			p->drained_all = true;
			return false;
		}
		p->failed = true;
		return false;
	}
}

/*---------------------------------------------------------------------------
 * Audio
 *-------------------------------------------------------------------------*/

// Downmix frame `s` of a sch-channel PCM stream to destination channel c.
static long Movie_SampleChannel(const short *pcm, long s, int sch, int dch, int c)
{
	const short *f = pcm + (size_t)s * sch;
	if (dch == 1) {
		long acc = 0;
		for (int k = 0; k < sch; k++) acc += f[k];
		return acc / sch;
	}
	// map destination channel c onto the source range [c*sch/dch, (c+1)*sch/dch)
	int s0 = (int)((long)c * sch / dch);
	int s1 = (int)((long)(c + 1) * sch / dch);
	if (s1 <= s0) s1 = s0 + 1;
	if (s1 > sch) { s1 = sch; s0 = s1 - 1; }
	long acc = 0;
	for (int k = s0; k < s1; k++) acc += f[k];
	return acc / (s1 - s0);
}

// Decode every opus packet, convert to the primary buffer's format and start
// the secondary buffer. Returns false when audio is unavailable (the wall
// clock then paces the video instead).
static bool Movie_StartAudio(MoviePlayer *p)
{
	VQAConfig *cfg = &p->cfg;
	if (p->audio_packets <= 0) return false;
	if (cfg->SoundObject == NULL || cfg->PrimaryBufferPtr == NULL) return false;

	// 1) The primary buffer's format. Rather than calling IDirectSoundBuffer::
	// GetFormat (whose signature the Windows 10 SDK redefined to a 3-argument
	// form, an ABI hazard), use the game's own authoritative copy of it: WIN32LIB
	// keeps PrimaryBuffFormat in sync whenever the primary buffer is created or
	// its format is changed (Set_Primary_Buffer_Format uses exactly this global).
	// Fallback = the game default (STARTUP.CPP: Audio_Init(MainWindow, 16, false,
	// 11025*2, 0) = 22050 Hz mono s16).
	extern WAVEFORMATEX PrimaryBuffFormat;
	WAVEFORMATEX pf;
	memset(&pf, 0, sizeof pf);
	if (PrimaryBuffFormat.wFormatTag != WAVE_FORMAT_PCM
			|| PrimaryBuffFormat.wBitsPerSample != 16
			|| PrimaryBuffFormat.nChannels < 1 || PrimaryBuffFormat.nChannels > 2
			|| PrimaryBuffFormat.nSamplesPerSec < 8000
			|| PrimaryBuffFormat.nSamplesPerSec > OPUS_RATE) {
		pf.wFormatTag = WAVE_FORMAT_PCM;
		pf.nChannels = 1;
		pf.nSamplesPerSec = 22050;
	} else {
		pf = PrimaryBuffFormat;
	}
	pf.wBitsPerSample = 16;
	pf.nBlockAlign = (WORD)(pf.nChannels * 2);
	pf.nAvgBytesPerSec = pf.nSamplesPerSec * pf.nBlockAlign;
	pf.cbSize = 0;

	// 2) decode all opus packets -> 48 kHz PCM
	int oerr = 0;
	OpusDecoder *dec = opus_decoder_create(OPUS_RATE, (int)p->audio_channels, &oerr);
	if (oerr != 0 || dec == NULL) return false;
	long cap = p->audio_packets * 960 * p->audio_channels;		// samples; grown on demand
	short *pcm48 = (short *)malloc((size_t)cap * sizeof(short));
	if (pcm48 == NULL) {
		opus_decoder_destroy(dec);
		return false;
	}
	long nsamples = 0;											// frames (per channel)
	short tmp[5760 * 2];
	bool ok = true;
	for (long i = 0; i < p->audio_packets; i++) {
		long len = Movie_LE32(p->file + p->pkt_off[i]);
		int got = opus_decode(dec, p->file + p->pkt_off[i] + 4, (opus_int32)len,
				tmp, 5760, 0);
		if (got < 0) {
			ok = false;
			break;
		}
		if (nsamples + got > cap) {
			cap = (nsamples + got) * 2;
			short *n2 = (short *)realloc(pcm48, (size_t)cap * sizeof(short));
			if (n2 == NULL) {
				ok = false;
				break;
			}
			pcm48 = n2;
		}
		memcpy(pcm48 + (size_t)nsamples * p->audio_channels, tmp,
				(size_t)got * p->audio_channels * sizeof(short));
		nsamples += got;
	}
	opus_decoder_destroy(dec);
	if (!ok || nsamples == 0) {
		free(pcm48);
		return false;
	}

	// 3) downmix + linear resample 48000 -> primary rate
	const int sch = (int)p->audio_channels;
	const int dch = pf.nChannels;
	const long dframes = (long)((double)nsamples * pf.nSamplesPerSec / OPUS_RATE + 0.5);
	short *dst = (short *)malloc(((size_t)dframes * dch + 1) * sizeof(short));
	if (dst == NULL) {
		free(pcm48);
		return false;
	}
	for (long i = 0; i < dframes; i++) {
		double sp = (double)i * OPUS_RATE / pf.nSamplesPerSec;
		long i0 = (long)sp;
		double fr = sp - (double)i0;
		if (i0 > nsamples - 2) {
			i0 = nsamples - 2 < 0 ? 0 : nsamples - 2;
			fr = i0 < nsamples - 1 ? 1.0 : 0.0;
		}
		for (int c = 0; c < dch; c++) {
			long v0 = Movie_SampleChannel(pcm48, i0, sch, dch, c);
			long v1 = (fr > 0.0 && i0 + 1 < nsamples)
					? Movie_SampleChannel(pcm48, i0 + 1, sch, dch, c) : v0;
			long v = v0 + (long)((v1 - v0) * fr);
			if (v < -32768) v = -32768;
			if (v > 32767) v = 32767;
			dst[(size_t)i * dch + c] = (short)v;
		}
	}
	free(pcm48);

	// 4) secondary buffer + volume + play
	p->dstfmt = pf;
	p->pcm = dst;
	p->pcm_bytes = dframes * dch * (long)sizeof(short);
	p->dst_bytes_per_frame = (long)((double)pf.nAvgBytesPerSec / p->fps + 0.5);
	if (p->dst_bytes_per_frame < 1) p->dst_bytes_per_frame = 1;

	DSBUFFERDESC dsbd;
	memset(&dsbd, 0, sizeof dsbd);
	dsbd.dwSize = sizeof dsbd;
	dsbd.dwFlags = 0;
	dsbd.dwBufferBytes = ((size_t)p->pcm_bytes + pf.nBlockAlign - 1)
			/ pf.nBlockAlign * pf.nBlockAlign;
	dsbd.lpwfxFormat = &pf;
	if (cfg->SoundObject->CreateSoundBuffer(&dsbd, &p->sec, NULL) != DS_OK || p->sec == NULL) {
		p->sec = NULL;
		free(dst);
		p->pcm = NULL;
		p->pcm_bytes = 0;
		return false;
	}
	void *p1, *p2;
	DWORD l1, l2;
	if (p->sec->Lock(0, (DWORD)p->pcm_bytes, &p1, &l1, &p2, &l2, 0) == DS_OK) {
		memcpy(p1, dst, (size_t)l1);
		if (p2 != NULL && l2 > 0) {
			long rem = p->pcm_bytes - (long)l1;
			memcpy(p2, dst + l1, (size_t)(rem < (long)l2 ? rem : (long)l2));
		}
		p->sec->Unlock(p1, l1, p2, l2);
	}
	p->sec->SetVolume((LONG)Convert_HMI_To_Direct_Sound_Volume((int)Options.Volume));
	p->sec->Play(0, 0, 0);
	return true;
}

static void Movie_StopAudio(MoviePlayer *p)
{
	if (p->sec != NULL) {
		p->sec->Stop();
		p->sec->Release();
		p->sec = NULL;
	}
	free(p->pcm);
	p->pcm = NULL;
	p->pcm_bytes = 0;
	p->audio_on = false;
}

/*---------------------------------------------------------------------------
 * VQA API
 *-------------------------------------------------------------------------*/

void VQA_INIConfig(VQAConfig *)
{
	// The game only ever calls VQA_DefaultConfig; there is no VQA32.INI to read.
}

void VQA_DefaultConfig(VQAConfig * config)
{
	if (config) memset(config, 0, sizeof(VQAConfig));
}

VQAHandle * VQA_Alloc(void)
{
	MoviePlayer *p = new MoviePlayer();
	if (p == NULL) return NULL;
	return &p->handle;
}

void VQA_Free(VQAHandle *vqa)
{
	MoviePlayer *p = (MoviePlayer *)vqa;
	if (p == NULL) return;
	VQA_Close(vqa);
	delete p;
}

void VQA_Reset(VQAHandle *vqa)
{
	MoviePlayer *p = (MoviePlayer *)vqa;
	if (p == NULL || !p->opened) return;
	// Restart playback state (the decoder itself stays usable: frame 0 is a
	// keyframe, so re-feeding the stream from the start is well-defined).
	while (p->fifo_n > 0) dav1d_picture_unref(&p->fifo[--p->fifo_n]);
	p->fed = 0;
	p->drawn = 0;
	p->drained_all = false;
	p->failed = false;
	p->stop_requested = false;
}

void VQA_InitAsDOS(VQAHandle *)
{
}

void VQA_Init(VQAHandle *, long (*)(VQAHandle *, long, void *, long))
{
	// The backend loads the whole .RAV itself (CCFileClass, mixfile-aware);
	// the caller's IO handler (MixFileHandler) is not needed.
}

unsigned char *VQA_GetPalette(VQAHandle *vqa)
{
	MoviePlayer *p = (MoviePlayer *)vqa;
	if (p == NULL || !p->opened) return NULL;
	return p->pal8;
}

long VQA_GetPaletteSize(VQAHandle *vqa)
{
	MoviePlayer *p = (MoviePlayer *)vqa;
	if (p == NULL || !p->opened) return 0;
	return 768;
}

void VQA_Set_DrawBuffer(VQAHandle *vqa, unsigned char *buffer,
		unsigned long width, unsigned long height, long xpos, long ypos)
{
	MoviePlayer *p = (MoviePlayer *)vqa;
	if (p == NULL || !p->opened) return;
	p->cfg.ImageBuf = buffer;
	p->cfg.ImageWidth = (long)width;
	p->cfg.ImageHeight = (long)height;
	(void)xpos;
	(void)ypos;
}

long VQA_Open(VQAHandle *vqa, char const *filename, VQAConfig *config)
{
	MoviePlayer *p = (MoviePlayer *)vqa;
	if (p == NULL || config == NULL || p->opened) return -1;
	p->cfg = *config;

	// Resolve the movie: "NAME.VQA" (what Play_Movie/Open_Movie pass) maps to
	// movies\NAME.RAV; any other name is tried as-is (lets the self-test and
	// future callers point directly at a .RAV).
	char base[_MAX_FNAME + 1];
	Movie_BaseName(filename, base, sizeof base);
	char ravpath[_MAX_PATH + 16];
	_makepath(ravpath, NULL, "movies", base, ".RAV");

	CCFileClass file(ravpath);
	if (!file.Is_Available()) {
		file.Set_Name(filename);
	}
	if (!file.Is_Available()) return -1;

	long sz = file.Size();
	if (sz <= RAV_HEADER_LEN) return -1;
	unsigned char *buf = (unsigned char *)malloc((size_t)sz);
	if (buf == NULL) return -1;
	if (file.Open(READ) == -1) {
		free(buf);
		return -1;
	}
	long got = file.Read(buf, sz);
	file.Close();
	if (got != sz) {
		free(buf);
		return -1;
	}
	p->file = buf;
	p->file_size = sz;

	// --- RAV1 header ---
	if (memcmp(buf, RAV_MAGIC, 4) != 0) goto fail;
	p->video_off = Movie_LE32(buf + 4);
	p->video_size = Movie_LE32(buf + 8);
	p->audio_off = Movie_LE32(buf + 12);
	p->audio_size = Movie_LE32(buf + 16);
	long pal_off = Movie_LE32(buf + 20);
	long pal_size = Movie_LE32(buf + 24);
	// (offsets 28/32: reserved, ignored)
	if (p->video_off + p->video_size > sz || p->audio_off + p->audio_size > sz
			|| pal_off + pal_size > sz || pal_size != 768) {
		goto fail;
	}

	if (Movie_ParseIVF(p) != 0) goto fail;
	if (Movie_ParseAudio(p) != 0) goto fail;
	p->pal8 = buf + pal_off;
	Movie_BuildPalette(p);

	// renderer scratch: vid_w columns x destination height
	p->rgb = (unsigned char *)malloc((size_t)p->vid_w * (size_t)p->cfg.ImageHeight * 3);
	if (p->rgb == NULL) goto fail;

	Dav1dSettings settings;
	dav1d_default_settings(&settings);
	if (dav1d_open(&p->dav1d, &settings) != 0) goto fail;

	p->opened = true;

	// Upload the movie palette through the game's standard path: WINSTUB.CPP's
	// Check_VQ_Palette_Set (called from VQ_Call_Back before the first blit)
	// applies it via SetPalette (6-bit mask + luminance boost + Set_Palette).
	Flag_To_Set_Palette(p->pal6, 768,
			(p->cfg.OptionFlags & VQAOPTF_SLOWPAL) ? 1 : 0);
	return 0;

fail:
	// Free the partial state (no goto-fail point is reached after a successful
	// dav1d_open / fifo / audio allocation, so only the parse buffers exist).
	free(p->file);		p->file = NULL;
	free(p->frame_off);	p->frame_off = NULL;
	p->frame_size = NULL;
	free(p->rgb);		p->rgb = NULL;
	free(p->pkt_off);	p->pkt_off = NULL;
	return -1;
}

void VQA_Close(VQAHandle *vqa)
{
	MoviePlayer *p = (MoviePlayer *)vqa;
	if (p == NULL || !p->opened) return;

	Movie_StopAudio(p);
	if (g_playing == p) g_playing = NULL;

	while (p->fifo_n > 0) dav1d_picture_unref(&p->fifo[--p->fifo_n]);
	if (p->dav1d != NULL) {
		dav1d_close(&p->dav1d);
		p->dav1d = NULL;
	}
	free(p->file);		p->file = NULL;
	free(p->frame_off);	p->frame_off = NULL;
	p->frame_size = NULL;
	free(p->rgb);		p->rgb = NULL;
	free(p->pkt_off);	p->pkt_off = NULL;
	free(p->fifo);		p->fifo = NULL;
	p->fifo_n = p->fifo_cap = 0;
	p->pal8 = NULL;
	p->opened = false;
}

long VQA_Play(VQAHandle *vqa, long mode)
{
	MoviePlayer *p = (MoviePlayer *)vqa;
	if (p == NULL || !p->opened) return -1;
	if (mode != VQAMODE_RUN) return -1;		// the game only ever uses VQAMODE_RUN

	g_playing = p;
	p->fed = 0;
	p->drawn = 0;
	p->drained_all = false;
	p->failed = false;
	p->stop_requested = false;
	p->fifo_n = 0;
	p->audio_paused = false;
	p->audio_finished = false;
	p->saved_pos = 0;
	p->clock_ms = timeGetTime();
	p->clock_frame = 0;

	p->audio_on = false;
	if (p->cfg.OptionFlags & VQAOPTF_AUDIO) {
		p->audio_on = Movie_StartAudio(p);		// false -> wall clock paces the video
	}

	const double fps = p->fps;

	while (!p->stop_requested) {
		// ---- target frame: audio play cursor, else pause-aware wall clock ----
		long target;
		if (p->audio_on && !p->audio_paused && !p->audio_finished) {
			DWORD pos = 0;
			if (p->sec->GetCurrentPosition(NULL, &pos) == DS_OK) {
				target = (long)((double)pos / (double)p->dst_bytes_per_frame);
			} else {
				target = p->drawn;
			}
			DWORD st = 0;
			if (p->sec->GetStatus(&st) == DS_OK && (st & DSBSTATUS_PLAYING) == 0) {
				// one-shot track reached its end: finish the video on the wall clock
				p->audio_finished = true;
				p->clock_ms = timeGetTime();
				p->clock_frame = p->drawn;
			}
		} else {
			// Wall clock (audio off / paused / finished). clock_ms/clock_frame is
			// the anchor; VQA_PauseAudio/VQA_ResumeAudio shifts clock_ms over the
			// pause, and the audio-finished transition re-anchors it here above.
			unsigned long el = timeGetTime() - p->clock_ms;
			target = p->clock_frame + (long)((double)el * fps / 1000.0);
		}

		// ---- draw up to the target ----
		bool drew_any = false;
		while (p->drawn < target && p->drawn < p->n_frames && !p->stop_requested) {
			if (!Movie_EnsurePicture(p)) break;			// EOF or decode failure
			Dav1dPicture pic;
			Movie_FifoPop(p, &pic);
			Movie_RenderPicture(p, &pic);
			dav1d_picture_unref(&pic);
			p->drawn++;
			drew_any = true;
			if (p->cfg.DrawerCallback != NULL) {
				if (p->cfg.DrawerCallback(p->cfg.ImageBuf, p->drawn - 1) != 0) {
					p->stop_requested = true;				// ESC / caller asked to stop
					break;
				}
			}
		}

		if (p->stop_requested) break;
		if (p->failed) break;
		if (p->drawn >= p->n_frames || p->drained_all) {
			// Video content exhausted. With audio, the audio track is the remaining
			// master clock (hold the last frame until it ends - this also covers
			// AV1 show_existing_frame units, which decode to no new picture);
			// without audio the movie simply ends here.
			if (!p->audio_on || p->audio_finished) break;
			Sleep(10);
			continue;
		}
		if (!drew_any) Sleep(4);							// pacing / waiting for the decoder
	}

	// Diagnostic (2026-12-12): log every non-ESC exit that stopped before the
	// last declared frame -- "briefing never seen / no cursor after the opening
	// movie" led here (SOVIET1: 5851 declared frames, playback ended after ~11 s).
	// Appended to MOVIEPLAY.LOG so repeated plays all show up.
	if (!p->stop_requested && (p->drawn < p->n_frames || p->failed)) {
		FILE *mf = fopen("MOVIEPLAY.LOG", "a");
		if (mf != NULL) {
			fprintf(mf, "VQA_Play early end: drawn=%d/%d failed=%d drained_all=%d "
				"audio_on=%d audio_finished=%d vid=%dx%d\n",
				(int)p->drawn, (int)p->n_frames, p->failed ? 1 : 0,
				p->drained_all ? 1 : 0, p->audio_on ? 1 : 0,
				p->audio_finished ? 1 : 0, p->vid_w, p->vid_h);
			fclose(mf);
		}
	}

	Movie_StopAudio(p);
	if (g_playing == p) g_playing = NULL;

	while (p->fifo_n > 0) dav1d_picture_unref(&p->fifo[--p->fifo_n]);

	return (p->failed && p->drawn == 0) ? -1 : 0;
}

long VQA_SeekFrame(VQAHandle *, long, long)
{
	return -1;		// not supported (the game never seeks within a movie)
}

long VQA_SetStop(VQAHandle *vqa, long stop)
{
	MoviePlayer *p = (MoviePlayer *)vqa;
	if (p == NULL || !p->opened) return -1;
	p->stop_requested = (stop != 0);
	return 0;
}

void VQA_GetInfo(VQAHandle *vqa, VQAInfo *info)
{
	MoviePlayer *p = (MoviePlayer *)vqa;
	if (p == NULL || info == NULL) return;
	memset(info, 0, sizeof *info);
	if (p->opened) {
		info->NumFrames = p->n_frames;
		info->ImageWidth = p->cfg.ImageWidth;
		info->ImageHeight = p->cfg.ImageHeight;
		info->ImageBuf = p->cfg.ImageBuf;
	}
}

void VQA_GetStats(VQAHandle *vqa, VQAStatistics *stats)
{
	MoviePlayer *p = (MoviePlayer *)vqa;
	if (p == NULL || stats == NULL) return;
	memset(stats, 0, sizeof *stats);
	if (p->opened) {
		stats->FramesDrawn = p->drawn;
	}
}

char *VQA_Version(void)
{
	return "RAV1 dav1d/opus backend";
}

char *VQA_IDString(void)
{
	return "RAV";
}

/*---------------------------------------------------------------------------
 * Focus-loss pause/resume (handle-less; WINSTUB.CPP / CONQUER.CPP contract)
 *-------------------------------------------------------------------------*/

void VQA_PauseAudio(void)
{
	MoviePlayer *p = g_playing;
	if (p == NULL || p->audio_paused) return;			// idempotent: Check_For_Focus_Loss
	p->audio_paused = true;								// re-calls VQA_PauseAudio on regain
	p->pause_ms = timeGetTime();
	if (p->sec != NULL) {
		DWORD pos = 0;
		if (p->sec->GetCurrentPosition(NULL, &pos) == DS_OK) {
			p->saved_pos = (long)pos;
		}
		p->sec->Stop();
	}
}

void VQA_ResumeAudio(void)
{
	MoviePlayer *p = g_playing;
	if (p == NULL || !p->audio_paused) return;
	p->audio_paused = false;
	p->clock_ms += timeGetTime() - p->pause_ms;			// keep the wall clock pause-aware
	if (p->sec != NULL) {
		p->sec->SetCurrentPosition((DWORD)p->saved_pos);
		p->sec->Play(0, 0, 0);
	}
}

/*---------------------------------------------------------------------------
 * RA_MOVIE_TEST env-gated headless self-test (hooked from CONQUER.CPP's
 * Main_Game, same pattern as RA_WINTEST). Plays a capped number of frames of
 * a few representative .RAV movies through the real playback path and logs
 * to MOVIES_TEST.LOG; RA_MOVIE_TEST=ALL instead plays every movie in
 * movies\*.RAV at the real in-game 640x400 geometry (full-cache pass,
 * 2026-12-12). Exit code: 0 = all ok, 1 = a movie failed, 4 = no log.
 *-------------------------------------------------------------------------*/

static long MovieTest_frames = 0;
static long MovieTest_content = 0;
static long MovieTest_cap = 90;

// RA_MOVIE_DUMP=1: write the first frames of the rendered page (raw palette
// indices) to dump\<NAME>_<W>x<H>_<nn>.raw so they can be compared offline
// against an ffmpeg reference downscale (the model/test can't eyeball images).
static bool MovieTest_dump = false;
static int MovieTest_dump_n = 0;
static int MovieTest_dump_w = 0, MovieTest_dump_h = 0;
static char MovieTest_dump_name[64];
// Page geometry of the current test pass. The "is anything drawn" check in
// MovieTest_CallBack samples the whole page with it (2026-12-12: CRONFAIL has
// a black letterbox in its top rows, so a top-rows-only sample false-FAILed
// it even though the movie decodes and renders fine).
static int MovieTest_w = 320, MovieTest_h = 200;

static void MovieTest_DumpFrame(unsigned char *screen, long frame)
{
	if (MovieTest_dump_name[0] == '\0') return;			// movie not selected for dumping
	// dump the first frames plus a few mid/late ones (the open is a fade-in,
	// frames 0-2 are black; the interesting content is later)
	static long const want[] = { 0, 29, 59, 88 };
	bool hit = false;
	for (int i = 0; i < 4; i++) if (frame == want[i]) hit = true;
	if (!hit) return;
	char path[_MAX_PATH];
	char fnum[16];
	_snprintf(fnum, sizeof fnum, "_%03ld", frame);
	_makepath(path, NULL, "dump", MovieTest_dump_name, ".RAW");
	// append the frame number before the extension
	char *dot = strrchr(path, '.');
	size_t blen = (size_t)(dot - path);
	char full[_MAX_PATH];
	_snprintf(full, sizeof full, "%.*s%s%s", (int)blen, path, fnum, dot);
	FILE *f = fopen(full, "wb");
	if (f != NULL) {
		fwrite(screen, 1, (size_t)MovieTest_dump_w * MovieTest_dump_h, f);
		fclose(f);
	}
}

// RA_MOVIE_DUMP=1 also runs the real 320x200->640x400 movie upscale that
// VQ_Call_Back performs (Interpolate_2X_Scale with CopyType=1, reading the
// PaletteInterpolationTable Movie_BuildPalette built at open) and dumps the
// SeenBuff result, so the interpolation stage -- previously only verified by
// inspection -- can be checked numerically offline against a Python model of
// the same pipeline. File: 12-byte header {Width, XAdd, Pitch} (int32 each),
// then min(SeenBuff height, 400) rows of Width bytes, gathered from the live
// row stride so the layout is independent of the viewport geometry.
static bool MovieTest_interp = false;

static void MovieTest_DumpSeenBuff(long frame)
{
	if (!MovieTest_interp || MovieTest_dump_name[0] == '\0') return;
	static long const want[] = { 0, 29, 59, 88 };
	bool hit = false;
	for (int i = 0; i < 4; i++) if (frame == want[i]) hit = true;
	if (!hit) return;

	const int w = SeenBuff.Get_Width();
	const int xadd = SeenBuff.Get_XAdd();
	const int pitch = SeenBuff.Get_Pitch();
	const int stride = w + xadd + pitch;
	unsigned char *base = (unsigned char *)SeenBuff.Get_Offset();
	if (w <= 0 || stride <= 0 || base == NULL) return;
	int rows = SeenBuff.Get_Height();
	if (rows > 400) rows = 400;				// the upscale fills 2*200 rows

	char path[_MAX_PATH];
	char fnum[16];
	_snprintf(fnum, sizeof fnum, "_%03ld", frame);
	_makepath(path, NULL, "dump", MovieTest_dump_name, ".RAW");
	char *dot = strrchr(path, '.');
	size_t blen = (size_t)(dot - path);
	char full[_MAX_PATH];
	_snprintf(full, sizeof full, "%.*sSEEN%s%s", (int)blen, path, fnum, dot);

	FILE *f = fopen(full, "wb");
	if (f == NULL) return;
	int hdr[3] = { w, xadd, pitch };
	fwrite(hdr, 1, sizeof hdr, f);
	for (int y = 0; y < rows; y++) {
		fwrite(base + (size_t)y * stride, 1, (size_t)w, f);
	}
	fclose(f);
}

static long MovieTest_CallBack(unsigned char *screen, long frame)
{
	MovieTest_frames++;
	if (MovieTest_dump) MovieTest_DumpFrame(screen, frame);
	if (MovieTest_interp) {
		// Run the real movie upscale exactly like VQ_Call_Back (CONQUER.CPP)
		// does, then dump the SeenBuff result for offline comparison.
		if (SysMemPage.Get_Width() == 320 && SysMemPage.Get_Height() == 200) {
			memcpy((void *)(intptr_t)SysMemPage.Get_Offset(), screen, (size_t)320 * 200);
			CopyType = 1;
			Interpolate_2X_Scale(&SysMemPage, &SeenBuff, NULL);
			CopyType = 0;
			MovieTest_DumpSeenBuff(frame);
		}
	}
	// crude "is anything drawn" check: scan the whole page for non-zero pixels
	// (stride 61 is coprime with both 320*200 and 640*400, so the 4096 samples
	// spread over the entire buffer instead of only its first ~28 KB)
	const unsigned char *s = screen;
	const size_t npix = (size_t)MovieTest_w * (size_t)MovieTest_h;
	for (int i = 0; i < 4096; i++) {
		if (s[(size_t)i * 61 % npix] != 0) {
			MovieTest_content++;
			break;
		}
	}
	if (MovieTest_frames >= MovieTest_cap) return 1;		// stop like ESC would
	return 0;
}

/***************************************************************************
 * MovieTest_RunAll -- RA_MOVIE_TEST=ALL: full-cache regression pass.      *
 *                                                                         *
 *   Enumerates movies\*.RAV and plays every movie through the real path   *
 *   at the geometry the game actually uses (640x400; Play_Movie sets       *
 *   IsVQ640 for every movie since 2026-12-12), silent, capped at          *
 *   MovieTest_cap frames. Added 2026-12-12 for the 89-movie batch         *
 *   transcode: proves open + dav1d decode + scale + quantize for the      *
 *   whole cache (incl. the 4K/1080p sources), not just the fixed list.    *
 *   Logs to MOVIES_TEST.LOG; exit 0 = all ok, 1 = failures/no cache.      *
 ***************************************************************************/
static int MovieTest_RunAll(FILE *log)
{
	int failures = 0, total = 0;
	WIN32_FIND_DATAA ffd;
	HANDLE h = FindFirstFileA("movies\\*.RAV", &ffd);
	if (h == INVALID_HANDLE_VALUE) {
		fprintf(log, "RA_MOVIE_TEST=ALL: no movies\\*.RAV found\n");
		return 1;
	}
	static unsigned char page640[640 * 400];
	do {
		if (ffd.cFileName[0] == '.') continue;
		char name[_MAX_FNAME];
		char *dot = strrchr(ffd.cFileName, '.');
		int baselen = dot ? (int)(dot - ffd.cFileName) : (int)strlen(ffd.cFileName);
		if (baselen >= _MAX_FNAME) baselen = _MAX_FNAME - 1;
		memcpy(name, ffd.cFileName, (size_t)baselen);
		name[baselen] = '\0';

		total++;
		char fname[_MAX_FNAME + _MAX_EXT];
		_makepath(fname, NULL, NULL, name, ".VQA");	// VQA_Open maps this to movies\<NAME>.RAV

		VQAHandle *vqa = VQA_Alloc();
		if (vqa == NULL) {
			fprintf(log, "%s: VQA_Alloc failed\n", name);
			failures++;
			continue;
		}
		VQA_Init(vqa, NULL);
		memset(page640, 0, sizeof page640);
		VQAConfig cfg;
		VQA_DefaultConfig(&cfg);
		cfg.DrawerCallback = MovieTest_CallBack;
		cfg.ImageWidth = 640;
		cfg.ImageHeight = 400;
		cfg.ImageBuf = page640;
		cfg.OptionFlags &= ~VQAOPTF_AUDIO;			// silent: picture path only
		MovieTest_w = 640; MovieTest_h = 400;

		MovieTest_dump = false;
		MovieTest_dump_name[0] = '\0';
		MovieTest_frames = 0;
		MovieTest_content = 0;
		if (VQA_Open(vqa, fname, &cfg) != 0) {
			fprintf(log, "%-12s: OPEN FAILED (movies\\%s.RAV)\n", name, name);
			failures++;
			VQA_Free(vqa);
			continue;
		}
		long rc = VQA_Play(vqa, VQAMODE_RUN);
		VQA_Close(vqa);
		VQA_Free(vqa);
		bool ok = (rc == 0 && MovieTest_frames > 0 && MovieTest_content > 0);
		if (!ok) failures++;
		fprintf(log, "%-12s: rc=%ld frames=%ld with_content=%ld -> %s\n",
				name, rc, MovieTest_frames, MovieTest_content, ok ? "OK" : "FAIL");
	} while (FindNextFileA(h, &ffd));
	FindClose(h);

	fprintf(log, "RA_MOVIE_TEST=ALL: %d movie%s, %d failure%s\n",
			total, total == 1 ? "" : "s", failures, failures == 1 ? "" : "s");
	return failures == 0 ? 0 : 1;
}

int MovieTest_Run(void)
{
	FILE *log = fopen("MOVIES_TEST.LOG", "w");
	if (log == NULL) return 4;

	// RA_MOVIE_TEST=ALL: full-cache pass over movies\*.RAV instead of the
	// fixed representative list below.
	{
		const char *mode = getenv("RA_MOVIE_TEST");
		if (mode && !_stricmp(mode, "ALL")) {
			int rc = MovieTest_RunAll(log);
			fclose(log);
			return rc;
		}
	}

	fprintf(log, "RA_MOVIE_TEST: .RAV movie cache self-test (%d frames per movie)\n",
			(int)MovieTest_cap);

	static char const * const tests[] = {
		"FROZEN", "SIZZLE", "AAGUN", "ALLY1",			// original verification set
		"ALLY2", "REDINTRO", "MONTPASS", "MCV",			// M2 briefing chain + startup intro
		"SIZZLE2",										// title-screen animation (SEL_INTRO)
	};
	const int ntests = (int)(sizeof tests / sizeof tests[0]);
	int failures = 0;

	MovieTest_dump = (getenv("RA_MOVIE_DUMP") != NULL);
	if (MovieTest_dump) _mkdir("dump");

	for (int t = 0; t < ntests; t++) {
		char fname[_MAX_FNAME + _MAX_EXT];
		_makepath(fname, NULL, NULL, tests[t], ".VQA");	// VQA_Open maps this to movies\<NAME>.RAV

		VQAHandle *vqa = VQA_Alloc();
		if (vqa == NULL) {
			fprintf(log, "%s: VQA_Alloc failed\n", tests[t]);
			failures++;
			continue;
		}
		VQA_Init(vqa, NULL);

		static unsigned char page[320 * 200];
		memset(page, 0, sizeof page);
		VQAConfig cfg;
		VQA_DefaultConfig(&cfg);
		cfg.DrawerCallback = MovieTest_CallBack;
		cfg.ImageWidth = 320;
		cfg.ImageHeight = 200;
		cfg.ImageBuf = page;
		MovieTest_w = 320; MovieTest_h = 200;
		if (MovieTest_dump && (!strcmp(tests[t], "ALLY2") || !strcmp(tests[t], "REDINTRO"))) {
			MovieTest_dump = true;
			MovieTest_dump_n = 0;
			MovieTest_dump_w = 320;
			MovieTest_dump_h = 200;
			_snprintf(MovieTest_dump_name, sizeof MovieTest_dump_name, "%s_320x200", tests[t]);
			MovieTest_interp = true;					// also verify the 640x400 upscale stage
		} else {
			MovieTest_dump_name[0] = '\0';				// no stale dumps for other movies
			MovieTest_interp = false;
		}
		if (!Debug_Quiet && Get_Digi_Handle() != -1) {
			cfg.OptionFlags |= VQAOPTF_AUDIO;
			cfg.SoundObject = SoundObject;
			cfg.PrimaryBufferPtr = PrimaryBufferPtr;
		}

		if (VQA_Open(vqa, fname, &cfg) != 0) {
			fprintf(log, "%s: OPEN FAILED (is movies\\%s.RAV present?)\n", tests[t], tests[t]);
			failures++;
			VQA_Free(vqa);
			continue;
		}

		MovieTest_frames = 0;
		MovieTest_content = 0;
		const bool want_audio = (cfg.OptionFlags & VQAOPTF_AUDIO) != 0;
		long rc = VQA_Play(vqa, VQAMODE_RUN);
		VQA_Close(vqa);
		VQA_Free(vqa);

		fprintf(log, "%s: rc=%ld frames=%ld with_content=%ld audio_req=%d -> %s\n",
				tests[t], rc, MovieTest_frames, MovieTest_content, (int)want_audio,
				(rc == 0 && MovieTest_frames > 0 && MovieTest_content > 0) ? "OK" : "FAIL");
		if (rc != 0 || MovieTest_frames <= 0 || MovieTest_content <= 0) failures++;
	}

	// Extra pass: render EVERY movie at the 640x400 VQ640 geometry the game now
	// uses for all of them (Play_Movie sets IsVQ640 unconditionally), with failure
	// counting. The 720x396 and 320x156 sources in particular were only ever
	// exercised at 320x200 before, so this is the pass that proves the real
	// in-game path for every movie in the cache.
	if (MovieTest_dump) {
		MovieTest_interp = false;						// no interpolation on the VQ640 path
		static unsigned char page640[640 * 400];
		const int n640 = (int)(sizeof tests / sizeof tests[0]);
		for (int t = 0; t < n640; t++) {
			char fname[_MAX_FNAME + _MAX_EXT];
			_makepath(fname, NULL, NULL, tests[t], ".VQA");
			VQAHandle *vqa = VQA_Alloc();
			if (vqa == NULL) { failures++; continue; }
			VQA_Init(vqa, NULL);
			memset(page640, 0, sizeof page640);
			VQAConfig cfg;
			VQA_DefaultConfig(&cfg);
			cfg.DrawerCallback = MovieTest_CallBack;
			cfg.ImageWidth = 640;
			cfg.ImageHeight = 400;
			cfg.ImageBuf = page640;
			cfg.OptionFlags &= ~VQAOPTF_AUDIO;		// silent: we only want the picture
			MovieTest_w = 640; MovieTest_h = 400;
			MovieTest_dump_n = 0;
			MovieTest_dump_w = 640;
			MovieTest_dump_h = 400;
			_snprintf(MovieTest_dump_name, sizeof MovieTest_dump_name, "%s_640x400", tests[t]);
			if (VQA_Open(vqa, fname, &cfg) == 0) {
				MovieTest_frames = 0;
				MovieTest_content = 0;
				long rc64 = VQA_Play(vqa, VQAMODE_RUN);
				fprintf(log, "%s_640x400: rc=%ld frames=%ld with_content=%ld -> %s\n",
						tests[t], rc64, MovieTest_frames, MovieTest_content,
						(rc64 == 0 && MovieTest_frames > 0 && MovieTest_content > 0) ? "OK" : "FAIL");
				if (rc64 != 0 || MovieTest_frames <= 0 || MovieTest_content <= 0) failures++;
			} else {
				fprintf(log, "%s_640x400: OPEN FAILED\n", tests[t]);
				failures++;
			}
			VQA_Close(vqa);
			VQA_Free(vqa);
		}
	}

	fprintf(log, "RA_MOVIE_TEST: %s (%d failure%s)\n",
			failures == 0 ? "PASS" : "FAIL", failures, failures == 1 ? "" : "s");
	fclose(log);
	return failures == 0 ? 0 : 1;
}