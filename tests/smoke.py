"""Smoke test for apps/board (Playwright + Chromium, headless).

    python3 tests/smoke.py
    (別のChromiumを使うときは環境変数 CHROMIUM_PATH にパスを指定)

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
        b = await p.chromium.launch(args=['--autoplay-policy=no-user-gesture-required', '--use-fake-ui-for-media-stream', '--use-fake-device-for-media-stream'], executable_path=os.environ.get('CHROMIUM_PATH') or None)
        page = await (await b.new_context(viewport={'width': 1440, 'height': 900}, accept_downloads=True, permissions=['microphone'])).new_page()
        errs = []
        page.on('pageerror', lambda e: errs.append(str(e)))
        await page.goto(APP); await page.wait_for_selector('.pnl'); await page.wait_for_timeout(600)
        ev = page.evaluate
        check('sample loaded', await ev('allPanels().length') >= 4)
        # panel / cut bar: opened from the transport row, stays open while used, closes on a click elsewhere
        async def bar(which):
            if await ev('editBar') != which: await page.click('#pAddPanel' if which == 'panel' else '#pAdd')
        check('no add buttons in the sheet or on the timeline', await ev("document.querySelectorAll('.sheet button.btn, .blk-add').length") == 0)
        await bar('panel'); n0 = await ev('allPanels().length')
        await page.click('#nAfter'); await page.click('#nAfter')
        check('panel bar stays open', await ev("!$('#panelBar').hidden && $('#cutBar').hidden") and await ev('allPanels().length') == n0 + 2)
        await page.click('#nDel'); await page.wait_for_timeout(100)
        await bar('cut'); check('switch to cut bar', await ev("$('#panelBar').hidden && !$('#cutBar').hidden"))
        await page.click('#pAdd'); check('toggle closes the bar', await ev('editBar') is None)
        # scenes: the first cut always starts one; others are toggled from the cut bar; names are edited in the sheet table
        sel0 = await ev('selPid')
        check('sample scenes', await ev("scenes().map(s => s.name).join()") == 'アバン,Aパート' and await ev("$('#scnBody').rows.length") == 2)
        check('scene totals', await ev("scenes().reduce((a, s) => a + s.frames, 0) === totalFrames() && $('#scnCuts').textContent === project.cuts.length + 'カット'"))
        await ev("selectPanel(project.cuts[0].panels[0].id, true)"); await bar('cut'); c0 = await ev('project.cuts[0].id')
        await page.click('#cRight')
        check('moving the first cut keeps the scene at the top', await ev("project.cuts[0].scene.name === 'アバン' && !project.cuts[1].scene && project.cuts[1].id === '%s'" % c0))
        await page.click('#cLeft')
        check('first cut always starts a scene', await ev("project.cuts[0].scene.name === 'アバン' && project.cuts[0].id === '%s' && $('#cScene').disabled" % c0))
        await ev("selectPanel(project.cuts[1].panels[0].id, true)"); await bar('cut'); await page.click('#cScene')
        check('scene start toggled', await ev('scenes().length') == 3 and await ev("track.querySelectorAll('.blk.is-scene').length") == 3)
        check('old files get one scene', await ev("(() => { const q = normalize({ version: 3, cuts: [{ id: 'a', panels: [{ id: 'p1', frames: 24 }] }, { id: 'b', panels: [{ id: 'p2', frames: 24 }] }] }); return q.cuts[0].scene.name === '' && !q.cuts[1].scene; })()"))
        await page.fill('#scnBody tr:nth-child(2) input', 'Bパート')
        check('scene renamed in the table', await ev("project.cuts[1].scene.name === 'Bパート' && track.querySelectorAll('.blk-sc')[1].textContent === 'Bパート'"))
        await page.click('#pAdd'); await ev("selectPanel('%s', true)" % sel0)
        await bar('panel')
        # draw a stroke on a new panel (the click on the paper also closes the bar)
        bb = await page.locator('#cvLine').bounding_box()
        await page.mouse.move(bb['x'] + 100, bb['y'] + 100); await page.mouse.down()
        await page.mouse.move(bb['x'] + 400, bb['y'] + 160, steps=15); await page.mouse.up()
        check('stroke drawn', await ev('artOf(selPid).line.length') == 1)
        check('click elsewhere closes the bar', await ev("editBar === null && $('#panelBar').hidden"))
        # 6-frame snap on panel resize
        h = page.locator('.pnl.is-sel .blk-h'); hb = await h.bounding_box(); pps = await ev('pps')
        await page.mouse.move(hb['x'] + 6, hb['y'] + 30); await page.mouse.down()
        await page.mouse.move(hb['x'] + 6 + pps * .4, hb['y'] + 30, steps=5); await page.mouse.up()
        check('panel length snaps to 6', await ev('curPanel().frames % 6') == 0, str(await ev('curPanel().frames')))
        # split / merge
        await bar('cut'); await page.click('#cSplit'); n1 = await ev('project.cuts.length'); await page.click('#cMerge')
        check('split + merge', n1 == await ev('project.cuts.length') + 1)
        # camera work: a taller paper, keys by dragging the frame, key timing on the timeline, split/merge keep the motion
        await bar('cut'); await page.click('#cAfter'); await page.wait_for_timeout(200)
        await page.click('#tPaper'); await page.wait_for_selector('dialog[open]')
        await page.select_option('dialog select[data-k="up"]', '1'); await page.click('dialog .btn.primary'); await page.wait_for_timeout(300)
        check('paper enlarged', await ev('JSON.stringify(curPanel().paper)') == '{"x":0,"y":-1080,"w":1920,"h":2160}')
        await page.keyboard.press('c')
        async def stage_pt(expr):
            return await ev(f"(() => {{ const m = paperMap(), h = camHandles(camCtx().cam, m), r = stage.getBoundingClientRect(), q = {expr}; return [q[0] + r.left, q[1] + r.top]; }})()")
        async def drag(a, b):
            await page.mouse.move(*a); await page.mouse.down(); await page.mouse.move(*b, steps=8); await page.mouse.up(); await page.wait_for_timeout(100)
        c0 = await stage_pt('[m.ox + camCtx().cam.x * m.sc, m.oy + camCtx().cam.y * m.sc]')
        await drag(c0, (c0[0], c0[1] - 60))
        check('camera key by moving the frame', await ev('camKeys(loc(selPid).c).length') == 1 and await ev('camKeys(loc(selPid).c)[0].y') < 500)
        await ev('seekCut(loc(selPid).c, 71)')
        k = await stage_pt('h.corners[2]'); cc = await stage_pt('[m.ox + camCtx().cam.x * m.sc, m.oy + camCtx().cam.y * m.sc]')
        await drag(k, ((k[0] + cc[0]) / 2, (k[1] + cc[1]) / 2))
        keys = await ev('camKeys(loc(selPid).c)')
        check('second key zooms in', len(keys) == 2 and keys[1]['f'] == 71 and keys[1]['s'] < .8, str(keys))
        check('auto label', 'T.U' in await ev('camLabel(...camKeys(loc(selPid).c))'))
        await page.keyboard.press('Control+z'); n_undo = await ev('camKeys(loc(selPid).c).length')
        await page.keyboard.press('Control+Shift+z'); n_redo = await ev('camKeys(loc(selPid).c).length')
        check('camera undo / redo', n_undo == 1 and n_redo == 2)
        await ev("document.querySelectorAll('.toast').forEach(t => t.remove())")
        mk = page.locator('.blk.is-sel .ckey[data-k="1"]'); mb = await mk.bounding_box()
        await drag((mb['x'] + mb['width'] / 2, mb['y'] + mb['height'] / 2), (mb['x'] + mb['width'] / 2 - pps * .5, mb['y'] + mb['height'] / 2))
        check('key moved on the timeline', await ev('camKeys(loc(selPid).c)[1].f') == 59, str(await ev('camKeys(loc(selPid).c)[1].f')))
        await bar('panel'); await page.click('#nAfter'); await ev('setKeyAt(loc(selPid).c, 130, { x: 600, y: 300, s: .6, r: 10 })')
        probe = '(() => { const c = loc(selPid).c, s = cutStartF(loc(selPid).ci); return JSON.stringify([10, 59, 80, 100, 130].map(f => { const e = at(s + f), q = camAt(e.c, s + f - cutStartF(e.ci)); return [q.x, q.y, q.s, q.r].map(v => Math.round(v * 10) / 10); })); })()'
        before_cam = await ev(probe)
        await bar('cut'); await page.click('#cSplit'); n_split = await ev('project.cuts.length')
        await page.click('#cMerge'); await ev('selectPanel(loc(selPid).c.panels[0].id, true)')
        check('split / merge keep the camera motion', before_cam == await ev(probe), before_cam + ' / ' + await ev(probe))
        await page.keyboard.press('b')
        # audio
        await page.set_input_files('#fileAudio', str(tmp / 'a.wav'))
        await page.wait_for_function('allClips().length === 1 && [...assets.values()].every(a => a.buf)')
        check('audio imported', await ev('allClips()[0].c.length') == 36)
        # scrubbing: dragging on the ruler plays a short slice where the playhead is
        await ev('scrubF = -1; playhead = allClips()[0].c.start + 3; placePlayhead()')
        rb = await page.locator('#ruler').bounding_box(); px = await ev('fx(playhead) - tlScroll.scrollLeft')
        await page.mouse.move(rb['x'] + px, rb['y'] + 8); await page.mouse.down(); await page.mouse.move(rb['x'] + px + 10, rb['y'] + 8)
        check('scrub plays a slice', await ev('scrubSrc.length') == 1, str(await ev('[scrubSrc.length, actx && actx.state, playhead]')))
        await page.mouse.up()
        check('no scrub outside clips', await ev('(() => { scrubAudio(allClips()[0].c.start + 500); return scrubSrc.length; })()') == 0)
        # recording: record → re-record → listen → save (placed at the playhead as sound0001)
        await ev('playhead = 48; placePlayhead()')
        await page.click('#pAudio'); check('audio bar opens', await ev("!$('#audioBar').hidden && $('#aSave').disabled"))
        await page.click('#aRec'); await page.wait_for_function('recording()'); await page.wait_for_timeout(500)
        await page.click('#aRec'); await page.wait_for_function('Rec.take && !Rec.busy')
        first = await ev('Rec.take.dur')
        await page.click('#aRec'); await page.wait_for_function('recording()')
        check('re-record discards the take', await ev('Rec.take === null'))
        await page.wait_for_timeout(1200); await page.click('#aRec'); await page.wait_for_function('Rec.take && !Rec.busy')
        check('take recorded', await ev('Rec.take.dur') > first, f"{first} / {await ev('Rec.take.dur')}")
        boosted = await ev('(() => { const b = new AudioBuffer({ length: 5, sampleRate: 48000 }); b.getChannelData(0).set([.1, -.3, .4, .6, -1]); boostTake(b); return [...b.getChannelData(0)].map(v => Math.round(v * 1000) / 1000); })()')
        check('take boosted x2 with a soft limit', boosted == [0.2, -0.6, 0.8, 0.993, -1.0], str(boosted))
        await page.click('#aPlay'); check('take plays', await ev('!!Rec.src')); await page.click('#aPlay')
        await page.click('#aSave'); await page.wait_for_function('allClips().length === 2')
        rec = await ev("(() => { const x = findClip(selClip), a = assets.get(x.c.asset); return [x.ti, x.c.start, a.name, a.ext, !!a.buf, $('#audioBar').hidden]; })()")
        check('take saved to the timeline', rec[1:] == [48, 'sound0001', 'wav', True, True], str(rec))
        # split at the playhead
        await ev('playhead = 1000; placePlayhead()'); check('split disabled off the clip', await ev("$('#clipSplit').disabled"))
        await ev('playhead = 60; placePlayhead()'); check('split enabled on the clip', not await ev("$('#clipSplit').disabled"))
        whole = await ev('(() => { const c = findClip(selClip).c; return c.start + c.length; })()')
        await page.click('#clipSplit')
        parts = await ev('allClips().filter(x => x.c.asset === findClip(selClip).c.asset).map(x => [x.c.start, x.c.offset, x.c.length])')
        check('split at the playhead', sorted(parts) == [[48, 0, 12], [60, 12, whole - 60]], str(parts))
        # exports
        async def download(click, name, dialog=False):
            if dialog:
                await page.click(click); await page.wait_for_selector('dialog[open]')
                click = 'dialog .btn.primary'
            async with page.expect_download(timeout=300000) as dl: await page.click(click)
            d = await dl.value; await d.save_as(tmp / name); return tmp / name
        pdf = await download('#bPdf', 'out.pdf')
        check('pdf export', pdf.read_bytes()[:5] == b'%PDF-')
        mp4 = await download('#bMp4', 'out.mp4', True)
        check('mp4 export', mp4.stat().st_size > 1000)
        if shutil.which('ffprobe'):
            out = subprocess.run(['ffprobe', '-v', 'error', '-show_entries', 'stream=codec_type,nb_frames', '-of', 'csv=p=0', str(mp4)], capture_output=True, text=True).stdout
            total = await ev('totalFrames()')
            check('mp4 frames = total', f'video,{total}' in out, out.strip().replace('\n', ' '))
            check('mp4 has audio', 'audio' in out)
        sig = 'JSON.stringify([project.cuts.map(c => [c.camera || null, c.panels.map(p => [p.frames, artOf(p.id).line.length, p.paper || null]), c.scene || null]), allClips().map(x => [x.c.start, x.c.length])])'
        before = await ev(sig)
        z = await download('#bSave', 'project.zip')
        await page.click('#bNew'); await page.click('dialog .btn:nth-child(2)'); await page.wait_for_timeout(300)
        await page.click('#bOpen'); await page.set_input_files('#fileOpen', str(z))
        await page.wait_for_function('allClips().length === 3'); await page.wait_for_timeout(300)
        check('zip round trip', before == await ev(sig))
        await page.reload(); await page.wait_for_selector('.pnl'); await page.wait_for_timeout(800)
        check('device storage reload', before == await ev(sig))
        await page.click('#tOut'); await page.wait_for_timeout(200)
        big = await ev('PG.w > W && PG.h > H && PG.x < 0 && PG.y < 0')
        await page.click('#tOut'); await page.wait_for_timeout(200)
        check('outside-frame view toggles', big and await ev('sameRect(PG, paperOf(curPanel()))'))
        check('no page errors', not errs, '; '.join(errs))
        await b.close()
    shutil.rmtree(tmp, ignore_errors=True)
    print('\n' + ('all passed' if not failures else f'{len(failures)} failed: ' + ', '.join(failures)))
    sys.exit(1 if failures else 0)

asyncio.run(main())
