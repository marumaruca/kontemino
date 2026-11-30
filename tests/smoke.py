"""Smoke test for apps/board (Playwright + Chromium, headless).

    python3 tests/smoke.py

Loads the sample project, draws, edits panels, adds audio, exports PDF/MP4/zip and reopens the zip.
Exits non-zero on failure. Checks the MP4 with ffprobe when it is installed.
"""
import asyncio, math, os, shutil, struct, subprocess, sys, tempfile, wave
from pathlib import Path
from playwright.async_api import async_playwright

APP = (Path(__file__).resolve().parent.parent / 'apps' / 'board' / 'index.html').as_uri()
failures = []

def check(name, ok, detail=''):
    print(('OK   ' if ok else 'FAIL ') + name + (f'  ({detail})' if detail else ''))
    if not ok: failures.append(name)

def tone(path, f, sec, sr=44100):
    with wave.open(str(path), 'wb') as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(sr)
        w.writeframes(b''.join(struct.pack('<h', int(12000 * math.sin(2 * math.pi * f * i / sr))) for i in range(int(sr * sec))))

async def main():
    tmp = Path(tempfile.mkdtemp(prefix='kontemino-'))
    tone(tmp / 'a.wav', 440, 1.5)
    async with async_playwright() as p:
        b = await p.chromium.launch(args=['--autoplay-policy=no-user-gesture-required'])
        page = await (await b.new_context(viewport={'width': 1440, 'height': 900}, accept_downloads=True)).new_page()
        errs = []
        page.on('pageerror', lambda e: errs.append(str(e)))
        await page.goto(APP); await page.wait_for_selector('.pnl'); await page.wait_for_timeout(600)
        ev = page.evaluate
        check('sample loaded', await ev('allPanels().length') >= 4)
        # draw a stroke on a new panel
        await page.click('#nAfter')
        bb = await page.locator('#cvLine').bounding_box()
        await page.mouse.move(bb['x'] + 100, bb['y'] + 100); await page.mouse.down()
        await page.mouse.move(bb['x'] + 400, bb['y'] + 160, steps=15); await page.mouse.up()
        check('stroke drawn', await ev('artOf(selPid).line.length') == 1)
        # 6-frame snap on panel resize
        h = page.locator('.pnl.is-sel .blk-h'); hb = await h.bounding_box(); pps = await ev('pps')
        await page.mouse.move(hb['x'] + 6, hb['y'] + 30); await page.mouse.down()
        await page.mouse.move(hb['x'] + 6 + pps * .4, hb['y'] + 30, steps=5); await page.mouse.up()
        check('panel length snaps to 6', await ev('curPanel().frames % 6') == 0, str(await ev('curPanel().frames')))
        # split / merge
        await page.click('#cSplit'); n1 = await ev('project.cuts.length'); await page.click('#cMerge')
        check('split + merge', n1 == await ev('project.cuts.length') + 1)
        # audio
        await page.set_input_files('#fileAudio', str(tmp / 'a.wav'))
        await page.wait_for_function('allClips().length === 1 && [...assets.values()].every(a => a.buf)')
        check('audio imported', await ev('allClips()[0].c.length') == 36)
        # exports
        async def download(click, name, dialog=False):
            if dialog:
                await page.click(click); await page.wait_for_selector('dialog[open]')
                click = 'dialog .btn.primary'
            async with page.expect_download(timeout=300000) as dl: await page.click(click)
            d = await dl.value; await d.save_as(tmp / name); return tmp / name
        pdf = await download('#bPdf', 'out.pdf', True)
        check('pdf export', pdf.read_bytes()[:5] == b'%PDF-')
        mp4 = await download('#bMp4', 'out.mp4', True)
        check('mp4 export', mp4.stat().st_size > 1000)
        if shutil.which('ffprobe'):
            out = subprocess.run(['ffprobe', '-v', 'error', '-show_entries', 'stream=codec_type,nb_frames', '-of', 'csv=p=0', str(mp4)], capture_output=True, text=True).stdout
            total = await ev('totalFrames()')
            check('mp4 frames = total', f'video,{total}' in out, out.strip().replace('\n', ' '))
            check('mp4 has audio', 'audio' in out)
        sig = 'JSON.stringify([project.cuts.map(c => c.panels.map(p => [p.frames, artOf(p.id).line.length])), allClips().map(x => [x.c.start, x.c.length])])'
        before = await ev(sig)
        z = await download('#bSave', 'project.zip')
        await page.click('#bNew'); await page.click('dialog .btn:nth-child(2)'); await page.wait_for_timeout(300)
        await page.click('#bOpen'); await page.set_input_files('#fileOpen', str(z))
        await page.wait_for_function('allClips().length === 1'); await page.wait_for_timeout(300)
        check('zip round trip', before == await ev(sig))
        await page.reload(); await page.wait_for_selector('.pnl'); await page.wait_for_timeout(800)
        check('device storage reload', before == await ev(sig))
        check('no page errors', not errs, '; '.join(errs))
        await b.close()
    shutil.rmtree(tmp, ignore_errors=True)
    print('\n' + ('all passed' if not failures else f'{len(failures)} failed: ' + ', '.join(failures)))
    sys.exit(1 if failures else 0)

asyncio.run(main())
