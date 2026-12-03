#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
AC3 Gecikme (Delay) Bulucu
--------------------------
Filmin kendi sesi ile harici AC3 dosyasını çapraz korelasyonla karşılaştırır,
  * sabit gecikmeyi (ms),
  * zamanla artan kaymayı (23.976 <-> 25 fps gibi hız farkı)
bulur ve çözüm için gereken değerleri verir.

Gereksinimler:  pip install numpy      +   ffmpeg (PATH'te)
Kullanım:       python ac3_gecikme_bulucu.py            (arayüz)
                python ac3_gecikme_bulucu.py film.mkv ses.ac3 [film_ses_no]

Not: Filmdeki referans ses, AC3 ile aynı dilde/aynı miksten olursa en iyi sonucu
verir. Farklı dil dublajında müzik/efekt üzerinden eşleşir, skor düşük çıkabilir.
"""
import json
import os
import queue
import shutil
import subprocess
import sys
import threading

try:
    import numpy as np
except ImportError:
    np = None

SR = 8000            # çözme örnekleme hızı (Hz)
DEC = 40             # zarf (envelope) için küçültme -> 200 Hz (5 ms)
ER = SR // DEC
MIN_SCORE = 0.25     # bundan düşük korelasyon güvenilmez sayılır

# (ses_fps, film_fps) çiftleri. Oran = ac3_süresi / film_süresi = film_fps / ses_fps
PAIRS = [(24000 / 1001, 25.0), (25.0, 24000 / 1001), (24.0, 25.0),
         (25.0, 24.0), (24000 / 1001, 24.0), (24.0, 24000 / 1001)]
RATIOS = [(1.0, "aynı hız")] + [
    (ff / fa, f"ses {fa:.3f} fps tabanlı, film {ff:.3f} fps") for fa, ff in PAIRS]


# ----------------------------------------------------------------- ses işleme
FFMPEG_PATH = ""


def set_ffmpeg_path(p):
    global FFMPEG_PATH
    FFMPEG_PATH = p


def find_ffmpeg():
    """Sırayla: elle seçilen yol, PATH, programın yanındaki klasörler."""
    if FFMPEG_PATH and os.path.isfile(FFMPEG_PATH):
        return FFMPEG_PATH
    ff = shutil.which("ffmpeg")
    if ff:
        return ff
    exe = "ffmpeg.exe" if os.name == "nt" else "ffmpeg"
    here = os.path.dirname(os.path.abspath(__file__))
    for d in (here, os.path.join(here, "bin"), os.path.join(here, "ffmpeg", "bin")):
        c = os.path.join(d, exe)
        if os.path.isfile(c):
            return c
    raise RuntimeError("ffmpeg bulunamadı.\n"
                       "Arayüzdeki 'ffmpeg seç' düğmesiyle ffmpeg dosyasını göster, "
                       "ya da ffmpeg'i programın yanındaki klasöre koy.")


def probe_video(path):
    """(video_fps, video_süresi_sn) döner; ffprobe bulunamazsa None."""
    d = os.path.dirname(find_ffmpeg())
    name = "ffprobe.exe" if os.name == "nt" else "ffprobe"
    fp = os.path.join(d, name) if d else ""
    if not (fp and os.path.isfile(fp)):
        fp = shutil.which("ffprobe")
    if not fp:
        return None
    cmd = [fp, "-v", "error", "-select_streams", "v:0",
           "-show_entries", "stream=r_frame_rate,duration:format=duration",
           "-of", "json", path]
    flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                       creationflags=flags)
    if p.returncode != 0:
        return None
    data = json.loads(p.stdout.decode(errors="ignore"))
    st = data["streams"][0]
    num, den = st["r_frame_rate"].split("/")
    fps = float(num) / float(den)
    dur = float(st.get("duration") or data["format"]["duration"])
    return fps, dur


def decode(path, track, label):
    ff = find_ffmpeg()
    cmd = [ff, "-v", "error", "-i", path, "-map", f"0:a:{track}",
           "-vn", "-sn", "-dn", "-ac", "1", "-ar", str(SR), "-f", "s16le", "-"]
    flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                       creationflags=flags)
    if p.returncode != 0 or not p.stdout:
        err = p.stderr.decode(errors="ignore")[-400:]
        raise RuntimeError(f"{label} çözülemedi (ses no {track}).\n{err}")
    return np.frombuffer(p.stdout, dtype=np.int16)


def envelope(sig):
    """Mutlak değer zarfı (200 Hz), yavaş değişen kısmı çıkarılmış."""
    n = len(sig) // DEC
    out = np.empty(n, np.float32)
    step = 600 * ER
    for i in range(0, n, step):
        j = min(n, i + step)
        blk = sig[i * DEC:j * DEC].astype(np.float32)
        out[i:j] = np.abs(blk).reshape(-1, DEC).mean(1)
    out = np.sqrt(out)
    w = 4 * ER
    c = np.concatenate(([0.0], np.cumsum(out, dtype=np.float64)))
    idx = np.arange(n)
    lo = np.maximum(idx - w, 0)
    hi = np.minimum(idx + w, n)
    ma = (c[hi] - c[lo]) / (hi - lo)
    return (out - ma).astype(np.float32)


def ncc_search(f, x):
    """f'in x içindeki en iyi konumunu bulur -> (konum(float), skor) veya None."""
    n, m = len(f), len(x)
    if m < n or n < 10:
        return None
    f = f - f.mean()
    fn = float(np.sqrt((f * f).sum()))
    if fn < 1e-6:
        return None
    size = 1 << int(np.ceil(np.log2(n + m)))
    c = np.fft.irfft(np.conj(np.fft.rfft(f, size)) * np.fft.rfft(x, size), size)[:m - n + 1]
    cs = np.concatenate(([0.0], np.cumsum(x.astype(np.float64) ** 2)))
    e = cs[n:] - cs[:-n]
    ncc = c / (np.sqrt(np.maximum(e, 1e-9)) * fn)
    k = int(np.argmax(ncc))
    kf = float(k)
    if 0 < k < len(ncc) - 1:
        y0, y1, y2 = ncc[k - 1], ncc[k], ncc[k + 1]
        d = y0 - 2 * y1 + y2
        if d != 0:
            kf += float(0.5 * (y0 - y2) / d)
    return kf, float(ncc[k])


def fmt_t(sec):
    h, r = divmod(int(sec), 3600)
    m, s = divmod(r, 60)
    return f"{h}:{m:02d}:{s:02d}"


# ---------------------------------------------------------------- ana analiz
def analyze(film, ac3, track=0, npts=6, search=90, log=print):
    log("Film sesi çözülüyor (ffmpeg)...")
    fw = decode(film, track, "Film sesi")
    log("AC3 çözülüyor...")
    aw = decode(ac3, 0, "AC3")
    fdur, adur = len(fw) / SR, len(aw) / SR
    log(f"Film ses süresi : {fmt_t(fdur)} ({fdur:.2f} sn)")
    log(f"AC3 süresi      : {fmt_t(adur)} ({adur:.2f} sn)")
    try:
        vinfo = probe_video(film)
    except Exception:
        vinfo = None
    if vinfo:
        vfps, vdur = vinfo
        log(f"Film video      : {vfps:.3f} fps, süre {fmt_t(vdur)} ({vdur:.2f} sn)")
        log(f"AC3 / video süre oranı       : {adur / vdur:.5f}")
        log(f"Film sesi / video süre oranı : {fdur / vdur:.5f}")
        if abs(fdur / vdur - 1) > 0.003:
            log("UYARI: Seçilen film sesi videoyla aynı uzunlukta değil; bu ses videoya göre")
            log("       de hız/süre farkı taşıyor olabilir. Filmdeki başka bir ses no'yu dene.")
    else:
        log("(ffprobe bulunamadı: video süresi/fps gösterilemiyor)")
    if min(fdur, adur) < 120:
        raise ValueError("Dosyalar analiz için çok kısa (en az 2 dk gerekir).")
    log("Zarf çıkarılıyor...")
    ef, ea = envelope(fw), envelope(aw)
    del fw, aw

    L = 20
    n = L * ER
    pts = []
    for q, frac in enumerate(np.linspace(0.08, 0.92, npts), 1):
        base = frac * (fdur - L)
        best_ti, best_sd = None, -1.0
        for tc in (base, base + 90, base - 90):       # en "dolu" parçayı seç
            tc = min(max(tc, 0), fdur - L - 1)
            ti = int(tc * ER)
            f = ef[ti:ti + n]
            if len(f) < n:
                continue
            sd = float(f.std())
            if sd > best_sd:
                best_sd, best_ti = sd, ti
        if best_ti is None:
            continue
        ti = best_ti
        f = ef[ti:ti + n]
        f = f - f.mean()
        best = None
        for r, name in RATIOS:                        # hız farkı adaylarını dene
            m = int(n * r)
            g = np.interp(np.arange(m) / r, np.arange(n), f).astype(np.float32)
            c = ti * r
            a0 = max(0, int(c - search * ER))
            a1 = min(len(ea), int(c + m + search * ER))
            res = ncc_search(g, ea[a0:a1])
            if res is None:
                continue
            k, score = res
            if best is None or score > best[0]:
                best = (score, (a0 + k) / ER, r)
        if best is None:
            continue
        score, p, r = best
        t = ti / ER
        pts.append((t, p, score))
        log(f"Nokta {q}/{npts}: film {fmt_t(t)}  fark {(p - t) * 1000:+8.0f} ms  skor {score:.2f}")

    good = [x for x in pts if x[2] >= MIN_SCORE]
    log("")
    if len(good) < 2:
        log("Güvenilir eşleşme bulunamadı (skorlar çok düşük).")
        log("Olası nedenler: farklı dil dublajı, çok farklı miks, yanlış film ses no,")
        log("ya da AC3 farklı bir sürümden (kesik/ek sahne) geliyor.")
        return

    t = np.array([x[0] for x in good])
    p = np.array([x[1] for x in good])
    inl = list(range(len(good)))
    while len(inl) >= 3:                               # aykırı noktaları ele
        rho, d0 = np.polyfit(t[inl], p[inl], 1)
        res = p[inl] - (rho * t[inl] + d0)
        w = int(np.argmax(np.abs(res)))
        if abs(res[w]) > 0.15:
            inl.pop(w)
        else:
            break
    rho, d0 = np.polyfit(t[inl], p[inl], 1)
    resid = p[inl] - (rho * t[inl] + d0)
    log(f"Kullanılan nokta: {len(inl)}/{len(pts)}   (kalıntı sapma ≈ {np.std(resid) * 1000:.0f} ms)")
    log("")

    total_drift = abs(rho - 1.0) * fdur
    if total_drift < 0.05:
        d = float(np.median(p[inl] - t[inl]))
        dms = d * 1000
        yon = "GEÇ" if dms > 0 else "ERKEN"
        log("=" * 54)
        log(f"SONUÇ: Sabit gecikme. Ses filmden {abs(dms):.0f} ms {yon} geliyor.")
        log("Kayma zamanla artmıyor (hız farkı yok).")
        log("=" * 54)
        log("")
        log("Düzeltme için uygulanacak gecikme (delay):")
        log(f"  {-dms:+.0f} ms")
        log("")
        log("  MKVToolNix GUI : AC3 track'inde 'Delay' kutusuna yukarıdaki değeri yaz")
        log(f'  mkvmerge       : --sync 0:{-dms:.0f} "ses.ac3"')
        log(f'  ffmpeg         : -itsoffset {-d:.3f} -i "ses.ac3"')
    else:
        near = min(RATIOS, key=lambda x: abs(x[0] - rho))
        snapped = abs(near[0] - rho) < 0.0008
        r = near[0] if snapped else float(rho)
        d0s = float(np.median(p[inl] - r * t[inl]))
        log("=" * 54)
        log("SONUÇ: Hız farkı var, kayma zamanla artıyor.")
        log(f"Ses/film süre oranı : {rho:.6f}")
        if snapped:
            log(f"Oran şuna benziyor : {near[1]} (sadece oran eşleşmesi, gerçek fps değil)")
        else:
            log("Bilinen bir fps dönüşümüne tam uymuyor (farklı sürüm/kesik olabilir).")
        log(f"Film boyunca toplam kayma ≈ {total_drift:.1f} sn")
        if vinfo and abs(adur / vdur - 1) < 0.003:
            log("")
            log("DİKKAT: AC3 süresi VİDEO süresiyle zaten uyumlu. Kayma, seçtiğin film")
            log("sesinin videoya göre farklı hızda olmasından geliyor. Tempo düzeltmesi")
            log("uygulama! Filmdeki ses no'yu değiştirip tekrar dene.")
        log("=" * 54)
        log("")
        log("Önce sesi film hızına getir (perde korunur), sonra gecikmeyi uygula:")
        log(f'  ffmpeg -i "ses.ac3" -filter:a "atempo={r:.6f}" -c:a ac3 -b:a 640k "ses_duzeltilmis.ac3"')
        post_ms = -d0s / r * 1000
        log("")
        log(f"Sonra yeni dosyaya uygulanacak gecikme: {post_ms:+.0f} ms")
        log(f'  mkvmerge: --sync 0:{post_ms:.0f} "ses_duzeltilmis.ac3"')
        log("")
        log("Düzeltilmiş dosyayı bu programla tekrar test ederek doğrulayabilirsin.")


# -------------------------------------------------------------------- arayüz
def run_gui():
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk

    root = tk.Tk()
    root.title("AC3 Gecikme Bulucu")
    root.geometry("760x600")
    v_film, v_ac3 = tk.StringVar(), tk.StringVar()
    v_trk, v_pts, v_rng = tk.IntVar(value=0), tk.IntVar(value=6), tk.IntVar(value=90)
    q = queue.Queue()

    frm = ttk.Frame(root)
    frm.pack(fill="x", padx=8, pady=6)

    def pick(var, types):
        pth = filedialog.askopenfilename(filetypes=types)
        if pth:
            var.set(pth)

    ttk.Label(frm, text="Film:").grid(row=0, column=0, sticky="w")
    ttk.Entry(frm, textvariable=v_film, width=70).grid(row=0, column=1, padx=6, pady=3)
    ttk.Button(frm, text="Seç", command=lambda: pick(
        v_film, [("Video", "*.mkv *.mp4 *.avi *.mov *.ts *.m2ts"), ("Tümü", "*.*")])
    ).grid(row=0, column=2)
    ttk.Label(frm, text="AC3 dosyası:").grid(row=1, column=0, sticky="w")
    ttk.Entry(frm, textvariable=v_ac3, width=70).grid(row=1, column=1, padx=6, pady=3)
    ttk.Button(frm, text="Seç", command=lambda: pick(
        v_ac3, [("AC3", "*.ac3 *.eac3 *.mka"), ("Tümü", "*.*")])
    ).grid(row=1, column=2)

    opt = ttk.Frame(root)
    opt.pack(fill="x", padx=8)
    ttk.Label(opt, text="Filmdeki ses no (0=ilk):").pack(side="left")
    ttk.Spinbox(opt, from_=0, to=20, textvariable=v_trk, width=4).pack(side="left", padx=(4, 14))
    ttk.Label(opt, text="Ölçüm noktası:").pack(side="left")
    ttk.Spinbox(opt, from_=3, to=12, textvariable=v_pts, width=4).pack(side="left", padx=(4, 14))
    ttk.Label(opt, text="Arama aralığı ± sn:").pack(side="left")
    ttk.Spinbox(opt, from_=10, to=600, increment=10, textvariable=v_rng, width=5).pack(side="left", padx=4)

    def pick_ffmpeg():
        pth = filedialog.askopenfilename(
            title="ffmpeg dosyasını seç",
            filetypes=[("ffmpeg", "ffmpeg.exe ffmpeg"), ("Tümü", "*.*")])
        if pth:
            set_ffmpeg_path(pth)
            return True
        return False

    ttk.Button(opt, text="ffmpeg seç", command=pick_ffmpeg).pack(side="right")

    btn = ttk.Button(root, text="Analiz Et")
    btn.pack(pady=6)
    bar = ttk.Progressbar(root, mode="indeterminate")
    bar.pack(fill="x", padx=8)
    out = tk.Text(root, font=("Consolas", 10), wrap="word")
    out.pack(fill="both", expand=True, padx=8, pady=6)

    def worker(film, ac3, trk, npts, rng):
        try:
            analyze(film, ac3, trk, npts, rng, log=lambda s: q.put(("log", s)))
        except Exception as e:
            q.put(("log", f"\nHATA: {e}"))
        q.put(("done", ""))

    def poll():
        try:
            while True:
                kind, s = q.get_nowait()
                if kind == "log":
                    out.insert("end", s + "\n")
                    out.see("end")
                else:
                    bar.stop()
                    btn.state(["!disabled"])
        except queue.Empty:
            pass
        root.after(100, poll)

    def start():
        if not os.path.isfile(v_film.get()) or not os.path.isfile(v_ac3.get()):
            messagebox.showerror("Hata", "Film ve AC3 dosyasını seçin.")
            return
        try:
            find_ffmpeg()
        except RuntimeError:
            if not messagebox.askyesno(
                    "ffmpeg bulunamadı",
                    "ffmpeg bulunamadı. Şimdi ffmpeg dosyasını seçmek ister misin?"):
                return
            if not pick_ffmpeg():
                return
        out.delete("1.0", "end")
        btn.state(["disabled"])
        bar.start(12)
        threading.Thread(target=worker, daemon=True, args=(
            v_film.get(), v_ac3.get(), v_trk.get(), v_pts.get(), v_rng.get())).start()

    btn.config(command=start)
    poll()
    root.mainloop()


if __name__ == "__main__":
    try:
        if np is None:
            raise ImportError("numpy yüklü değil.\n\nKomut satırına (cmd) şunu yaz:\n\n"
                              "    pip install numpy\n\nSonra programı tekrar aç.")
        if len(sys.argv) >= 3:
            analyze(sys.argv[1], sys.argv[2], int(sys.argv[3]) if len(sys.argv) > 3 else 0)
        else:
            run_gui()
    except Exception as exc:
        import traceback
        msg = str(exc) if isinstance(exc, ImportError) else traceback.format_exc()
        try:
            import tkinter as tk
            from tkinter import messagebox
            r = tk.Tk()
            r.withdraw()
            messagebox.showerror("AC3 Gecikme Bulucu", msg)
        except Exception:
            print(msg)
            input("Kapatmak için Enter'a bas...")
