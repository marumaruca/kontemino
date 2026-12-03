"""Generate a large dummy project (.zip, format version 4) for load testing apps/board.

    python3 tests/gen_dummy.py [out.zip] [--seed N] [--minutes 22] [--cuts 300] [--panels 400]
                               [--strokes 50] [--audio-min 13] [--camera 30] [--scenes 3] [--wav]

Defaults: 22 min, 300 cuts / 400 panels, ~50 random strokes per panel (45 lines + 5 fills),
~13 min of audio clips on A1 with overlapping clips on A2 here and there, 30 cuts with camera work,
3 scenes. Audio needs ffmpeg (encodes Opus/WebM like Chrome's recorder; --wav for 48kHz mono WAV).
"""
import argparse, json, math, os, random, shutil, subprocess, tempfile, zipfile
from pathlib import Path

FPS, W, H = 24, 1920, 1080
PALETTE = ["#1b1f24", "#5c636b", "#c4c9cf", "#d6453d", "#e8892f", "#3d9a50", "#3f8fd8", "#2b4fb8"]
ACTIONS = ["振り向く", "ゆっくり歩いてくる", "窓の外を見る", "驚いて立ち上がる", "走り去る", "ドアを開ける", "手を伸ばす",
           "風で髪がなびく", "うつむく", "笑う", "空を見上げる", "カバンを置く", "電車が通過", "夕日、逆光", "雨が降り出す"]
LINES = ["待って!", "そんなの、知らないよ。", "どうしてここに?", "大丈夫、心配しないで。", "行こう。", "……ありがとう。",
         "嘘だろ…", "今日は早いね。", "あの日のこと、覚えてる?", "もう少しだけ、ここにいたい。", "急げ!", "うん。"]

def rid(rng): return 'c' + ''.join(rng.choice('0123456789abcdefghijklmnopqrstuvwxyz') for _ in range(9))
def r2(v, q): return round(v / q) * q

def stroke(rng, paper, fill=False):
    px, py, pw, ph = paper['x'], paper['y'], paper['w'], paper['h']
    x, y = rng.uniform(px + 40, px + pw - 40), rng.uniform(py + 40, py + ph - 40)
    n = rng.randint(30, 120) if fill else rng.randint(15, 150)
    ang, step = rng.uniform(0, 2 * math.pi), rng.uniform(2.5, 6)
    base = rng.uniform(14, 40) if fill else rng.uniform(1.2, 3.5)
    pts = []
    for i in range(n):
        ang += rng.gauss(0, .12); x += math.cos(ang) * step; y += math.sin(ang) * step
        t = i / max(1, n - 1); pr = math.sin(math.pi * min(1, .15 + t * .85)) * .7 + .3   # pressure swell
        pts += [round(r2(x, .05), 2), round(r2(y, .05), 2), round(r2(base * (1 if fill else pr), .01), 2)]
    return {"c": rng.choice(PALETTE[1:3] + PALETTE[3:]) if fill else rng.choice(PALETTE[:2] + [PALETTE[0]] * 4), "p": pts}

def split_total(rng, total_units, n, lo, hi):
    v = [rng.randint(lo, hi) for _ in range(n)]
    while sum(v) != total_units:
        i = rng.randrange(n)
        if sum(v) > total_units and v[i] > lo: v[i] -= 1
        elif sum(v) < total_units and v[i] < hi * 2: v[i] += 1
    return v

def make_audio(path, sec, rng, wav):
    # speech-ish: band-limited noise with a slow amplitude wobble
    f = rng.uniform(2, 5)
    filt = f"highpass=f=150,lowpass=f=3500,volume='0.5+0.4*sin(2*PI*{f:.2f}*t)':eval=frame"
    src = f"anoisesrc=d={sec:.3f}:c=pink:r=48000:a=0.3"
    codec = ['-c:a', 'pcm_s16le'] if wav else ['-c:a', 'libopus', '-b:a', '48k']
    subprocess.run(['ffmpeg', '-v', 'error', '-y', '-f', 'lavfi', '-i', src, '-af', filt, '-ac', '1', *codec, str(path)], check=True)

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('out', nargs='?', default='dummy22.zip')
    ap.add_argument('--seed', type=int, default=22)
    ap.add_argument('--minutes', type=float, default=22)
    ap.add_argument('--cuts', type=int, default=300)
    ap.add_argument('--panels', type=int, default=400)
    ap.add_argument('--strokes', type=int, default=50)
    ap.add_argument('--audio-min', type=float, default=13)
    ap.add_argument('--camera', type=int, default=30)
    ap.add_argument('--scenes', type=int, default=3)
    ap.add_argument('--wav', action='store_true')
    a = ap.parse_args(); rng = random.Random(a.seed)

    total = int(a.minutes * 60 * FPS) // 6 * 6
    units = split_total(rng, total // 6, a.panels, 4, 22)           # panel lengths in 6-frame steps (1+0 .. 5+12)
    extra = set(rng.sample(range(a.cuts), a.panels - a.cuts))       # cuts that get a 2nd panel
    cam_cuts = set(rng.sample(range(a.cuts), a.camera))
    scene_at = [0] + sorted(rng.sample(range(20, a.cuts - 20), a.scenes - 1))
    cuts, k = [], 0
    for ci in range(a.cuts):
        np_ = 2 if ci in extra else 1
        panels = []
        for _ in range(np_):
            p = {"id": rid(rng), "frames": units[k] * 6, "action": rng.choice(ACTIONS) if rng.random() < .8 else "",
                 "dialogue": rng.choice(LINES) if rng.random() < .5 else ""}
            panels.append(p); k += 1
        c = {"id": rid(rng), "panels": panels}
        if ci in scene_at: c["scene"] = {"name": f"{'ABCDEFG'[scene_at.index(ci)]}パート"}
        if ci in cam_cuts:
            dur = sum(p["frames"] for p in panels); kind = rng.choice(['pan', 'pan', 'tu', 'tb', 'roll', 'quick'])
            if kind == 'pan':
                paper = {"x": 0, "y": 0, "w": W * 2, "h": H}
                for p in panels: p["paper"] = paper
                keys = [{"f": 0, "x": 960, "y": 540, "s": 1, "r": 0}, {"f": dur - 1, "x": 2880, "y": 540, "s": 1, "r": 0}]
            elif kind == 'tu':
                keys = [{"f": 0, "x": 960, "y": 540, "s": 1, "r": 0}, {"f": min(dur - 1, 48), "x": 1100, "y": 480, "s": .6, "r": 0}]
            elif kind == 'tb':
                keys = [{"f": 6, "x": 800, "y": 600, "s": .5, "r": 0}, {"f": dur - 1, "x": 960, "y": 540, "s": 1, "r": 0}]
            elif kind == 'roll':
                keys = [{"f": 0, "x": 960, "y": 540, "s": .8, "r": 0}, {"f": dur - 1, "x": 960, "y": 540, "s": .8, "r": 15}]
            else:
                keys = [{"f": 12, "x": 960, "y": 540, "s": 1, "r": 0}, {"f": 20, "x": 960, "y": 540, "s": .55, "r": 0}]
            c["camera"] = {"keys": keys, "ease": rng.random() < .7, "label": ""}
        cuts.append(c)

    tmp = Path(tempfile.mkdtemp(prefix='kdummy-'))
    # audio: dialogue-length clips on A1 until ~audio-min, ~20% of them overlapped by a clip on A2
    ext, typ = ('wav', 'audio/wav') if a.wav else ('webm', 'audio/webm')
    a1, a2, assets, fstart, budget = [], [], [], 0, a.audio_min * 60 * FPS
    used = 0
    while used < budget and fstart < total - 48:
        sec = rng.uniform(1.5, 8); n = int(sec * FPS)
        fstart += rng.randint(12, 72)
        if fstart + n >= total: break
        aid = rid(rng); make_audio(tmp / f"{aid}.{ext}", sec, rng, a.wav)
        assets.append({"id": aid, "name": f"台詞{len(assets) + 1}", "type": typ, "ext": ext, "dur": round(sec, 3)})
        clip = {"id": rid(rng), "asset": aid, "start": fstart, "offset": 0, "length": n - 1, "gain": 1}
        if rng.random() < .2 and a1:   # overlap: put on A2, starting inside the previous A1 clip
            prev = a1[-1]; clip["start"] = prev["start"] + prev["length"] // 2; a2.append(clip)
        else:
            a1.append(clip); fstart += n
        used += n
    proj = {"app": "konte-desk", "version": 4, "title": "負荷検証ダミー(22分)", "fps": FPS, "width": W, "height": H,
            "overlay": {"cut": True, "tc": True, "dialogue": True, "action": True}, "cuts": cuts,
            "audio": {"tracks": [{"mute": False, "clips": a1}, {"mute": False, "clips": a2}], "assets": assets}}

    out = Path(a.out); npts = 0
    with zipfile.ZipFile(out, 'w') as z:
        z.writestr('project.json', json.dumps(proj, ensure_ascii=False, indent=2), compress_type=zipfile.ZIP_STORED)
        for c in cuts:
            for p in c["panels"]:
                paper = p.get("paper", {"x": 0, "y": 0, "w": W, "h": H})
                nf = max(1, a.strokes // 10)
                vec = {"v": 1, "unit": "px@1920x1080", "fill": [stroke(rng, paper, True) for _ in range(nf)],
                       "line": [stroke(rng, paper) for _ in range(a.strokes - nf)]}
                npts += sum(len(s["p"]) // 3 for s in vec["line"] + vec["fill"])
                z.writestr(f"vectors/{p['id']}.json", json.dumps(vec, separators=(',', ':')), compress_type=zipfile.ZIP_DEFLATED)
        for m in assets: z.write(tmp / f"{m['id']}.{ext}", f"audio/{m['id']}.{ext}", compress_type=zipfile.ZIP_STORED)
    shutil.rmtree(tmp)
    ov = sum(1 for c in a2 for d in a1 if d["start"] < c["start"] + c["length"] and c["start"] < d["start"] + d["length"])
    print(json.dumps({"out": str(out), "bytes": out.stat().st_size, "frames": total, "cuts": len(cuts), "panels": k,
                      "points": npts, "clips_A1": len(a1), "clips_A2": len(a2), "A2_overlapping_A1": ov,
                      "audio_sec": round(used / FPS, 1), "camera_cuts": len(cam_cuts), "scenes": len(scene_at)}, ensure_ascii=False))

if __name__ == '__main__': main()
