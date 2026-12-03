"""Smoke test for apps/board (Playwright + Chromium, headless).

    python3 tests/smoke.py
    (別のChromiumを使うときは環境変数 CHROMIUM_PATH にパスを指定)

Loads the sample project, draws, edits panels, adds audio, exports PDF/MP4/zip and reopens the zip.
Exits non-zero on failure. Checks the MP4 with ffprobe when it is installed.
"""
import asyncio, json, math, os, shutil, struct, subprocess, sys, tempfile, wave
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

FAKE_PICKERS = """
window.__picks = 0; window.__writes = 0;
const fakeHandle = name => ({ kind: 'file', name,
  queryPermission: async () => 'granted', requestPermission: async () => 'granted',
  async createWritable(){ let b; return { write: async x => { b = x; }, abort: async () => {}, close: async () => {
    window.__last = b; window.__writes++;
    const a = document.createElement('a'); a.href = URL.createObjectURL(b); a.download = name; document.body.append(a); a.click(); a.remove(); } }; },
  async getFile(){ return new File([window.__last], name, { type: 'application/zip' }); } });
window.showSaveFilePicker = async o => { window.__picks++; return fakeHandle(o.suggestedName); };
window.showOpenFilePicker = async () => [fakeHandle('opened.zip')];
"""

async def main():
    tmp = Path(tempfile.mkdtemp(prefix='kontemino-'))
    tone(tmp / 'a.wav', 440, 1.5)
    async with async_playwright() as p:
        b = await p.chromium.launch(args=['--autoplay-policy=no-user-gesture-required', '--use-fake-ui-for-media-stream', '--use-fake-device-for-media-stream'], executable_path=os.environ.get('CHROMIUM_PATH') or None)
        page = await (await b.new_context(viewport={'width': 1440, 'height': 900}, accept_downloads=True, permissions=['microphone'])).new_page()
        errs = []
        page.on('pageerror', lambda e: errs.append(str(e)))
        # stand-ins for Chrome's save / open dialogs (File System Access API): writing a file turns into a download
        await page.add_init_script(FAKE_PICKERS)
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
        await page.keyboard.press('k')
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
        # --- editor (0.12.0) ---
        # 3分割線 and the fixed cut tag with the scene name
        vis = "getComputedStyle($('#safe')).display !== 'none'"
        check('thirds lines', await ev("!!document.querySelector('#scr svg.thirds')") and await ev(vis))
        await page.click('#tSafe'); off = await ev(vis); await page.click('#tSafe')
        check('thirds lines toggle off and on', not off and await ev(vis))
        await ev("selectPanel(project.cuts[0].panels[0].id, true)")
        check('cut tag shows the scene', await ev("$('#tagScene').textContent") == 'アバン' and (await ev("$('#tagCut').textContent")).startswith('1-1'))
        # playback centres the screen and hides the tag; stopping restores the view
        await ev("view.s = .5; view.tx = 120; view.ty = -40; view.rot = .3; applyView()")
        await ev("play()"); await page.wait_for_function('playing')
        check('play centres the view', await ev("view.s === 1 && view.tx === 0 && view.ty === 0 && view.rot === 0 && $('#cutTag').hidden"))
        await ev("stopPlay()")
        check('stop restores the view', await ev("view.s === .5 && view.tx === 120 && view.ty === -40 && view.rot === .3 && !$('#cutTag').hidden"))
        await ev("fitView()")
        # touch helpers (synthetic pointer events)
        async def touch(kind, pid, x, y):
            await ev(f"stage.dispatchEvent(new PointerEvent('{kind}', {{ pointerId: {pid}, pointerType: 'touch', clientX: {x}, clientY: {y}, bubbles: true, isPrimary: {str(pid == 11).lower()} }}))")
        sb = await page.locator('#stage').bounding_box(); cx0, cy0 = sb['x'] + sb['width'] / 2, sb['y'] + sb['height'] / 2
        # a finger does not draw
        n_line = await ev('artOf(selPid).line.length')
        await touch('pointerdown', 11, cx0, cy0); await touch('pointermove', 11, cx0 + 80, cy0 + 30); await touch('pointerup', 11, cx0 + 80, cy0 + 30)
        check('finger pans, does not draw', await ev('artOf(selPid).line.length') == n_line and await ev('view.tx') != 0)
        await ev("fitView()")
        # two-finger pinch turns the view
        await touch('pointerdown', 11, cx0 - 100, cy0); await touch('pointerdown', 12, cx0 + 100, cy0)
        for i in range(1, 7):
            a = math.radians(5 * i); await touch('pointermove', 12, cx0 + 100 * math.cos(a), cy0 + 100 * math.sin(a)); await touch('pointermove', 11, cx0 - 100 * math.cos(a), cy0 - 100 * math.sin(a))
        await touch('pointerup', 11, 0, 0); await touch('pointerup', 12, 0, 0)
        rot = await ev('view.rot')
        check('two fingers rotate the view', abs(rot - math.radians(30)) < .02, str(rot))
        # drawing still lands where the pen is on a rotated view
        P = await ev(f"toFrame({cx0 + 50}, {cy0 + 20})"); Q = await ev(f"(() => {{ const m = paperMap(), [x, y] = [m.ox + {P[0]} * m.sc, m.oy + {P[1]} * m.sc], c = Math.cos(view.rot), s = Math.sin(view.rot), dx = x - view.cw / 2, dy = y - view.ch / 2, r = stage.getBoundingClientRect(); return [r.left + view.cw / 2 + c * dx - s * dy, r.top + view.ch / 2 + s * dx + c * dy]; }})()")
        check('rotated view maps pointer to paper', abs(Q[0] - cx0 - 50) < .01 and abs(Q[1] - cy0 - 20) < .01, str(Q))
        await page.click('#tFit'); check('全体 resets the rotation', await ev('view.rot') == 0)
        # Windows: wheel zooms in 0.1x steps, Shift+drag moves the paper, C / V turn the view 5°
        await page.mouse.move(cx0, cy0); s0 = await ev('view.s')
        await page.mouse.wheel(0, -100); await page.wait_for_timeout(50); s1 = await ev('view.s')
        await page.mouse.wheel(0, -100); await page.wait_for_timeout(50); s2 = await ev('view.s')
        await page.mouse.wheel(0, 100); await page.wait_for_timeout(50); s3 = await ev('view.s')
        check('wheel zooms in 0.1 steps', abs(s1 * 10 - round(s1 * 10)) < 1e-9 and s1 > s0 and abs(s2 - s1 - .1) < 1e-9 and abs(s3 - s1) < 1e-9, f'{s0} {s1} {s2} {s3}')
        n_line = await ev('artOf(selPid).line.length'); tx0 = await ev('view.tx')
        await page.keyboard.down('Shift'); await page.mouse.down(); await page.mouse.move(cx0 + 60, cy0 + 30, steps=5); await page.mouse.up(); await page.keyboard.up('Shift')
        check('shift+drag pans, does not draw', await ev('artOf(selPid).line.length') == n_line and abs(await ev('view.tx') - tx0 - 60) < 1)
        await page.keyboard.press('c'); await page.keyboard.press('c'); r1 = await ev('view.rot')
        await page.keyboard.press('v'); r2 = await ev('view.rot')
        check('C / V rotate 5°', abs(r1 + math.radians(10)) < 1e-9 and abs(r2 + math.radians(5)) < 1e-9 and await ev('Ed.tool') != 'camera', f'{r1} {r2}')
        await page.keyboard.press('k'); check('K = camera tool', await ev('Ed.tool') == 'camera'); await page.keyboard.press('b')
        await page.click('#tFit')
        # two-finger tap = undo, three-finger tap = pen <-> eraser
        await page.mouse.move(cx0 - 50, cy0 - 50); await page.mouse.down(); await page.mouse.move(cx0 + 50, cy0 - 20, steps=6); await page.mouse.up()
        n_line = await ev('artOf(selPid).line.length')
        await touch('pointerdown', 11, cx0, cy0); await touch('pointerdown', 12, cx0 + 60, cy0); await touch('pointerup', 11, cx0, cy0); await touch('pointerup', 12, cx0 + 60, cy0)
        check('two-finger tap undoes', await ev('artOf(selPid).line.length') == n_line - 1)
        await ev('Ed.redo()')
        await touch('pointerdown', 11, cx0, cy0); await touch('pointerdown', 12, cx0 + 60, cy0); await touch('pointerdown', 13, cx0 + 120, cy0)
        await touch('pointerup', 11, cx0, cy0); await touch('pointerup', 12, cx0 + 60, cy0); await touch('pointerup', 13, cx0 + 120, cy0)
        e1 = await ev('Ed.tool')
        await touch('pointerdown', 11, cx0, cy0); await touch('pointerdown', 12, cx0 + 60, cy0); await touch('pointerdown', 13, cx0 + 120, cy0)
        await touch('pointerup', 11, cx0, cy0); await touch('pointerup', 12, cx0 + 60, cy0); await touch('pointerup', 13, cx0 + 120, cy0)
        check('three-finger tap toggles eraser', e1 == 'eraser' and await ev('Ed.tool') == 'pen', e1)
        # 反転: the drawing is mirrored around the camera frame's centre (data itself); twice = unchanged
        p0 = await ev('Array.from(artOf(selPid).line[0].p.slice(0, 3))'); cam = await ev('camCtx().cam.x')
        await page.click('#tFlip'); p1 = await ev('Array.from(artOf(selPid).line[0].p.slice(0, 3))')
        check('flip mirrors the strokes', abs(p1[0] - (2 * cam - p0[0])) < .01 and abs(p1[1] - p0[1]) < .01, f'{p0} {p1} {cam}')
        await page.click('#tFlip'); p2 = await ev('Array.from(artOf(selPid).line[0].p.slice(0, 3))')
        check('flip twice restores', all(abs(a - b) < .01 for a, b in zip(p0, p2)), f'{p0} {p2}')
        check('no 指で描かない', await ev("!document.querySelector('#tPenOnly')"))
        # lasso bar at the bottom: copy / paste across panels / flip; a finger pan keeps the selection
        await page.keyboard.press('l')
        check('lasso bar shown with paste disabled', await ev("!$('#selBar').hidden && $('#selPaste').disabled && $('#selCopy').disabled"))
        await ev("selectLasso([[-5000,-5000],[9000,-5000],[9000,9000],[-5000,9000]]); renderSelUI(); drawOverlay()")
        nsel = await ev('Ed.sel.set.size')
        await touch('pointerdown', 11, sb['x'] + 5, sb['y'] + 5); await touch('pointermove', 11, sb['x'] + 60, sb['y'] + 40); await touch('pointerup', 11, sb['x'] + 60, sb['y'] + 40)
        check('selection kept while panning', await ev('Ed.sel && Ed.sel.set.size') == nsel)
        sel_bottom = await ev("$('#selBar').getBoundingClientRect().top > stage.getBoundingClientRect().top + stage.clientHeight / 2")
        check('lasso bar sits at the bottom', sel_bottom)
        await page.click('#selCopy'); src_pid = await ev('selPid')
        await ev("selectPanel(project.cuts[1].panels[0].id, true)"); n_dst = await ev('artOf(selPid).line.length + artOf(selPid).fill.length')
        await page.click('#selPaste')
        check('paste into another panel', await ev('artOf(selPid).line.length + artOf(selPid).fill.length') == n_dst + nsel and await ev('Ed.sel.set.size') == nsel)
        bx = await ev('Ed.sel.box.cx'); first = await ev('(() => { const s = [...Ed.sel.set][0]; return [s.p[0], s.p[1]]; })()')
        await page.click('#selFlip')
        flipped = await ev('(() => { const s = [...Ed.sel.set][0]; return [s.p[0], s.p[1]]; })()')
        check('selection flip', abs(flipped[0] - (2 * bx - first[0])) < .05 and abs(flipped[1] - first[1]) < .05, f'{first} {flipped} {bx}')
        await ev('Ed.undo(); Ed.undo()'); await page.keyboard.press('b')
        await ev("selectPanel('%s', true)" % src_pid)
        # 2-1: grabbing the camera frame's right edge moves it sideways only, the top edge up and down only
        await page.keyboard.press('k')
        cam0 = await ev('pickCam(camCtx().cam)')
        edge = await ev("(() => { const m = paperMap(), c = camCtx().cam, r = stage.getBoundingClientRect(); return [r.left + m.ox + (c.x + W * c.s / 2) * m.sc, r.top + m.oy + c.y * m.sc]; })()")
        check('right edge hit = sideways', await ev(f"hitCam(...stageXY({edge[0]}, {edge[1]}), false)") == 'moveX')
        await page.mouse.move(*edge); await page.mouse.down(); await page.mouse.move(edge[0] + 40, edge[1] + 50, steps=6); await page.mouse.up(); await page.wait_for_timeout(50)
        cam1 = await ev('pickCam(camCtx().cam)')
        check('edge drag moves sideways only', cam1['x'] > cam0['x'] + 5 and abs(cam1['y'] - cam0['y']) < .01, f'{cam0} {cam1}')
        top = await ev("(() => { const m = paperMap(), c = camCtx().cam, r = stage.getBoundingClientRect(); return [r.left + m.ox + c.x * m.sc, r.top + m.oy + (c.y - H * c.s / 2) * m.sc]; })()")
        await page.mouse.move(*top); await page.mouse.down(); await page.mouse.move(top[0] + 50, top[1] + 30, steps=6); await page.mouse.up(); await page.wait_for_timeout(50)
        cam2 = await ev('pickCam(camCtx().cam)')
        check('top edge drag moves vertically only', abs(cam2['x'] - cam1['x']) < .01 and cam2['y'] > cam1['y'] + 5, f'{cam1} {cam2}')
        await ev('camUndo(); camUndo()'); await page.keyboard.press('b')
        # 2-5: 下絵 bar, image placed and transformed, kept in the file
        await page.click('#tImg')
        check('下絵 bar opens', await ev("!$('#bgBar').hidden && !$('#bgLoad').disabled && $('#bgDel').disabled"))
        await ev("(async () => { const cv = Object.assign(document.createElement('canvas'), { width: 800, height: 400 }); const g = cv.getContext('2d'); g.fillStyle = '#e8892f'; g.fillRect(0, 0, 800, 400); await setBgImage(await canvasBlob(cv)); })()")
        await page.wait_for_function('!!artOf(selPid).bg')
        check('下絵 fits the screen', await ev('JSON.stringify(artOf(selPid).bgT)') == '{"x":960,"y":540,"w":1920,"h":960,"r":0,"f":false}', await ev('JSON.stringify(artOf(selPid).bgT)'))
        check('load / clipboard greyed out', await ev("$('#bgLoad').disabled && $('#bgPaste').disabled && !$('#bgDel').disabled"))
        await page.mouse.move(cx0, cy0); await page.mouse.down(); await page.mouse.move(cx0 + 60, cy0 + 20, steps=5); await page.mouse.up()
        moved = await ev('artOf(selPid).bgT')
        check('下絵 moved on the stage', moved['x'] > 960 and moved['y'] > 540 and await ev('artOf(selPid).line.length') == n_line, str(moved))
        corner = await ev("(() => { const m = paperMap(), t = artOf(selPid).bgT, r = stage.getBoundingClientRect(); return [r.left + m.ox + (t.x + t.w / 2) * m.sc, r.top + m.oy + (t.y + t.h / 2) * m.sc]; })()")
        await page.mouse.move(*corner); await page.mouse.down(); await page.mouse.move(corner[0] - 80, corner[1] - 40, steps=5); await page.mouse.up()
        check('下絵 scaled from the corner', await ev('artOf(selPid).bgT.w') < moved['w'] - 10)
        await page.click('#tImg'); check('下絵 bar closes', await ev("$('#bgBar').hidden"))
        # 3-1 / 3-2: hide the sheet, compact timeline
        await page.click('#tSheet'); await page.wait_for_timeout(100)
        check('sheet hidden', await ev("getComputedStyle($('.sheet')).display === 'none' && $('#tSheet').getAttribute('aria-expanded') === 'false'"))
        await page.click('#tSheet'); await page.wait_for_timeout(100)
        check('sheet shown again', await ev("getComputedStyle($('.sheet')).display !== 'none'"))
        await page.click('#pCompact'); await page.wait_for_timeout(100)
        check('timeline compact', await ev("tlInner.offsetHeight === 76 && getComputedStyle(track.querySelector('.blk-th')).display === 'none'"))
        frames0 = await ev('JSON.stringify(allPanels().map(p => p.frames))'); sel1 = await ev('selPid')
        hb2 = await page.locator('.pnl.is-sel .blk-h').bounding_box() if await ev("getComputedStyle(document.querySelector('.pnl.is-sel .blk-h')).display !== 'none'") else None
        await ev("document.querySelectorAll('.toast').forEach(t => t.remove())")
        tb = await page.locator('#track').bounding_box(); x_target = await ev('fx(cutStartF(2)) + 3 - tlScroll.scrollLeft')
        await page.mouse.move(tb['x'] + x_target, tb['y'] + 12); await page.mouse.down(); await page.mouse.move(tb['x'] + x_target + 30, tb['y'] + 12, steps=4); await page.mouse.up()
        check('compact: press moves the playhead, no edits', hb2 is None and await ev('JSON.stringify(allPanels().map(p => p.frames))') == frames0 and await ev('playhead') > await ev('cutStartF(2)'))
        await page.click('#pCompact'); await page.wait_for_timeout(100)
        check('timeline restored', await ev('tlInner.offsetHeight') == 212)
        await ev("selectPanel('%s', true)" % src_pid)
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
        await page.click('#bPdf'); await page.wait_for_selector('dialog[open] .pdf-menu')
        pdf = await download('dialog [data-a="none"]', 'out.pdf')
        check('pdf export', pdf.read_bytes()[:5] == b'%PDF-')
        # templates: make one in the editor (drag a column border, move the page number), save it, export with it
        await page.click('#bPdf'); await page.click('dialog [data-a="new"]'); await page.wait_for_selector('#tplEd:not([hidden])')
        await page.wait_for_timeout(300)
        box = await page.locator('#tplOv').bounding_box(); s = await ev('TE.s'); x2 = await ev('TE.T.xs[2]'); y0 = await ev('TE.T.ys[0]')
        await page.mouse.move(box['x'] + x2 * s, box['y'] + (y0 + 60) * s); await page.mouse.down()
        await page.mouse.move(box['x'] + (x2 + 6) * s, box['y'] + (y0 + 60) * s, steps=4); await page.mouse.up()
        check('template drag column border', abs(await ev('TE.T.xs[2]') - (x2 + 6)) < .6, str(await ev('TE.T.xs')))
        await page.fill('#tplName', 'テスト社'); await page.select_option('[data-k="pageNo.fmt"]', 'n')
        await page.fill('[data-k="pageNo.y"]', '288'); await page.dispatch_event('[data-k="pageNo.y"]', 'input')
        # a small sheet image so the file carries one
        await ev("(async () => { const cv = Object.assign(document.createElement('canvas'), { width: 210, height: 297 }); const c = cv.getContext('2d'); c.fillStyle = '#fff'; c.fillRect(0, 0, 210, 297); c.strokeRect(10, 20, 190, 260); TE.T.bg = cv.toDataURL('image/jpeg', .8); await tplLoadImg(TE.T); teFields(); })()")
        await page.check('#tplBgPrint')
        async with page.expect_download() as dl: await page.click('#tplSave')
        d = await dl.value; tf = tmp / 'tpl.zip'; await d.save_as(tf)
        import zipfile as _zf
        with _zf.ZipFile(tf) as zf:
            tj = json.loads(zf.read('template.json')); names = zf.namelist(); sheet = zf.read('sheet.jpg')
        check('template file is one zip', d.suggested_filename.endswith('.kontemino-template.zip') and tj['kind'] == 'kontemino-template' and tj['name'] == 'テスト社' and tj['pageNo']['y'] == 288 and tj['pageNo']['fmt'] == 'n' and tj['bg'] == 'sheet.jpg' and tj['bgPrint'] and sheet[:2] == b'\xff\xd8', str(names) + str(tj)[:160])
        await page.click('#tplCancel')
        check('template kept in browser', await ev("(async () => (await tplList()).some(t => t.name === 'テスト社'))()"))
        geo = await ev("(async () => { const T = (await tplList())[0], G = pdfGeom(T); return [G.colX[2], G.colW[1], pdfPages(T).length, pdfPages(TPL0).length]; })()")
        check('template geometry', abs(geo[0] - (x2 + 6)) < .6 and geo[2] == geo[3], str(geo))
        await page.click('#bPdf')
        tpdf = await download('dialog [data-a="use"]', 'tpl.pdf')
        check('pdf export with template', tpdf.read_bytes()[:5] == b'%PDF-')
        async with page.expect_download(timeout=300000) as dl: await page.set_input_files('#fileTpl', str(tf))
        check('pdf export from template file', (await dl.value).suggested_filename.endswith('.pdf'))
        rt = await ev("(async () => { const T = (await tplList()).find(t => t.name === 'テスト社'); return [!!T && T.bg && T.bg.startsWith('data:image/jpeg;base64,'), T && T.bgPrint]; })()")
        check('template zip read back with its sheet image', rt == [True, True], str(rt))
        old = tmp / 'old.json'; old.write_text(json.dumps({**tj, 'name': '旧形式', 'bg': None}))
        async with page.expect_download(timeout=300000) as dl: await page.set_input_files('#fileTpl', str(old))
        check('old JSON template still read', (await dl.value).suggested_filename.endswith('.pdf') and await ev("(async () => (await tplList()).some(t => t.name === '旧形式'))()"))
        bad = await ev("(() => { try { normTpl({ kind: 'x' }); return false; } catch { return true; } })()")
        odd = await ev("normTpl({ kind: 'kontemino-template', xs: [1, 2], ys: [50, 40, 10], pad: 99, bg: 'javascript:1' })")
        check('template validation', bad and odd['xs'] == (await ev('TPL0.xs')) and odd['pad'] == 10 and odd['bg'] is None, str(odd)[:200])
        if await ev("$('#dlg').open"): await page.keyboard.press('Escape')
        # scenes: every scene after the first starts a page with its name in the first row; a cover sheet comes first
        lay = await ev("(() => { const P = pdfPages(TPL0); return { pages: P.length, heads: P.flatMap((pg, i) => pg.filter(it => it.scene).map(it => [i, it.r0, pg.indexOf(it)])), firsts: P.map(pg => pg.find(it => !it.scene)).map(it => it && it.e.pi === 0 && (it.e.ci === 0 || !!it.e.c.scene)), nsc: scenes().length }; })()")
        check('pdf scene page breaks', len(lay['heads']) == lay['nsc'] - 1 and all(h[1] == 0 and h[2] == 0 for h in lay['heads']), str(lay))
        raw = pdf.read_bytes()
        check('pdf cover + page labels', f"/Count {lay['pages'] + 1} ".encode() in raw and b'/PageLabels' in raw)
        mp4 = await download('#bMp4', 'out.mp4', True)
        check('mp4 export', mp4.stat().st_size > 1000)
        if shutil.which('ffprobe'):
            out = subprocess.run(['ffprobe', '-v', 'error', '-show_entries', 'stream=codec_type,nb_frames', '-of', 'csv=p=0', str(mp4)], capture_output=True, text=True).stdout
            total = await ev('totalFrames()')
            check('mp4 frames = total', f'video,{total}' in out, out.strip().replace('\n', ' '))
            check('mp4 has audio', 'audio' in out)
        # palette: two clicks on a swatch open the HSV bar; 確定 changes the colour and keeps it in the project
        await page.click('#swatches .sw:nth-child(4)'); await page.click('#swatches .sw:nth-child(4)')
        check('palette bar opens', await ev("editBar === 'pal' && !$('#palBar').hidden && $('#palHOut').textContent !== ''"))
        await ev("(() => { const h = $('#palH'); h.value = 200; h.dispatchEvent(new Event('input')); })()")
        check('cancel keeps the palette', await ev("(() => { $('#palCancel').click(); return !project.palette && editBar === null; })()"))
        await page.click('#swatches .sw:nth-child(4)'); await page.wait_for_timeout(500); await page.click('#swatches .sw:nth-child(4)'); await page.click('#swatches .sw:nth-child(4)')
        await ev("(() => { const h = $('#palH'); h.value = 200; h.dispatchEvent(new Event('input')); })()")
        new_c = await ev("palEdit.c"); await page.click('#palOk')
        check('palette changed', await ev('project.palette && project.palette[3]') == new_c and await ev("toolCfg.pen.slot === 3 && toolCfg.pen.color === '%s'" % new_c), new_c)
        check('old files keep the default palette', await ev("!normalize({ cuts: [] }).palette && !normalize({ cuts: [], palette: ['#000'] }).palette"))
        # tool bar: two clicks on pen / fill / eraser open it; 太さ・筆圧カーブ・手ぶれ補正 per tool; キャンセル restores
        check('no size slider in the toolbar', await ev("!document.querySelector('#tSize')"))
        await page.click('#tFill'); await page.click('#tFill')
        check('tool bar opens on a double click', await ev("editBar === 'tool' && !$('#toolBar').hidden && $('#tbName').textContent === '塗り'"))
        check('defaults keep the old behaviour', await ev("toolCfg.pen.curve === CURVE0 && toolCfg.pen.stab === 5 && toolCfg.eraser.stab === 0 && stabK('pen', true) === .5 && stabK('pen', false) === .35 && radiusFor('pen', .3, true) === toolCfg.pen.size / 2 * (.18 + .82 * .3)"))
        await page.click('#tPen'); check('switching tools keeps the bar, shows that tool', await ev("editBar === 'tool' && $('#tbName').textContent === 'ペン'"))
        cb = await page.locator('#tbCurve').bounding_box()
        await page.mouse.move(cb['x'] + cb['width'] * .36, cb['y'] + cb['height'] * .64); await page.mouse.down()
        await page.mouse.move(cb['x'] + cb['width'] * .3, cb['y'] + cb['height'] * .3, steps=4); await page.mouse.up()
        check('curve point dragged makes light pressure thicker', await ev("applyCurve('pen', .25) > .5 && radiusFor('pen', .25, true) > toolCfg.pen.size / 2 * (.18 + .82 * .25)"), str(await ev('JSON.stringify(toolCfg.pen.curve)')))
        check('curve stays monotone', await ev("(() => { let a = -1; for (let i = 0; i <= 100; i++){ const v = applyCurve('pen', i / 100); if (v < a - 1e-6) return false; a = v; } return applyCurve('pen', 0) === 0 && Math.abs(applyCurve('pen', 1) - 1) < 1e-6; })()"))
        await page.fill('#tbStab', '0'); await page.dispatch_event('#tbStab', 'input')
        check('stabiliser 0 = no lag', await ev("toolCfg.pen.stab === 0 && stabK('pen', true) === 0"))
        check('tool bar stays open while drawing', await ev("(() => { document.querySelector('#stage').dispatchEvent(new PointerEvent('pointerdown', { bubbles: true })); return editBar === 'tool'; })()"))
        await page.click('#tEraser'); check('eraser: no curve, its own stabiliser', await ev("$('#tbCurveBox').hidden && $('#tbStab').value === '0' && $('#tbName').textContent === '消しゴム'"))
        await page.click('#tbCancel')
        check('cancel restores every tool', await ev("editBar === null && toolCfg.pen.curve === CURVE0 && toolCfg.pen.stab === 5"))
        await page.click('#tPen'); await page.wait_for_timeout(500); await page.click('#tPen'); await page.click('#tPen')
        await page.fill('#tbStab', '8'); await page.dispatch_event('#tbStab', 'input'); await page.click('#tbOk')
        check('確定 keeps it on the device', await ev("editBar === null && JSON.parse(localStorage.getItem('konte.tools')).pen.stab === 8 && stabK('pen', true) > .5"))
        await ev("toolCfg.pen.stab = 5; saveToolCfg()"); await page.keyboard.press('b')
        sig = 'JSON.stringify([project.palette || null, project.cuts.map(c => [c.camera || null, c.panels.map(p => [p.frames, artOf(p.id).line.length, p.paper || null, artOf(p.id).bg ? [artOf(p.id).bg.type, roundUnder(bgTOf(artOf(p.id)))] : null]), c.scene || null]), allClips().map(x => [x.c.start, x.c.length])])'
        before = await ev(sig)
        check('名前を付けて保存 shown where the save dialog exists', await ev("!$('#bSaveAs').hidden"))
        z = await download('#bSave', 'project.zip')
        check('first 保存 asks where to save', await ev('__picks === 1 && fileHandle && fileHandle.name.endsWith(".zip")') and '保存先' in await ev("$('#fileName').textContent"))
        await download('#bSave', 'again.zip')
        check('next 保存 overwrites without asking', await ev('__picks === 1 && __writes === 2 && !unsavedFile'))
        await download('#bSaveAs', 'saveas.zip')
        check('名前を付けて保存 asks again', await ev('__picks === 2 && __writes === 3'))
        await page.click('#bNew'); await page.click('dialog .btn:nth-child(2)'); await page.wait_for_timeout(300)
        check('新規 forgets the file', await ev("fileHandle === null && $('#fileName').textContent === ''"))
        await page.click('#bOpen')
        await page.wait_for_function('allClips().length === 3'); await page.wait_for_timeout(300)
        check('zip round trip', before == await ev(sig))
        check('開く remembers the file for 保存', await ev("fileHandle && fileHandle.name === 'opened.zip'"))
        await page.set_input_files('#fileOpen', str(z)); await page.wait_for_timeout(500)
        check('opening without the dialog forgets the file', await ev('fileHandle === null'))
        await page.reload(); await page.wait_for_selector('.pnl'); await page.wait_for_timeout(800)
        check('device storage reload', before == await ev(sig))
        import zipfile, json as _json
        with zipfile.ZipFile(z) as zf:
            names = zf.namelist(); pj = _json.loads(zf.read('project.json'))
        unders = [p.get('under') for c in pj['cuts'] for p in c['panels'] if p.get('under')]
        check('下絵 saved in the zip', any(n.startswith('images/') and n.endswith('.png') for n in names) and len(unders) == 1 and unders[0]['w'] < 1920, str(unders))
        await ev("selectPanel(allPanels().find(p => artOf(p.id).bg).id, true)"); await page.click('#tImg'); await page.click('#bgDel')
        z2 = await download('#bSave', 'project2.zip')
        with zipfile.ZipFile(z2) as zf:
            names = zf.namelist(); pj = _json.loads(zf.read('project.json'))
        check('deleted 下絵 leaves the zip', not any(n.startswith('images/') for n in names) and not any(p.get('under') for c in pj['cuts'] for p in c['panels']))
        await page.click('#tImg')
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
