"""Load test for apps/board with a large project (see tests/gen_dummy.py).

    python3 tests/gen_dummy.py /tmp/dummy22.zip
    python3 tests/loadtest.py /tmp/dummy22.zip [--out DIR] [--skip-mp4] [--skip-pdf]

Measures (headless Chromium): open time, memory, editor operations, playback, PDF / zip / MP4 export.
Prints a JSON report and writes it to DIR/report.json together with the exported files.
"""
import argparse, asyncio, json, os, re, statistics, subprocess, sys, time
from pathlib import Path
from playwright.async_api import async_playwright

APP = (Path(__file__).resolve().parent.parent / 'apps' / 'board' / 'index.html').as_uri()
R = {}

def log(*a): print(time.strftime('%H:%M:%S'), *a, flush=True)

def chrome_mem():
    """RSS (MB) of the renderer processes and of all Chromium processes."""
    rend = tot = 0
    for pid in os.listdir('/proc'):
        if not pid.isdigit(): continue
        try:
            cmd = open(f'/proc/{pid}/cmdline', 'rb').read()
            if b'chrom' not in cmd.lower(): continue
            rss = next(int(l.split()[1]) for l in open(f'/proc/{pid}/status') if l.startswith('VmRSS:')) / 1024
        except Exception: continue
        tot += rss
        if b'--type=renderer' in cmd: rend = max(rend, rss)
    return round(rend), round(tot)

class MemWatch:
    def __init__(self): self.peak = (0, 0); self.task = None
    async def run(self):
        while True:
            r, t = chrome_mem(); self.peak = (max(self.peak[0], r), max(self.peak[1], t)); await asyncio.sleep(.25)
    def start(self): self.peak = chrome_mem(); self.task = asyncio.create_task(self.run())
    def stop(self):
        self.task.cancel(); return {'renderer_peak_MB': self.peak[0], 'chromium_total_peak_MB': self.peak[1]}

def stats(v):
    v = sorted(v); n = len(v)
    if not n: return {}
    return {'n': n, 'mean': round(sum(v) / n, 2), 'p50': round(v[n // 2], 2), 'p95': round(v[min(n - 1, int(n * .95))], 2), 'max': round(v[-1], 2)}

async def main():
    ap = argparse.ArgumentParser(); ap.add_argument('zip'); ap.add_argument('--out', default='loadtest-out')
    ap.add_argument('--skip-mp4', action='store_true'); ap.add_argument('--skip-pdf', action='store_true')
    a = ap.parse_args(); out = Path(a.out); out.mkdir(parents=True, exist_ok=True); zp = Path(a.zip).resolve()
    R['project_zip_MB'] = round(zp.stat().st_size / 1e6, 2)
    async with async_playwright() as p:
        b = await p.chromium.launch(args=['--autoplay-policy=no-user-gesture-required', '--enable-precise-memory-info', '--js-flags=--expose-gc'])
        R['browser'] = 'Chromium ' + b.version + ' (headless, no GPU)'
        ctx = await b.new_context(viewport={'width': 1440, 'height': 900}, accept_downloads=True)
        page = await ctx.new_page(); ev = page.evaluate
        errs = []; page.on('pageerror', lambda e: errs.append(str(e))); page.on('console', lambda m: m.type == 'error' and errs.append(m.text))
        cdp = await ctx.new_cdp_session(page); await cdp.send('Performance.enable')
        async def heap():
            m = {x['name']: x['value'] for x in (await cdp.send('Performance.getMetrics'))['metrics']}
            return round(m['JSHeapUsedSize'] / 1e6)
        await page.goto(APP); await page.wait_for_selector('.pnl'); await page.wait_for_timeout(800)
        await ev("""window.__lt = []; new PerformanceObserver(l => { for (const e of l.getEntries()) __lt.push(e.duration); }).observe({ type: 'longtask', buffered: false });""")
        R['memory_before_open'] = {'js_heap_MB': await heap(), 'renderer_MB': chrome_mem()[0]}

        # ---- open ----
        log('open'); mw = MemWatch(); mw.start(); t0 = time.perf_counter()
        await page.set_input_files('#fileOpen', str(zp))
        await page.wait_for_function('allPanels().length >= 300', timeout=600000, polling=50); t_open = time.perf_counter() - t0
        await page.wait_for_function('allPanels().every(q => thumbFresh(q.id))', timeout=600000, polling=200); t_thumb = time.perf_counter() - t0
        await page.wait_for_function('assets.size > 0 && [...assets.values()].every(x => x.buf)', timeout=600000, polling=200); t_aud = time.perf_counter() - t0
        await page.wait_for_function('!saving && dirtyArt.size === 0 && !saveAgain', timeout=600000, polling=200); t_db = time.perf_counter() - t0
        R['open'] = {'until_editable_s': round(t_open, 2), 'all_thumbnails_s': round(t_thumb, 2), 'audio_decoded_s': round(t_aud, 2),
                     'device_save_done_s': round(t_db, 2), **mw.stop(), 'longtasks_ms': stats(await ev('__lt.splice(0)'))}
        info = await ev("({ cuts: project.cuts.length, panels: allPanels().length, frames: totalFrames(), scenes: scenes().length, cams: project.cuts.filter(c => c.camera).length, clips: allClips().length, strokes: allPanels().reduce((n, q) => n + artOf(q.id).line.length + artOf(q.id).fill.length, 0) })")
        R['project'] = info
        await page.wait_for_timeout(1500); await ev('window.gc && gc()')
        R['memory_after_open'] = {'js_heap_MB': await heap(), 'renderer_MB': chrome_mem()[0], 'chromium_total_MB': chrome_mem()[1]}
        log(R['open'], info)

        # ---- editor ----
        log('editor')
        sel = await ev("""(async () => { const ids = allPanels().map(q => q.id), t = [];
            for (let i = 0; i < 40; i++){ const id = ids[(i * 97) % ids.length]; const s = performance.now(); selectPanel(id, true);
              await new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r))); t.push(performance.now() - s); } return t; })()""")
        R['editor'] = {'select_panel_ms': stats(sel)}
        R['editor']['build_timeline_ms'] = stats(await ev("(() => { const t = []; for (let i = 0; i < 5; i++){ const s = performance.now(); buildTimeline(); t.push(performance.now() - s); } return t; })()"))
        R['editor']['layout_timeline_ms'] = stats(await ev("(() => { const t = []; for (let i = 0; i < 10; i++){ const s = performance.now(); layoutTimeline(); t.push(performance.now() - s); } return t; })()"))
        R['editor']['render_panel_canvas_ms'] = stats(await ev("""(() => { const c = Object.assign(document.createElement('canvas'), { width: 1920, height: 1080 }).getContext('2d'), t = [];
            for (const q of allPanels().slice(0, 60)){ const st = artOf(q.id); for (const s of [...st.line, ...st.fill]) delete s.path; const s0 = performance.now(); renderArtTo(c, st, 1); c.getImageData(0, 0, 1, 1); t.push(performance.now() - s0); } return t; })()"""))
        # draw strokes with the mouse on a heavy panel, measure frame gaps while drawing
        await ev("selectPanel(allPanels()[5].id, true)"); await page.wait_for_timeout(300); await ev('__lt.splice(0)')
        bb = await page.locator('#cvLine').bounding_box()
        await ev("window.__gaps = []; window.__rafOn = true; (function f(t0){ requestAnimationFrame(t => { if (t0) __gaps.push(t - t0); if (__rafOn) f(t); }); })()")
        n0 = await ev('artOf(selPid).line.length'); t0 = time.perf_counter()
        for i in range(10):
            x, y = bb['x'] + 80 + i * 20, bb['y'] + 80
            await page.mouse.move(x, y); await page.mouse.down(); await page.mouse.move(x + 300, y + 200, steps=40); await page.mouse.up()
        t_draw = time.perf_counter() - t0
        await page.wait_for_timeout(1500); await ev('__rafOn = false')
        R['editor']['draw_10_strokes'] = {'strokes_added': await ev('artOf(selPid).line.length') - n0, 'wall_s': round(t_draw, 2),
                                          'frame_gap_ms': stats(await ev('__gaps')), 'longtasks_ms': stats(await ev('__lt.splice(0)'))}
        R['editor']['undo_ms'] = stats(await ev("(async () => { const t = []; for (let i = 0; i < 5; i++){ const s = performance.now(); Ed.undo(); await new Promise(r => requestAnimationFrame(r)); t.push(performance.now() - s); } for (let i = 0; i < 5; i++) Ed.redo(); return t; })()"))
        # scroll the timeline end to end
        await ev("window.__gaps = []; window.__rafOn = true; (function f(t0){ requestAnimationFrame(t => { if (t0) __gaps.push(t - t0); if (__rafOn) f(t); }); })()")
        await ev("(async () => { const s = tlScroll; for (let x = 0; x <= s.scrollWidth; x += 400){ s.scrollLeft = x; await new Promise(r => requestAnimationFrame(r)); } })()")
        await ev('__rafOn = false')
        R['editor']['timeline_scroll'] = {'width_px': await ev('tlScroll.scrollWidth'), 'frame_gap_ms': stats(await ev('__gaps'))}
        await page.wait_for_function('!saving && dirtyArt.size === 0', timeout=120000, polling=200)
        R['editor']['longtasks_ms'] = stats(await ev('__lt.splice(0)'))
        log(R['editor'])

        # ---- playback ----
        log('playback: offline frame cost')
        fc = await ev("""(() => { const c = Object.assign(document.createElement('canvas'), { width: 1920, height: 1080 }).getContext('2d'), total = totalFrames(), t = [], slow = []; let i = 0;
            for (const e of flat()) for (let k = 0; k < e.p.frames; k++, i++){ const s = performance.now(); drawFrame(c, e, i, project.overlay); const d = performance.now() - s; t.push(d); if (d > 41.7) slow.push([i, e.ci + 1, !!e.c.camera, Math.round(d)]); }
            t.sort((a, b) => a - b); const sum = t.reduce((a, b) => a + b, 0);
            return { frames: t.length, mean: sum / t.length, p95: t[Math.floor(t.length * .95)], p99: t[Math.floor(t.length * .99)], max: t[t.length - 1], over_1frame_41ms: slow.length, slow_on_camera_cuts: slow.filter(x => x[2]).length, worst: slow.sort((a, b) => b[3] - a[3]).slice(0, 5) }; })()""")
        R['playback_frame_cost_ms'] = {k: (round(v, 2) if isinstance(v, float) else v) for k, v in fc.items()}
        log(R['playback_frame_cost_ms'])
        async def realplay(label, start_f, sec):
            await ev(f"playhead = {start_f}; 0")
            await ev("window.__gaps = []; window.__rafOn = true; (function f(t0){ requestAnimationFrame(t => { if (t0) __gaps.push(t - t0); if (__rafOn) f(t); }); })()")
            await ev('__lt.splice(0)'); t0 = time.perf_counter(); h0 = start_f
            await ev('play()'); await page.wait_for_function('playing', timeout=60000); tp = time.perf_counter() - t0
            await page.wait_for_timeout(sec * 1000); h1 = await ev('playhead'); await ev('stopPlay(); __rafOn = false')
            g = await ev('__gaps')
            return {'start_frame': start_f, 'seconds': sec, 'time_to_start_s': round(tp, 2), 'frames_advanced': h1 - h0, 'expected_frames': sec * 24,
                    'rAF_gap_ms': stats(g), 'gaps_over_50ms': sum(1 for x in g if x > 50), 'longtasks_ms': stats(await ev('__lt.splice(0)'))}
        log('playback: realtime')
        pan = await ev("(() => { const i = project.cuts.findIndex(c => c.camera && c.panels[0].paper); return cutStartF(i); })()")
        R['playback_realtime'] = [await realplay('head', 0, 20), await realplay('pan', max(0, pan - 24), 15), await realplay('mid', 15000, 15)]
        R['memory_after_play'] = {'js_heap_MB': await heap(), 'renderer_MB': chrome_mem()[0]}
        log(R['playback_realtime'])

        async def download(click, name, timeout, dialog_sel=None):
            if dialog_sel: await page.click(click); await page.wait_for_selector(dialog_sel); click = dialog_sel if dialog_sel.endswith('"]') else 'dialog .btn.primary'
            async with page.expect_download(timeout=timeout) as dl: await page.click(click)
            d = await dl.value; await d.save_as(out / name); return out / name

        # ---- zip save ----
        log('zip'); mw.start(); t0 = time.perf_counter(); await ev('__lt.splice(0)')
        z = await download('#bSave', 'saved.zip', 600000)
        R['save_zip'] = {'seconds': round(time.perf_counter() - t0, 2), 'MB': round(z.stat().st_size / 1e6, 2), **mw.stop(), 'longtasks_ms': stats(await ev('__lt.splice(0)'))}
        log(R['save_zip'])

        # ---- PDF ----
        if not a.skip_pdf:
            log('pdf'); mw.start(); await page.click('#bPdf'); await page.wait_for_selector('dialog[open] .pdf-menu'); t0 = time.perf_counter(); await ev('__lt.splice(0)')
            async with page.expect_download(timeout=3600000) as dl: await page.click('dialog [data-a="none"]')
            d = await dl.value; pdf = out / 'out.pdf'; await d.save_as(pdf)
            pi = subprocess.run(['pdfinfo', str(pdf)], capture_output=True, text=True).stdout
            pages = int(re.search(r'Pages:\s+(\d+)', pi).group(1)) if 'Pages' in pi else None
            R['pdf'] = {'seconds': round(time.perf_counter() - t0, 2), 'MB': round(pdf.stat().st_size / 1e6, 2), 'pages': pages, 'valid': pdf.read_bytes()[:5] == b'%PDF-' and pages is not None,
                        **mw.stop(), 'longtasks_ms': stats(await ev('__lt.splice(0)'))}
            subprocess.run(['pdftoppm', '-r', '60', '-png', '-f', '1', '-l', '3', str(pdf), str(out / 'pdfpage')])
            log(R['pdf'])

        # ---- reload from device storage ----
        log('reload'); t0 = time.perf_counter(); await page.reload(); await page.wait_for_function('(() => { try { return allPanels().length >= 300; } catch { return false; } })()', timeout=600000, polling=50)
        t1 = time.perf_counter() - t0
        await page.wait_for_function('(() => { try { return assets.size > 0 && [...assets.values()].every(x => x.buf) && allPanels().every(q => thumbFresh(q.id)); } catch { return false; } })()', timeout=600000, polling=200)
        R['reload_from_device_storage'] = {'until_editable_s': round(t1, 2), 'thumbs_and_audio_s': round(time.perf_counter() - t0, 2)}
        log(R['reload_from_device_storage'])
        await ev("""window.__lt = []; new PerformanceObserver(l => { for (const e of l.getEntries()) __lt.push(e.duration); }).observe({ type: 'longtask', buffered: false });""")

        # ---- MP4 ----
        if not a.skip_mp4:
            log('mp4'); mw.start(); await page.click('#bMp4'); await page.wait_for_selector('dialog[open]'); t0 = time.perf_counter()
            enc = await ev('pickEncoderConfig()'); R['mp4_encoder'] = enc
            async with page.expect_download(timeout=7200000) as dl: await page.click('dialog .btn.primary')
            d = await dl.value; mp4 = out / 'out.mp4'; await d.save_as(mp4)
            pr = subprocess.run(['ffprobe', '-v', 'error', '-show_entries', 'stream=codec_type,codec_name,nb_frames,duration:format=duration', '-of', 'json', str(mp4)], capture_output=True, text=True).stdout
            R['mp4'] = {'seconds': round(time.perf_counter() - t0, 2), 'MB': round(mp4.stat().st_size / 1e6, 2), **mw.stop(), 'ffprobe': json.loads(pr or '{}'),
                        'expected_frames': info['frames'], 'longtasks_ms': stats(await ev('__lt.splice(0)'))}
            subprocess.run(['ffmpeg', '-v', 'error', '-y', '-ss', '00:05:00', '-i', str(mp4), '-frames:v', '1', '-vf', 'scale=960:-1', str(out / 'mp4_5min.png')])
            log(R['mp4'])
        R['page_errors'] = errs[:20]
        await b.close()
    (out / 'report.json').write_text(json.dumps(R, ensure_ascii=False, indent=2))
    print(json.dumps(R, ensure_ascii=False, indent=2))

asyncio.run(main())
