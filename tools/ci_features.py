"""Feature test for the window, run by the build on Windows and Mac before anything is published.
Covers what changes or moves your files: designs (copy, rename, delete), back panels, the Front Panel folder layout and
the move from the old flat layout, text added in KiCad, text blocks, and the left column closing up.
Run from anywhere: python tools/ci_features.py"""
import glob, importlib.machinery, io, contextlib, json, os, re, shutil, sys, tempfile, traceback

root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
work = tempfile.mkdtemp()
os.environ['APPDATA'] = work
os.makedirs(os.path.join(work, 'synth'))
board = shutil.copy(os.path.join(root, 'examples', 'demo_synth', 'Demo_Synth.kicad_pcb'), os.path.join(work, 'synth'))
FP = os.path.join(work, 'synth', 'Front Panel')
sys.path.insert(0, root)
import panelgen as P
gui = importlib.machinery.SourceFileLoader('gui', os.path.join(root, 'panelgen_gui.pyw')).load_module()
said = []
gui.messagebox.showwarning = gui.messagebox.showinfo = gui.messagebox.showerror = lambda *a, **k: said.append(a[1])
gui.messagebox.askyesno = lambda *a, **k: True               # yes to "delete this design?"
fails = []

def check(what, ok):
    print(('ok    ' if ok else 'FAIL  ') + what, flush=True)
    if not ok:
        fails.append(what)

def generate(app):
    with contextlib.redirect_stdout(io.StringIO()) as out:
        P.main(app.build_args())
    return out.getvalue()

def centre(g):
    b = g.bounds
    return round((b[0] + b[2]) / 2, 2), round((b[1] + b[3]) / 2, 2)

def flat_layout_test():
    """Panels made before v0.32 sit straight in Front Panel: they move into a folder per design, your own files stay."""
    d = os.path.join(work, 'old')
    os.makedirs(os.path.join(d, 'Front Panel', 'images'))
    b = shutil.copy(board, d)
    with contextlib.redirect_stdout(io.StringIO()):
        P.main([b, '-o', os.path.join(d, 'Front Panel', 'Demo_Synth_panel.kicad_pcb')])
    f = os.path.join(d, 'Front Panel')
    for n in ('Demo_Synth_panel_artwork.svg', 'Demo_Synth_panel_gerbers.zip', 'Demo_Synth_panel.before-reset.kicad_pcb',
              'images/logo.png', 'my_own_drawing.svg', '~Demo_Synth_panel.kicad_pcb.lck'):
        open(os.path.join(f, n), 'w').write('x')
    moved, blocked = P.tidy_panel_folder(b)
    check('old layout: a KiCad lock file stops the move', blocked == ['Front'] and not os.path.isdir(os.path.join(f, 'Front')))
    moved, blocked = P.tidy_panel_folder(b, force=True)
    at = lambda *p: os.path.exists(os.path.join(f, *p))
    check('old layout: moved into Front, Inkscape, Gerbers, Backups and Pictures',
          not blocked and at('Front', 'Demo_Synth_panel.kicad_pcb') and at('Front', 'Demo_Synth_panel.panelgen.json')
          and at('Front', 'Inkscape', 'Demo_Synth_panel_artwork.svg') and at('Front', 'Gerbers', 'Demo_Synth_panel_gerbers.zip')
          and at('Front', 'Backups', 'Demo_Synth_panel.before-reset.kicad_pcb') and at('Pictures', 'logo.png')
          and not at('Demo_Synth_panel.kicad_pcb') and not at('~Demo_Synth_panel.kicad_pcb.lck'))
    check('old layout: a file the app did not make stays where it was', at('my_own_drawing.svg'))
    check('old layout: the panel is found in its new place',
          P.panel_path_now(b) == os.path.join(f, 'Front', 'Demo_Synth_panel.kicad_pcb'))

def run(app):
    v = app.vars
    check('demo board loads', bool(app.pv) and len(app.pv['shapes']) > 3)

    # saved before the first Generate: only looking makes no files, a change is on disk straight away
    mems = lambda: glob.glob(os.path.join(FP, '**', '*.panelgen.json'), recursive=True)
    check('only looking at a PCB makes no files next to it', not mems())
    app.ui['texts'] = [dict(id='keep', text='KEEP ME', x=40, y=20, size=2)]; app.persist_ui(); app.update()
    v['label_gap'].set('2.5'); app.update(); app.update_preview(); app.update()
    m = mems(); mem = json.load(open(m[0], encoding='utf-8')) if m else {}
    check('an edit and a setting are saved before the first Generate',
          [t['text'] for t in mem.get('texts', [])] == ['KEEP ME'] and str(mem.get('settings', {}).get('label_gap')) == '2.5')
    app.board_changed(); app.update()
    check('and they come back when the PCB opens again',
          [t['text'] for t in app.ui['texts']] == ['KEEP ME'] and v['label_gap'].get() == '2.5')
    app.ui['texts'] = []; v['label_gap'].set('1.5'); app.persist_ui(); app.update(); app.update_preview(); app.update()

    out = generate(app)
    front = os.path.join(FP, 'Front', 'Demo_Synth_panel.kicad_pcb')
    check('a new panel goes into Front Panel/Front', os.path.exists(front))

    # the left column closes up when a block is hidden (Tk keeps an emptied frame at its old size)
    holder = app.sides_row.master
    v['per_side'].set(True); app.refresh_states(); app.update()
    v['per_side'].set(False); app.refresh_states(); app.update()
    check('a hidden block leaves no empty space', holder.winfo_height() <= 2)

    # text block: lines held by their left end, one under the other
    x1, y1, x2, y2 = app.pv['panel_box']
    app.ask_text = lambda: ('FIRST LINE\nA MUCH LONGER SECOND LINE', 'left')
    app.add_text_at(x1 + 20, y1 + 8); app.update()
    blk = [t for t in app.ui['texts'] if t['text'] in ('FIRST LINE', 'A MUCH LONGER SECOND LINE')]
    check('a two-line text block, lined up on the left', len(blk) == 2 and all(t.get('align') == 'left' for t in blk)
          and blk[0]['x'] == blk[1]['x'] and blk[1]['y'] > blk[0]['y'])
    n_front_texts = len(app.ui['texts'])
    app.persist_ui(); generate(app)

    # designs: a copy has its own folder and settings
    app.ask_new_design = lambda cur: ('Dark', 'copy')
    app.new_design(); app.update()
    dark = os.path.join(FP, 'Dark', 'Demo_Synth_dark_panel.kicad_pcb')
    check('New design (copy) gets its own folder and panel file', app.design_name.get() == 'Dark' and os.path.exists(dark))
    app.ui['texts'] = []; app.persist_ui(); app.update_preview(); app.update()
    app.switch_design('Front'); app.update()
    check('each design keeps its own settings', len(app.ui['texts']) == n_front_texts)
    app.switch_design('Dark'); app.update()
    check('switching back opens the copy', app.design_name.get() == 'Dark' and len(app.ui['texts']) == 0)
    gui.simpledialog = getattr(gui, 'simpledialog', None)
    from tkinter import simpledialog
    simpledialog.askstring = lambda *a, **k: 'Dark 2'
    app.rename_design(); app.update()
    check('Rename moves the folder and renames the files',
          app.design_name.get() == 'Dark 2' and os.path.exists(os.path.join(FP, 'Dark 2', 'Demo_Synth_dark_2_panel.kicad_pcb'))
          and not os.path.exists(os.path.join(FP, 'Dark')))
    app.delete_design(); app.update()
    check('Delete moves the design into Deleted designs',
          app.design_name.get() == 'Front' and glob.glob(os.path.join(FP, 'Deleted designs', 'Dark 2 *', 'Demo_Synth_dark_2_panel.kicad_pcb'))
          and not os.path.exists(os.path.join(FP, 'Dark 2')))

    # back panel: mirrored about the PCB's middle, only the holes you keep
    front_boxes = [s['geom'].bounds for s in app.pv['shapes']]
    pc = app.pv['pcb_box']; cx = (pc[0] + pc[2]) / 2
    app.ask_new_design = lambda cur: ('Back', 'back')
    app.new_design(); app.update()
    pv = app.pv
    # each part's hole on its own (the front merges a row of switches into one slot), flipped back = inside a front hole
    back = [(round(2 * cx - x, 2), y) for x, y in (centre(h['geom']) for h in pv.get('back_hidden', []))]
    inside = lambda p, b: b[0] - 0.02 <= p[0] <= b[2] + 0.02 and b[1] - 0.02 <= p[1] <= b[3] + 0.02
    check('back panel: the other holes are guides, at mirrored positions',
          pv.get('side') == 'back' and back and all(any(inside(p, b) for b in front_boxes) for p in back)
          and all(any(inside(p, b) for p in back) for b in front_boxes))
    check('back panel: no labels or part artwork', not pv.get('labels') and v['labels_on'].get() is False)
    h = pv['back_hidden'][0]
    app.back_hole(h['key'], True); app.update()
    check('back panel: a hole added with the right-click command', len(app.pv['shapes']) == len(pv['shapes']) + 1
          and centre(app.pv['shapes'][-1]['geom']) in {centre(h['geom'])} | {centre(s['geom']) for s in app.pv['shapes']})
    generate(app)
    back = os.path.join(FP, 'Back', 'Demo_Synth_back_panel.kicad_pcb')
    mem = json.load(open(back[:-len('.kicad_pcb')] + '.panelgen.json', encoding='utf-8'))
    check('back panel: written to Front Panel/Back, and stays a back panel',
          os.path.exists(back) and mem.get('side') == 'back' and mem.get('back_on') == [h['key']])
    app.back_hole(h['key'], False); app.update()
    check('back panel: the hole taken off again', len(app.pv['shapes']) == len(pv['shapes']))

    # text and lines added in KiCad: kept, shown, checked
    app.switch_design('Front'); app.update()
    hole = app.pv['shapes'][0]['geom'].bounds
    t = open(front, encoding='utf-8').read().rstrip()
    assert t.endswith(')')
    add = (f'\t(gr_text "ADDED IN KICAD" (at {x1 + 40:.2f} {y2 - 6:.2f} 0) (layer "F.SilkS") (uuid "11111111-2222-3333-4444-555555555555")\n'
           f'\t\t(effects (font (size 1.5 1.5) (thickness 0.2))))\n'
           f'\t(gr_text "OVER A HOLE" (at {(hole[0] + hole[2]) / 2:.2f} {(hole[1] + hole[3]) / 2:.2f} 0) (layer "F.SilkS") '
           f'(uuid "11111111-2222-3333-4444-666666666666")\n\t\t(effects (font (size 1.5 1.5) (thickness 0.2))))\n'
           f'\t(gr_line (start {x1 + 40:.2f} {y2 - 4:.2f}) (end {x1 + 60:.2f} {y2 - 4:.2f}) (stroke (width 0.3) (type solid)) '
           f'(layer "F.SilkS") (uuid "11111111-2222-3333-4444-777777777777"))\n')
    open(front, 'w', encoding='utf-8').write(t[:-1] + add + ')\n')
    app.update_preview(); app.update()
    items = app.pv.get('kicad_items', [])
    st = {i.get('text') or i['what']: i.get('status') for i in items}
    check('KiCad items: shown in the preview', len(items) == 3)
    check('KiCad items: one over a hole is warned, the others are not',
          st.get('OVER A HOLE') == 'warn' and st.get('ADDED IN KICAD') == 'ok' and st.get('a line') == 'ok'
          and any('added in KiCad' in l and 'OVER A HOLE' in l for l in app.pv.get('log', [])))
    generate(app)
    t2 = open(front, encoding='utf-8').read()
    check('KiCad items: kept when the panel is generated again',
          t2.count('ADDED IN KICAD') == 1 and t2.count('OVER A HOLE') == 1 and '11111111-2222-3333-4444-777777777777' in t2)

    # box ends can come in past their first size; a box never gets shorter than its text
    app.switch_design('Front'); app.update()
    st = next(t for t in app.ui['texts'] if t['text'] == 'FIRST LINE')
    st['box'] = 'filled'; key = 'box:text:' + st['id']
    tbox = lambda: next(b for b in app.pv['tab_boxes'] if b['key'] == key)
    app.persist_ui(); app.update_preview(); app.update(); b0 = tbox()['box']
    app.ui['label_edits'][key] = {'r': 10.0, 'l': -4.0}; app.update_preview(); app.update(); b1 = tbox()['box']
    check('a box end comes in past its first size', abs(b1[0] - (b0[0] + 4)) < 0.05 and abs(b1[2] - (b0[2] + 10)) < 0.05)
    app.ui['label_edits'][key] = {'r': 10.0, 'l': -40.0}; app.update_preview(); app.update(); b2 = tbox()['box']
    kb = next(k['box'] for k in app.pv['knocked'] if k['text'] == 'FIRST LINE')
    check('a box never gets shorter than its text', b2[0] < kb[0] and kb[2] < b2[2])
    st.pop('box'); app.ui['label_edits'].pop(key, None)
    # an output box can go round its hole only, with its label printed outside it
    app.vars['labels_on'].set(True); app.vars['art_outputs'].set(True); app.update_preview(); app.update()
    outs = [b for b in app.pv['tab_boxes'] if b['kind'] == 'output']
    if outs:
        o = outs[0]; fid = o['key'][4:]
        cut = lambda: any(k['fid'] == fid for k in app.pv['knocked'])
        was = cut()
        app.ui['label_edits']['tab:*output'] = {'t': -(o['hole'][1] - o['box'][1])}; app.update_preview(); app.update()
        o2 = next(b for b in app.pv['tab_boxes'] if b['key'] == o['key'])
        check('an output box can go round its hole only, its label outside',
              was and not cut() and abs(o2['box'][1] - o['hole'][1]) < 0.05 and any(L['fid'] == fid for L in app.pv['labels']))
        app.ui['label_edits'].pop('tab:*output', None); app.update_preview(); app.update()
        # sizes from the centre of the hole: typed exactly, and the same on all sides
        o = next(b for b in app.pv['tab_boxes'] if b['key'] == o['key'])
        app.set_output_dists(o, {'l': 6.0}); app.update()
        o = next(b for b in app.pv['tab_boxes'] if b['key'] == o['key'])
        check('an output box side typed as a distance from the hole centre', abs(app.output_dists(o)['l'] - 6.0) < 0.02)
        app.set_output_dists(o, {k: 4.3 for k in 'ltrb'}); app.update()
        o = next(b for b in app.pv['tab_boxes'] if b['key'] == o['key'])
        dd = app.output_dists(o)
        check('an output box the same on all sides (label outside)', max(dd.values()) - min(dd.values()) < 0.02
              and abs(dd['l'] - 4.3) < 0.02 and not cut())
        app.ui['label_edits'].pop('tab:*output', None); app.ui['label_edits'].pop(o['key'], None)
    else:
        check('an output box can go round its hole only, its label outside', False)

    # a box round a row of pots: deleted with the Delete key, then brought back with its tick box
    kept = app.ui.get('texts', []); app.ui['texts'] = []           # (the texts the tests above added are in its way)
    v = app.vars; v['art_on'].set(True); v['art_groups_pot'].set(True); app.update_preview(); app.update()
    grp = [b for b in app.pv['tab_boxes'] if b['kind'] == 'group' and b.get('of') == 'pot']
    if grp:
        app.multi, app.shape_sel, app.body_sel = [], [], None
        app.sel = app.sel_key(next(t for t in app.targets if t[1] == 'tab' and t[2]['key'] == grp[0]['key'])); app.delete_selected(); app.update_preview(); app.update()
        gone = not any(b['key'] == grp[0]['key'] for b in app.pv['tab_boxes'])
        check('a deleted row box is gone, and Result says how to bring it back',
              gone and any('you deleted the box round' in l for l in app.pv['log']))
        v['art_groups_pot'].set(False); app.update_preview(); app.update()
        v['art_groups_pot'].set(True); app.update_preview(); app.update()
        check('untick and tick brings a deleted row box back', any(b['key'] == grp[0]['key'] for b in app.pv['tab_boxes']))
        v['art_groups_pot'].set(False)
        app.ui['texts'] = kept; app.update_preview(); app.update()
    else:
        check('a deleted row box is gone, and Result says how to bring it back', False)

    # texts of your own stacked or on their side, as the title can be
    kept = app.ui.get('texts', [])
    app.ui['texts'] = [dict(id='st', text='ACID', x=60, y=45, size=2, dir='stacked'),
                       dict(id='up', text='UP SIDE', x=20, y=45, size=2, dir='on'),
                       dict(id='dn', text='DOWN', x=30, y=45, size=2, dir='on-mirror')]
    app.persist_ui(); app.update_preview(); app.update()
    own = {L['fid']: L for L in app.pv['labels'] if L.get('own')}
    st, up = own.get('text:st'), own.get('text:up')
    check('a stacked text is tall and narrow, a text on its side too',
          st is not None and up is not None and P.label_rect(st)[3] - P.label_rect(st)[1] > 3 * st['w']
          and P.label_rect(up)[3] - P.label_rect(up)[1] > 3 * up['w'])
    generate(app)
    pan = open(os.path.join(work, 'synth', 'Front Panel', 'Front', 'Demo_Synth_panel.kicad_pcb'), encoding='utf-8').read()
    check('in KiCad: on its side is turned 90 or 270, stacked is one text per letter',
          re.search(r'gr_text "UP SIDE" \(at 20 45 90\)', pan) is not None and re.search(r'gr_text "DOWN" \(at 30 45 270\)', pan) is not None
          and all(re.search(r'gr_text "%s" \(at 60 [0-9.]+ 0\)' % ch, pan) for ch in 'ACID'))
    app.ui['texts'] = [dict(id='sb', text='ACID', x=60, y=45, size=2, dir='stacked', box='outline'),
                       dict(id='ab', text='ACID', x=100, y=15, size=2, box='outline')]
    app.persist_ui(); app.update_preview(); app.update()
    bx = {b['key']: b['box'] for b in app.pv['tab_boxes'] if b['kind'] == 'textbox'}
    sb, ab = bx.get('box:text:sb'), bx.get('box:text:ab')
    check('a box round a stacked text is as wide as the same box across is tall',
          sb is not None and ab is not None and -0.05 < (sb[2] - sb[0]) - (ab[3] - ab[1]) < 0.15)   # (wider only by letters wider than capitals are tall)
    # boxes over keys: one height for all, and the ends the same gap in from the outer keys (2 keys or 4)
    app.ui['texts'] = [dict(id='k12', text='AB', x=40.3, y=60, size=2, box='outline'),
                       dict(id='k34', text='CDEF', x=78.4, y=60, size=2, box='outline'),
                       dict(id='k58', text='GH', x=135.6, y=60, size=2, box='outline')]
    app.ui['label_edits']['box:text:k58'] = dict(l=25.0, r=25.0)
    v['box_height'].set('3'); v['box_key_ends'].set(True); v['box_key_gap'].set('1.5')
    app.persist_ui(); app.update_preview(); app.update()
    bx = {b['key']: b['box'] for b in app.pv['tab_boxes'] if b['kind'] == 'textbox'}
    k12, k34, k58 = (bx.get('box:text:' + k) for k in ('k12', 'k34', 'k58'))
    ln = lambda b: b[2] - b[0]
    check('every box round a text is as tall as Box height', all(b and abs(b[3] - b[1] - 3) < 0.01 for b in (k12, k34, k58)))
    check('boxes over 2 keys are the same length, and one over 4 keys is 2 key pitches longer',
          k12 and k34 and k58 and abs(ln(k12) - ln(k34)) < 0.05 and abs(ln(k58) - ln(k12) - 2 * 19.05) < 0.4)
    app.ui['label_edits'].pop('box:text:k58', None); v['box_height'].set('0'); v['box_key_ends'].set(False)
    app.ui['texts'] = kept; app.persist_ui(); app.update_preview(); app.update()

    # saved work moved into a folder inside the design's folder: found, and copied back into place
    fr = os.path.join(FP, 'Front'); keep = os.path.join(fr, '13 Dec - old version'); os.makedirs(keep, exist_ok=True)
    app.ui['texts'] = [dict(id='lost', text='FIND ME', x=40, y=20, size=2)]; app.persist_ui(); app.update()
    for f in glob.glob(os.path.join(fr, 'Demo_Synth_panel.*')):
        shutil.move(f, keep)
    app.board_changed(); app.update()
    check('work moved into a folder inside Front is offered and brought back',
          [t['text'] for t in app.ui['texts']] == ['FIND ME'] and os.path.exists(os.path.join(fr, 'Demo_Synth_panel.panelgen.json'))
          and os.path.exists(os.path.join(keep, 'Demo_Synth_panel.panelgen.json')))
    shutil.rmtree(keep); app.ui['texts'] = kept; app.persist_ui(); app.update_preview(); app.update()

    # a PCB that is itself the panel: no holes for parts, the PCB kept whole in the copy, artwork added
    v['panel_type'].set('pcb'); app.ui['texts'] = [dict(id='pp', text='ON THE PCB', x=60, y=20, size=2)]
    app.persist_ui(); app.update_preview(); app.update()
    check('this PCB is the panel: no holes are made for its parts',
          app.pv.get('is_pcb') and not [s_ for s_ in app.pv['shapes'] if not str(s_.get('key')).startswith('board:')])
    generate(app)
    src = open(os.path.join(work, 'synth', 'Demo_Synth.kicad_pcb'), encoding='utf-8').read()
    cp = open(os.path.join(FP, 'Front', 'Demo_Synth_panel.kicad_pcb'), encoding='utf-8').read()
    check('…and the panel file is the whole PCB with the artwork added',
          all(src[a_:b_] in cp for a_, b_ in P.top_level_spans(src)) and 'ON THE PCB' in cp)
    v['panel_type'].set('separate'); app.ui['texts'] = kept; app.persist_ui(); app.update_preview(); app.update()
    generate(app)

    flat_layout_test()
    check('no error boxes', not said)

def main():
    app = gui.App(board); app.geometry('1400x900+0+0')
    def go():
        try:
            run(app)
        except Exception:
            traceback.print_exc(); fails.append('crashed')
        app.destroy()
    app.after(3000, go)
    app.mainloop()
    for s in said:
        print('said:', s)
    sys.exit(1 if fails else 0)

main()
