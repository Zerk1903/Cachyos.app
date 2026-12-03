#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
AC3 FPS Bulucu
--------------
AC3 dosyasının içinde fps bilgisi yoktur. Bu program:
  1) AC3 frame'lerini sayarak sesin kesin süresini bulur,
  2) Referans videonun süresi ve fps'i ile karşılaştırarak
     sesin hangi fps'e göre hazırlandığını (23.976 / 24 / 25 ...) tahmin eder.

Referans için ffprobe (FFmpeg) varsa video dosyası seçilebilir,
yoksa süre ve fps elle girilebilir.
"""
import json
import os
import shutil
import subprocess
import tkinter as tk
from tkinter import filedialog, ttk, messagebox

# AC3 frame boyutu tablosu (16-bit word cinsinden), frmsizecod 0..37
FRAME_WORDS = {
    0: [64, 64, 80, 80, 96, 96, 112, 112, 128, 128, 160, 160, 192, 192, 224, 224,
        256, 256, 320, 320, 384, 384, 448, 448, 512, 512, 640, 640, 768, 768,
        896, 896, 1024, 1024, 1152, 1152, 1280, 1280],           # 48 kHz
    1: [69, 70, 87, 88, 104, 105, 121, 122, 139, 140, 174, 175, 208, 209, 243, 244,
        278, 279, 348, 349, 417, 418, 487, 488, 557, 558, 696, 697, 835, 836,
        975, 976, 1114, 1115, 1253, 1254, 1393, 1394],           # 44.1 kHz
    2: [96, 96, 120, 120, 144, 144, 168, 168, 192, 192, 240, 240, 288, 288, 336, 336,
        384, 384, 480, 480, 576, 576, 672, 672, 768, 768, 960, 960, 1152, 1152,
        1344, 1344, 1536, 1536, 1728, 1728, 1920, 1920],         # 32 kHz
}
SAMPLE_RATES = {0: 48000, 1: 44100, 2: 32000}
BITRATES = [32, 32, 40, 40, 48, 48, 56, 56, 64, 64, 80, 80, 96, 96, 112, 112,
            128, 128, 160, 160, 192, 192, 224, 224, 256, 256, 320, 320, 384, 384,
            448, 448, 512, 512, 576, 576, 640, 640]

KNOWN_FPS = [23.976, 24.0, 25.0, 29.970, 30.0]


def analyze_ac3(path):
    """AC3 frame'lerini sayar. (frame_sayisi, sample_rate, bitrate_kbps, sure_sn) döner."""
    size = os.path.getsize(path)
    frames = 0
    fs = None
    bitrate = None
    with open(path, "rb") as f:
        pos = 0
        while pos + 7 < size:
            f.seek(pos)
            h = f.read(8)
            if len(h) < 8:
                break
            if h[0] == 0x0B and h[1] == 0x77:
                fscod = h[4] >> 6
                frmsizecod = h[4] & 0x3F
                bsid = h[5] >> 3
                if fscod < 3 and frmsizecod <= 37 and bsid <= 8:
                    if fs is None:
                        fs = SAMPLE_RATES[fscod]
                        bitrate = BITRATES[frmsizecod]
                    pos += FRAME_WORDS[fscod][frmsizecod] * 2
                    frames += 1
                    continue
            pos += 1  # senkron kaybı: bayt bayt ilerle
    if not frames:
        raise ValueError("Geçerli AC3 frame'i bulunamadı (E-AC3 / bozuk dosya olabilir).")
    duration = frames * 1536 / fs
    return frames, fs, bitrate, duration


def probe_video(path):
    """ffprobe ile (sure_sn, fps) döner."""
    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        raise RuntimeError("ffprobe bulunamadı. Süreyi ve fps'i elle girin.")
    cmd = [ffprobe, "-v", "error", "-select_streams", "v:0",
           "-show_entries", "stream=r_frame_rate:format=duration",
           "-of", "json", path]
    out = subprocess.run(cmd, capture_output=True, text=True, check=True).stdout
    data = json.loads(out)
    num, den = data["streams"][0]["r_frame_rate"].split("/")
    fps = float(num) / float(den)
    return float(data["format"]["duration"]), fps


def parse_time(s):
    """'1:42:30.5', '42:30' veya saniye cinsinden sayıyı saniyeye çevirir."""
    s = s.strip().replace(",", ".")
    parts = s.split(":")
    sec = 0.0
    for p in parts:
        sec = sec * 60 + float(p)
    return sec


def fmt_time(sec):
    h, r = divmod(sec, 3600)
    m, s = divmod(r, 60)
    return f"{int(h)}:{int(m):02d}:{s:06.3f}"


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("AC3 FPS Bulucu")
        self.geometry("640x520")
        self.ac3_var = tk.StringVar()
        self.vid_var = tk.StringVar()
        self.dur_var = tk.StringVar()
        self.fps_var = tk.StringVar(value="23.976")
        self.ac3_duration = None
        self._build()

    def _build(self):
        pad = {"padx": 8, "pady": 4}
        frm = ttk.Frame(self)
        frm.pack(fill="x", **pad)

        ttk.Label(frm, text="AC3 dosyası:").grid(row=0, column=0, sticky="w")
        ttk.Entry(frm, textvariable=self.ac3_var, width=55).grid(row=0, column=1, **pad)
        ttk.Button(frm, text="Seç", command=self.pick_ac3).grid(row=0, column=2)

        ttk.Label(frm, text="Video (ops.):").grid(row=1, column=0, sticky="w")
        ttk.Entry(frm, textvariable=self.vid_var, width=55).grid(row=1, column=1, **pad)
        ttk.Button(frm, text="Seç", command=self.pick_video).grid(row=1, column=2)

        ref = ttk.LabelFrame(self, text="Referans (video süresi + video fps)")
        ref.pack(fill="x", **pad)
        ttk.Label(ref, text="Video süresi (s:dk:sn):").grid(row=0, column=0, sticky="w", **pad)
        ttk.Entry(ref, textvariable=self.dur_var, width=18).grid(row=0, column=1, **pad)
        ttk.Label(ref, text="Video fps:").grid(row=0, column=2, sticky="w", **pad)
        ttk.Combobox(ref, textvariable=self.fps_var, width=10,
                     values=["23.976", "24", "25", "29.97", "30"]).grid(row=0, column=3, **pad)

        ttk.Button(self, text="Analiz Et", command=self.run).pack(pady=6)

        self.out = tk.Text(self, height=18, font=("Consolas", 10), wrap="word")
        self.out.pack(fill="both", expand=True, **pad)

    def pick_ac3(self):
        p = filedialog.askopenfilename(filetypes=[("AC3", "*.ac3"), ("Tümü", "*.*")])
        if p:
            self.ac3_var.set(p)

    def pick_video(self):
        p = filedialog.askopenfilename(
            filetypes=[("Video", "*.mkv *.mp4 *.avi *.mov *.ts *.m2ts"), ("Tümü", "*.*")])
        if not p:
            return
        self.vid_var.set(p)
        try:
            dur, fps = probe_video(p)
            self.dur_var.set(fmt_time(dur))
            self.fps_var.set(f"{fps:.3f}".rstrip("0").rstrip("."))
        except Exception as e:
            messagebox.showwarning("ffprobe", str(e))

    def write(self, s=""):
        self.out.insert("end", s + "\n")

    def run(self):
        self.out.delete("1.0", "end")
        path = self.ac3_var.get().strip()
        if not os.path.isfile(path):
            messagebox.showerror("Hata", "AC3 dosyasını seçin.")
            return
        try:
            frames, fs, br, dur = analyze_ac3(path)
        except Exception as e:
            messagebox.showerror("Hata", str(e))
            return

        self.write(f"AC3 frame sayısı : {frames}")
        self.write(f"Örnekleme hızı   : {fs} Hz")
        self.write(f"Bitrate          : {br} kbps")
        self.write(f"AC3 süresi       : {fmt_time(dur)}  ({dur:.3f} sn)")
        self.write()

        if not self.dur_var.get().strip():
            self.write("Not: AC3 tek başına fps bilgisi taşımaz.")
            self.write("Video süresini ve fps'ini girip tekrar 'Analiz Et'e basın.")
            return

        try:
            vdur = parse_time(self.dur_var.get())
            vfps = float(self.fps_var.get().replace(",", "."))
        except ValueError:
            messagebox.showerror("Hata", "Süre veya fps değeri geçersiz.")
            return

        ratio = dur / vdur
        implied = vfps * vdur / dur   # sesin hazırlandığı fps
        nearest = min(KNOWN_FPS, key=lambda x: abs(x - implied))

        self.write(f"Video süresi     : {fmt_time(vdur)}  ({vfps} fps)")
        self.write(f"Süre oranı (ses/video): {ratio:.5f}")
        self.write(f"Hesaplanan ses fps'i  : {implied:.3f}")
        self.write()
        if abs(implied - nearest) < 0.05:
            self.write(f"==> Ses büyük olasılıkla {nearest:g} fps tabanlı.")
            if abs(nearest - vfps) < 0.05:
                self.write("    Video ile aynı fps -> senkron sorunu beklenmez.")
            else:
                self.write(f"    Video {vfps:g} fps -> ses ile uyumsuz, "
                           f"{nearest:g} <-> {vfps:g} dönüşümü gerekir.")
        else:
            self.write("==> Bilinen bir fps ile eşleşmedi. Süre farkı başka bir nedenden "
                       "(kesik/ek sahne, farklı sürüm) olabilir.")


if __name__ == "__main__":
    App().mainloop()
