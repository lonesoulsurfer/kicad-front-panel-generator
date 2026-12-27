#!/usr/bin/env python3
"""Panel Generator - a window for panelgen. Double-click to run (or: py panelgen_gui.pyw [board.kicad_pcb])."""
import contextlib, glob, io, json, math, os, re, shutil, subprocess, sys, time, traceback
import tkinter as tk
from tkinter import ttk, filedialog, messagebox, font as tkfont

HERE = os.path.dirname(sys.executable) if getattr(sys, 'frozen', False) else os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
if getattr(sys, 'frozen', False) and HERE.endswith(os.path.join('.app', 'Contents', 'MacOS')):
    HERE = os.path.dirname(os.path.dirname(os.path.dirname(HERE)))     # a Mac app: the folder the app is in
CONFIG = os.path.join(os.environ.get('APPDATA') or os.path.expanduser('~'), 'panelgen', 'gui.json')

DEFAULTS = dict(panel_type='separate', margin=0.0, margin_top=0.0, margin_right=0.0, margin_bottom=0.0, margin_left=0.0,
                screws='none', screw_dia=2.2, screw_inset=3.5, screw_slot=0.0, rail_slot=0.0, screw_head='auto',
                corner_radius=0.0, grow=0.0, svg=False, check_uncut='on', copper='back',
                artwork='off', labels='off', label_size=2.0, label_gap=1.5, label_pos='above', label_font='', label_bold='off', label_caps='off',
                extras='on', auto_art='off', art_style='Classic synth', art_scale='ticks', art_rings='on', art_outputs='off', art_border='off',
                art_border_radius=0.0, art_border_gap=0.0, art_border_width=0.6, ring_width=0.8, ring_gap=0.8, box_height=0.0, box_key_ends='off', box_key_gap=1.0, art_groups='off', art_tabs='off',
                art_title='', art_maker='', title_size=5.0, knob_size=13.0)
SCREW_HEADS = ['Auto (twice the hole)', 'Off', '4 · M2 pan head', '5 · M2.5 pan head', '5.6 · M3 pan head',
               '5.7 · M3 button head', '7 · M3 with washer']
ART_STYLES = {   # what each style switches on
    'None': dict(scale='None', rings=False, outputs=False, border=False, groups=False, tabs=False),
    'Minimal': dict(scale='Ticks', rings=False, outputs=False, border=False, groups=False, tabs=False),
    'Classic synth': dict(scale='Numbers 0-10', rings=True, outputs=False, border=True, groups=True, tabs=True),
    'Modular': dict(scale='Ticks', rings=False, outputs=True, border=False, groups=False, tabs=True),
}
STYLE_KEYS = ('scale', 'rings', 'outputs', 'border', 'tabs')
GROUP_KINDS = ('pot', 'button', 'jack')
TECH_URL = 'https://github.com/lonesoulsurfer/kicad-front-panel-generator/blob/main/docs/TECHNICAL.md'
HOW_PANEL = [("Change the size of one part's hole", "In KiCad, on the PCB, open the part's properties and add a field named Panel. Its value sets the hole: circle:6.5 (a 6.5 mm round hole), square:7, rect:8x6. The hole stays centred on the part and moves with it. For several parts the same (all the tactile switches with caps, say), add the field to the symbol in the schematic and use Update PCB from Schematic."), ("Give a hole to a part the generator doesn't know", 'Draw the hole on the User.1 layer of the PCB: any closed shape there is cut exactly as drawn. Or add a Panel field (above). If you use the part often, add a rule for it to panel_rules.json, next to the app.'), ('Stop a part getting a hole', "Add a Panel field with the value skip. Or, if it shows an orange 'no cutout?' box, click the box. Or delete its hole in the panel file in KiCad - it then stays off, and is listed under Holes you removed or changed."), ("Add a hole for something that isn't on the PCB", 'A jack or switch wired to the board: use Extra holes above. Or, in the panel file in KiCad, place a part from PanelParts.pretty (jacks, LEDs, toggles, tactile switch, screws, a USB-C charge slot).'), ('Move or resize a hole just on the panel', 'Change it in the panel file in KiCad and save. Your version is kept every time you generate, and listed under Holes you removed or changed - pick it there and click Bring back to undo it.'), ('Show where a part is without cutting a hole', 'Draw it on the User.2 layer of the PCB. It shows in the preview as a blue guide to line things up with, and is never cut or printed.'), ('Check the spacing by the size of the parts',
  "Right-click a hole and choose Show the part's size round it: a dashed blue circle or rectangle for the part's body, nut or knob. Drag its edge to set the size - the size and the gap to the nearest part show as you drag. A rectangle's sides move one at a time, so it can stick out to one side of its hole (a board with its connector at one end); a corner moves two sides; Shift keeps it even round the hole. Or put one on every hole that size at once. They're never cut or printed."),
 ('Start again from the PCB', 'Reset (above the preview) takes the panel back to the bare PCB: its own size and holes, nothing added. Undo brings it all back.')]
HOW_ART = [('Change what a label says', "Click it (or right-click, Change text). To set it on the PCB so it's the same every time, add a field named Label to the part in KiCad - it's used instead of the part's Value."), ('Line labels up', 'Drag a label: it snaps level with the others, to the middle of holes and of the keys under a window (the blue dotted outlines), and half way between two holes. Hold Alt to place it freely.'), ('Change several things at once', 'Drag a box round them, or Shift-click each. Then drag them together, copy them (Ctrl+C, Ctrl+V), or press Delete.'), ('White text on a black bar', "Click the text and set Box to A filled bar - the text is cut out of it. Drag the bar's ends to stretch it over a row of keys."), ('Put a shape round a hole', 'Set it up under Shapes, then right-click the hole and choose Add a shape round it. A filled box pulled over a label cuts the label out of it.'), ('Measure, or place something an exact distance away', 'Click Measure, click the first point, then type a length and press Enter. The ruler stays as a guide: things snap to its ends and middle. Hold Ctrl to keep it straight. To move a label an exact distance from a hole: measure from the hole edge to the label edge, click the figure on the ruler, type the distance and press Enter.'), ('Anything else', 'Switch on Artwork from Inkscape and draw it there: black prints, white cuts out of black.')]
MULTI = ('text', 'label', 'line', 'image')    # what a box or Shift-click can pick up, besides holes you added
MARKS = {'Circle': 'circle', 'Box': 'box', 'Triangle': 'triangle', 'Hexagon': 'hexagon', 'Diamond': 'diamond'}
LINE_ENDS = {'Plain': 'none', 'Arrow at the end': 'end', 'Arrows at both ends': 'both'}
MY_STYLE = 'My style'
STYLE_VARS = ('labels_on', 'label_pos', 'label_gap', 'label_size', 'label_font', 'label_bold', 'label_caps', 'art_scale',
              'knob_size', 'art_rings', 'ring_width', 'ring_gap', 'box_height', 'box_key_ends', 'box_key_gap', 'art_outputs', 'art_tabs', 'art_border', 'border_gap',
              'border_radius', 'border_width', 'title_size', 'title_dir', 'art_maker', 'line_w') + tuple('art_groups_' + k for k in GROUP_KINDS)
TITLE_DIRS = {'Across': 'off', 'Stacked': 'stacked', 'On its side': 'on', 'On its side, reading down': 'on-mirror'}
SCALES = {'None': 'none', 'Ticks': 'ticks', 'Numbers 0-10': 'numbers', 'Centre zero (- 0 +)': 'bipolar'}
KICAD_FONT = "KiCad's own font"
HOLE_SIZES = ('3.2  ·  3 mm LED or M3 screw', '5.2  ·  5 mm LED or small toggle', '6.2  ·  3.5 mm jack', '6.5  ·  mini toggle switch',
              '7.5  ·  pot or encoder', '4  ·  6x6 tactile switch', '10  ·  6.35 mm jack', '2.7  ·  M2.5 screw', '2.2  ·  M2 screw')
SHAPE_NAMES = {'hole': 'hole', 'rect': 'rectangle', 'slot': 'slot'}
# Alt held (on Windows, 0x0008 is Num Lock; on a Mac, Option is 0x0010 and 0x0008 is Command)
ALT_MASK = 0x20000 if sys.platform == 'win32' else 0x0010 if sys.platform == 'darwin' else 0x0008
STRAIGHT_MASK = 0x0005 | (0x0008 if sys.platform == 'darwin' else 0)   # Shift or Ctrl, and Command on a Mac
MAC = sys.platform == 'darwin'
MONO = ('Consolas', 9) if sys.platform == 'win32' else ('Menlo', 11) if MAC else ('DejaVu Sans Mono', 9)

# preview colours
C_BG, C_PANEL, C_PANEL_EDGE, C_HOLE = '#eef1f4', '#3b4754', '#1f262e', '#eef1f4'
C_PCB, C_RAIL = '#3d8bfd', '#8b97a4'
C_WARN, C_WARN_FILL, C_ERR, C_ERR_FILL = '#e8930c', '#fbe3b6', '#d93025', '#f6c3bf'
C_OK_TXT, C_WARN_TXT, C_ERR_TXT, C_DIM = '#1e7e34', '#b35c00', '#c00000', '#6b7580'


DESIGN_OF = {}        # board -> the design open for it ('' = the first one, Front)
# a back panel starts with none of the artwork made for the parts (labels, rings, scales, boxes, tabs, the title)
BACK_SETTINGS = dict(labels='off', art_rings='off', art_tabs='off', art_groups='off', art_scale='none', art_outputs='off',
                     art_title='', artwork='off', check_uncut='off')


def board_key(board):
    return os.path.normcase(os.path.normpath(os.path.abspath(board))) if board else ''


def panel_paths(board, design=None):
    """Panel and its memory file, for the design open for this board unless one is named: in the design's own folder
    in Front Panel (or where an older version put it, if it hasn't been moved yet)."""
    import panelgen
    if design is None:
        design = DESIGN_OF.get(board_key(board), '')
    p = panelgen.panel_path_now(board, design)
    return p, p[:-len('.kicad_pcb')] + '.panelgen.json'


def design_files(board, design):
    """The files of one design: in its folder and its Inkscape/Gerbers/Backups folders, every file or folder whose name
    starts with the panel's name (another PCB's designs can share the folder). Returns (paths, KiCad lock files)."""
    stem_path = panel_paths(board, design)[0][:-len('.kicad_pcb')]
    d, stem = os.path.split(stem_path)
    out, locks = [], []
    for sub in ('', 'Inkscape', 'Gerbers', 'Backups'):
        dd = os.path.join(d, sub)
        if sub and (not os.path.isdir(dd) or os.path.basename(dd) == os.path.basename(d)):
            continue
        for f in (os.listdir(dd) if os.path.isdir(dd) else []):
            if f.startswith(stem) and f[len(stem):len(stem) + 1] in ('.', '_', '-'):
                out.append(os.path.join(dd, f))
            elif f.startswith('~' + stem):
                locks.append(os.path.join(dd, f))
    return sorted(out), locks


def list_designs(board):
    """The designs made for this board: Front first, then the others by name (their memory file says their name)."""
    import glob, panelgen
    names = ['Front']
    if not board:
        return names
    root = panelgen.panel_root(board)
    head = os.path.basename(panelgen.panel_file_name(board))[:-len('_panel.kicad_pcb')] + '_'
    found = glob.glob(os.path.join(glob.escape(root), '*', glob.escape(head) + '*_panel.panelgen.json')) + \
        glob.glob(os.path.join(glob.escape(root), glob.escape(head) + '*_panel.panelgen.json'))
    for mp in sorted(found, key=lambda x: os.path.basename(x).lower()):
        nm = load_json(mp).get('design')
        slug = os.path.basename(mp)[len(head):-len('_panel.panelgen.json')]
        if nm and panelgen.design_slug(nm) == slug and nm not in names:
            names.append(nm)
    return names


def lock_file(path):
    d, f = os.path.split(path)
    return os.path.join(d, '~' + f + '.lck')


def open_path(p):
    """Open a file or folder the way double-clicking it would."""
    if hasattr(os, 'startfile'):
        os.startfile(p)
    else:
        subprocess.Popen(['open' if MAC else 'xdg-open', p])


def find_kicad():
    """Newest KiCad PCB editor, or None. On a Mac, the pcbnew app inside the KiCad folder."""
    if MAC:
        import panelgen
        for d in panelgen.mac_kicad_dirs():
            p = os.path.join(d, 'pcbnew.app')
            if os.path.isdir(p):
                return p
        return None
    hits = glob.glob(r'C:\Program Files\KiCad\*\bin\pcbnew.exe')
    def ver(p):
        m = re.search(r'KiCad\\([\d.]+)\\', p)
        return [int(x) for x in m.group(1).split('.')] if m else [0]
    return sorted(hits, key=ver)[-1] if hits else None


def load_json(path):
    try:
        with open(path, encoding='utf-8') as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def mtime(path):
    try:
        return os.path.getmtime(path)
    except OSError:
        return None


class E_:
    """A stand-in mouse event at a known spot on the preview."""
    def __init__(self, xy, state=0):
        self.x, self.y, self.state = xy[0], xy[1], state


class Tip:
    """Hover help for a widget."""
    def __init__(self, widget, text):
        self.w, self.text, self.top = widget, text, None
        widget.bind('<Enter>', self.show, add='+')
        widget.bind('<Leave>', self.hide, add='+')

    def show(self, _=None):
        if self.top or not self.text:
            return
        x, y = self.w.winfo_rootx() + 12, self.w.winfo_rooty() + self.w.winfo_height() + 4
        self.top = tk.Toplevel(self.w); self.top.wm_overrideredirect(True); self.top.wm_geometry(f'+{x}+{y}')
        tk.Label(self.top, text=self.text, justify='left', wraplength=340, bg='#fffbe6', fg='#222',
                 relief='solid', borderwidth=1, padx=8, pady=5).pack()
        # keep it inside the window (and the screen): near the right edge it opens to the left, near the bottom above
        self.top.update_idletasks()
        tw, th = self.top.winfo_reqwidth(), self.top.winfo_reqheight()
        win = self.w.winfo_toplevel()
        right = min(win.winfo_rootx() + win.winfo_width(), self.w.winfo_screenwidth()) - 4
        bottom = min(win.winfo_rooty() + win.winfo_height(), self.w.winfo_screenheight()) - 4
        if x + tw > right:
            x = max(win.winfo_rootx() + 4, right - tw)
        if y + th > bottom:
            y = max(4, self.w.winfo_rooty() - th - 4)
        self.top.wm_geometry(f'+{x}+{y}')

    def hide(self, _=None):
        if self.top:
            self.top.destroy(); self.top = None


class App(tk.Tk):
    def __init__(self, board=None):
        super().__init__()
        import panelgen
        self.pg = panelgen
        self.title(f'Panel Generator {panelgen.VERSION}')
        self.geometry('1200x800'); self.minsize(1000, 700)
        self.themed = self.apply_theme()
        self.cfg = load_json(CONFIG)
        self.board = tk.StringVar(value=board or self.cfg.get('last_board', ''))
        DESIGN_OF.update(self.cfg.get('designs', {}))     # the design you used last, for each board
        v = self.vars = {}
        v['margin'] = tk.StringVar(value='0')
        v['per_side'] = tk.BooleanVar()
        v['panel_type'] = tk.StringVar(value='separate')
        for s in ('top', 'right', 'bottom', 'left'):
            v[s] = tk.StringVar(value='0')
        v['screws'] = tk.StringVar(value='none')
        v['screw_head'] = tk.StringVar(value=SCREW_HEADS[0])
        v['screw_dia'] = tk.StringVar(value='2.2'); v['screw_inset'] = tk.StringVar(value='3.5')
        v['case_shape'] = tk.StringVar(value='round'); v['slot'] = tk.StringVar(value='4')
        v['rail_shape'] = tk.StringVar(value='round'); v['rslot'] = tk.StringVar(value='5')
        v['radius'] = tk.StringVar(value='0')
        v['svg'] = tk.BooleanVar(); v['open'] = tk.BooleanVar(value=self.cfg.get('open_after', True))
        v['art_on'] = tk.BooleanVar()
        v['texts_on'] = tk.BooleanVar(value=True); v['pictures_on'] = tk.BooleanVar(value=True)
        v['art_style'] = tk.StringVar(value='None')
        v['art_scale'] = tk.StringVar(value='None'); v['art_rings'] = tk.BooleanVar()
        v['art_outputs'] = tk.BooleanVar(); v['art_border'] = tk.BooleanVar()
        for k in GROUP_KINDS:
            v['art_groups_' + k] = tk.BooleanVar()
            v['art_groups_' + k].trace_add('write', lambda *_, k=k: self.group_ticked(k))
        v['copper'] = tk.BooleanVar(value=True)
        v['art_tabs'] = tk.BooleanVar(); v['border_radius'] = tk.StringVar(value='0')
        v['border_width'] = tk.StringVar(value='0.6')
        v['border_gap'] = tk.StringVar(value='0'); v['ring_width'] = tk.StringVar(value='0.8'); v['ring_gap'] = tk.StringVar(value='0.8')
        v['box_height'] = tk.StringVar(value='0'); v['box_key_ends'] = tk.BooleanVar(value=False); v['box_key_gap'] = tk.StringVar(value='1')
        v['art_title'] = tk.StringVar(); v['art_maker'] = tk.StringVar(); v['title_mirror'] = tk.BooleanVar()
        v['line_w'] = tk.StringVar(value='0.5')
        v['mark_kind'] = tk.StringVar(value='Circle'); v['mark_fill'] = tk.BooleanVar(); v['mark_gap'] = tk.StringVar(value='1')
        v['mark_w'] = tk.StringVar(value='0.6'); v['mark_r'] = tk.StringVar(value='1')
        v['title_size'] = tk.StringVar(value='5'); v['knob_size'] = tk.StringVar(value='13')
        v['title_dir'] = tk.StringVar(value='Across')
        v['labels_on'] = tk.BooleanVar(); v['label_pos'] = tk.StringVar(value='above')
        v['label_gap'] = tk.StringVar(value='1.5'); v['label_size'] = tk.StringVar(value='2')
        v['label_font'] = tk.StringVar(value=KICAD_FONT); v['label_bold'] = tk.BooleanVar(); v['label_caps'] = tk.BooleanVar()
        self.ui = {'ignore': {}, 'label_edits': {}, 'texts': [], 'art_pos': {}, 'images': [], 'shapes': [], 'lines': [], 'titles': [], 'marks': [], 'bodies': []}   # ignored parts, label changes, your texts, moved title, pictures
        self.undo_stack, self.state_prev, self.restoring = [], None, False
        self.editor = None
        self.mode, self.pv, self.after_id, self.loading = None, None, None, False
        self.stamp = None
        self.guides_at = None        # when the guides in the artwork file were last brought up to date
        self.result_is_preview = True
        self.build()
        for k, var in v.items():
            if k != 'open':
                var.trace_add('write', lambda *_: self.settings_changed())
        if self.board.get():
            self.board_changed()
        else:
            self.show_boards()
        self.refresh_states()
        self.after(1500, self.watch_files)

    # ------------------------------------------------------------------ look
    def apply_theme(self):
        try:
            import sv_ttk
            sv_ttk.set_theme('light')
            themed = True
        except Exception:
            self.theme_error = traceback.format_exc()
            st = ttk.Style(self)
            for t in ('vista', 'clam'):
                if t in st.theme_names():
                    st.theme_use(t); break
            themed = False
        base = tkfont.nametofont('TkDefaultFont')
        fam = base.actual('family')
        self.f_title = tkfont.Font(family=fam, size=base.actual('size') + 3, weight='bold')
        self.f_head = tkfont.Font(family=fam, size=base.actual('size') + 1, weight='bold')
        self.f_small = tkfont.Font(family=fam, size=max(8, base.actual('size') - 1))
        st = ttk.Style(self)
        st.configure('Head.TLabel', font=self.f_head)
        st.configure('Title.TLabel', font=self.f_title)
        st.configure('Dim.TLabel', foreground=C_DIM, font=self.f_small)
        st.configure('Badge.TLabel', font=self.f_head)
        st.configure('Group.TLabel', font=self.f_head, foreground='#2563eb')
        self.f_sub = tkfont.Font(family=fam, size=max(8, base.actual('size') - 1), weight='bold')
        st.configure('Sub.TLabel', font=self.f_sub, foreground='#5b6b7d')
        st.configure('Chev.TLabel', font=self.f_head, foreground='#5b6b7d')
        if not themed:
            st.configure('Card.TFrame', relief='solid', borderwidth=1)
            st.configure('Accent.TButton', font=self.f_head, padding=8)
        return themed

    # ------------------------------------------------------------------ layout
    def build(self):
        v = self.vars
        root = ttk.Frame(self, padding=(14, 10)); root.pack(fill='both', expand=True)
        root.columnconfigure(2, weight=1); root.rowconfigure(1, weight=1)


        bg = ttk.Style(self).lookup('TFrame', 'background') or C_BG
        lc = self.left_col = ttk.Frame(root, width=int(self.cfg.get('left_w', 530))); lc.grid(row=1, column=0, sticky='nsew')
        lc.pack_propagate(False)                  # its width is what you drag it to, not what its contents ask for
        self.sash(root, 'v').grid(row=1, column=1, sticky='ns')
        self.sections, self.switches = {}, {}
        self.collapsed = set(self.cfg.get('collapsed', []))
        self.tab = 'panel'

        # always in view: the PCB, and the two halves of the job
        top = ttk.Frame(lc); top.pack(fill='x')
        s = self.section('pcb', 'Your PCB', None, parent=top, fold=False)
        row = ttk.Frame(s); row.pack(fill='x')
        self.board_name = tk.StringVar()
        cb = self.board_box = ttk.Combobox(row, textvariable=self.board_name, state='readonly')
        cb.pack(side='left', fill='x', expand=True)
        cb.bind('<<ComboboxSelected>>', self.pick_recent)
        self.board_tip = Tip(cb, 'The synth PCB with the parts on it. Save it in KiCad first.')
        ttk.Button(row, text='Browse…', command=self.browse).pack(side='left', padx=(6, 0))
        drow = ttk.Frame(s); drow.pack(fill='x', pady=(6, 0))
        ttk.Label(drow, text='Design').pack(side='left', padx=(0, 6))
        self.design_name = tk.StringVar(value='Front')
        dcb = self.design_box = ttk.Combobox(drow, textvariable=self.design_name, state='readonly', width=8)
        dcb.pack(side='left', fill='x', expand=True)
        dcb.bind('<<ComboboxSelected>>', lambda e: self.switch_design(self.design_name.get()))
        Tip(dcb, 'Several panels for the same PCB: try other looks, or make a back panel. Each design has its own '
                 'panel file and gerbers. The first one is called Front.')
        for txt, cmd, tip in (('New…', self.new_design, 'Start another design for this PCB: a copy of this one, or a back panel.'),
                              ('Rename…', self.rename_design, 'Give this design another name. (Front keeps its name.)'),
                              ('Delete…', self.delete_design, 'Delete this design. Its files go into a "Deleted designs" folder, '
                                                              'so you can get them back. (Front stays.)')):
            b_ = ttk.Button(drow, text=txt, command=cmd); b_.pack(side='left', padx=(6, 0))
            Tip(b_, tip)
            setattr(self, 'w_design_' + txt[:3].lower(), b_)
        self.mode_lbl = ttk.Label(s, text='', style='Badge.TLabel'); self.mode_lbl.pack(anchor='w', pady=(6, 0))
        Tip(self.mode_lbl, 'A PCB with a Eurorack_xHP template from Eurorack.pretty on it gets a standard Eurorack panel; '
                           'any other PCB gets a panel fitted to its outline.')
        self.mode_hint = ttk.Label(s, text='', style='Dim.TLabel', wraplength=440, justify='left')
        self.mode_hint.pack(anchor='w')
        self.kicad_row = ttk.Frame(s)
        self.kicad_link = ttk.Label(self.kicad_row, text='＋ Add an "Open Panel Generator" button to KiCad', cursor='hand2',
                                    foreground='#2563eb')
        self.kicad_link.bind('<Button-1>', lambda e: self.kicad_button())
        Tip(self.kicad_link, "A button in KiCad's PCB editor that opens Panel Generator with the board you're working on.")
        self.kicad_off = ttk.Label(self.kicad_row, text='－ Remove the "Open Panel Generator" button from KiCad', cursor='hand2',
                                   foreground='#2563eb')
        self.kicad_off.bind('<Button-1>', lambda e: self.kicad_button_remove())
        Tip(self.kicad_off, "Take the Open Panel Generator button out of KiCad again. A button installed with KiCad's "
                            "Plugin and Content Manager is removed there.")
        self.show_kicad_link()
        tabs = ttk.Frame(top); tabs.pack(fill='x', pady=(4, 8))
        tabs.columnconfigure(0, weight=1, uniform='t'); tabs.columnconfigure(1, weight=1, uniform='t')
        self.tab_btn = {}
        for i, (key, txt, tip) in enumerate((('panel', 'Panel', 'The board itself: its size, shape and holes.'),
                                             ('art', 'Artwork', 'Everything printed on the panel: labels, your own text and '
                                                                'pictures, scales, borders, Inkscape artwork.'))):
            bt = self.tab_btn[key] = ttk.Button(tabs, text=txt, command=lambda k=key: self.show_tab(k))
            bt.grid(row=0, column=i, sticky='ew', padx=(0, 3) if i == 0 else (3, 0), ipady=2)
            Tip(bt, tip)

        sc_ = ttk.Frame(lc); sc_.pack(fill='both', expand=True)
        cv = tk.Canvas(sc_, highlightthickness=0, width=200, bg=bg)
        lsb = ttk.Scrollbar(sc_, orient='vertical', command=cv.yview)
        cv.configure(yscrollcommand=lsb.set)
        cv.pack(side='left', fill='both', expand=True)
        left = ttk.Frame(cv, padding=(0, 0, 8, 0)); win = cv.create_window(0, 0, window=left, anchor='nw')
        def fit(_=None):
            cv.configure(scrollregion=cv.bbox('all'))
            need = left.winfo_reqheight() > cv.winfo_height() + 2
            if need and not lsb.winfo_manager():
                lsb.pack(side='right', fill='y', before=cv)
            elif not need and lsb.winfo_manager():
                lsb.pack_forget(); cv.yview_moveto(0)
            keep = getattr(self, '_keep_y', None)          # a rebuilt part of the panel mustn't move what you're looking at
            if keep is not None and need:
                cv.yview_moveto(keep / max(1, left.winfo_reqheight()))
        left.bind('<Configure>', fit)
        cv.bind('<Configure>', lambda e: (cv.itemconfigure(win, width=e.width), fit()))
        def wheel(e):
            if lsb.winfo_manager():
                cv.yview_scroll(-1 if (getattr(e, 'delta', 0) > 0 or e.num == 4) else 1, 'units')
        wheels = ('<MouseWheel>', '<Button-4>', '<Button-5>')
        cv.bind('<Enter>', lambda e: [self.bind_all(x, wheel) for x in wheels])
        cv.bind('<Leave>', lambda e: [self.unbind_all(x) for x in wheels])
        self.left = left
        for x in wheels:                         # the wheel scrolls the panel; it must never change a list it passes over
            self.unbind_class('TCombobox', x)
        field, sub, mm = self.field, self.sub, self.mm

        # ================================================================ PANEL
        # size (fit to PCB)
        s = self.section('size', 'Size and shape', 'The panel starts the same size as your PCB.')
        f = self.form(s)
        c = field(f, 'Panel type', 'A separate panel: a new board with holes for your parts, fitted over your PCB. '
                                   'This PCB is the panel: your PCB is the front (a watch face, a keypad with switches on it) - '
                                   'its edge, cutouts, pads and tracks stay exactly as they are, and only artwork is added. '
                                   'The panel file is then a copy of your PCB with the artwork on it.')
        for val, txt in (('separate', 'A separate panel'), ('pcb', 'This PCB is the panel')):
            ttk.Radiobutton(c, text=txt, value=val, variable=v['panel_type'], command=self.refresh_states).pack(side='left', padx=(0, 10))
        c = field(f, 'Extra round the PCB', 'Extra panel on every side, e.g. 10 mm to leave room for a case or wired jacks. '
                                            '0 = the same size as the PCB.')
        self.w_margin = mm(c, 'margin')
        c = field(f, 'Each side')
        self.w_per = ttk.Checkbutton(c, text='Set each side separately', variable=v['per_side'], command=self.refresh_states)
        self.w_per.pack(side='left')
        h2 = ttk.Frame(s); h2.pack(fill='x')                # holder for a block that comes and goes
        sides = self.sides_row = self.form(h2)
        self.w_sides = [mm(field(sides, side.capitalize()), side) for side in ('top', 'right', 'bottom', 'left')]
        f = self.form(s)
        c = field(f, 'Corner radius', 'Rounds the four corners of the panel. 0 = square corners.')
        self.w_radius = mm(c, 'radius')
        c = field(f, 'Copper', "Copper over the back of the panel, 0.5 mm in from the edges and cutouts. Board houses such as "
                               "JLCPCB work out the panel's size from its copper - with none, they can get it wrong. It also "
                               "makes the panel stiffer. It's on the back, so the front looks the same.")
        ttk.Checkbutton(c, text='On the back (helps board houses)', variable=v['copper']).pack(side='left')

        # rail holes (Eurorack)
        s = self.section('rail', 'Rail holes', '3.2 mm holes at the standard Eurorack positions. 4 holes from 10HP up.')
        f = self.form(s)
        c = field(f, 'Shape')
        ttk.Radiobutton(c, text='Round', value='round', variable=v['rail_shape'], command=self.refresh_states).pack(side='left', padx=(0, 12))
        r_ = ttk.Radiobutton(c, text='Slots', value='slot', variable=v['rail_shape'], command=self.refresh_states)
        r_.pack(side='left')
        Tip(r_, 'Horizontal slots centred on the standard hole position, so the module can slide a little along the rail.')
        c = field(f, 'Slot length', 'End to end.')
        self.w_rslot = mm(c, 'rslot')

        # case holes (fit to PCB)
        s = self.section('case', 'Case mounting holes', 'Screw holes round the panel edge, for fixing it to a case.')
        f = self.form(s)
        c = field(f, 'Where')
        for txt, val in (('None', 'none'), ('Corners', 'corners'), ('All sides', 'corners+mid')):   # short: the column is narrow
            r_ = ttk.Radiobutton(c, text=txt, value=val, variable=v['screws'], command=self.refresh_states)
            r_.pack(side='left', padx=(0, 12))
        Tip(r_, 'A hole in each corner and one in the middle of each side.')
        h3 = ttk.Frame(s); h3.pack(fill='x')
        det = self.case_detail = ttk.Frame(h3); det.pack(fill='x')
        f = self.form(det)
        self.w_dia = mm(field(f, 'Hole size'), 'screw_dia')
        c = field(f, 'Edge to hole centre', 'Measured from the panel edge to the centre of the hole. For slots, to the centre '
                                            'of the end nearest that edge.')
        self.w_inset = mm(c, 'screw_inset')
        c = field(f, 'Shape')
        self.w_cround = ttk.Radiobutton(c, text='Round', value='round', variable=v['case_shape'], command=self.refresh_states)
        self.w_cround.pack(side='left', padx=(0, 12))
        self.w_cslot = ttk.Radiobutton(c, text='Slots', value='slot', variable=v['case_shape'], command=self.refresh_states)
        self.w_cslot.pack(side='left')
        Tip(self.w_cslot, 'Slots along the edge give the case screws some play. Corner slots run inwards from the corner position.')
        self.w_slot = mm(field(f, 'Slot length', 'End to end.'), 'slot')
        self.edge_info = tk.Label(det, text='', anchor='w', justify='left', wraplength=440, font=self.f_small)
        self.edge_info.pack(anchor='w', pady=(4, 0))

        # screw heads: a keep-out round every screw hole
        s = self.section('heads', 'Screw heads', "A screw's head is wider than its hole. Labels and artwork under a head "
                                                 'are warned about, and the head shows as a dotted circle.')
        f = self.form(s)
        c = field(f, 'Head size', 'Across the head, in mm. Auto is twice the hole: about right for pan-head screws. '
                                  'Covers the PCB mounting holes, the case holes and the screw holes of parts such as screens.')
        hb = self.w_head = ttk.Combobox(c, textvariable=v['screw_head'], width=28); hb.pack(side='left')
        ttk.Label(c, text='mm').pack(side='left', padx=(4, 0))
        hb.bind('<<ComboboxSelected>>', lambda e: self.head_size_picked())
        hb.bind('<Return>', lambda e: self.keep_head_size()); hb.bind('<FocusOut>', lambda e: self.keep_head_size())
        self.head_list()
        ttk.Label(f, text='Pick a size, or choose "Your own size…" (or just type one in the box) - e.g. 4.5. Sizes you '
                          'type are added to the list.', style='Dim.TLabel', wraplength=420, justify='left'
                  ).grid(row=f._rows, column=0, columnspan=2, sticky='w'); f._rows += 1
        # (the preview follows the box by itself, a moment after it changes - nothing bound here, so the list opens at once)
        ttk.Label(f, text='Or drag the edge of any dotted circle in the preview: every screw head changes to that size.',
                  style='Dim.TLabel', wraplength=420, justify='left').grid(row=f._rows, column=0, columnspan=2, sticky='w'); f._rows += 1

        # holes you add yourself
        s = self.section('holes', 'Extra holes', "Holes, rectangles and slots for things that aren't on the PCB "
                                                 '(a wired jack, a switch, a window).')
        f = self.form(s)
        c = field(f, 'Hole size', 'Pick a usual size or type your own in mm. These are common sizes: check them against your own parts.')
        self.hole_size = tk.StringVar(value=HOLE_SIZES[2])
        self.hole_size.trace_add('write', lambda *_: self.hole_size_changed())   # changes the selected hole, if one is
        hb = self.w_hole_size = ttk.Combobox(c, textvariable=self.hole_size, width=28); hb.pack(side='left')
        ttk.Label(c, text='mm').pack(side='left', padx=(4, 0))
        hb.bind('<<ComboboxSelected>>', lambda e: self.hole_size_picked())
        hb.bind('<Return>', lambda e: self.keep_hole_size()); hb.bind('<FocusOut>', lambda e: self.keep_hole_size())
        self.hole_list()
        ttk.Label(f, text='Pick a size, or choose "Your own size…" (or just type one in the box) - e.g. 4.5. Sizes you '
                          'type are added to the list.', style='Dim.TLabel', wraplength=420, justify='left'
                  ).grid(row=f._rows, column=0, columnspan=2, sticky='w'); f._rows += 1
        c = field(f, 'Add')
        for kind, txt in (('hole', 'Hole'), ('rect', 'Rectangle'), ('slot', 'Slot')):
            bt = ttk.Button(c, text=txt, command=lambda k=kind: self.start_add(k)); bt.pack(side='left', padx=(0, 6))
            Tip(bt, 'Click this, then click on the panel where it goes (or right-click the panel). It snaps into line with '
                    'the other holes; hold Alt to place it freely. Then set its exact place and size here.')
        sub(s, 'Selected')
        self.hole_box = ttk.Frame(s); self.hole_box.pack(fill='x')
        self.shape_sel, self.last_size = [], {'rect': (20.0, 10.0), 'slot': (10.0, 3.2)}
        self.measuring, self.measure = False, []

        # holes you removed
        s = self.section('restore', 'Holes you removed or changed', 'Delete or resize a hole in the panel in KiCad and it stays '
                                                                   'that way. Parts you said need no cutout are listed here too.')
        row = ttk.Frame(s); row.pack(fill='x')
        self.restore_list = tk.Listbox(row, height=2, selectmode='extended', activestyle='none', relief='flat',
                                       highlightthickness=1, highlightcolor='#c8ced5', highlightbackground='#c8ced5')
        self.restore_list.pack(side='left', fill='x', expand=True)
        ttk.Button(row, text='Bring back', command=self.restore).pack(side='left', padx=(6, 0), anchor='n')

        # ================================================================ ARTWORK
        # labels: the ones from the PCB, and texts of your own
        s = self.section('labels', 'Labels', "Names next to the controls, taken from the PCB, and texts you add yourself.")
        sub(s, 'From the PCB', first=True)
        f = self.form(s)
        c = field(f, 'Labels', "Each part's text comes from its Label field if it has one, otherwise its Value or Reference "
                               "(e.g. 'Cutoff', 'Play'). Change, hide or move any of them after.")
        ttk.Checkbutton(c, text='A name next to each control', variable=v['labels_on'], command=self.refresh_states).pack(side='left')
        h4 = ttk.Frame(s); h4.pack(fill='x')
        det = self.label_detail = ttk.Frame(h4); det.pack(fill='x')
        f = self.form(det)
        c = field(f, 'Position')
        ttk.Radiobutton(c, text='Above the hole', value='above', variable=v['label_pos']).pack(side='left', padx=(0, 12))
        ttk.Radiobutton(c, text='Below', value='below', variable=v['label_pos']).pack(side='left')
        c = field(f, 'Gap from the hole', 'Distance from the edge of the hole to the text. Keys in a merged switch slot follow '
                                          'their own side of the slot.')
        mm(c, 'label_gap')
        c = field(f, 'Each label')
        bt = ttk.Button(c, text='Edit labels…', command=self.edit_labels); bt.pack(side='left')
        Tip(bt, 'A list of every label: change its text, hide it, set its own gap, or choose its artwork. '
                'You can also click a label in the preview, or right-click it.')
        sub(s, 'Your own')
        f = self.form(s)
        row = self.extras_row = field(f, 'Add')
        bt = ttk.Button(row, text='Text…', command=self.start_add_text); bt.pack(side='left')
        Tip(bt, "For things that aren't on the PCB, such as what a key does. Click this, then click on the panel where the text "
                "goes. Drag any text or label to move it: it snaps into line with other labels, to the middle of holes and to "
                "the middle of gaps (hold Alt to place it freely).")
        c = field(f, 'Show', "Untick to leave your own texts off the panel (and the preview) without losing them. Handy when "
                             "you change to Inkscape artwork that already has its own text.")
        ttk.Checkbutton(c, text='My own texts on the panel', variable=v['texts_on']).pack(side='left')
        sub(s, 'Text')
        f = self.form(s)
        mm(field(f, 'Size', 'For every label and text. One of your own texts can have its own size: click it.'), 'label_size')
        c = field(f, 'Font', "KiCad's own font always works. Any other font has to be installed on the computer that opens the "
                             "panel (the gerbers carry the shapes, so the fab doesn't need it).")
        fonts = [KICAD_FONT] + sorted({x for x in tkfont.families() if not x.startswith('@')})
        ttk.Combobox(c, textvariable=v['label_font'], values=fonts, width=24, state='readonly').pack(side='left')
        c = field(f, 'Style')
        ttk.Checkbutton(c, text='Bold', variable=v['label_bold']).pack(side='left', padx=(0, 12))
        ttk.Checkbutton(c, text='ALL CAPS', variable=v['label_caps']).pack(side='left')
        sub(s, 'Boxes round text')
        f = self.form(s)
        c = field(f, 'Height', 'The same for every box round a text: type 3 and all of them are 3 mm tall. 0: each box fits its '
                               "text (the height of its capitals, so a '/' doesn't make one taller). 'Bigger on the top/bottom' "
                               'of one box still adds to it.')
        mm(c, 'box_height'); ttk.Label(c, text='  0 = fits the text', style='Dim.TLabel').pack(side='left')
        c = field(f, 'Over keys', 'A box above or below a row of keys goes from its first key to its last key, with this gap in '
                                  'from the outer edges at each end: every bar lines up with its keys the same way, and a bar '
                                  'over 4 keys lines up as well as one over 2. Drag an end over the next key to take it in.')
        ttk.Checkbutton(c, text='Ends', variable=v['box_key_ends']).pack(side='left')
        mm(c, 'box_key_gap'); ttk.Label(c, text='  in from the outer keys', style='Dim.TLabel').pack(side='left')
        sub(s, 'Selected')
        self.sel_boxes, self.sel_subs = {'labels': ttk.Frame(s)}, {}
        self.sel_boxes['labels'].pack(fill='x')

        # pictures
        s = self.section('extras', 'Pictures', 'A logo, a glider: its dark parts print.', switch='pictures_on',
                         tip="Switch off to leave your pictures off the panel (and the preview) without losing them.")
        f = self.form(s)
        bt = ttk.Button(field(f, 'Add'), text='Picture…', command=self.add_picture); bt.pack(side='left')
        Tip(bt, 'A PNG, JPG or SVG. Its dark parts print, transparent parts never do. It is copied into the Front Panel folder. '
                'Drag it into place; click it and drag a corner to resize it.')
        sub(s, 'Selected')
        self.sel_box = self.sel_boxes['extras'] = ttk.Frame(s); self.sel_box.pack(fill='x')
        self.sel = None

        # the look to start from
        s = self.section('style', 'Style', 'A look to start from. It sets the scales, rings, boxes, tabs and border below; '
                                           'change any of them after.')
        f = self.form(s)
        c = field(f, 'Style', 'None: nothing added. Minimal: ticks round the pots. Classic synth: numbered scales, rings round '
                              'buttons, boxes round rows of controls, tabs for horizontal jacks, a border. Modular: ticks, and '
                              'outputs in filled boxes. Custom: your own mix.')
        sc = self.w_style = ttk.Combobox(c, textvariable=v['art_style'], width=24, state='readonly')
        sc.pack(side='left')
        sc.bind('<<ComboboxSelected>>', lambda e: self.apply_style())
        c = field(f, 'My style', 'Remembers how this panel looks - the label size and font, scales, rings, boxes, tabs, border, '
                                 'title size and direction, maker name and line thickness - as "My style". Every new PCB you '
                                 'open then starts with it, and you can pick it from the Style list on any panel. '
                                 'It does not include the title text, the panel size or the holes.')
        ttk.Button(c, text='Save this look as my style', command=self.save_my_style).pack(side='left')
        self.w_style_note = ttk.Label(s, text='', style='Dim.TLabel', wraplength=440, justify='left')
        self.w_style_note.pack(anchor='w', pady=(2, 0))
        self.style_list()

        # title
        s = self.section('title', 'Title', "The synth's name on the panel, and yours if you like. Leave empty for none.")
        f = self.form(s)
        ttk.Entry(field(f, 'Text'), textvariable=v['art_title'], width=27).pack(side='left')
        mm(field(f, 'Size', 'Or click the title in the preview and drag one of its corners.'), 'title_size')
        c = field(f, 'Direction', 'Across, along the top. Stacked: the letters one under another, each the right way up. '
                                  'On its side: turned to read from the bottom. On its side, reading down: turned the other way. '
                                  'Drag it anywhere after.')
        ttk.Combobox(c, textvariable=v['title_dir'], values=list(TITLE_DIRS), width=24, state='readonly').pack(side='left')
        c = field(f, 'Mirror', 'The letters flipped left to right, as in a mirror. Usually for a copy of the title next to the '
                               'real one: copy the title (Ctrl+C, Ctrl+V), click the copy and tick this on it.')
        ttk.Checkbutton(c, text='Mirror image', variable=v['title_mirror']).pack(side='left')
        c = field(f, 'Maker name', 'Your name or brand, small, along the bottom. Leave empty for none.')
        ttk.Entry(c, textvariable=v['art_maker'], width=27).pack(side='left')
        self.sel_subs['title'] = sub(s, 'Selected')
        self.sel_boxes['title'] = ttk.Frame(s); self.sel_boxes['title'].pack(fill='x')

        row_tip = ('A box round 3 or more of them in a row or a column, with their scales and labels inside. Click the box in the '
                   'preview and drag its top, bottom or a side to resize it. Left out (with a note) when it would run into '
                   'another part, a label or the edge.')
        # pots
        s = self.section('pots', 'Pots', 'Scales round the pots, and a box round a row of them.')
        f = self.form(s)
        c = field(f, 'Scale', 'Marks round every pot, over a 300 degree turn. Change one pot (e.g. centre zero for a pan pot) '
                              'in Edit labels.')
        ttk.Combobox(c, textvariable=v['art_scale'], values=list(SCALES), width=24, state='readonly').pack(side='left')
        c = field(f, 'Knob size', 'Knob diameter: the scale and the label start outside it, so the knob never hides them.')
        mm(c, 'knob_size')
        ttk.Checkbutton(field(f, 'Box', row_tip), text='A box round a row of pots', variable=v['art_groups_pot']).pack(side='left')
        self.sel_subs['pots'] = sub(s, 'Selected')
        self.sel_boxes['pots'] = ttk.Frame(s); self.sel_boxes['pots'].pack(fill='x')

        # shapes round holes
        s = self.section('shapes', 'Shapes', 'A circle, box, triangle, hexagon or diamond round any hole - an outline, or filled '
                                             'with the label cut out of it.')
        sub(s, 'Shape settings', first=True)
        f = self.form(s)
        c = field(f, 'Shape')
        ttk.Combobox(c, textvariable=v['mark_kind'], values=list(MARKS), width=14, state='readonly').pack(side='left')
        ttk.Checkbutton(c, text='Filled', variable=v['mark_fill']).pack(side='left', padx=(12, 0))
        self.mark_entries = {
            'mark_gap': mm(field(f, 'Gap from the hole', 'An outline: from the edge of the hole to the inside of the line. '
                                                         'Filled: from the edge of the hole to the outside of the shape.'), 'mark_gap'),
            'mark_w': mm(field(f, 'Line thickness', 'For an outline: the line starts at the gap and grows outwards, so the gap '
                                                    'stays the same. A filled shape has no line: untick Filled to use this.'),
                         'mark_w', note='outline only'),
            'mark_r': mm(field(f, 'Box corners', 'Corner radius of a box. 0 = square corners.'), 'mark_r', note='0 = square')}
        bt = ttk.Button(field(f, 'Add'), text='Shape round a hole…', command=self.start_mark); bt.pack(side='left')
        Tip(bt, 'Click this, then click a hole - any hole, from the PCB, the panel file or one you added. Or right-click a hole and '
                'choose Add a shape round it. It gets the settings above; change the one you added below, or drag its edges.')
        self.w_mark_note = ttk.Label(s, text='', style='Dim.TLabel', wraplength=440, justify='left'); self.w_mark_note.pack(anchor='w', pady=(2, 0))
        for k in ('mark_kind', 'mark_fill', 'mark_gap', 'mark_w', 'mark_r'):     # these change the selected shape, if one is
            v[k].trace_add('write', lambda *_: self.mark_vars_changed())
        v['mark_fill'].trace_add('write', lambda *_: self.mark_entries['mark_w'].state(
            ['disabled'] if v['mark_fill'].get() else ['!disabled']))
        ttk.Label(s, text='Right-click any hole and choose Add a shape round it. A new shape gets these settings; click a '
                          'shape and these change it.', style='Dim.TLabel', wraplength=440,
                  justify='left').pack(anchor='w', pady=(2, 0))
        sub(s, 'Made for you')
        f = self.form(s)
        c = field(f, 'Rings')
        ttk.Checkbutton(c, text='A ring round every push button', variable=v['art_rings'], command=self.refresh_states).pack(side='left')
        self.w_ringw = mm(field(f, 'Ring thickness', 'How thick the line of the ring is.'), 'ring_width')
        self.w_ringg = mm(field(f, 'Ring gap', 'Between the edge of the button hole and the ring.'), 'ring_gap')
        c = field(f, 'Vertical outputs', "Jacks that come up through the panel and whose label says OUT get a filled box with the "
                                         "label cut out of it. If a jack isn't picked up, right-click it and add a filled box instead.")
        ttk.Checkbutton(c, text='In filled boxes', variable=v['art_outputs']).pack(side='left')
        c = field(f, 'Horizontal jacks', "Jacks lying flat on the PCB at the panel edge (no hole, the plug goes in from the side) "
                                         "get a filled tab hanging from the edge with their labels cut out. Neighbours share a tab; "
                                         "labels with the same first word (MIDI IN, MIDI OUT) become IN / OUT with MIDI underneath.")
        ttk.Checkbutton(c, text='In tabs on the edge', variable=v['art_tabs']).pack(side='left')
        c = field(f, 'Rows', row_tip)
        ttk.Checkbutton(c, text='Buttons', variable=v['art_groups_button']).pack(side='left', padx=(0, 12))
        ttk.Checkbutton(c, text='Jacks', variable=v['art_groups_jack']).pack(side='left')
        self.sel_subs['shapes'] = sub(s, 'Selected')
        self.sel_boxes['shapes'] = ttk.Frame(s); self.sel_boxes['shapes'].pack(fill='x')

        # border
        s = self.section('border', 'Border', 'A line round the panel.', switch='art_border')
        f = self.form(s)
        c = field(f, 'Gap from the edge', 'From the edge of the panel to the border. 0 = automatic: 1.5 mm, or just inside the '
                                          'case holes if there are any.')
        self.w_bgap = mm(c, 'border_gap', note='0 = automatic')
        c = field(f, 'Corner radius', '0 = the border follows the panel corners. Any other value rounds the border corners by that much.')
        self.w_bradius = mm(c, 'border_radius', note='0 = follows the panel')
        c = field(f, 'Thickness', 'How thick the border line is. 0.6 mm is the default; silkscreen needs at least about 0.15 mm.')
        self.w_bwidth = mm(c, 'border_width')
        for k in STYLE_VARS:                     # changing any of these by hand makes the style 'Custom'
            v[k].trace_add('write', lambda *_: self.style_custom())

        # lines
        s = self.section('lines', 'Lines', 'A divider between sections, an arrow from one jack to the next, a bracket over two controls.')
        f = self.form(s)
        bt = ttk.Button(field(f, 'Add'), text='Line', command=self.start_line); bt.pack(side='left')
        Tip(bt, 'Click this, then click where the line starts and where it ends. It snaps to the middle and edge of holes, to '
                'the ends of other lines and to the panel edges; hold Ctrl to keep it dead level or straight up and down, Alt '
                'to place it freely. Lines are broken round holes. Click a line to change it, drag it to move it, drag an end '
                'to re-aim it.')
        mm(field(f, 'Thickness', 'For the next line you draw - or, with a line selected, that line.'), 'line_w')
        v['line_w'].trace_add('write', lambda *_: self.line_w_changed())
        self.sel_subs['lines'] = sub(s, 'Selected')
        self.sel_boxes['lines'] = ttk.Frame(s); self.sel_boxes['lines'].pack(fill='x')
        self.line_from = None

        # artwork from Inkscape
        s = self.section('art', 'Artwork from Inkscape', 'Your own graphics and text, drawn on a 1:1 copy of the panel.',
                         switch='art_on',
                         tip="Panel Generator makes an Inkscape file of the panel with the cutouts on a locked layer. Draw on its "
                             "'Artwork' layer: black prints, white cuts out of black (for white-on-black text). Inkscape renders "
                             "it, so every font and effect works.")
        h5 = ttk.Frame(s); h5.pack(fill='x')
        det = self.art_detail = ttk.Frame(h5); det.pack(fill='x')
        self.art_status = ttk.Label(det, text='', wraplength=440, justify='left'); self.art_status.pack(anchor='w', pady=(4, 0))
        row = ttk.Frame(det); row.pack(fill='x', pady=(6, 0))
        self.w_art_make = ttk.Button(row, text='Create artwork file', command=self.make_artwork)
        self.w_art_open = ttk.Button(row, text='Open in Inkscape', command=self.open_artwork)
        self.w_art_dir = ttk.Button(row, text='Show folder', command=self.open_folder)
        self.w_art_make.pack(side='left'); self.w_art_open.pack(side='left', padx=6); self.w_art_dir.pack(side='left')
        ttk.Label(det, text="Draw on the 'Artwork' layer, save in Inkscape, and the preview updates by itself.",
                  style='Dim.TLabel', wraplength=440).pack(anchor='w', pady=(4, 0))


        # how to: the tricks for what the generator can't guess, at the bottom of each tab
        for key, items in (('howto_panel', HOW_PANEL), ('howto_art', HOW_ART)):
            s = self.section(key, 'How to…', 'Tricks for what the generator can\'t guess. Click a question to see the answer.')
            for q, a in items:
                self.howto_item(s, q, a)
            row = ttk.Frame(s); row.pack(fill='x', pady=(8, 0))
            ttk.Button(row, text='The full technical guide', command=lambda: __import__('webbrowser').open(TECH_URL)).pack(side='left')

        self.show_selected()
        self.left_end = ttk.Frame(left); self.left_end.pack(fill='x')

        # right: preview + result
        right = ttk.Frame(root); right.grid(row=1, column=2, sticky='nsew')
        root.rowconfigure(0, weight=0)
        right.rowconfigure(1, weight=1); right.columnconfigure(0, weight=1)
        ph = ttk.Frame(right); ph.grid(row=0, column=0, sticky='ew')
        ttk.Label(ph, text='Preview', style='Head.TLabel').pack(side='left')
        self.chip = tk.Label(ph, text='', font=self.f_head, padx=8, pady=1); self.chip.pack(side='left', padx=10)
        rb = ttk.Button(ph, text='Refresh', command=self.update_preview); rb.pack(side='right')
        fb = ttk.Button(ph, text='Fit', command=self.fit_view, width=5); fb.pack(side='right', padx=(0, 6))
        self.snap_on = tk.BooleanVar(value=bool(self.cfg.get('snap', True)))
        sb = ttk.Checkbutton(ph, text='Snap', variable=self.snap_on, command=lambda: (self.cfg.__setitem__('snap', self.snap_on.get()), self.save_cfg()))
        sb.pack(side='right', padx=(0, 10))
        Tip(sb, 'When on, things you move or add line up with holes, the middle of parts and other labels as they come near. '
                'Untick for free placement (or hold Alt while dragging). The arrow keys nudge what is selected: 0.1 mm a press, '
                '1 mm with Shift - never snapped.')
        self.w_measure = ttk.Button(ph, text='Measure', command=self.toggle_measure, width=11)
        self.w_measure.pack(side='right', padx=(0, 6))
        Tip(self.w_measure, 'A ruler: click two points in the preview to see how far apart they are. It snaps to the middle '
                            'and edge of holes, the panel edges and the edges of labels and texts (hold Alt for anywhere). Hold Ctrl '
                            'to keep it dead level or straight up and down. After the first click you can type a length instead and '
                            'press Enter. The ruler then stays as a guide: anything you drag, add or paste snaps to its ends and its '
                            'middle. Click the figure on it to type an exact length: a label or text at its end moves to fit. '
                            'Press M for a new one.')
        self.w_undo = ttk.Button(ph, text='Undo', command=self.undo, width=6); self.w_undo.pack(side='right', padx=(0, 6))
        rs = ttk.Button(ph, text='Reset', command=self.reset_panel, width=6); rs.pack(side='right', padx=(0, 6))
        Tip(rs, 'Start this panel again from the PCB: the same size as the PCB, with its holes and nothing else. Clears the '
                'labels, artwork, your texts, pictures, lines and extra holes. It asks first, and Undo brings it all back.')
        self.w_undo.state(['disabled'])
        Tip(self.w_undo, 'Take back the last change (Ctrl+Z): a setting on the left, or a move, text, picture, box '
                         'or label edit in the preview. Up to 50 steps.')
        self.bind_all('<Control-z>', self.undo); self.bind_all('<Control-Z>', self.undo)
        if MAC:                                      # on a Mac, Command does what Ctrl does on Windows
            self.bind_all('<Command-z>', self.undo); self.bind_all('<Command-Z>', self.undo)

        Tip(fb, 'Show the whole panel again. Mouse wheel zooms in and out where the pointer is; drag with the right '
                '(or middle) mouse button to move around; double-click also fits.')
        self.zoom_lbl = ttk.Label(ph, text='', style='Dim.TLabel'); self.zoom_lbl.pack(side='right', padx=6)
        Tip(rb, 'The preview updates by itself when you change a setting or save the PCB in KiCad.')
        self.canvas = tk.Canvas(right, bg=C_BG, highlightthickness=1, highlightbackground='#d5dbe1')
        self.canvas.grid(row=1, column=0, sticky='nsew', pady=(6, 0))
        self.canvas.bind('<Configure>', lambda _: self.draw())
        self.view = None                 # (scale px/mm, tx, ty) once you zoom or pan; None = fit to window
        self.clicks, self.drag = {}, None
        pc = self.canvas
        pc.bind('<MouseWheel>', self.wheel_zoom)
        pc.bind('<Button-4>', self.wheel_zoom); pc.bind('<Button-5>', self.wheel_zoom)
        pc.bind('<ButtonPress-1>', self.press); pc.bind('<B1-Motion>', self.motion)
        pc.bind('<ButtonRelease-1>', self.release); pc.bind('<Double-Button-1>', lambda e: self.fit_view())
        for n in (2, 3):                 # right or middle button: drag moves the view, a click opens the menu
            pc.bind(f'<ButtonPress-{n}>', self.pan_press); pc.bind(f'<B{n}-Motion>', self.pan_motion)
            pc.bind(f'<ButtonRelease-{n}>', self.pan_release)
        pc.bind('<Motion>', self.measure_motion)
        self.pan = None
        typing = lambda: isinstance(self.focus_get(), (ttk.Entry, tk.Entry, ttk.Combobox))
        self.bind_all('<Delete>', lambda e: None if typing() else self.delete_selected())
        for key, (ax, ay) in (('Left', (-1, 0)), ('Right', (1, 0)), ('Up', (0, -1)), ('Down', (0, 1))):
            self.bind_all(f'<{key}>', lambda e, ax=ax, ay=ay: None if typing() else self.nudge(e, ax, ay))
        for mod in ('Control', 'Command') if MAC else ('Control',):
            self.bind_all(f'<{mod}-d>', lambda e: None if typing() else self.shapes_duplicate())
            for k in ('c', 'C'):
                self.bind_all(f'<{mod}-{k}>', lambda e: None if typing() else self.copy_selected())
            for k in ('v', 'V'):
                self.bind_all(f'<{mod}-{k}>', lambda e: None if typing() else self.paste())
        self.clip, self.mouse, self.pasted_at = None, None, None
        self.multi = []                              # several texts, labels, lines or pictures picked at once
        self.bind_all('<Escape>', self.escape)
        self.bind_all('<Key>', self.ruler_key, add='+')
        self.adding = False
        bar = ttk.Frame(right)                         # hover text and legend side by side: each in its own cell, so a
        bar.grid(row=2, column=0, sticky='ew', pady=(3, 0))   # shorter hover text clears the old one completely
        bar.columnconfigure(0, weight=1)
        self.hover = ttk.Label(bar, text='Hover over a cutout to see what it is.', style='Dim.TLabel', anchor='w')
        self.hover.grid(row=0, column=0, sticky='ew')
        self.legend(bar).grid(row=0, column=1, sticky='e', padx=(8, 0))

        self.sash(right, 'h').grid(row=3, column=0, sticky='ew', pady=(4, 0))
        go = ttk.Frame(right); go.grid(row=4, column=0, sticky='ew', pady=(6, 0))
        self.go = ttk.Button(go, text='   Generate panel   ', style='Accent.TButton', command=self.generate)
        self.go.pack(side='right', ipady=3)
        gb = ttk.Button(go, text='Make gerbers', command=lambda: self.generate(gerbers=True)); gb.pack(side='right', padx=(0, 8), ipady=3)
        Tip(gb, "Generates the panel, then has KiCad make the gerbers and drill files, zipped ready to upload to the PCB maker, "
                "and runs KiCad's design rule check on it.")
        ttk.Button(go, text='Show folder', command=self.open_folder).pack(side='right', padx=(0, 8))
        b = ttk.Button(go, text='Open in KiCad', command=self.open_saved_panel); b.pack(side='right', padx=(0, 6))
        Tip(b, 'Open the panel as it was last generated. Close it in KiCad before you generate again.')
        st = ttk.Frame(go); st.pack(side='left', fill='x', expand=True)
        self.status = tk.Label(st, text='', anchor='w', font=self.f_head, bg=ttk.Style(self).lookup('TFrame', 'background') or C_BG)
        self.status.pack(anchor='w')
        c = ttk.Checkbutton(st, text='Open in KiCad after generating', variable=v['open']); c.pack(anchor='w')
        ttk.Label(right, text='Result', style='Head.TLabel').grid(row=5, column=0, sticky='w', pady=(8, 4))
        outf = self.result_box = ttk.Frame(right, height=int(self.cfg.get('result_h', 150))); outf.grid(row=6, column=0, sticky='nsew')
        outf.pack_propagate(False)                # its height is what you drag it to
        self.out = tk.Text(outf, height=5, wrap='word', font=MONO, relief='flat',
                           highlightthickness=1, highlightbackground='#d5dbe1', padx=8, pady=6)
        sb = ttk.Scrollbar(outf, command=self.out.yview); self.out['yscrollcommand'] = sb.set
        sb.pack(side='right', fill='y'); self.out.pack(fill='both', expand=True)
        for tag, colour in (('ERROR', C_ERR_TXT), ('WARN', C_WARN_TXT), ('CHECK', C_WARN_TXT), ('NOTE', '#777777'),
                            ('ok', C_OK_TXT), ('head', '#000000'), ('dim', '#888888')):
            self.out.tag_configure(tag, foreground=colour)
        self.out.tag_configure('head', font=MONO + ('bold',))
        self.out.tag_configure('fold', foreground='#2563eb', underline=True)
        self.out.tag_bind('fold', '<Button-1>', lambda e: self.toggle_notes())
        self.out.tag_bind('fold', '<Enter>', lambda e: self.out.config(cursor='hand2'))
        self.out.tag_bind('fold', '<Leave>', lambda e: self.out.config(cursor=''))
        self.notes_open, self.last_parts = False, []
        self.out.configure(state='disabled')
        self.renumber()

    def sash(self, parent, way):
        """A bar you drag to give the preview more room: 'v' between the settings and the preview, 'h' above the buttons
        and the Result box."""
        bar = tk.Frame(parent, width=10 if way == 'v' else 1, height=1 if way == 'v' else 8,
                       cursor='sb_h_double_arrow' if way == 'v' else 'sb_v_double_arrow',
                       bg=ttk.Style(self).lookup('TFrame', 'background') or C_BG)
        grip = tk.Frame(bar, bg='#c3cad3', cursor=bar['cursor'])
        grip.place(relx=0.5, rely=0.5, anchor='center', **(dict(width=3, relheight=0.12) if way == 'v' else dict(height=3, relwidth=0.08)))
        Tip(bar, 'Drag to give the preview more room, or the settings.' if way == 'v' else
                 'Drag to give the preview more room, or the Result box.')
        def start(e):
            bar._from = (e.x_root, e.y_root, self.left_col.winfo_width(), self.result_box.winfo_height())
        def move(e):
            x0, y0, w0, h0 = bar._from
            if way == 'v':
                w = max(260, min(self.winfo_width() - 320, w0 + e.x_root - x0))
                self.left_col.configure(width=w); self.cfg['left_w'] = w
            else:
                h = max(0, min(self.winfo_height() - 320, h0 - (e.y_root - y0)))
                self.result_box.configure(height=h); self.cfg['result_h'] = h
        for w in (bar, grip):
            w.bind('<ButtonPress-1>', start); w.bind('<B1-Motion>', move)
            w.bind('<ButtonRelease-1>', lambda e: self.save_cfg())
            w.bind('<Enter>', lambda e: grip.config(bg='#2563eb')); w.bind('<Leave>', lambda e: grip.config(bg='#c3cad3'))
        return bar

    LABEL_W = 150            # every setting's name sits in a column this wide, so the boxes line up

    def section(self, key, title, sub, parent=None, switch=None, tip=None, fold=True):
        """A card: a heading you can click to fold it away, an on/off switch if the whole thing is optional, and a body."""
        f = ttk.Frame(parent or self.left, style='Card.TFrame', padding=(12, 8))
        if parent is not None:
            f.pack(fill='x', pady=(0, 4))
        h = ttk.Frame(f); h.pack(fill='x')
        chev = ttk.Label(h, text='', style='Chev.TLabel', width=2)
        t = ttk.Label(h, text=title, style='Head.TLabel')
        if fold:
            chev.pack(side='left')
        t.pack(side='left')
        if switch:
            sw = ttk.Checkbutton(h, variable=self.vars[switch], command=lambda: self.switched(key, switch),
                                 style='Switch.TCheckbutton' if self.themed else 'TCheckbutton')
            sw.pack(side='right')
            self.switches[key] = switch
            if tip:
                Tip(sw, tip)
        holder = ttk.Frame(f); holder.pack(fill='x')
        body = ttk.Frame(holder); body.pack(fill='x', pady=(4, 2))
        if sub:
            ttk.Label(body, text=sub, style='Dim.TLabel', wraplength=440, justify='left').pack(anchor='w', pady=(0, 6))
        self.sections[key] = (f, chev, holder)
        if fold:
            for w in (chev, t, h):
                w.bind('<Button-1>', lambda e, k=key: self.fold(k))
                w.configure(cursor='hand2')
        return body

    def fold(self, key, to=None):
        """Fold a section away to its heading, or open it again."""
        shut = (key not in self.collapsed) if to is None else to
        (self.collapsed.add if shut else self.collapsed.discard)(key)
        self.cfg['collapsed'] = sorted(self.collapsed)
        self.save_cfg()
        self.show_folds()

    def switched(self, key, var):
        if self.vars[var].get():
            self.collapsed.discard(key)          # switching something on opens it
        self.refresh_states()

    def show_folds(self):
        for key, (f, chev, body) in self.sections.items():
            # an optional section that's switched off has nothing to show: it reads as shut
            off = key in self.switches and key != 'extras' and not self.vars[self.switches[key]].get()   # (pictures: Add stays in reach)
            shut = key in self.collapsed or off
            chev.config(text='▸' if shut else '▾')
            if shut and body.winfo_manager():          # (an empty frame keeps its old height, so the holder itself goes)
                body.pack_forget()
            elif not shut and not body.winfo_manager():
                body.pack(fill='x')

    def howto_item(self, parent, q, a):
        """A question you click to show (or hide) its answer."""
        f = ttk.Frame(parent); f.pack(fill='x', pady=(2, 0))
        head = ttk.Label(f, text='▸  ' + q, cursor='hand2', foreground='#2563eb')
        head.pack(anchor='w')
        ans = ttk.Label(f, text=a, wraplength=420, justify='left', style='Dim.TLabel')
        def flip(_=None):
            if ans.winfo_manager():
                ans.pack_forget(); head.config(text='▸  ' + q)
            else:
                ans.pack(anchor='w', padx=(18, 0), pady=(2, 6)); head.config(text='▾  ' + q)
        head.bind('<Button-1>', flip)

    def form(self, parent):
        """A block of settings: names down the left, their boxes lined up down the right."""
        f = ttk.Frame(parent); f.pack(fill='x')
        f.columnconfigure(0, minsize=self.LABEL_W)
        f._rows = 0
        return f

    def field(self, form, label, tip=None):
        l = ttk.Label(form, text=label); l.grid(row=form._rows, column=0, sticky='w', pady=3)
        cell = ttk.Frame(form); cell.grid(row=form._rows, column=1, sticky='w', pady=3)
        form._rows += 1
        if tip:
            Tip(l, tip)
        return cell

    def sub(self, parent, text, first=False):
        """A small heading inside a section."""
        f = ttk.Frame(parent); f.pack(fill='x', pady=(2 if first else 10, 2))
        ttk.Label(f, text=text.upper(), style='Sub.TLabel').pack(side='left')
        ttk.Separator(f).pack(side='left', fill='x', expand=True, padx=(8, 0))
        return f

    def mm(self, cell, key, note=None):
        e = ttk.Entry(cell, textvariable=self.vars[key], width=7); e.pack(side='left')
        ttk.Label(cell, text='mm').pack(side='left', padx=(4, 0))
        if note:
            ttk.Label(cell, text=note, style='Dim.TLabel').pack(side='left', padx=(10, 0))
        return e

    TABS = {'panel': ('size', 'rail', 'case', 'heads', 'holes', 'restore', 'howto_panel'),
            'art': ('style', 'title', 'labels', 'pots', 'shapes', 'border', 'lines', 'extras', 'art', 'howto_art')}

    def show_tab(self, tab):
        if tab != self.tab:
            self.tab = tab
            self.left.master.yview_moveto(0)
        self.renumber()

    def renumber(self):
        """Show the sections of the tab you're on that apply to this kind of panel."""
        hide = {'size', 'case'} if self.mode == 'eurorack' else {'rail'}
        if getattr(self, '_laid', None) == (self.tab, self.mode):
            return self.show_folds()
        self._laid = (self.tab, self.mode)
        for k, (f, _, _) in self.sections.items():
            if k != 'pcb':
                f.pack_forget()
        for k in self.TABS[self.tab]:
            if k not in hide:
                self.sections[k][0].pack(fill='x', pady=(0, 7), before=self.left_end)
        for k, bt in self.tab_btn.items():
            bt.configure(style='Accent.TButton' if k == self.tab else 'TButton')
        self.show_folds()

    def num(self, parent, key, grid=None):
        e = ttk.Entry(parent, textvariable=self.vars[key], width=6)
        if grid:
            e.grid(row=grid[0], column=grid[1], padx=4)
        else:
            e.pack(side='left', padx=4)
        return e

    def legend(self, parent):
        f = ttk.Frame(parent)
        for colour, fill, txt, dash in ((C_PANEL_EDGE, C_PANEL, 'panel', None), (C_PCB, '', 'PCB', (4, 2)),
                                        (C_WARN, '', 'no cutout?', (3, 2)), ('#58a6ff', '', 'marker', (3, 2)),
                                        (C_WARN, C_WARN_FILL, 'too thin', None),
                                        (C_ERR, C_ERR_FILL, 'problem', None)):
            c = tk.Canvas(f, width=16, height=12, highlightthickness=0, bg=ttk.Style(self).lookup('TFrame', 'background') or C_BG)
            c.create_rectangle(2, 2, 14, 10, outline=colour, fill=fill, width=2, dash=dash)
            c.pack(side='left', padx=(10, 3))
            ttk.Label(f, text=txt, style='Dim.TLabel').pack(side='left')
        return f

    # ------------------------------------------------------------------ states
    def refresh_states(self):
        v = self.vars
        def en(w, on):
            w.state(['!disabled'] if on else ['disabled'])
        self.show(self.sides_row, v['per_side'].get(), fill='x')
        self.show(self.case_detail, v['screws'].get() != 'none', fill='x')
        self.show(self.label_detail, v['labels_on'].get(), fill='x')
        self.show(self.art_detail, v['art_on'].get(), fill='x')
        en(self.w_bradius, v['art_border'].get()); en(self.w_bwidth, v['art_border'].get()); en(self.w_bgap, v['art_border'].get())
        en(self.w_ringw, v['art_rings'].get()); en(self.w_ringg, v['art_rings'].get())
        self.art_state()
        pcbp = v['panel_type'].get() == 'pcb'          # your PCB is the panel: its own size, edge and holes
        en(self.w_margin, not v['per_side'].get() and not pcbp); en(self.w_per, not pcbp)
        self.show_folds()
        on = v['screws'].get() != 'none' and not pcbp
        for w in (self.w_dia, self.w_inset, self.w_cround, self.w_cslot):
            en(w, on)
        en(self.w_slot, on and v['case_shape'].get() == 'slot')
        en(self.w_rslot, v['rail_shape'].get() == 'slot')
        self.show_edge()

    # ------------------------------------------------------------------ artwork
    def art_file(self):
        b = self.board.get()
        return self.pg.artwork_path_for(panel_paths(b)[0]) if b else None

    def art_state(self):
        f = self.art_file()
        if not f:
            self.art_status.config(text=''); return
        ink = self.pg.find_inkscape()
        if os.path.exists(f):
            import time
            when = time.strftime('%d %b %H:%M', time.localtime(mtime(f)))
            txt = f"{os.path.basename(f)}  ·  last saved {when}"
            self.w_art_make.pack_forget()
            if not self.w_art_open.winfo_manager():
                self.w_art_open.pack(side='left', padx=(0, 6), before=self.w_art_dir)
        else:
            txt = "No artwork file yet - click Create artwork file."
            if not self.w_art_make.winfo_manager():
                self.w_art_make.pack(side='left', padx=(0, 6), before=self.w_art_dir)
            self.w_art_open.pack_forget()
        if self.guides_at and os.path.exists(f):
            txt += (f"\n⟳ Guides updated {self.guides_at} (the PCB or a setting changed). If the file is open in Inkscape: "
                    "save your artwork, then File → Revert to see them.")
        if not ink:
            txt += "\nInkscape wasn't found - install it from inkscape.org (it's needed to read the artwork)."
        self.art_status.config(text=txt)

    def make_artwork(self):
        try:
            args = self.build_args()
        except ValueError as e:
            messagebox.showerror('Panel Generator', str(e)); return
        self.config(cursor='watch'); self.update()
        try:
            code, text = self.run_engine(args + ['--make-artwork-file'], preview={})
        finally:
            self.config(cursor='')
        self.art_state()
        if os.path.exists(self.art_file() or ''):
            self.open_artwork()
        else:
            messagebox.showerror('Panel Generator', "Couldn't make the artwork file:\n\n" + text[-600:])

    def open_artwork(self):
        f = self.art_file()
        ink = self.pg.find_inkscape()
        try:
            if ink:
                gui_exe = ink[:-4] + '.exe' if ink.lower().endswith('.com') else ink
                subprocess.Popen([gui_exe, f])
            else:
                open_path(f)
        except OSError as e:
            messagebox.showerror('Panel Generator', f"Couldn't open Inkscape ({e}). Open {f} yourself.")

    def open_folder(self):
        d = os.path.dirname(panel_paths(self.board.get())[0]) if self.board.get() else None
        if d and os.path.isdir(d):
            open_path(d)
        elif d:
            messagebox.showinfo('Panel Generator', f"The panel folder is:\n{d}" + ('' if os.path.isdir(d) else '\n(not made yet)'))

    def style_list(self):
        mine = self.cfg.get('my_style')
        self.w_style['values'] = list(ART_STYLES) + ([MY_STYLE] if mine else []) + ['Custom']
        self.w_style_note.config(text=('"My style" is saved: new PCBs start with it, and it is in the Style list.' if mine else
                                       'Nothing saved yet.'))

    def save_my_style(self):
        v = self.vars
        self.cfg['my_style'] = {k: v[k].get() for k in STYLE_VARS}
        self.save_cfg()
        self.loading_style = True
        v['art_style'].set(MY_STYLE)
        self.loading_style = False
        self.style_list()
        self.hover.config(text='Saved as "My style". New PCBs will start with this look.')

    def use_my_style(self):
        mine = self.cfg.get('my_style')
        if not mine:
            return False
        self.applying_style = True
        try:
            for k, x in mine.items():
                if k in self.vars and k in STYLE_VARS:
                    self.vars[k].set(x)
            self.vars['art_style'].set(MY_STYLE)
        finally:
            self.applying_style = False
        return True

    def apply_style(self):
        if self.vars['art_style'].get() == MY_STYLE:
            self.use_my_style()
            return self.refresh_states()
        st = ART_STYLES.get(self.vars['art_style'].get())
        if not st:
            return
        self.applying_style = True
        try:
            v = self.vars
            v['art_scale'].set(st['scale']); v['art_rings'].set(st['rings'])
            v['art_outputs'].set(st['outputs']); v['art_border'].set(st['border'])
            for k in GROUP_KINDS:
                v['art_groups_' + k].set(st['groups'])
            v['art_tabs'].set(st['tabs'])
        finally:
            self.applying_style = False
        self.refresh_states()

    def style_custom(self):
        """Changing a single item by hand makes the style 'Custom'."""
        if getattr(self, 'applying_style', False) or self.loading:
            return
        v = self.vars
        if v['art_style'].get() == MY_STYLE:           # changed away from what was saved
            mine = self.cfg.get('my_style') or {}
            if any(k in mine and v[k].get() != mine[k] for k in STYLE_VARS):
                v['art_style'].set('Custom')
            return
        st = ART_STYLES.get(self.vars['art_style'].get())
        now = tuple(v['art_' + k].get() for k in STYLE_KEYS) + tuple(v['art_groups_' + k].get() for k in GROUP_KINDS)
        if st and now != tuple(st[k] for k in STYLE_KEYS) + (st['groups'],) * len(GROUP_KINDS):
            v['art_style'].set('Custom')

    def show(self, w, on, **pack):
        if on and not w.winfo_manager():
            w.pack(**pack)
        elif not on and w.winfo_manager():
            w.pack_forget()
            # Tk keeps a frame at its last size when its last child goes, so the space stayed empty: shrink it
            if not w.master.pack_slaves() and not w.master.grid_slaves():
                w.master.configure(height=1)

    def show_edge(self):
        """Live readout of how much panel is left between a case hole and the edge."""
        v = self.vars
        if v['screws'].get() == 'none':
            self.edge_info.config(text=''); return
        try:
            d, i = float(v['screw_dia'].get()), float(v['screw_inset'].get())
            L = float(v['slot'].get()) if v['case_shape'].get() == 'slot' else 0.0
        except ValueError:
            self.edge_info.config(text=''); return
        if v['case_shape'].get() == 'slot' and L <= d:
            self.edge_info.config(text=f'Slot length must be longer than the {d:g} mm hole', fg=C_ERR_TXT); return
        edge = i - d / 2
        if edge < 0:
            txt, col = 'The hole would cut through the panel edge', C_ERR_TXT
        elif edge < d - 1e-6:
            txt, col = (f'{edge:.2f} mm of panel between hole and edge - thin, may crack. '
                        f'Aim for {d:g} mm (edge to centre {1.5 * d:g}+)'), C_WARN_TXT
        else:
            txt, col = f'{edge:.2f} mm of panel between hole and edge', C_DIM
        self.edge_info.config(text=txt, fg=col)

    def settings_changed(self):
        if self.loading:
            return
        self.settings_touched = True          # you changed a setting: from now on it's saved, also before the first Generate
        self.result_is_preview = True
        if self.after_id:
            self.after_cancel(self.after_id)
        self.after_id = self.after(200, self.update_preview)   # soon after you stop typing

    # ------------------------------------------------------------------ board + saved settings
    def browse(self):
        start = os.path.dirname(self.board.get()) if self.board.get() else os.path.expanduser('~')
        f = filedialog.askopenfilename(title='Choose the synth PCB', initialdir=start,
                                       filetypes=[('KiCad PCB', '*.kicad_pcb')])
        if f:
            if f.endswith('_panel.kicad_pcb'):
                messagebox.showwarning('Panel Generator', 'That looks like a panel. Choose the PCB it was made from.')
                return
            self.board.set(os.path.normpath(f))
            self.board_changed()

    def recent(self):
        return [b for b in self.cfg.get('recent', []) if os.path.exists(b)]

    @staticmethod
    def board_label(path):
        d = os.path.dirname(path)
        return f"{os.path.splitext(os.path.basename(path))[0]}   ({os.path.basename(d)})"

    def show_boards(self):
        b = self.board.get()
        if b and os.path.exists(b):
            rec = [os.path.normpath(b)] + [r for r in self.recent() if os.path.normpath(r) != os.path.normpath(b)]
            self.cfg['recent'] = rec[:10]
            self.save_cfg()
        self.board_box['values'] = [self.board_label(r) for r in self.recent()]
        self.board_name.set(self.board_label(b) if b else 'Choose your PCB with Browse…')
        self.board_tip.text = b or ''
        self.show_designs()

    # ------------------------------------------------------------ designs: several panels for one PCB
    def design_now(self):
        import panelgen
        b = self.board.get()
        nm = DESIGN_OF.get(board_key(b), '')
        names = list_designs(b)
        # a design whose files were deleted or moved: back to Front
        return next((n for n in names if panelgen.design_slug(n) == panelgen.design_slug(nm)), 'Front')

    def tidy_folder(self, board):
        """Panels made before v0.32 sit straight in the Front Panel folder: move them into a folder for each design."""
        try:
            moved, blocked = self.pg.tidy_panel_folder(board)
            if blocked and messagebox.askyesno(
                    'Panel Generator',
                    f"Panel Generator now keeps each design in its own folder in Front Panel, with Inkscape, Gerbers and "
                    f"Backups folders inside.\n\n{', '.join(blocked)} looks open in KiCad (KiCad's lock file is there), so "
                    f"its files weren't moved.\n\nClose the panel in KiCad, then click Yes to move them. If KiCad is "
                    f"already closed, the lock file was left behind (for example after a crash): click Yes too.\n\n"
                    f"No leaves them where they are for now. Everything still works."):
                more, blocked = self.pg.tidy_panel_folder(board, force=True)
                moved += more
        except OSError as e:
            messagebox.showwarning('Panel Generator', f"Couldn't move the panel files into their folders ({e}). "
                                                      f"They stay where they are; everything still works.")
            return
        if moved:
            messagebox.showinfo('Panel Generator',
                                f"Tidied the Front Panel folder: each design now has its own folder (Front for the first "
                                f"one), with Inkscape, Gerbers and Backups folders inside. Pictures are in Front Panel\\Pictures."
                                f"\n\nMoved {len(moved)} files. Files that Panel Generator didn't make were left where they are.")

    def show_designs(self):
        if not hasattr(self, 'design_box'):
            return
        b = self.board.get()
        names = list_designs(b) if b and os.path.exists(b) else ['Front']
        now = self.design_now() if b else 'Front'
        self.design_box['values'] = names
        self.design_name.set(now)
        front = now == 'Front'
        for w in (self.w_design_ren, self.w_design_del):
            w.state(['disabled'] if front else ['!disabled'])
        self.w_design_new.state(['!disabled'] if b and os.path.exists(b) else ['disabled'])

    def set_design(self, name):
        import panelgen
        b = self.board.get()
        DESIGN_OF[board_key(b)] = '' if not panelgen.design_slug(name) else name
        self.cfg['designs'] = {k: v for k, v in DESIGN_OF.items() if v}
        self.save_cfg()

    def switch_design(self, name):
        b = self.board.get()
        if not b or name == self.design_now():
            return
        self.persist_ui(record=False)                  # what you did in this design stays with it
        self.set_design(name)
        self.board_changed()

    def ask_design_name(self, title, prompt, start=''):
        from tkinter import simpledialog
        import panelgen
        b = self.board.get()
        while True:
            nm = simpledialog.askstring(title, prompt, parent=self, initialvalue=start)
            if nm is None:
                return None
            nm = ' '.join(nm.split())
            slug = panelgen.design_slug(nm)
            if not slug:
                messagebox.showwarning('Panel Generator', 'Type a name with at least one letter or number, other than "Front".')
            elif any(panelgen.design_slug(n) == slug for n in list_designs(b)):
                messagebox.showwarning('Panel Generator', f'There is already a design called "{nm}" (or a name very like it).')
            elif panelgen.design_folder_name(nm).lower() in panelgen.RESERVED_FOLDERS:
                messagebox.showwarning('Panel Generator', f'"{nm}" is the name of a folder Panel Generator uses. Choose another name.')
            else:
                return nm
            start = nm

    def new_design(self):
        """A new design for this PCB: a full copy of the one that is open (its panel file too, so what you changed in
        KiCad comes along), under a new name. Then you change the copy, and the first one stays as it was."""
        import shutil, panelgen
        b = self.board.get()
        if not b or not os.path.exists(b):
            return
        cur = self.design_now()
        got = self.ask_new_design(cur)
        if not got:
            return
        nm, kind = got
        self.persist_ui(record=False)
        if kind == 'back':
            return self.new_back_design(nm)
        new_panel = self.pg.default_panel_path(b, nm)
        new_stem = new_panel[:-len('.kicad_pcb')]
        files, _ = design_files(b, cur)
        # made again from the new design when you need them: gerbers, backups, KiCad's own backups
        self.move_design_files(cur, files, os.path.dirname(new_panel), os.path.basename(new_stem), copy=True,
                               skip=('Gerbers', 'Backups', '-backups', '_gerbers', '_gerbers.zip', '_drc.json',
                                     '.before-reset.kicad_pcb'))
        mem_path = new_stem + '.panelgen.json'
        mem = load_json(mem_path)
        if not mem:                                    # never generated: start its memory from what you see now
            mem = {'settings': self.pv.get('settings') or {}}
            for k in ('ignore', 'label_edits', 'texts', 'art_pos', 'images', 'shapes', 'lines', 'marks', 'bodies', 'titles'):
                mem['ignore_uncut' if k == 'ignore' else k] = self.ui.get(k, {} if k in ('ignore', 'label_edits', 'art_pos') else [])
        mem['design'] = nm
        mem.pop('side', None)
        with open(mem_path, 'w', encoding='utf-8') as f:
            json.dump(mem, f, indent=1)
        self.set_design(nm)
        self.board_changed()
        self.hover.config(text=f'New design "{nm}": a copy of "{cur}". Change it as you like - "{cur}" stays as it was.')

    def ask_new_design(self, cur):
        """Name and kind of a new design. Returns (name, 'copy' | 'back') or None."""
        import panelgen
        b = self.board.get()
        d = tk.Toplevel(self); d.withdraw(); d.title('New design'); d.transient(self); d.resizable(False, False)
        f = ttk.Frame(d, padding=14); f.pack(fill='both', expand=True)
        ttk.Label(f, text='Name of the new design:').pack(anchor='w')
        name = tk.StringVar(); e = ttk.Entry(f, textvariable=name, width=36); e.pack(fill='x', pady=(4, 10))
        kind = tk.StringVar(value='copy')
        ttk.Radiobutton(f, text=f'A copy of "{cur}" - to try another look', value='copy', variable=kind).pack(anchor='w')
        rb = ttk.Radiobutton(f, text='A back panel - covers the back of the PCB', value='back', variable=kind)
        rb.pack(anchor='w', pady=(4, 0))
        ttk.Label(f, text='Same size, corners and screw holes as the front. It starts with only the mounting holes and the\n'
                          'screen screws; you add other holes and text. You see it from behind, as you will in your hand.',
                  style='Dim.TLabel', justify='left').pack(anchor='w', padx=(22, 0))
        if self.mode == 'eurorack':
            rb.state(['disabled'])
        err = ttk.Label(f, text='', foreground=C_ERR_TXT); err.pack(anchor='w', pady=(6, 0))
        out = {}
        def ok(_=None):
            nm = ' '.join(name.get().split()); slug = panelgen.design_slug(nm)
            if not slug:
                err.config(text='Type a name with at least one letter or number, other than "Front".'); return
            if any(panelgen.design_slug(n) == slug for n in list_designs(b)):
                err.config(text=f'There is already a design called "{nm}".'); return
            if panelgen.design_folder_name(nm).lower() in panelgen.RESERVED_FOLDERS:
                err.config(text=f'"{nm}" is the name of a folder Panel Generator uses. Choose another name.'); return
            out['v'] = (nm, kind.get()); d.destroy()
        bt = ttk.Frame(f); bt.pack(fill='x', pady=(10, 0))
        ttk.Button(bt, text='Cancel', command=d.destroy).pack(side='right')
        ttk.Button(bt, text='Make it', command=ok).pack(side='right', padx=(0, 6))
        e.bind('<Return>', ok); d.bind('<Escape>', lambda _e: d.destroy())
        d.update_idletasks()
        d.geometry(f'+{self.winfo_rootx() + (self.winfo_width() - d.winfo_reqwidth()) // 2}'
                   f'+{self.winfo_rooty() + (self.winfo_height() - d.winfo_reqheight()) // 3}')
        d.deiconify(); d.lift(); d.attributes('-topmost', True)
        d.after(300, lambda: d.winfo_exists() and d.attributes('-topmost', False))
        try:
            d.wait_visibility(); d.grab_set()
        except tk.TclError:
            pass
        d.focus_force(); e.focus_set(); self.wait_window(d)
        return out.get('v')

    def new_back_design(self, nm):
        """A back panel: the front's size, corners, case screws and border, none of the artwork made for the parts,
        and only the mounting holes at the start (the engine keeps those)."""
        b = self.board.get()
        st = dict(self.pv.get('settings') or load_json(panel_paths(b)[1]).get('settings') or {})
        st.update(BACK_SETTINGS)
        mem = {'design': nm, 'side': 'back', 'back_on': [], 'back_off': [], 'settings': st,
               'texts': [], 'images': [], 'shapes': [], 'lines': [], 'marks': [], 'bodies': [], 'titles': [],
               'label_edits': {}, 'ignore_uncut': {}, 'art_pos': {}}
        mem_path = panel_paths(b, nm)[1]
        os.makedirs(os.path.dirname(mem_path), exist_ok=True)
        with open(mem_path, 'w', encoding='utf-8') as f:
            json.dump(mem, f, indent=1)
        self.set_design(nm)
        self.board_changed()
        self.hover.config(text=f'Back panel "{nm}": seen from behind. Right-click a dashed outline to add that hole; '
                               'right-click a hole to take it off.')

    def back_hole(self, key, on):
        """Put a hole on the back panel, or take it off."""
        bon, boff = set(self.ui.get('back_on', [])), set(self.ui.get('back_off', []))
        if on:
            bon.add(key); boff.discard(key)
        else:
            boff.add(key); bon.discard(key)
        self.ui['back_on'], self.ui['back_off'] = sorted(bon), sorted(boff)
        self.persist_ui(); self.update_preview()

    def back_hidden_at(self, x, y):
        from shapely.geometry import Point
        p = Point(x, y)
        return next((h for h in (self.pv or {}).get('back_hidden', []) if h['geom'].buffer(0.3).contains(p)), None)

    def move_design_files(self, cur, files, to_dir, new_stem=None, copy=False, skip=()):
        """Copy or move a design's files to another folder, keeping their subfolders, renamed to new_stem if given."""
        import shutil
        b = self.board.get()
        stem_path = panel_paths(b, cur)[0][:-len('.kicad_pcb')]
        d, stem = os.path.split(stem_path)
        for f in files:
            rel = os.path.relpath(f, d)
            sub, name = os.path.split(rel)
            if sub in skip or name.endswith(tuple(skip)):
                continue
            to = os.path.join(to_dir, sub, (new_stem + name[len(stem):]) if new_stem else name)
            os.makedirs(os.path.dirname(to), exist_ok=True)
            if copy:
                (shutil.copytree if os.path.isdir(f) else shutil.copyfile)(f, to)
            else:
                shutil.move(f, to)
        if not copy:                                   # the folders it leaves empty go
            for sub in ('Inkscape', 'Gerbers', 'Backups', ''):
                try:
                    os.rmdir(os.path.join(d, sub))
                except OSError:
                    pass

    def rename_design(self):
        import panelgen
        b = self.board.get()
        cur = self.design_now()
        if cur == 'Front':
            return
        files, locks = design_files(b, cur)
        if locks:
            messagebox.showwarning('Panel Generator', f'"{cur}" is open in KiCad. Close it there first, then rename it.')
            return
        nm = self.ask_design_name('Rename design', f'New name for "{cur}":', cur)
        if not nm:
            return
        self.persist_ui(record=False)
        new_panel = self.pg.default_panel_path(b, nm)
        new_stem = new_panel[:-len('.kicad_pcb')]
        self.move_design_files(cur, files, os.path.dirname(new_panel), os.path.basename(new_stem))
        mem = load_json(new_stem + '.panelgen.json')
        if mem:
            mem['design'] = nm
            with open(new_stem + '.panelgen.json', 'w', encoding='utf-8') as f:
                json.dump(mem, f, indent=1)
        self.set_design(nm)
        self.board_changed()

    def delete_design(self):
        import shutil, time
        b = self.board.get()
        cur = self.design_now()
        if cur == 'Front':
            return
        files, locks = design_files(b, cur)
        if locks:
            messagebox.showwarning('Panel Generator', f'"{cur}" is open in KiCad. Close it there first, then delete it.')
            return
        if not messagebox.askyesno('Panel Generator',
                                   f'Delete the design "{cur}"?\n\nIts {len(files)} files go into the "Deleted designs" folder '
                                   f'in your Front Panel folder, so you can get them back.'):
            return
        dest = os.path.join(self.pg.panel_root(b), 'Deleted designs',
                            f"{self.pg.design_folder_name(cur)} {time.strftime('%Y-%m-%d %H%M%S')}")
        os.makedirs(dest, exist_ok=True)
        self.move_design_files(cur, files, dest)
        self.set_design('Front')
        self.board_changed()
        self.hover.config(text=f'Deleted "{cur}". Its files are in Front Panel\\Deleted designs.')

    def pick_recent(self, _=None):
        i = self.board_box.current()
        rec = self.recent()
        if 0 <= i < len(rec) and rec[i] != self.board.get():
            self.board.set(rec[i]); self.board_changed()

    def screw_head(self):
        """The head size for the engine. While you're picking "Your own size…" or half-way through typing, the last good one."""
        t = self.vars['screw_head'].get().strip().split(' ')[0].lower()
        if t in ('auto', 'off'):
            self._head_ok = t
            return t
        try:
            d = float(t.replace(',', '.'))
            if not 0.5 <= d <= 50:
                raise ValueError
            self._head_ok = f'{d:g}'
        except ValueError:
            pass
        return getattr(self, '_head_ok', 'auto')

    def head_list(self):
        """Like Hole size: your own sizes first, then the usual screws, then "Your own size…"."""
        mine = [f"{d:g}  ·  your size" for d in self.cfg.get('head_sizes', [])]
        self.w_head['values'] = mine + list(SCREW_HEADS) + [self.OWN_SIZE]

    def head_size_picked(self):
        if self.vars['screw_head'].get() == self.OWN_SIZE:
            self.vars['screw_head'].set('')
            self.w_head.focus_set(); self.w_head.icursor('end')
            self.hover.config(text='Type the screw head size in mm (e.g. 5.5) and press Enter.')

    def keep_head_size(self, d=None):
        """A head size you typed (or dragged) that isn't in the list goes into it, so it's there next time."""
        if d is None:
            t = self.vars['screw_head'].get().strip().split(' ')[0]
            try:
                d = float(t.replace(',', '.'))
            except ValueError:
                return
        d = round(d, 2)
        if not 0.5 <= d <= 50 or any(abs(float(h.split()[0]) - d) < 1e-6 for h in SCREW_HEADS if h[0].isdigit()):
            return
        mine = [x for x in self.cfg.get('head_sizes', []) if abs(x - d) > 1e-6]
        self.cfg['head_sizes'] = ([d] + mine)[:6]
        self.save_cfg()
        self.head_list()

    def set_vars(self, s):
        """Every setting on the left, from a panel's saved settings (or the bare defaults)."""
        v = self.vars
        v['panel_type'].set(s.get('panel_type', 'separate'))
        sides = [s['margin_top'], s['margin_right'], s['margin_bottom'], s['margin_left']]
        v['per_side'].set(len(set(sides)) > 1)
        v['margin'].set(f"{max(sides):g}")
        for name, val in zip(('top', 'right', 'bottom', 'left'), sides):
            v[name].set(f"{val:g}")
        v['screws'].set(s['screws'])
        sh = str(s.get('screw_head', 'auto'))
        v['screw_head'].set(next((x for x in SCREW_HEADS if x.split(' ')[0].lower() == sh.lower()), sh))
        v['screw_dia'].set(f"{s['screw_dia']:g}"); v['screw_inset'].set(f"{s['screw_inset']:g}")
        v['case_shape'].set('slot' if s['screw_slot'] > 0 else 'round')
        if s['screw_slot'] > 0:
            v['slot'].set(f"{s['screw_slot']:g}")
        v['rail_shape'].set('slot' if s['rail_slot'] > 0 else 'round')
        if s['rail_slot'] > 0:
            v['rslot'].set(f"{s['rail_slot']:g}")
        v['radius'].set(f"{s['corner_radius']:g}")
        v['copper'].set(s.get('copper', 'back') == 'back')
        v['svg'].set(bool(s['svg']))
        v['art_on'].set(s['artwork'] == 'on')
        v['labels_on'].set(s['labels'] == 'on')
        v['texts_on'].set(s.get('extras', 'on') in ('on', 'texts')); v['pictures_on'].set(s.get('extras', 'on') in ('on', 'pictures'))
        v['art_style'].set(s.get('art_style') or 'Custom')
        v['art_scale'].set(next((k for k, x in SCALES.items() if x == s['art_scale']), 'Ticks'))
        v['art_rings'].set(s['art_rings'] == 'on'); v['art_outputs'].set(s['art_outputs'] == 'on')
        v['art_border'].set(s['art_border'] == 'on')
        kinds = GROUP_KINDS if s['art_groups'] == 'on' else [k for k in str(s['art_groups']).split(',')]
        for k in GROUP_KINDS:
            v['art_groups_' + k].set(k in kinds)
        v['art_tabs'].set(s['art_tabs'] == 'on')
        v['border_radius'].set(f"{s['art_border_radius']:g}"); v['border_gap'].set(f"{s['art_border_gap']:g}")
        v['border_width'].set(f"{s.get('art_border_width', 0.6):g}")
        v['ring_width'].set(f"{s['ring_width']:g}"); v['ring_gap'].set(f"{s['ring_gap']:g}")
        v['box_height'].set(f"{s.get('box_height', 0.0):g}"); v['box_key_ends'].set(s.get('box_key_ends', 'off') == 'on')
        v['box_key_gap'].set(f"{s.get('box_key_gap', 1.0):g}")
        v['art_title'].set(s['art_title']); v['art_maker'].set(s['art_maker'])
        v['title_size'].set(f"{s['title_size']:g}"); v['knob_size'].set(f"{s['knob_size']:g}")
        v['title_dir'].set(next((k for k, x in TITLE_DIRS.items() if x == s.get('title_vertical', 'off')), 'Across'))
        v['title_mirror'].set(s.get('title_mirror', 'off') == 'on')
        if s['auto_art'] != 'on':            # made artwork was switched off as a whole: that's every part of it off now
            v['art_style'].set('None'); self.apply_style()
            v['art_title'].set(''); v['art_maker'].set('')
        v['label_pos'].set(s['label_pos']); v['label_gap'].set(f"{s['label_gap']:g}"); v['label_size'].set(f"{s['label_size']:g}")
        v['label_font'].set(s['label_font'] or KICAD_FONT)
        v['label_bold'].set(s['label_bold'] == 'on'); v['label_caps'].set(s['label_caps'] == 'on')

    def reset_panel(self):
        """Back to the bare panel: the PCB's own shape and holes, nothing added. Undo brings it all back."""
        b = self.board.get()
        if not b or not os.path.exists(b) or not self.pv:
            return
        if not messagebox.askyesno('Start this panel again?',
                                   "This takes the panel back to how it comes from your PCB: the same size as the PCB, with its "
                                   "holes and nothing else.\n\n"
                                   "It clears the extra size, corners and case holes, the labels and changes to them, your texts, "
                                   "pictures, lines, shapes and extra holes, the title, scales, rings, boxes and border, and switches "
                                   "Inkscape artwork off (your Inkscape file is not deleted).\n\n"
                                   "It also leaves out everything you placed or changed in the panel file in KiCad: jacks, screws "
                                   "and other panel parts, cutouts drawn on Edge.Cuts, and holes you moved, resized or deleted.\n\n"
                                   "Your PCB is not touched. Nothing changes in KiCad until you click Generate panel, and then the "
                                   "old panel file is kept as a backup. Undo brings everything back.\n\nStart again?", icon='warning', parent=self):
            return
        self.record_state()
        self.end_measure()
        self.loading = True
        try:
            back = self.ui.get('side') == 'back'         # a back panel starts again as a back panel
            self.set_vars(dict(DEFAULTS, **(BACK_SETTINGS if back else {})))
            self.ui = {'ignore': self.ui.get('ignore', {}), 'label_edits': {}, 'texts': [], 'art_pos': {}, 'images': [],
                       'shapes': [], 'lines': [], 'titles': [], 'marks': [], 'bodies': [],   # parts you said need no hole stay that way
                       'fresh': True,       # and the panel file in KiCad is left out: its hand-placed parts, drawn cutouts, edits
                       **({'side': 'back', 'back_on': [], 'back_off': []} if back else {})}
        finally:
            self.loading = False
        self.sel, self.shape_sel, self.view = None, [], None
        self.persist_ui()
        self.refresh_states()
        self.update_preview()
        self.hover.config(text='Started again from the PCB. Undo brings everything back.')

    def board_changed(self):
        board = self.board.get()
        self.guides_at = None
        self.settings_touched = False
        if getattr(self, 'measure', None) or getattr(self, 'measuring', False):
            self.end_measure()                 # a ruler belongs to the board it was drawn on
        self.show_boards()
        if not board or not os.path.exists(board):
            self.mode = None; self.renumber(); self.update_preview(); return
        self.tidy_folder(board)
        _, mem_path = panel_paths(board)
        mem = load_json(mem_path)
        if not mem:
            mem = self.bring_back_lost_work(board, mem_path) or mem
        s = dict(DEFAULTS, **mem.get('settings', {}))
        self.loading = True
        try:
            self.set_vars(s)
            if not mem.get('settings'):          # a PCB you haven't made a panel for yet starts with your own look
                self.use_my_style()
            self.ui = {'ignore': dict(mem.get('ignore_uncut', {})), 'label_edits': dict(mem.get('label_edits', {})),
                       'texts': [dict(t) for t in mem.get('texts', [])], 'art_pos': dict(mem.get('art_pos', {})),
                       'images': [dict(i) for i in mem.get('images', [])],
                       'shapes': [dict(i) for i in mem.get('shapes', [])],
                       'lines': [dict(i) for i in mem.get('lines', [])],
                       'marks': [dict(i) for i in mem.get('marks', [])],
                       'bodies': [dict(i) for i in mem.get('bodies', [])],
                       'titles': [dict(i) for i in mem.get('titles', [])]}
            if mem.get('side') == 'back':              # a back panel: which holes it has
                self.ui.update(side='back', back_on=list(mem.get('back_on', [])), back_off=list(mem.get('back_off', [])))
            self.reset_undo()
        finally:
            self.loading = False
        self.refresh_states()
        self.fill_restore(mem)
        self.result_is_preview = True
        self.view = None
        self.update_preview()

    def find_lost_work(self, mem_path):
        """Saved work for this design that isn't where Panel Generator looks: moved into a folder inside the design's
        folder, or saved under the PCB's old name (the PCB file was renamed). Newest first."""
        d = os.path.dirname(mem_path)
        if not os.path.isdir(d):
            return []
        design = DESIGN_OF.get(board_key(self.board.get()), '') or None
        found = []
        for root, dirs, files in os.walk(d):
            dirs[:] = [x for x in dirs if x not in ('Backups', 'Inkscape', 'Gerbers', 'Deleted designs')
                       and not x.endswith('-backups') and root.count(os.sep) - d.count(os.sep) < 3]
            for f in files:
                p = os.path.join(root, f)
                if not f.endswith('_panel.panelgen.json') or os.path.normcase(p) == os.path.normcase(mem_path):
                    continue
                m = load_json(p)
                if m.get('settings') and (m.get('design') or None) == design and m.get('side') != 'back':
                    found.append((os.path.getmtime(p), p, m))
        return [(p, m) for _, p, m in sorted(found, reverse=True)]

    def bring_back_lost_work(self, board, mem_path):
        """No saved work where it should be, but some nearby: offer to copy it into place (the original stays)."""
        declined = self.cfg.setdefault('lost_work_declined', [])
        cands = [(p, m) for p, m in self.find_lost_work(mem_path) if os.path.normcase(p) not in declined]
        if not cands:
            return None
        p, m = cands[0]
        rel = os.path.relpath(p, os.path.dirname(os.path.dirname(mem_path)))
        when = time.strftime('%d %b %Y %H:%M', time.localtime(os.path.getmtime(p)))
        more = f"\n\n({len(cands) - 1} older one{'s' if len(cands) > 2 else ''} also found: this is the newest.)" if len(cands) > 1 else ''
        if not messagebox.askyesno('Panel Generator',
                                   f"This panel has no saved work where Panel Generator looks for it, but there is some here:\n\n"
                                   f"Front Panel\\{rel}\nsaved {when}, {len(m.get('texts', []))} texts, "
                                   f"{len(m.get('label_edits', {}))} label changes{more}\n\n"
                                   "Use it? Panel Generator copies it into place; the original stays where it is.\n\n"
                                   "(Files moved into another folder, or saved under the PCB's old name, can't be found. To "
                                   "keep a version, use Design → New… instead.)", parent=self):
            declined.append(os.path.normcase(p)); self.save_cfg()
            return None
        try:
            os.makedirs(os.path.dirname(mem_path), exist_ok=True)
            shutil.copy2(p, mem_path)
            src_pcb, dst_pcb = p[:-len('.panelgen.json')] + '.kicad_pcb', mem_path[:-len('.panelgen.json')] + '.kicad_pcb'
            if os.path.exists(src_pcb) and not os.path.exists(dst_pcb):
                shutil.copy2(src_pcb, dst_pcb)
        except OSError as e:
            messagebox.showerror('Panel Generator', f"Couldn't copy it:\n\n{e}", parent=self)
            return None
        return load_json(mem_path)

    def fill_restore(self, mem=None):
        if mem is None:
            mem = load_json(panel_paths(self.board.get())[1]) if self.board.get() else {}
        self.restore_list.delete(0, 'end')
        self.restore_refs = []
        if self.ui.get('fresh'):                       # started again: nothing from the old panel file to bring back
            return
        for v in mem.get('suppressed', {}).values():
            self.restore_list.insert('end', f"{v['ref']}  - deleted"); self.restore_refs.append(('hole', v['ref']))
        for v in mem.get('kept', {}).values():
            self.restore_list.insert('end', f"{v['ref']}  - resized/moved by you"); self.restore_refs.append(('hole', v['ref']))
        for fid, ref in self.ui.get('ignore', {}).items():
            self.restore_list.insert('end', f"{ref}  - no cutout needed (not warned about)"); self.restore_refs.append(('ignore', fid))
        if not self.restore_refs:
            self.restore_list.insert('end', '(none)')
        self.restore_list.config(height=min(max(len(self.restore_refs), 2), 6))

    def watch_files(self):
        """Refresh the preview when the PCB is saved in KiCad, or the panel changes."""
        b = self.board.get()
        if b and os.path.exists(b):
            stamp = (mtime(b), mtime(panel_paths(b)[0]), mtime(self.art_file()))
            if self.stamp is not None and stamp != self.stamp:
                self.fill_restore()
                self.art_state()
                self.update_preview()
            self.stamp = stamp
        self.after(1500, self.watch_files)

    # ------------------------------------------------------------------ run
    def number(self, key, label):
        try:
            x = float(self.vars[key].get().strip())
        except ValueError:
            raise ValueError(f"'{self.vars[key].get()}' isn't a number ({label})")
        if x < 0:
            raise ValueError(f"{label} can't be negative")
        return x

    def build_args(self, restore=()):
        v = self.vars
        board = self.board.get().strip().strip('"')
        if not board:
            raise ValueError('Choose your PCB first (Browse…)')
        if not os.path.exists(board):
            raise ValueError(f"Can't find {board}")
        args = [board, '--panel-type', v['panel_type'].get()]
        if DESIGN_OF.get(board_key(board)):
            args += ['--design', DESIGN_OF[board_key(board)]]
        if self.mode == 'eurorack':      # size and holes are standard
            args += ['--margin', '0', '--screws', 'none',
                     '--rail-slot', f"{self.number('rslot', 'rail slot length'):g}" if v['rail_shape'].get() == 'slot' else '0']
        else:
            if v['per_side'].get():
                for s in ('top', 'right', 'bottom', 'left'):
                    args += [f'--margin-{s}', f"{self.number(s, s + ' margin'):g}"]
                args += ['--margin', '0']
            else:
                args += ['--margin', f"{self.number('margin', 'extra round the PCB'):g}"]
            if v['screws'].get() != 'none':
                args += ['--screws', v['screws'].get(),
                         '--screw-dia', f"{self.number('screw_dia', 'case hole size'):g}",
                         '--screw-inset', f"{self.number('screw_inset', 'edge to hole centre'):g}",
                         '--screw-slot', f"{self.number('slot', 'slot length'):g}" if v['case_shape'].get() == 'slot' else '0']
            else:
                args += ['--screws', 'none']
            args += ['--corner-radius', f"{self.number('radius', 'corner radius'):g}"]
        args += ['--grow', '0', '--screw-head', self.screw_head(), '--copper', 'back' if v['copper'].get() else 'off']
        size = self.number('label_size', 'label text size')          # your own texts use these too
        if size < 0.5:
            raise ValueError('Label text size must be at least 0.5 mm (1 mm or more is safer for silkscreen)')
        font = v['label_font'].get()
        args += ['--labels', 'on' if v['labels_on'].get() else 'off', '--label-size', f'{size:g}',
                 '--label-gap', f"{self.number('label_gap', 'label gap'):g}",
                 '--label-pos', v['label_pos'].get(), '--label-font', '' if font == KICAD_FONT else font,
                 '--label-bold', 'on' if v['label_bold'].get() else 'off', '--label-caps', 'on' if v['label_caps'].get() else 'off']
        args += ['--extras', {(True, True): 'on', (True, False): 'texts', (False, True): 'pictures',
                              (False, False): 'off'}[(v['texts_on'].get(), v['pictures_on'].get())]]
        groups = [k for k in GROUP_KINDS if v['art_groups_' + k].get()]
        if (v['art_title'].get().strip() or v['art_maker'].get().strip() or SCALES[v['art_scale'].get()] != 'none' or groups
                or any(v[k].get() for k in ('art_rings', 'art_outputs', 'art_border', 'art_tabs'))):
            ts, ks = self.number('title_size', 'title size'), self.number('knob_size', 'knob size')
            if ts < 1:
                raise ValueError('Title size must be at least 1 mm')
            if ks < 3:
                raise ValueError('Knob size is the knob diameter in mm (13 is typical for small synth knobs)')
            args += ['--auto-art', 'on', '--art-style', v['art_style'].get(), '--art-scale', SCALES[v['art_scale'].get()],
                     '--art-rings', 'on' if v['art_rings'].get() else 'off',
                     '--art-outputs', 'on' if v['art_outputs'].get() else 'off',
                     '--art-border', 'on' if v['art_border'].get() else 'off',
                     '--art-border-radius', f"{self.number('border_radius', 'border corner radius'):g}" if v['art_border'].get() else '0',
                     '--art-border-width', f"{max(0.15, self.number('border_width', 'border thickness')):g}" if v['art_border'].get() else '0.6',
                     '--art-border-gap', f"{self.number('border_gap', 'border gap from the edge'):g}" if v['art_border'].get() else '0',
                     '--ring-width', f"{max(0.15, self.number('ring_width', 'ring thickness')):g}",
                     '--ring-gap', f"{self.number('ring_gap', 'ring gap'):g}",
                     '--box-height', f"{max(0.0, self.number('box_height', 'box height')):g}",
                     '--box-key-ends', 'on' if v['box_key_ends'].get() else 'off',
                     '--box-key-gap', f"{self.number('box_key_gap', 'gap in from the keys'):g}",
                     '--art-groups', ','.join(groups) or 'off', '--art-tabs', 'on' if v['art_tabs'].get() else 'off',
                     '--art-title', v['art_title'].get(), '--art-maker', v['art_maker'].get(),
                     '--title-size', f'{ts:g}', '--knob-size', f'{ks:g}',
                     '--title-vertical', TITLE_DIRS.get(v['title_dir'].get(), 'off'),
                     '--title-mirror', 'on' if v['title_mirror'].get() else 'off']
        else:
            args += ['--auto-art', 'off']
        args += ['--artwork', 'on' if v['art_on'].get() else 'off']
        args += ['--ui-state', json.dumps(self.ui)]
        for r in restore:
            args += ['--restore', r]
        return args

    def run_engine(self, args, preview=None):
        buf = io.StringIO()
        try:
            with contextlib.redirect_stdout(buf):
                code = self.pg.main(args, preview=preview)
        except ImportError as e:
            code = 2
            buf.write(f"ERROR panelgen needs the 'shapely' package. In Command Prompt run:\n    py -m pip install shapely\n({e})\n")
        except SystemExit as e:
            code = e.code if isinstance(e.code, int) else 2
            if not isinstance(e.code, int) and e.code:
                buf.write(f"ERROR {e.code}\n")
        except Exception:
            code = 2
            buf.write('ERROR panelgen crashed - please send this to whoever looks after it:\n' + traceback.format_exc())
        return code, buf.getvalue()

    def update_preview(self):
        self.after_id = None
        self.record_state()
        try:
            args = self.build_args()
        except ValueError as e:
            self.pv = {'message': str(e)}
            self.draw(); self.set_chip(None); return
        pv = {}
        self.config(cursor='watch'); self.update_idletasks()
        try:
            code, text = self.run_engine(args, preview=pv)
        finally:
            self.config(cursor='')
        if not pv:
            self.pv = {'message': (text.strip().splitlines() or ["Couldn't read the PCB"])[-1]}
            self.draw(); self.set_chip(None)
            if self.result_is_preview:
                self.show_result(text, [], 2, preview=True)
            return
        self.pv = pv
        self.gone_seen = {**getattr(self, 'gone_seen', {}), **{b['key']: b.get('of') for b in pv.get('gone_boxes', [])}}
        self.save_settings(pv.get('settings'))
        self.note_guides(pv['log'])
        if 'label_edits' in pv:
            self.ui['label_edits'] = dict(pv['label_edits'])
        new_mode = 'eurorack' if pv['eurorack'] else 'fit'
        if new_mode != self.mode:
            self.mode = new_mode
            self.renumber()
            return self.update_preview()    # the settings that apply differ per mode: build the args again
        x1, y1, x2, y2 = pv['panel_box']
        if pv['eurorack']:
            self.mode_lbl.config(text=f"Eurorack {pv['eurorack']}HP panel  ·  {x2 - x1:g} × {y2 - y1:g} mm")
            self.mode_hint.config(text='Found a Eurorack template on the PCB, so the panel size and rail holes are standard.')
        else:
            p = pv['pcb_box']
            back = pv.get('side') == 'back'
            self.mode_lbl.config(text=(f"Back panel, seen from behind  ·  {x2 - x1:.1f} × {y2 - y1:.1f} mm" if back else
                                       f"Panel fitted to your PCB  ·  {x2 - x1:.1f} × {y2 - y1:.1f} mm"))
            self.mode_hint.config(text=(f"PCB {p[2] - p[0]:.1f} × {p[3] - p[1]:.1f} mm  ·  mirrored: fit it with the printed side "
                                        f"out. Right-click a dashed outline to add that hole." if back else
                                        f"PCB {p[2] - p[0]:.1f} × {p[3] - p[1]:.1f} mm"))
        self.set_chip(pv)
        self.show_status()
        self.draw()
        self.show_selected(); self.show_shapes()
        if self.editor and self.editor.winfo_exists():
            self.editor.refresh()
        if self.result_is_preview:
            self.show_result('\n'.join(pv['log']), [], code, preview=True)

    def note_guides(self, lines):
        """The engine updated the guide layers in the artwork file: say so, and don't treat that save as a change."""
        if any(l.strip().startswith('art   updated') for l in lines):
            import time
            self.guides_at = time.strftime('%H:%M')
            b = self.board.get()
            if b:
                self.stamp = (mtime(b), mtime(panel_paths(b)[0]), mtime(self.art_file()))
            self.art_state()

    def set_chip(self, pv):
        if not pv:
            self.chip.config(text='', bg=self.cget('bg')); return
        errs = sum(1 for l in pv['log'] if l.startswith('ERROR'))
        warns = sum(1 for l in pv['log'] if l.startswith('WARN'))
        uncut = len(pv.get('uncut', []))
        if errs:
            self.chip.config(text=f" {errs} problem{'s' if errs > 1 else ''} ", bg=C_ERR_FILL, fg=C_ERR_TXT)
        elif warns or uncut:
            bits = ([f"{warns} warning{'s' if warns > 1 else ''}"] if warns else []) + \
                   ([f"{uncut} part{'s' if uncut > 1 else ''} with no cutout"] if uncut else [])
            self.chip.config(text=' ' + ' · '.join(bits) + ' ', bg=C_WARN_FILL, fg=C_WARN_TXT)
        else:
            self.chip.config(text=' No problems ', bg='#d4f0dc', fg=C_OK_TXT)

    # ------------------------------------------------------------------ preview drawing
    def draw(self):
        c = self.canvas
        c.delete('all')
        W, H = c.winfo_width(), c.winfo_height()
        pv = self.pv
        if not pv or 'message' in pv:
            msg = pv['message'] if pv else 'Choose your PCB to see the panel here.'
            c.create_text(W / 2, H / 2, text=msg, fill=C_DIM, width=W - 60, font=self.f_head)
            return
        x1, y1, x2, y2 = pv['panel_box']
        m = 40
        fit = min((W - 2 * m) / max(x2 - x1, 1), (H - 2 * m - 16) / max(y2 - y1, 1))
        self.fit_scale = fit
        if self.view:
            sc, ox, oy = self.view
        else:
            sc = fit
            ox, oy = (W - (x2 - x1) * sc) / 2 - x1 * sc, (H - 16 - (y2 - y1) * sc) / 2 - y1 * sc
        self.cur_view = (sc, ox, oy)
        self.zoom_lbl.config(text=f'{sc / fit * 100:.0f}%' if self.view else '')
        self.clicks = {}
        X = lambda x: ox + x * sc
        Y = lambda y: oy + y * sc
        def poly(geom, **kw):
            ids = []
            for p in (geom.geoms if hasattr(geom, 'geoms') else [geom]):
                pts = [v for x, y in p.exterior.coords for v in (X(x), Y(y))]
                if len(pts) >= 6:
                    ids.append(c.create_polygon(pts, **kw))
            return ids
        poly(pv['outline'], fill=C_PANEL, outline=C_PANEL_EDGE, width=2)
        if pv['eurorack']:
            r = pv['rail']
            for a, b in ((y1, y1 + r), (y2 - r, y2)):
                c.create_rectangle(X(x1), Y(a), X(x2), Y(b), fill=C_RAIL, stipple='gray25', outline='')
            c.create_text(X((x1 + x2) / 2), Y(y1 + r / 2), text='RAIL', fill='#dfe5ea', font=self.f_small)
            c.create_text(X((x1 + x2) / 2), Y(y2 - r / 2), text='RAIL', fill='#dfe5ea', font=self.f_small)
        if pv.get('is_pcb'):                      # your PCB is the panel: its copper, so the artwork can go round it
            for g in pv.get('tracks', []):
                poly(g, fill='#55606e', outline='')
            for g in pv.get('pads', []):
                for i in poly(g, fill='#c9a227', outline=''):
                    c.tag_bind(i, '<Enter>', lambda e: self.hover.config(text='bare copper (a pad, or a shape on F.Mask)  ·  nothing is printed on it or 0.2 mm round it'))
                    c.tag_bind(i, '<Leave>', lambda e: self.hover.config(text='Hover over a cutout to see what it is.'))
        # Tk polygons can't have holes: draw each shape, then its holes (the middle of an O, the inside of a ring) in
        # the panel colour. Biggest first, so a letter inside a ring's hole is drawn after the hole.
        for g in sorted(pv.get('artwork', []), key=lambda g: -g.envelope.area):
            for ring, col in [(g.exterior, '#ffffff')] + [(r, C_PANEL) for r in g.interiors]:
                pts = [v for x, y in ring.coords for v in (X(x), Y(y))]
                if len(pts) >= 6:
                    c.create_polygon(pts, fill=col, outline='')
        for h in pv.get('back_hidden', []):       # a back panel: the PCB's other holes, left off - right-click to add one
            for p in (h['geom'].geoms if hasattr(h['geom'], 'geoms') else [h['geom']]):
                pts = [v for x, y in p.exterior.coords for v in (X(x), Y(y))]
                if len(pts) >= 6:
                    i = c.create_polygon(pts, fill='', outline='#8b97a4', dash=(2, 3))
                    c.tag_bind(i, '<Enter>', lambda e, t=h['ref']: self.hover.config(
                        text=f"{t}  ·  not on the back panel - right-click to add this hole"))
                    c.tag_bind(i, '<Leave>', lambda e: self.hover.config(text='Hover over a cutout to see what it is.'))
        for mk in pv.get('markers', []):          # parts with no cutout (edge jacks...) and User.2 drawings: guides only
            if mk.get('centre'):                  # the middle of a part on a PCB that is the panel: a small target
                cx, cy = mk['at']; r = 0.75
                ids = [c.create_oval(X(cx - r), Y(cy - r), X(cx + r), Y(cy + r), outline='#58a6ff', width=1),
                       c.create_line(X(cx - 1.4 * r), Y(cy), X(cx + 1.4 * r), Y(cy), fill='#58a6ff'),
                       c.create_line(X(cx), Y(cy - 1.4 * r), X(cx), Y(cy + 1.4 * r), fill='#58a6ff')]
                for i in ids:
                    c.tag_bind(i, '<Enter>', lambda e, t=mk['text']: self.hover.config(
                        text=f"{t}  ·  its middle - text snaps to it; not printed  ·  right-click to hide it"))
                    c.tag_bind(i, '<Leave>', lambda e: self.hover.config(text='Hover over a cutout to see what it is.'))
                continue
            for p in (mk['geom'].geoms if hasattr(mk['geom'], 'geoms') else [mk['geom']]):
                pts = [v for x, y in p.exterior.coords for v in (X(x), Y(y))]
                if len(pts) >= 6:
                    i = c.create_polygon(pts, fill='', outline='#58a6ff', dash=(3, 2))
                    c.tag_bind(i, '<Enter>', lambda e, t=mk['text']: self.hover.config(
                        text=f"{t or 'User.2 marker'}  ·  marker - not cut or printed; in the panel file and the artwork file as a guide"))
                    c.tag_bind(i, '<Leave>', lambda e: self.hover.config(text='Hover over a cutout to see what it is.'))
            if mk['text'] and mk['text'].split(' ')[0] not in {L['ref'] for L in pv.get('labels', [])}:
                b = mk['geom'].bounds
                c.create_text(X((b[0] + b[2]) / 2), Y(b[3]) + 2, text=mk['text'].split(' ')[0], anchor='n',
                              fill='#58a6ff', font=self.f_small)
        px1, py1, px2, py2 = pv['pcb_box']
        c.create_rectangle(X(px1), Y(py1), X(px2), Y(py2), outline=C_PCB, dash=(5, 3), width=1)
        self.hover_items = {}
        for s in pv['shapes']:
            fill, outline, w = {'ok': (C_HOLE, C_PANEL_EDGE, 1), 'warn': (C_WARN_FILL, C_WARN, 2),
                                'error': (C_ERR_FILL, C_ERR, 2)}[s['status']]
            for i in poly(s['geom'], fill=fill, outline=outline, width=w):
                self.hover_items[i] = s
                c.tag_bind(i, '<Enter>', lambda e, s=s: self.show_hover(s))
                c.tag_bind(i, '<Leave>', lambda e: self.hover.config(text='Hover over a cutout to see what it is.'))
        for k in pv.get('keepouts', []):              # where screw heads will sit (never cut or printed)
            kb = k['geom'].bounds
            i = c.create_oval(X(kb[0]), Y(kb[1]), X(kb[2]), Y(kb[3]), outline=C_WARN if k['bad'] else '#7d8590',
                              dash=(2, 3), width=2 if k['bad'] else 1)
            c.tag_bind(i, '<Enter>', lambda e, b=k['bad'], d=kb[2] - kb[0]: self.hover.config(
                text=f"Screw head, {d:.1f} mm across (dotted - never cut or printed)" +
                     ("  ·  something is under it - see Result" if b else '')))
            c.tag_bind(i, '<Leave>', lambda e: self.hover.config(text='Hover over a cutout to see what it is.'))
        for ref, (bx1, by1, bx2, by2), fid in pv.get('uncut', []):
            i = c.create_rectangle(X(bx1), Y(by1), X(bx2), Y(by2), outline=C_WARN, width=2, dash=(3, 3), fill=C_PANEL)
            self.clicks[i] = lambda r=ref, f=fid: self.ignore_part(r, f)
            wide = X(bx2) - X(bx1) > 70
            c.create_text(X((bx1 + bx2) / 2), Y((by1 + by2) / 2), text=f'{ref}\nno cutout?' if wide else ref, fill='#ffd28a',
                          font=self.f_small, justify='center')
            c.tag_bind(i, '<Enter>', lambda e, r=ref: self.hover.config(
                text=f"{r}  ·  no cutout - click if it doesn't need one, or see Result for how to add one"))
            c.tag_bind(i, '<Leave>', lambda e: self.hover.config(text='Hover over a cutout to see what it is.'))
        fam = pv.get('label_font') or tkfont.nametofont('TkDefaultFont').actual('family')
        self.targets = [(tuple(a['box']), 'shape', a) for a in pv.get('added', [])]       # things you can drag, topmost last
        self.targets += [(tuple(tb['box']), 'tab', tb) for tb in pv.get('tab_boxes', [])]
        self.targets += [(tuple(ln['box']), 'line', ln) for ln in pv.get('lines', [])]
        for L in pv.get('labels', []):
            self.targets.append((self.pg.label_rect(L), 'text' if L.get('own') else 'label', L))
        for it in pv.get('art_items', []):
            self.targets.append((it['box'], 'art', it))
        for k in pv.get('knocked', []):            # labels cut out of an output box, edge tab or bar: the box follows them
            self.targets.append((k['box'], 'text' if k['fid'].startswith('text:') else 'label', k))
        for im in pv.get('images', []):
            self.targets.append((im['box'], 'image', im))
        for L in pv.get('labels', []):
            px = -max(5, round(L['h'] * self.pg.KICAD_EM * sc))     # KiCad's em square is 1.4 x the text size
            fnt = (fam, px, 'bold' if pv.get('label_bold') else 'normal')
            # KiCad puts the baseline of centred text half the text size below its middle, so the capitals sit in the
            # label's box. Tk centres the whole line (with room for accents and descenders), which drew the letters
            # low: draw them on KiCad's baseline instead.
            al = L.get('align')                     # a line of a block: held by its left or right end
            col = '#ffffff' if L['status'] == 'ok' else '#ffb347'
            down = Y(L['y'] + L['h'] / 2) + self.font_descent(fnt) - Y(L['y'])     # middle to baseline, in pixels
            if L.get('dir') == 'stacked':           # each letter where KiCad puts it
                ids_ = [c.create_text(X(x), Y(y) + down, anchor='s', text=ch, fill=col, font=fnt)
                        for ch, x, y in self.pg.stacked_letters(L)]
                i = ids_[0] if ids_ else c.create_text(X(L['x']), Y(L['y']), text='')
                for j in ids_[1:]:
                    c.addtag_withtag(f'lbl{i}', j)
                c.addtag_withtag(f'lbl{i}', i); i = f'lbl{i}'
            elif L.get('dir') in self.pg.KICAD_ANGLE:   # on its side: turned round its middle, as KiCad turns it
                ang = self.pg.KICAD_ANGLE[L['dir']]
                i = c.create_text(X(L['x']) + (down if ang == 90 else -down), Y(L['y']), anchor='s', angle=ang,
                                  text=L['text'], fill=col, font=fnt)
            else:
                i = c.create_text(X(L.get('ax', L['x'])), Y(L['y'] + L['h'] / 2) + self.font_descent(fnt),
                                  anchor={'left': 'sw', 'right': 'se'}.get(al, 's'), text=L['text'], fill=col, font=fnt)
            c.tag_bind(i, '<Enter>', lambda e, L=L: self.hover.config(
                text=f"{L['ref']}  ·  label '{L['text']}'" + ('  ·  runs into something (see Result)' if L['status'] != 'ok' else '')
                     + ('  ·  drag to move, right-click to change or delete' if L.get('own') else '  ·  drag to move, click to edit')))
            c.tag_bind(i, '<Leave>', lambda e: self.hover.config(text='Hover over a cutout to see what it is.'))
        # what you added yourself in KiCad on the printed side: shown (in blue, orange if Result warns about it), not movable
        fams = set(tkfont.families())
        for it in pv.get('kicad_items', []):
            col = '#9ccfff' if it.get('status', 'ok') == 'ok' else '#ffb347'
            tip = (f"{it['what']}  ·  added in KiCad - change or move it in KiCad"
                   + ('  ·  runs into something (see Result)' if it.get('status') == 'warn' else ''))
            ids = []
            if it['kind'] == 'text':
                fnt = (it['face'] if it.get('face') in fams else fam, -max(4, round(it['h'] * self.pg.KICAD_EM * sc)),
                       'bold' if it.get('bold') else 'normal')
                anc = ({'top': 'n', 'bottom': 's'}.get(it['vj'], '') + {'left': 'w', 'right': 'e'}.get(it['hj'], '')) or 'center'
                ids.append(c.create_text(X(it['x']), Y(it['y']), text=it['text'], anchor=anc, angle=it.get('angle', 0),
                                         justify={'left': 'left', 'right': 'right'}.get(it['hj'], 'center'),
                                         fill=col, font=fnt))
            else:
                for p in (it['geom'].geoms if hasattr(it['geom'], 'geoms') else [it['geom']]):
                    if p.is_empty or not hasattr(p, 'exterior'):
                        continue
                    for ring, fill in [(p.exterior, col)] + [(r_, C_PANEL) for r_ in p.interiors]:
                        pts = [v for x, y in ring.coords for v in (X(x), Y(y))]
                        if len(pts) >= 6:
                            ids.append(c.create_polygon(pts, fill=fill, outline=''))
            for i in ids:
                c.tag_bind(i, '<Enter>', lambda e, t=tip: self.hover.config(text=t))
                c.tag_bind(i, '<Leave>', lambda e: self.hover.config(text='Hover over a cutout to see what it is.'))
        for g in self.group_targets():             # several picked at once
            if g[1] != 'shape':
                b = g[0]
                c.create_rectangle(X(b[0]) - 3, Y(b[1]) - 3, X(b[2]) + 3, Y(b[3]) + 3, outline='#2563eb', width=2, dash=(5, 2))
        sel = self.selected_target()
        if sel:                                    # what's selected: its box, so you can see what the left panel is changing
            b = sel[0]
            if sel[1] == 'line':                   # a line: shown along itself, with a square on each end to drag
                d = sel[2]
                c.create_line(X(d['x1']), Y(d['y1']), X(d['x2']), Y(d['y2']), fill='#2563eb', width=2, dash=(5, 2))
                for hx, hy in ((X(d['x1']), Y(d['y1'])), (X(d['x2']), Y(d['y2']))):
                    c.create_rectangle(hx - 4, hy - 4, hx + 4, hy + 4, fill='#ffffff', outline='#2563eb', width=2)
            else:
                c.create_rectangle(X(b[0]) - 3, Y(b[1]) - 3, X(b[2]) + 3, Y(b[3]) + 3, outline='#2563eb', width=2, dash=(5, 2))
            if self.resizable(sel):                # corner handles: drag one to make it bigger or smaller
                for hx in (X(b[0]) - 3, X(b[2]) + 3):
                    for hy in (Y(b[1]) - 3, Y(b[3]) + 3):
                        c.create_rectangle(hx - 4, hy - 4, hx + 4, hy + 4, fill='#ffffff', outline='#2563eb', width=2)
        for a in pv.get('added', []):
            if a['id'] in self.shape_sel:
                b = a['box']
                c.create_rectangle(X(b[0]) - 3, Y(b[1]) - 3, X(b[2]) + 3, Y(b[3]) + 3, outline='#2563eb', width=2, dash=(5, 2))
                if len(self.shape_sel) == 1:           # one on its own: a square on each corner to drag it bigger or smaller
                    for hx in (X(b[0]) - 3, X(b[2]) + 3):
                        for hy in (Y(b[1]) - 3, Y(b[3]) + 3):
                            c.create_rectangle(hx - 4, hy - 4, hx + 4, hy + 4, fill='#ffffff', outline='#2563eb', width=2)
        self.draw_bodies()
        self.draw_measure()
        for sh in pv.get('shapes', []):               # the parts you see through a cutout (keys under a window): where
            for ref, (px, py), pb in sh.get('points', []):    # each one is, so labels can be lined up over them
                c.create_rectangle(X(pb[0]), Y(pb[1]), X(pb[2]), Y(pb[3]), outline=C_PCB, dash=(2, 3), width=1)
                c.create_line(X(px) - 5, Y(py), X(px) + 5, Y(py), fill=C_PCB)
                c.create_line(X(px), Y(py) - 5, X(px), Y(py) + 5, fill=C_PCB)
        for ref, (bx1, by1, bx2, by2) in pv.get('rail_bad', []):
            c.create_rectangle(X(bx1), Y(by1), X(bx2), Y(by2), outline=C_ERR, width=2, dash=(4, 2))
            c.create_text(X(bx2) + 10, Y(by1) - 2, text=f'{ref} hits the rail', anchor='nw', fill=C_ERR_TXT, font=self.f_small)
        c.create_text(X((x1 + x2) / 2), Y(y2) + 14, text=f'{x2 - x1:.1f} mm', fill=C_DIM, font=self.f_small)
        c.create_text(X(x1) - 6, Y((y1 + y2) / 2), text=f'{y2 - y1:.1f}\nmm', fill=C_DIM, font=self.f_small, anchor='e', justify='right')

    # ------------------------------------------------------------------ zoom and pan
    def fit_view(self):
        self.view = None; self.draw()

    def wheel_zoom(self, e):
        if not getattr(self, 'cur_view', None) or not self.pv or 'message' in self.pv:
            return
        up = getattr(e, 'delta', 0) > 0 or e.num == 4
        sc, ox, oy = self.cur_view
        f = 1.25 if up else 0.8
        new = max(self.fit_scale * 0.5, min(self.fit_scale * 40, sc * f))
        f = new / sc
        # keep the point under the pointer where it is
        self.view = (new, e.x - (e.x - ox) * f, e.y - (e.y - oy) * f)
        self.draw()

    def to_mm(self, e):
        sc, ox, oy = self.cur_view
        return (e.x - ox) / sc, (e.y - oy) / sc

    def font_descent(self, fnt):
        """How far below the baseline Tk's line box reaches, in pixels, for this font (kept: asked on every redraw)."""
        cache = self.__dict__.setdefault('_descents', {})
        if fnt not in cache:
            try:
                cache[fnt] = tkfont.Font(family=fnt[0], size=fnt[1], weight=fnt[2]).metrics('descent')
            except Exception:
                cache[fnt] = round(abs(fnt[1]) * 0.21)
        return cache[fnt]

    def target_at(self, e):
        if not getattr(self, 'cur_view', None) or not getattr(self, 'targets', None):
            return None
        x, y = self.to_mm(e)
        pad = 4 / self.cur_view[0]                    # a few pixels of slack round small text
        for b, kind, data in reversed(self.targets):
            if b[0] - pad <= x <= b[2] + pad and b[1] - pad <= y <= b[3] + pad:
                if kind == 'tab' and data.get('kind') == 'mark':     # the hole inside a shape is the hole, not the shape
                    h = data['hole']
                    if h[0] <= x <= h[2] and h[1] <= y <= h[3]:
                        continue
                if kind == 'line':                    # a sloping line's box is mostly empty: it has to be near the line itself
                    ax, ay, bx, by = data['x1'], data['y1'], data['x2'], data['y2']
                    L2 = (bx - ax) ** 2 + (by - ay) ** 2
                    u = max(0.0, min(1.0, ((x - ax) * (bx - ax) + (y - ay) * (by - ay)) / L2)) if L2 > 1e-9 else 0.0
                    if math.hypot(x - ax - u * (bx - ax), y - ay - u * (by - ay)) > pad * 1.5 + float(data.get('w', 0.5)) / 2:
                        continue
                return b, kind, data
        return None

    def press(self, e):
        self.canvas.focus_set()        # keys (Delete, arrows, Ctrl+C) now act on the preview, not a box you typed in
        if self.measuring:
            self.drag = None
            return
        self._ruler_click = False
        if len(getattr(self, 'measure', [])) == 2 and set(self.canvas.find_withtag('rulerfig')) & \
                set(self.canvas.find_overlapping(e.x, e.y, e.x, e.y)):
            self.drag, self._ruler_click = None, True  # the figure on the ruler: type an exact length
            self.after_idle(self.edit_ruler)
            return
        k = None if self.adding else self.head_at(e)
        if k is not None:                              # the edge of a screw head: drag it to set every head's size
            self.canvas.delete('headhi'); self.head_mark(k)     # stays lit while you hold it
            self.drag = ('head', e.x, e.y, k, False, None)
            return
        hit = None if self.adding else self.body_at(e)
        if hit:                                        # the edge of a part-size guide: drag it bigger or smaller
            self.body_sel = hit[0]['id']
            edges = ''
            if hit[0]['kind'] != 'circle':             # which side(s) of a rectangle you took hold of
                gb = next(g for o, g, sh in self.body_shapes() if o['id'] == hit[0]['id']).bounds
                x, y = self.to_mm(e)
                pad = 6 / self.cur_view[0]
                edges = ''.join(k for k, near in (('l', abs(x - gb[0])), ('r', abs(x - gb[2])), ('t', abs(y - gb[1])),
                                                  ('b', abs(y - gb[3]))) if near <= pad) or 'r'
            self.drag = ('body', e.x, e.y, hit, False, None, edges)
            self.draw()
            return
        if getattr(self, 'body_sel', None):
            self.body_sel = None; self.draw()
        t = None if self.adding else self.target_at(e)
        sel = None if self.adding else self.selected_target()
        if not self.adding and len(self.shape_sel) == 1 and self.pv and getattr(self, 'cur_view', None):
            sc, ox, oy = self.cur_view                     # a corner of the one hole, rectangle or slot that's selected
            a = next((a for a in self.pv.get('added', []) if a['id'] == self.shape_sel[0]), None)
            if a:
                b = a['box']
                for i, hx in enumerate((ox + b[0] * sc - 3, ox + b[2] * sc + 3)):
                    for j, hy in enumerate((oy + b[1] * sc - 3, oy + b[3] * sc + 3)):
                        if abs(e.x - hx) <= 8 and abs(e.y - hy) <= 8:
                            self.drag = ('shapesize', e.x, e.y, a, False, (i, j), None)
                            return
        if sel and sel[1] == 'line' and getattr(self, 'cur_view', None):          # an end of the selected line: re-aim it
            sc, ox, oy = self.cur_view
            d = sel[2]
            for n, (px, py) in enumerate(((d['x1'], d['y1']), (d['x2'], d['y2']))):
                if abs(e.x - (ox + px * sc)) <= 8 and abs(e.y - (oy + py * sc)) <= 8:
                    self.drag = ('lineend', e.x, e.y, sel, False, n, None)
                    return
        if sel and self.resizable(sel) and getattr(self, 'cur_view', None):      # a corner of what's selected: resize it
            sc, ox, oy = self.cur_view
            b = sel[0]
            for hx in (ox + b[0] * sc - 3, ox + b[2] * sc + 3):
                for hy in (oy + b[1] * sc - 3, oy + b[3] * sc + 3):
                    if abs(e.x - hx) <= 8 and abs(e.y - hy) <= 8:
                        self.drag = ('resize', e.x, e.y, sel, False, 1.0)
                        return
        x_, y_ = self.to_mm(e) if getattr(self, 'cur_view', None) else (0, 0)
        on_text = bool(t and t[1] != 'tab' and t[0][0] <= x_ <= t[0][2] and t[0][1] <= y_ <= t[0][3])
        if not self.adding and not on_text and getattr(self, 'cur_view', None):   # near the edge of a tab or box: grab the
            x, y = self.to_mm(e)                                                   # edge - but a text you're on wins
            grab = 6 / self.cur_view[0]
            for tt in getattr(self, 'targets', []):
                if tt[1] != 'tab':
                    continue
                b = tt[0]
                if not (b[0] - grab <= x <= b[2] + grab and b[1] - grab <= y <= b[3] + grab):
                    continue
                d_ = {'l': abs(x - b[0]), 'r': abs(x - b[2]), 't': abs(y - b[1]), 'b': abs(y - b[3])}
                if min(d_[k] for k in tt[2]['edges']) <= grab:
                    t = tt
                    break
        if t and t[1] == 'tab':
            x, y = self.to_mm(e)
            b = t[0]
            dist = {'l': abs(x - b[0]), 'r': abs(x - b[2]), 't': abs(y - b[1]), 'b': abs(y - b[3])}
            edge = min(t[2]['edges'], key=lambda k: dist[k])
            if t[2]['kind'] in ('textbox', 'mark') and dist[edge] > 6 / self.cur_view[0]:
                self.drag = ('item', e.x, e.y, t, False)        # the middle of a box round text: move it, texts and all
                return
            if t[2]['kind'] == 'group' and dist[edge] > 6 / self.cur_view[0]:
                self.drag = ('band', e.x, e.y, False, t)        # inside a box round controls: drag a box to pick the
                return                                          # labels in it; a click selects the box
            self.drag = ('item', e.x, e.y, t, False, 0, 0, edge)
            return
        if t and t[1] == 'shape':                       # one of several selected holes: they all move together
            i = t[2]['id']
            if getattr(e, 'state', 0) & 0x0001:         # Shift: add to or take from the selection
                self.shape_sel = [k for k in self.shape_sel if k != i] if i in self.shape_sel else self.shape_sel + [i]
                self.sel = None; self.drag = None
                self.draw(); self.show_selected(); self.show_shapes()
                return
            if i not in self.shape_sel:
                self.shape_sel, self.multi = [i], []; self.sel = None
                self.draw(); self.show_selected(); self.show_shapes()
        if t and t[1] in MULTI:
            k = self.sel_key(t)
            if getattr(e, 'state', 0) & 0x0001:         # Shift: add to or take from the selection
                if self.sel and self.sel[0] in MULTI and self.sel not in self.multi:
                    self.multi.append(self.sel)        # what was selected on its own joins in
                self.multi = [x for x in self.multi if x != k] if k in self.multi else self.multi + [k]
                self.sel, self.drag = None, None
                self.draw(); self.show_selected(); self.show_shapes(); self.say_group()
                return
            if k not in self.multi and (self.multi or self.shape_sel):
                self.multi, self.shape_sel = [], []    # something else: the group is let go
        self.drag = ('item', e.x, e.y, t, False) if t else ('band', e.x, e.y, False)

    SIDES = ('l', 'r', 't', 'b')

    def box_family(self, key):
        """The shared key for a made box (its size is shared by every box of its kind), and the boxes of that kind."""
        src = next((tb for tb in (self.pv or {}).get('tab_boxes', []) if tb.get('key') == key), None)
        if not src or src.get('kind') not in ('group', 'output'):
            return None, []
        if src['kind'] == 'output':
            return 'tab:*output', [tb for tb in self.pv['tab_boxes'] if tb.get('kind') == 'output']
        return 'group:*' + str(src.get('of')), [tb for tb in self.pv['tab_boxes']
                                                if tb.get('kind') == 'group' and tb.get('of') == src.get('of')]

    def box_sides_now(self, key):
        """A made box's sides as they are used: its own, or else the size all boxes of its kind share."""
        own = {k: v for k, v in self.ui['label_edits'].get(key, {}).items() if k in self.SIDES}
        if own:
            return own
        shared, _ = self.box_family(key)
        return {k: v for k, v in self.ui['label_edits'].get(shared, {}).items() if k in self.SIDES} if shared else {}

    def sync_boxes(self, key):
        """A box round a row of controls, or round an output, changed size. With 'Keep all ... the same' on, that size is
        saved once for the whole kind (pots, buttons, jacks, outputs) and every box of that kind uses it, also boxes
        that are new or copied later. Off: the change stays on this box only."""
        shared, family = self.box_family(key)
        if not shared or not self.cfg.get('link_boxes', True):
            return
        E = self.ui['label_edits']
        sides = {k: v for k, v in E.get(key, {}).items() if k in self.SIDES}
        if sides:
            E[shared] = sides
        else:
            E.pop(shared, None)
        for tb in family:                              # they all follow the shared size now
            g = {k: v for k, v in E.get(tb['key'], {}).items() if k not in self.SIDES}   # keeps 'off'
            if g:
                E[tb['key']] = g
            else:
                E.pop(tb['key'], None)

    def hole_centre(self, d):
        h = d.get('hole')
        return ((h[0] + h[2]) / 2, (h[1] + h[3]) / 2) if h else None

    def output_dists(self, d):
        """An output box's edges as distances from the centre of its hole: left, top, right, bottom."""
        cx, cy = self.hole_centre(d)
        b = d['box']
        return {'l': cx - b[0], 't': cy - b[1], 'r': b[2] - cx, 'b': b[3] - cy}

    def set_output_dists(self, d, want):
        """Put an output box's edges at these distances from the centre of its hole ({'l': 7.5, ...}). The sides are kept
        as how much bigger the box is than its first size, so work out the change from where each edge is now."""
        gg = self.ui['label_edits'].setdefault(d['key'], {})
        if not any(k in gg for k in self.SIDES):
            gg.update(self.box_sides_now(d['key']))
        base = self.output_dists(dict(d, box=d['base']))      # each side is kept as its change from the first size
        hole = self.output_dists(dict(d, box=d['hole']))       # the box can't go inside the hole's own margin
        for k, v in want.items():
            v = max(v, hole[k])
            x = round(v - base[k], 3)
            if abs(x) > 0.005:
                gg[k] = x
            else:
                gg.pop(k, None)
        if not gg:
            self.ui['label_edits'].pop(d['key'], None)
        self.sync_boxes(d['key'])
        self.persist_ui(); self.update_preview()

    def mirrored(self, d, edge, e):
        """Pulling this edge also moves the opposite one: the sides of a box round controls, the top and bottom of a box
        round text, and the ends of a bar shared by several labels. Hold Shift to move just the one edge."""
        if getattr(e, 'state', 0) & 0x0001:
            return False
        if d['kind'] in ('group', 'edge'):         # a tab along the edge: its sides stay even about its jacks
            return edge in 'lr'
        if d['kind'] == 'mark':                   # a box round a hole: its sides stay even, its top or bottom reaches for a label
            return edge in 'lr' or d.get('shape') != 'box'
        return d['kind'] == 'textbox' and (edge in 'tb' or len(d.get('members', [])) > 1)

    def shape_size_drag(self, e):
        """Dragging a corner of a hole, rectangle or slot you added. A rectangle or slot keeps its opposite corner where it
        is, and its width and height change separately; a hole grows about its middle. Sizes go in 0.1 mm steps (Alt: finer)."""
        _, x0, y0, a, moved, (i, j), _ = self.drag
        if not moved and abs(e.x - x0) + abs(e.y - y0) < 3:
            return
        sc, ox, oy = self.cur_view
        x, y = self.to_mm(e)
        b = a['box']
        step = 0.01 if getattr(e, 'state', 0) & ALT_MASK else 0.1
        rnd = lambda v: max(0.5, round(v / step) * step)
        if a['kind'] == 'hole':
            cx, cy = (b[0] + b[2]) / 2, (b[1] + b[3]) / 2
            d = rnd(2 * max(abs(x - cx), abs(y - cy)))
            new, nb, txt = dict(d=round(d, 3)), (cx - d / 2, cy - d / 2, cx + d / 2, cy + d / 2), f'{d:g} mm across'
        else:
            fx, fy = b[2] if i == 0 else b[0], b[3] if j == 0 else b[1]         # the corner that stays put
            w, h = rnd(abs(x - fx)), rnd(abs(y - fy))
            nx, ny = (fx - w if i == 0 else fx + w), (fy - h if j == 0 else fy + h)
            nb = (min(fx, nx), min(fy, ny), max(fx, nx), max(fy, ny))
            new = dict(w=round(w, 3), h=round(h, 3), x=round((nb[0] + nb[2]) / 2, 3), y=round((nb[1] + nb[3]) / 2, 3))
            txt = f'{w:g} × {h:g} mm'
        c = self.canvas
        c.delete('dragbox')
        c.create_rectangle(ox + nb[0] * sc, oy + nb[1] * sc, ox + nb[2] * sc, oy + nb[3] * sc, outline='#ffd28a', dash=(4, 2),
                           width=2, tags='dragbox')
        ti = c.create_text(ox + (nb[0] + nb[2]) / 2 * sc, oy + nb[1] * sc - 14, text=txt, fill='#ffffff', font=self.f_head, tags='dragbox')
        r = c.create_rectangle(*[v + o_ for v, o_ in zip(c.bbox(ti), (-4, -2, 4, 2))], fill='#1f3a7a', outline='#ffd28a', tags='dragbox')
        c.tag_raise(ti, r)
        self.hover.config(text=('Hole: ' if a['kind'] == 'hole' else 'Width × height: ') + txt)
        self.drag = ('shapesize', x0, y0, a, True, (i, j), new)

    def resizable(self, t):
        return t[1] in ('image', 'text') or (t[1] == 'art' and str(t[2].get('key')).startswith('title'))

    def resize_drag(self, e):
        """Dragging a corner: the thing grows or shrinks about its middle, keeping its shape."""
        _, x0, y0, t, moved, f = self.drag
        if not moved and abs(e.x - x0) + abs(e.y - y0) < 3:
            return
        sc, ox, oy = self.cur_view
        b = t[0]
        cx, cy = ox + (b[0] + b[2]) / 2 * sc, oy + (b[1] + b[3]) / 2 * sc
        d0 = max(1.0, ((x0 - cx) ** 2 + (y0 - cy) ** 2) ** 0.5)
        f = max(0.15, min(8.0, ((e.x - cx) ** 2 + (e.y - cy) ** 2) ** 0.5 / d0))
        hw, hh = (b[2] - b[0]) / 2 * sc * f, (b[3] - b[1]) / 2 * sc * f
        c = self.canvas
        c.delete('dragbox')
        c.create_rectangle(cx - hw, cy - hh, cx + hw, cy + hh, outline='#ffd28a', dash=(4, 2), width=2, tags='dragbox')
        self.hover.config(text=self.resize_apply(t, f, dry=True))
        self.drag = ('resize', x0, y0, t, True, f)

    def resize_apply(self, t, f, dry=False):
        _, kind, d = t
        if kind == 'image':
            o = self.own_image(d['id'])
            new = round(max(1.0, min(500.0, float(d['w']) * f)), 1)
            if not dry and o:
                o['w'] = new
            return f'Picture: {new:g} mm wide'
        if kind == 'text':
            o = self.own_text(d['fid'])
            new = round(max(0.8, min(30.0, float(d['h']) * f)), 1)
            if not dry and o:
                o['size'] = new
            return f'Text: {new:g} mm'
        if str(d.get('key')).startswith('title:'):          # a copy of the title has its own size
            new = round(max(1.5, min(60.0, float(d.get('h', 5)) * f)), 1)
            o = self.own_title(d['key'])
            if not dry and o is not None:
                o['size'] = new
            return f'Title copy: {new:g} mm'
        try:
            cur = float(self.vars['title_size'].get())
        except ValueError:
            cur = 5.0
        new = round(max(1.5, min(60.0, cur * f)), 1)
        if not dry:
            self.vars['title_size'].set(f'{new:g}')
        return f'Title: {new:g} mm'

    def head_at(self, e):
        """A round screw-head circle whose dotted edge is under the pointer (and nothing you could drag is)."""
        if not self.pv or 'message' in self.pv or not getattr(self, 'cur_view', None) or not self.pv.get('keepouts'):
            return None
        if self.target_at(e):
            return None
        x, y = self.to_mm(e)
        pad = 5 / self.cur_view[0]
        for k in self.pv['keepouts']:
            b = k['geom'].bounds
            if abs((b[2] - b[0]) - (b[3] - b[1])) > 0.05:          # a slot's head: not this way
                continue
            if abs(math.hypot(x - (b[0] + b[2]) / 2, y - (b[1] + b[3]) / 2) - (b[2] - b[0]) / 2) <= pad:
                return k
        return None

    def head_hover(self, e):
        """Over the edge of a screw head: it lights up and the pointer changes, so you know a drag will size it."""
        c = self.canvas
        k = None if (self.drag or self.adding or self.measuring) else self.head_at(e)
        if getattr(self, '_head_hi', None) is k and (k is None or c.find_withtag('headhi')):
            return
        c.delete('headhi')
        self._head_hi = k
        if k is None:
            c.config(cursor='')
            return
        self.head_mark(k)
        c.config(cursor='fleur')
        d = k['geom'].bounds[2] - k['geom'].bounds[0]
        self.hover.config(text=f'Screw head, {d:.1f} mm across - drag its edge to change every screw head')

    def head_mark(self, k):
        sc, ox, oy = self.cur_view
        b = k['geom'].bounds
        self.canvas.create_oval(ox + b[0] * sc, oy + b[1] * sc, ox + b[2] * sc, oy + b[3] * sc, outline='#ffd28a', width=3,
                                tags='headhi')

    def head_drag(self, e):
        _, x0, y0, k, moved, _ = self.drag
        if not moved and abs(e.x - x0) + abs(e.y - y0) < 3:
            return
        sc, ox, oy = self.cur_view
        x, y = self.to_mm(e)
        b = k['geom'].bounds
        cx, cy = (b[0] + b[2]) / 2, (b[1] + b[3]) / 2
        step = 0.01 if getattr(e, 'state', 0) & ALT_MASK else 0.1
        d = max(0.5, round(2 * math.hypot(x - cx, y - cy) / step) * step)
        c = self.canvas
        c.delete('dragbox')
        for kk in self.pv['keepouts']:                 # all of them change together
            bb = kk['geom'].bounds
            if abs((bb[2] - bb[0]) - (bb[3] - bb[1])) > 0.05:
                continue
            mx, my = (bb[0] + bb[2]) / 2, (bb[1] + bb[3]) / 2
            c.create_oval(ox + (mx - d / 2) * sc, oy + (my - d / 2) * sc, ox + (mx + d / 2) * sc, oy + (my + d / 2) * sc,
                          outline='#ffd28a', dash=(2, 3), width=2, tags='dragbox')
        ti = c.create_text(ox + cx * sc, oy + (cy - d / 2) * sc - 14, text=f'{d:g} mm across', fill='#ffffff',
                           font=self.f_head, tags='dragbox')
        r = c.create_rectangle(*[v + o_ for v, o_ in zip(c.bbox(ti), (-4, -2, 4, 2))], fill='#1f3a7a', outline='#ffd28a', tags='dragbox')
        c.tag_raise(ti, r)
        self.hover.config(text=f'Screw heads: {d:g} mm across - every screw head changes to this when you let go (Alt: finer steps)')
        self.drag = ('head', x0, y0, k, True, d)

    def motion(self, e):
        if self.drag and self.drag[0] == 'head':
            return self.head_drag(e)
        if self.drag and self.drag[0] == 'body':
            return self.body_drag(e)
        if self.drag and self.drag[0] == 'resize':
            return self.resize_drag(e)
        if self.drag and self.drag[0] == 'shapesize':
            return self.shape_size_drag(e)
        if self.drag and self.drag[0] == 'lineend':
            _, x0, y0, t, moved, n, _ = self.drag
            if not moved and abs(e.x - x0) + abs(e.y - y0) < 3:
                return
            d = t[2]
            other = (d['x2'], d['y2']) if n == 0 else (d['x1'], d['y1'])
            p = self.line_point(e, other, skip=d['id'])
            self.rubber(other, p)
            self.drag = ('lineend', x0, y0, t, True, n, p)
            return
        if not self.drag or not getattr(self, 'cur_view', None):
            return
        if self.drag[0] == 'item':
            _, x0, y0, t, moved = self.drag[:5]
            if not moved and abs(e.x - x0) + abs(e.y - y0) < 4:
                return
            sc, ox, oy = self.cur_view
            b = t[0]
            if t[1] == 'tab' and len(self.drag) > 7:   # pull one edge of a tab: it snaps to the edges of the other tabs
                edge = self.drag[7]
                dx, dy = (e.x - x0) / sc, (e.y - y0) / sc
                axis = 0 if edge in 'lr' else 1
                pos = b[{'l': 0, 't': 1, 'r': 2, 'b': 3}[edge]] + (dx if axis == 0 else dy)
                g = None
                if not getattr(e, 'state', 0) & ALT_MASK:
                    cands = [ob[i] for tb in self.pv.get('tab_boxes', []) if tb is not t[2]
                             for ob in [tb['box']] for i in ((0, 2) if axis == 0 else (1, 3))]
                    if axis == 0:                      # a bar over two keys: snap its ends to key labels and hole edges
                        cands += [L['x'] for L in self.pv.get('labels', [])]
                        cands += [v for sh in self.pv.get('shapes', []) for v in (sh['geom'].bounds[0], sh['geom'].bounds[2])]
                    near = min(cands, key=lambda v: abs(v - pos), default=None)
                    if near is not None and abs(near - pos) <= 8 / sc:
                        pos, g = near, near
                nb = list(b); nb[{'l': 0, 't': 1, 'r': 2, 'b': 3}[edge]] = pos
                mirror = self.mirrored(t[2], edge, e) and not (len(self.drag) > 9 and self.drag[9])
                reach = False
                if mirror and t[2]['kind'] == 'textbox' and axis == 0:
                    # pulling an end past another label (or back off one) is reaching for it: only that end moves.
                    # A small change to the margin moves both ends.
                    pts = [(L['x'], L['y']) for L in self.pv.get('labels', [])] + \
                          [((k['box'][0] + k['box'][2]) / 2, (k['box'][1] + k['box'][3]) / 2) for k in self.pv.get('knocked', [])]
                    inside = lambda q: sum(1 for x, y in pts if q[0] <= x <= q[2] and q[1] <= y <= q[3])
                    reach = inside(nb) != inside(b) or abs(pos - b[0 if edge == 'l' else 2]) > 6
                    # Only an even bar keeps even: once its ends sit differently past its first and last label (one
                    # lined up with a cutout, say), pulling one end moves just that end.
                    xs = [x for x, y in pts if b[0] <= x <= b[2] and b[1] <= y <= b[3]]
                    even = not xs or abs((b[0] - min(xs)) + (b[2] - max(xs))) < 0.5
                    mirror = not reach and even
                if mirror and g is not None and t[2]['kind'] == 'textbox':   # it snapped to an edge: you're lining up this end, not both
                    mirror = False
                if mirror:                                     # the opposite side follows, so what's inside stays centred
                    i, j = {'l': (0, 2), 'r': (2, 0), 't': (1, 3), 'b': (3, 1)}[edge]
                    nb[j] = b[j] - (pos - b[i])
                hc = self.hole_centre(t[2]) if t[2]['kind'] == 'output' else None
                if hc and self.cfg.get('even_outputs', False):  # all four sides: a square on the hole
                    rad = max(abs(pos - hc[0 if axis == 0 else 1]), 0.1)
                    nb = [hc[0] - rad, hc[1] - rad, hc[0] + rad, hc[1] + rad]
                c = self.canvas
                c.delete('dragbox')
                # the size as you drag (and, round a hole, how far each edge is from its centre)
                info = f"{nb[2] - nb[0]:.2f} × {nb[3] - nb[1]:.2f} mm"
                if hc:
                    info += (f"   from the hole's centre: L {hc[0] - nb[0]:.2f}  T {hc[1] - nb[1]:.2f}  "
                             f"R {nb[2] - hc[0]:.2f}  B {nb[3] - hc[1]:.2f}")
                ti = c.create_text(ox + nb[0] * sc + 3, oy + nb[3] * sc + 8, text=info, anchor='nw', fill='#ffd28a',
                                   font=('TkDefaultFont', 9, 'bold'), tags='dragbox')
                bb = c.bbox(ti)                                  # on a dark band, so it reads over the panel and off it
                if bb:
                    c.tag_lower(c.create_rectangle(bb[0] - 3, bb[1] - 2, bb[2] + 3, bb[3] + 2, fill='#1f2933',
                                                   outline='', tags='dragbox'), ti)
                if g is not None:
                    if axis == 0:
                        c.create_line(ox + g * sc, 0, ox + g * sc, c.winfo_height(), fill='#ff4fd8', dash=(3, 3), tags='dragbox')
                    else:
                        c.create_line(0, oy + g * sc, c.winfo_width(), oy + g * sc, fill='#ff4fd8', dash=(3, 3), tags='dragbox')
                c.create_rectangle(ox + nb[0] * sc, oy + nb[1] * sc, ox + nb[2] * sc, oy + nb[3] * sc,
                                   outline='#ffd28a', dash=(4, 2), width=2, tags='dragbox')
                self.drag = ('item', x0, y0, t, True, pos - b[{'l': 0, 't': 1, 'r': 2, 'b': 3}[edge]], 0, edge, mirror,
                             reach or (len(self.drag) > 9 and self.drag[9]))      # once it's a reach, it stays one
                c.config(cursor='sb_h_double_arrow' if axis == 0 else 'sb_v_double_arrow')
                return
            dx, dy, gx, gy = self.snap(t, (e.x - x0) / sc, (e.y - y0) / sc, free=bool(getattr(e, 'state', 0) & ALT_MASK))
            c = self.canvas
            c.delete('dragbox')
            if gx is not None:
                c.create_line(ox + gx * sc, 0, ox + gx * sc, c.winfo_height(), fill='#ff4fd8', dash=(3, 3), tags='dragbox')
            if gy is not None:
                c.create_line(0, oy + gy * sc, c.winfo_width(), oy + gy * sc, fill='#ff4fd8', dash=(3, 3), tags='dragbox')
            for b in ([g[0] for g in self.group_targets()] if self.in_group(t) and self.group_size() > 1 else
                      [a['box'] for a in self.pv.get('added', []) if a['id'] in self.shape_sel] if t[1] == 'shape' else [b]):
                c.create_rectangle(ox + (b[0] + dx) * sc, oy + (b[1] + dy) * sc, ox + (b[2] + dx) * sc, oy + (b[3] + dy) * sc,
                                   outline='#ffd28a', dash=(4, 2), width=2, tags='dragbox')
            if t[1] == 'shape':
                px1, py1 = self.pv['panel_box'][:2]
                b = t[0]
                self.hover.config(text=f"{(b[0] + b[2]) / 2 + dx - px1:.2f} mm from the left edge, "
                                       f"{(b[1] + b[3]) / 2 + dy - py1:.2f} mm from the top edge (to its middle)")
            self.drag = ('item', x0, y0, t, True, dx, dy)
            c.config(cursor='fleur')
            return
        _, x0, y0, moved = self.drag[:4]                # a box round the holes you added, to select them
        if not moved and abs(e.x - x0) + abs(e.y - y0) < 4:
            return
        self.canvas.delete('dragbox')
        self.canvas.create_rectangle(x0, y0, e.x, e.y, outline='#2563eb', dash=(4, 2), tags='dragbox')
        self.drag = ('band', x0, y0, True) + tuple(self.drag[4:])

    def release(self, e):
        if getattr(self, '_ruler_click', False):
            self._ruler_click = False
            return
        if self.drag and self.drag[0] == 'head':
            _, _, _, _, moved, d = self.drag
            self.drag = None
            self.canvas.delete('dragbox'); self.canvas.delete('headhi'); self._head_hi = None
            if moved and d:
                self.vars['screw_head'].set(f'{round(d, 2):g}')   # the preview redraws from the setting
                self.keep_head_size(d)
            return
        if self.drag and self.drag[0] == 'body':
            _, _, _, (b, _), moved, new, _ = self.drag
            self.drag = None
            self.canvas.delete('dragbox')
            if moved and new:
                o = next((o for o in self.ui.get('bodies', []) if o['id'] == b['id']), None)
                if o is not None:
                    o.update(new)
                    self.cfg['body_' + o['kind']] = {k: v for k, v in new.items() if k not in ('ox', 'oy')}   # the next one starts this size
                    self.persist_ui()
            self.draw()
            return
        if self.drag and self.drag[0] == 'shapesize':
            _, _, _, a, moved, _, new = self.drag
            self.drag = None
            self.canvas.delete('dragbox')
            o = next((o for o in self.ui.get('shapes', []) if o['id'] == a['id']), None)
            if moved and new and o:
                o.update(new)
                if o['kind'] != 'hole':
                    self.last_size[o['kind']] = (o['w'], o['h'])
                self.persist_ui(); self.update_preview()
            return
        if self.drag and self.drag[0] == 'lineend':
            _, _, _, t, moved, n, p = self.drag
            self.drag = None
            self.canvas.delete('dragbox')
            o = self.own_line(t[2]['id'])
            if moved and p and o:
                o['x1' if n == 0 else 'x2'], o['y1' if n == 0 else 'y2'] = round(p[0], 3), round(p[1], 3)
                self.persist_ui(); self.update_preview()
            return
        if self.drag and self.drag[0] == 'resize':
            _, _, _, t, moved, f = self.drag
            self.drag = None
            self.canvas.delete('dragbox')
            if moved:
                self.resize_apply(t, f)
                self.persist_ui(); self.update_preview()
            return
        if self.drag and self.drag[0] == 'item':
            _, x0, y0, t, moved = self.drag[:5]
            dx, dy = self.drag[5:7] if len(self.drag) > 5 else (0, 0)
            edge = self.drag[7] if len(self.drag) > 7 else None
            mirror = self.drag[8] if len(self.drag) > 8 else False
            self.drag = None
            self.canvas.config(cursor='')
            self.canvas.delete('dragbox')
            if moved and t[1] == 'tab' and edge and t[2]['kind'] == 'output' and t[2].get('hole') \
                    and self.cfg.get('even_outputs', False):
                hc = self.hole_centre(t[2])
                pos = t[2]['box'][{'l': 0, 't': 1, 'r': 2, 'b': 3}[edge]] + dx
                rad = round(abs(pos - hc[0 if edge in 'lr' else 1]), 2)
                self.set_output_dists(t[2], {k: rad for k in 'ltrb'})
                self.select(t)
                return
            if moved and t[1] == 'tab' and edge:
                g = self.ui['label_edits'].setdefault(t[2]['key'], {})
                group = t[2]['kind'] == 'group'
                if t[2]['kind'] == 'output' and not any(k in g for k in self.SIDES):
                    g.update(self.box_sides_now(t[2]['key']))     # it uses the size shared by all outputs: start there
                if group:                                          # start from the size it's shown at (it may have been held back)
                    g.clear(); g.update({k: v for k, v in t[2].get('grow', {}).items() if abs(v) > 0.01})
                grow = g.get(edge, 0.0) + (dx if edge in 'rb' else -dx)
                grow = max(-1.2, grow) if group else grow          # a box round controls can also come in a little
                mk = self.own_mark(t[2]['key']) if t[2]['kind'] == 'mark' else None
                if mk is not None and t[2]['shape'] != 'box':      # a round shape: dragging it changes its gap from the hole
                    mk['gap'] = round(max(0.0, float(mk.get('gap', 1.0)) + grow - g.get(edge, 0.0)), 2)
                    g.clear()
                elif mk is not None:                               # a box round a hole: can also come in, down to the hole
                    grow = round(max(-float(mk.get('gap', 1.0)) + 0.2, grow), 3)
                    sides = 'lrtb' if t[2]['shape'] != 'box' else (edge + {'l': 'r', 'r': 'l', 't': 'b', 'b': 't'}[edge] if mirror else edge)
                    for k in sides:
                        if abs(grow) > 0.01:
                            g[k] = grow
                        else:
                            g.pop(k, None)
                    self.fold_mark_sides(mk)
                elif group:
                    for k in ('lr' if edge in 'lr' else edge):
                        if abs(grow) > 0.01:
                            g[k] = round(grow, 3)
                        else:
                            g.pop(k, None)
                else:                                              # a tab or a box round text; its opposite side may follow
                    delta = grow - g.get(edge, 0.0)
                    kind = t[2]['kind']
                    opp = {'l': 'r', 'r': 'l', 't': 'b', 'b': 't'}
                    if kind == 'output' and t[2].get('hole'):
                        # it can come in, down to the hole (past its label: the box then goes round the hole only)
                        i = {'l': 0, 't': 1, 'r': 2, 'b': 3}[edge]
                        room = (t[2]['hole'][i] - t[2]['box'][i]) * (1 if edge in 'lt' else -1)
                        delta = max(delta, -room)
                    for k in (edge + opp[edge] if mirror else edge):
                        x = g.get(k, 0.0) + delta
                        if kind == 'textbox':
                            # an end can come in past its first size, as long as the box stays as long as its text
                            x = max(x, -g.get(opp[k], 0.0))
                        if x > 0.01 or (kind in ('textbox', 'output') and x < -0.01):
                            g[k] = round(x, 3)
                        else:
                            g.pop(k, None)
                if not g:
                    self.ui['label_edits'].pop(t[2]['key'], None)
                self.sync_boxes(t[2]['key'])
                self.select(t); self.persist_ui(); self.update_preview()
                return
            if moved:
                if self.in_group(t) and self.group_size() > 1:
                    return self.move_group(round(dx, 3), round(dy, 3))
                if t[1] != 'shape':
                    self.select(t)
                self.move_target(t, round(dx, 3), round(dy, 3))
                return
            if t[1] != 'shape':
                self.select(t)
            else:                                      # a click on one of several: just that one
                self.shape_sel = [t[2]['id']]
                self.draw(); self.show_shapes(reveal=True)
            return
        if self.measuring:
            if getattr(self, 'cur_view', None) and self.pv and 'message' not in self.pv:
                p = self.measure_point(e)
                if len(self.measure) != 1:
                    self.measure, self.len_buf = [p], ''
                    self.draw()
                    self.hover.config(text='Ruler: now click where to measure to - or type a length in mm and press Enter. '
                                           'Hold Ctrl to keep it straight.')
                else:
                    self.set_ruler(p)
            return
        if self.drag and self.drag[0] == 'band' and not self.drag[3] and len(self.drag) > 4:
            t = self.drag[4]                           # a click inside a box round controls: the box is selected
            self.drag = None
            self.canvas.delete('dragbox')
            return self.select(t)
        band = self.drag if self.drag and self.drag[0] == 'band' and self.drag[3] else None
        self.drag = None
        self.canvas.config(cursor='')
        self.canvas.delete('dragbox')
        if band and getattr(self, 'cur_view', None):
            sc, ox, oy = self.cur_view
            ax, bx = sorted(((band[1] - ox) / sc, (e.x - ox) / sc))
            ay, by = sorted(((band[2] - oy) / sc, (e.y - oy) / sc))
            inb = lambda b: ax <= (b[0] + b[2]) / 2 <= bx and ay <= (b[1] + b[3]) / 2 <= by
            self.shape_sel = [a['id'] for a in (self.pv or {}).get('added', []) if inb(a['box'])]
            self.multi = []
            for t in self.targets:
                k = self.sel_key(t)
                if t[1] in MULTI and inb(t[0]) and k not in self.multi and not str(k[1]).startswith('tabword:'):
                    self.multi.append(k)
            self.sel = None
            if self.group_size() == 1 and self.multi:  # just one thing: select it the usual way
                self.sel, self.multi = self.multi[0], []
            self.draw(); self.show_selected(); self.show_shapes(reveal=bool(self.shape_sel))
            if not self.group_size() and not self.sel:
                self.hover.config(text='The box picks up labels, texts, lines, pictures and holes you added. To move around '
                                       'the panel, drag with the right mouse button.')
            else:
                self.say_group()
            return
        if self.adding:
            kind, self.adding = self.adding, False
            self.canvas.config(cursor='')
            x, y = self.to_mm(e)
            if kind == 'text':
                dx, dy, _, _ = self.snap(((x, y, x, y), 'new', None), 0, 0)
                self.add_text_at(x + dx, y + dy)
            elif kind == 'mark':
                sh = self.hole_at(x, y)
                if sh:
                    self.add_mark(sh)
                else:
                    self.hover.config(text="That isn't a hole - click Shape round a hole… again and click on a hole.")
            elif kind == 'line':
                if self.line_from is None:              # first click: where it starts
                    self.line_from = self.line_point(e)
                    self.adding = 'line'
                    self.canvas.config(cursor='crosshair')
                    self.hover.config(text='Now click where the line ends. Hold Ctrl to keep it dead level or straight up and down.')
                else:
                    self.add_line(self.line_from, self.line_point(e, self.line_from))
            else:
                self.add_shape_at(kind, x, y, free=bool(getattr(e, 'state', 0) & ALT_MASK))
            return
        for i in reversed(self.canvas.find_overlapping(e.x, e.y, e.x, e.y)):
            if i in self.clicks:
                self.clicks[i](); return
        if self.sel or self.shape_sel or self.multi:   # a click on nothing: nothing selected
            self.select(None)

    # ------------------------------------------------------------------ texts you add, and moving things
    def start_add_text(self):
        if not self.pv or 'message' in self.pv:
            return
        self.end_measure()
        self.adding = 'text'
        self.canvas.config(cursor='crosshair')
        self.hover.config(text='Click on the panel where the text should go.')

    def ask_text(self):
        """The text to add: one line, or several (one under the other). Returns (text, line up) or None."""
        d = tk.Toplevel(self); d.withdraw(); d.title('Add text'); d.transient(self); d.resizable(False, False)
        f = ttk.Frame(d, padding=12); f.pack(fill='both', expand=True)
        ttk.Label(f, text='Text (for several lines, push Enter between them):').pack(anchor='w')
        box_ = tk.Text(f, width=44, height=6, font=MONO, undo=True, wrap='none'); box_.pack(fill='both', pady=(4, 8))
        how = tk.StringVar(value=self.ui.get('text_align', 'left'))
        r = ttk.Frame(f); r.pack(anchor='w')
        ttk.Label(r, text='Several lines line up on the').pack(side='left')
        for v_, t_ in (('left', 'left'), ('centre', 'middle'), ('right', 'right')):
            ttk.Radiobutton(r, text=t_, value=v_, variable=how).pack(side='left', padx=(6, 0))
        out = {}
        def ok(_=None):
            out['t'] = box_.get('1.0', 'end'); d.destroy(); return 'break'
        b = ttk.Frame(f); b.pack(fill='x', pady=(10, 0))
        ttk.Button(b, text='Cancel', command=d.destroy).pack(side='right')
        ttk.Button(b, text='Add', command=ok).pack(side='right', padx=(0, 6))
        mod = 'Command' if MAC else 'Control'
        box_.bind(f'<{mod}-Return>', ok); d.bind('<Escape>', lambda e: d.destroy())
        # Open it in front of the window, in its middle (as Tk's own dialogs do). Opened from a right-click menu on
        # Windows, a new window can otherwise go behind the main one, where it still takes all the clicks.
        d.update_idletasks()
        x = self.winfo_rootx() + (self.winfo_width() - d.winfo_reqwidth()) // 2
        y = self.winfo_rooty() + (self.winfo_height() - d.winfo_reqheight()) // 3
        d.geometry(f'+{max(0, x)}+{max(0, y)}')
        d.deiconify(); d.lift(); d.attributes('-topmost', True)
        d.after(300, lambda: d.winfo_exists() and d.attributes('-topmost', False))
        try:
            d.wait_visibility(); d.grab_set()
        except tk.TclError:
            pass
        d.focus_force(); box_.focus_set(); self.wait_window(d)
        if 't' in out:
            self.ui['text_align'] = how.get()         # remembered for next time
        return (out['t'], how.get()) if out.get('t', '').strip() else None

    def add_text_at(self, x, y):
        got = self.ask_text()
        if not got:
            return
        lines = [ln.strip() for ln in got[0].splitlines() if ln.strip()]
        import uuid
        try:
            h = float(self.vars['label_size'].get())
        except ValueError:
            h = 2.0
        step = h * 1.7                                   # one line under the other
        al = got[1] if len(lines) > 1 and got[1] in ('left', 'right') else None
        new = []
        for i, ln in enumerate(lines):
            # several lines: you clicked where the first one starts (or ends); each line is held by that end
            new.append(dict(id=uuid.uuid4().hex[:8], text=ln, x=round(x, 2), y=round(y + i * step, 2),
                            **({'align': al} if al else {})))
        self.ui.setdefault('texts', []).extend(new)
        self.vars['texts_on'].set(True)                 # something you just added should show
        # and is selected, ready to adjust (several lines: picked together, so you can drag them as one)
        self.shape_sel, self.multi = [], [('text', 'text:' + n['id']) for n in new] if len(new) > 1 else []
        self.sel = None if self.multi else ('text', 'text:' + new[0]['id'])
        self.persist_ui(); self.update_preview()

    def snap(self, t, dx, dy, free=False):
        """Line a moved text up: its middle with the middle of a hole, and its height with other labels.
        Returns the (snapped) move and the guide lines to draw. Hold Alt to place it freely."""
        b, kind, d = t
        cx, cy = (b[0] + b[2]) / 2 + dx, (b[1] + b[3]) / 2 + dy
        if free or not self.pv or not self.snap_on.get():
            return dx, dy, None, None
        # how close counts is measured on screen, as in drawing programs: zoom in for fine moves and the pull gets smaller.
        # Lining up with a row of labels or a part's middle reaches a little further.
        thr = 6 / self.cur_view[0]
        strong = 12 / self.cur_view[0]
        xs, ys, sxs, sys_ = [], [], [], []
        moving = {'add:' + i for i in self.shape_sel} if kind == 'shape' else set()
        # several picked and moving together: they don't snap to each other (they'd hold the drag where it started)
        together = {k[1] for k in self.multi} if d is not None and self.in_group(t) and self.group_size() > 1 else set()
        mates = lambda it: it.get('fid') in together or it.get('id') in together or it.get('key') in together
        holes = [sh for sh in self.pv.get('shapes', []) if sh.get('key') not in moving]
        if kind in ('shape', 'newshape'):
            ys.append((self.pv['panel_box'][1] + self.pv['panel_box'][3]) / 2)
        for rx, ry in self.ruler_points():             # a ruler left on the panel: its ends and middle
            xs.append(rx); ys.append(ry)
        texty = kind not in ('shape', 'newshape')
        for sh in holes:
            g = sh['geom'].bounds
            xs.append((g[0] + g[2]) / 2); ys.append((g[1] + g[3]) / 2)
            if texty:
                sxs.append(((g[0] + g[2]) / 2, (g[1] + g[3]) / 2))
            for _, (px, py), _b in sh.get('points', []):   # each key in a merged slot, each part under a window
                xs.append(px)
                if texty:
                    sxs.append((px, py))
        for L in self.pv.get('labels', []):
            if d is not None and (L is d or (L.get('fid') is not None and L.get('fid') == d.get('fid')) or mates(L)):
                continue
            xs.append(L['x']); ys.append(L['y'])
            if texty:
                sys_.append(L['y'])                    # level with the labels already there
        boxes = []                                     # other things on the panel, as boxes
        for key in ('art_items', 'knocked', 'images'):
            for it in self.pv.get(key, []):
                if d is not None and (it is d or mates(it)):
                    continue
                boxes.append(it['box'])
        for mk in self.pv.get('markers', []):
            boxes.append(mk['geom'].bounds)
        boxes += [tuple(tb['box']) for tb in self.pv.get('tab_boxes', []) if not (d is not None and tb is d)]
        for ib in boxes:
            xs.append((ib[0] + ib[2]) / 2); ys.append((ib[1] + ib[3]) / 2)
        x1, y1, x2, y2 = self.pv['panel_box']
        xs.append((x1 + x2) / 2)
        # half way between two neighbouring holes in a row or a column (MIDI over its IN and OUT jacks)
        # (jacks with no hole, at the panel edge, count too: they are the markers)
        cs = sorted([((sh['geom'].bounds[0] + sh['geom'].bounds[2]) / 2, (sh['geom'].bounds[1] + sh['geom'].bounds[3]) / 2)
                     for sh in holes] +
                    [((m[0] + m[2]) / 2, (m[1] + m[3]) / 2) for m in (mk['geom'].bounds for mk in self.pv.get('markers', []))])
        for i, (ax, ay) in enumerate(cs):
            for bx_, by_ in cs[i + 1:]:
                if abs(ay - by_) < 1.0 and 0 < bx_ - ax < 40:
                    if not any(ax < qx < bx_ and abs(qy - ay) < 1.0 for qx, qy in cs):
                        xs.append((ax + bx_) / 2)
                if abs(ax - bx_) < 1.0 and 0 < abs(by_ - ay) < 40:
                    lo, hi = sorted((ay, by_))
                    if not any(lo < qy < hi and abs(qx - ax) < 1.0 for qx, qy in cs):
                        ys.append((ay + by_) / 2)
        # the middle of the gap between whatever is either side of it (e.g. between a screen and an edge tab)
        w2, h2 = (b[2] - b[0]) / 2, (b[3] - b[1]) / 2
        obst = [sh['geom'].bounds for sh in holes] + boxes + \
               [self.pg.label_rect(L)
                for L in self.pv.get('labels', []) if not (d is not None and (L is d or mates(L)))]
        row = [o for o in obst if o[1] < cy + h2 and o[3] > cy - h2]
        left = max([o[2] for o in row if o[2] <= cx - w2 + 0.01] + [x1])
        right = min([o[0] for o in row if o[0] >= cx + w2 - 0.01] + [x2])
        xs.append((left + right) / 2)
        col = [o for o in obst if o[0] < cx + w2 and o[2] > cx - w2]
        top = max([o[3] for o in col if o[3] <= cy - h2 + 0.01] + [y1])
        bot = min([o[1] for o in col if o[1] >= cy + h2 - 0.01] + [y2])
        ys.append((top + bot) / 2)
        def pick(cands, strong_cands, at):
            sb = min(strong_cands, key=lambda v: abs(v - at), default=None)
            if sb is not None and abs(sb - at) <= strong:
                return sb
            b_ = min(cands, key=lambda v: abs(v - at), default=None)
            return b_ if b_ is not None and abs(b_ - at) <= thr else None
        # over a part: of the holes and parts within reach across, the one nearest the text (the switch just above it,
        # not a pot further up that happens to be a little closer across)
        near = [p for p in sxs if abs(p[0] - cx) <= strong]
        sx = [min(near, key=lambda p: math.hypot(p[0] - cx, p[1] - cy))[0]] if near else []
        gx, gy = pick(xs, sx, cx), pick(ys, sys_, cy)
        ex = None                                      # a text's left or right edge lined up with another text's
        if texty:
            def ends(L, mv=0.0):                       # left and right end; exact for a line held by one of them
                al, ax = L.get('align'), L.get('ax')
                lft = ax if al == 'left' else (ax - L['w'] if al == 'right' else L['x'] - L['w'] / 2)
                rgt = ax if al == 'right' else lft + L['w']
                return lft + mv, rgt + mv
            tb_ = [ends(L) for L in self.pv.get('labels', [])
                   if L.get('own') and not (d is not None and (L is d or L.get('fid') == d.get('fid') or mates(L)))]
            me = ends(d, dx) if d is not None and 'w' in d and 'x' in d else (cx - w2, cx + w2)
            best = None
            for side, at in ((0, me[0]), (1, me[1])):
                for t_ in tb_:
                    dist = abs(t_[side] - at)
                    if dist <= strong and (best is None or dist < best[0]):
                        best = (dist, t_[side], at)
            # an edge wins over a middle that is further away
            if best and (gx is None or best[0] < abs(gx - cx) - 1e-6):
                gx, ex = None, best
        if ex:
            return dx + ex[1] - ex[2], dy + (gy - cy if gy is not None else 0), ex[1], gy
        if kind in ('shape', 'newshape'):              # not lined up with anything: whole half millimetres from the panel corner
            if gx is None:
                dx += round((cx - x1) * 2) / 2 + x1 - cx
            if gy is None:
                dy += round((cy - y1) * 2) / 2 + y1 - cy
        return dx + (gx - cx if gx is not None else 0), dy + (gy - cy if gy is not None else 0), gx, gy

    # ------------------------------------------------------------------ what's selected, changed in the left panel
    def sel_key(self, t):
        _, kind, d = t
        return kind, {'image': d.get('id'), 'art': d.get('key'), 'tab': d.get('key'), 'line': d.get('id')}.get(kind, d.get('fid'))

    def say_group(self):
        n = self.group_size()
        if n > 1:
            self.hover.config(text=f'{n} picked - drag one to move them all, Ctrl+C to copy, Delete to remove '
                                   '(PCB labels are hidden). Shift-click adds or takes one away.')

    def select(self, t):
        self.sel = self.sel_key(t) if t else None
        self.shape_sel, self.multi = [], []
        self.draw(); self.show_selected(); self.show_shapes()
        if self.sel:
            self.reveal(self.sel_home, self.sel_boxes[self.sel_home])

    def reveal(self, section, widget):
        """Bring a section of the left panel into view, if the part that matters isn't."""
        f = self.sections[section][0]
        cv = self.left.master
        try:
            tab = next(t for t, keys in self.TABS.items() if section in keys)
            if tab != self.tab or section in self.collapsed:
                self.collapsed.discard(section)
                self.show_tab(tab)
            cv.update_idletasks()
            total = max(1, self.left.winfo_height())
            top, bot = cv.yview()
            total = max(1, self.left.winfo_height())
            top, bot = cv.yview()
            y0 = widget.winfo_rooty() - self.left.winfo_rooty()
            y1 = y0 + max(60, widget.winfo_height())
            if y0 / total < top or y1 / total > bot:
                fits = y1 - f.winfo_y() + 20 < cv.winfo_height()       # show the whole section if it fits, else just the thing
                cv.yview_moveto(max(0.0, ((f.winfo_y() - 10) if fits else (y0 - 40)) / total))
            self._keep_y = None
        except tk.TclError:
            pass

    def selected_target(self):
        if not self.sel or not getattr(self, 'targets', None):
            return None
        return next((t for t in self.targets if self.sel_key(t) == self.sel), None)

    def show_selected(self):
        boxes = getattr(self, 'sel_boxes', None)
        if not boxes or 'lines' not in boxes:
            return
        cv = self.left.master                        # rebuilding these mustn't move the panel under your hand
        self._keep_y = cv.canvasy(0)
        self.after(150, lambda: setattr(self, '_keep_y', None))
        t = self.selected_target()
        if not t:
            self.sel = None
        # a label and its box live under Labels; your own text and pictures under theirs; the title, tabs and boxes under made artwork
        home = None
        if t:
            _, kind, d = t
            home = ('lines' if kind == 'line' else 'extras' if kind == 'image' else
                    'labels' if kind in ('label', 'text') or (kind == 'tab' and d['kind'] == 'textbox') else
                    'title' if kind == 'art' else
                    'pots' if d['kind'] == 'group' and d.get('of') == 'pot' else 'shapes')
        self.sel_home = home
        if hasattr(self, 'w_mark_note'):
            on_mark = bool(t and t[1] == 'tab' and t[2].get('kind') == 'mark')
            self.w_mark_note.config(text=f"Changing the shape round {t[2].get('ref')}." if on_mark else
                                    'For the next shape you add.', style='Head.TLabel' if on_mark else 'Dim.TLabel')
        hints = {'labels': 'Click a label or one of your texts in the preview, or the box round one, to change it here.',
                 'extras': 'Click a picture in the preview to change it here.',
                 'lines': '',
                 'title': 'Click the title or the maker name in the preview to change it here.',
                 'pots': 'Click the box round the pots in the preview to change it here.',
                 'shapes': 'Click a shape in the preview to change it here.'}
        for k, b in boxes.items():
            for w in b.winfo_children():
                w.destroy()
            if k in self.sel_subs:                    # these only appear while something of theirs is selected
                for w in (self.sel_subs[k], b):
                    if k == home and not w.winfo_manager():
                        w.pack(fill='x', pady=(10, 2) if w is self.sel_subs[k] else 0)
                    elif k != home and w.winfo_manager():
                        w.pack_forget()
            elif k != home:
                ttk.Label(b, text=hints[k], style='Dim.TLabel', wraplength=440, justify='left').pack(anchor='w')
        if not t:
            return
        box = boxes[home]
        def entry(row, value, apply, width=7):
            var = tk.StringVar(value=value)
            e = ttk.Entry(row, textvariable=var, width=width); e.pack(side='left', padx=(0, 4))
            done = lambda _=None: apply(var.get())
            e.bind('<Return>', done); e.bind('<FocusOut>', done)
            return e
        def num(v, lo, hi):
            try:
                x = float(str(v).replace('mm', '').strip())
            except ValueError:
                return None
            return max(lo, min(hi, x))
        head = ttk.Label(box, text='', style='Head.TLabel'); head.pack(anchor='w', pady=(0, 2))
        form = self.form(box)
        fld = lambda label, tip=None: self.field(form, label, tip)
        if kind == 'line':
            o = self.own_line(d['id'])
            length = math.hypot(d['x2'] - d['x1'], d['y2'] - d['y1'])
            head.config(text='Line')
            def change(key, x):
                if o is not None and x is not None and x != o.get(key):
                    o[key] = x; self.persist_ui(); self.update_preview()
            if o is not None:                          # Thickness above shows this line's; changing it changes the line
                self._line_sync, was = True, self.loading
                self.loading = True
                self.vars['line_w'].set(f"{float(o.get('w', 0.5)):g}")
                self.loading, self._line_sync = was, False
            ttk.Label(box, text='Change its thickness with Thickness, above.').pack(anchor='w')
            row = fld('Ends')
            ends = self._sel_ends = tk.StringVar(value=next((k for k, x in LINE_ENDS.items() if x == d.get('arrow', 'none')), 'Plain'))
            cb = ttk.Combobox(row, textvariable=ends, values=list(LINE_ENDS), width=24, state='readonly'); cb.pack(side='left')
            cb.bind('<<ComboboxSelected>>', lambda e: change('arrow', LINE_ENDS[ends.get()]))
            row = fld('Length', 'Type a length to make the line exactly that long. Its first end stays where it is.')
            def setlen(v):
                x = num(v, 0.2, 1000)
                if o is not None and x and abs(x - length) > 0.005 and length > 1e-6:
                    o['x2'] = round(o['x1'] + (o['x2'] - o['x1']) * x / length, 3)
                    o['y2'] = round(o['y1'] + (o['y2'] - o['y1']) * x / length, 3)
                    self.persist_ui(); self.update_preview()
            entry(row, f"{length:.2f}".rstrip('0').rstrip('.'), setlen); ttk.Label(row, text='mm').pack(side='left')
            ttk.Label(box, text='Drag the line to move it; drag one of its ends to re-aim it.', style='Dim.TLabel').pack(anchor='w', pady=(4, 0))
            ttk.Button(box, text='Delete line', command=lambda: self.line_delete(d['id'])).pack(anchor='w', pady=(6, 0))
        elif kind == 'image':
            o = self.own_image(d['id'])
            head.config(text=f"Picture: {o['file'] if o else ''}")
            row = fld('Width')
            def setw(v):
                x = num(v, 1, 500)
                if o and x and abs(x - o['w']) > 1e-6:
                    o['w'] = round(x, 2); self.persist_ui(); self.update_preview()
            entry(row, f"{d['w']:g}", setw); ttk.Label(row, text='mm  (the height follows)').pack(side='left')
            row = fld('Turn')
            def setr(v):
                x = num(v, -360, 360)
                if o is not None and x is not None and abs(x - float(o.get('rot', 0))) > 1e-6:
                    o['rot'] = round(x % 360, 2); self.persist_ui(); self.update_preview()
            entry(row, f"{float(d.get('rot', 0)):g}", setr, width=5); ttk.Label(row, text='degrees').pack(side='left')
            ttk.Button(row, text='↺ 90', width=5, command=lambda: setr(str(float(o.get('rot', 0)) - 90))).pack(side='left', padx=(8, 4))
            ttk.Button(row, text='↻ 90', width=5, command=lambda: setr(str(float(o.get('rot', 0)) + 90))).pack(side='left')
            inv = self._sel_inv = tk.BooleanVar(value=bool(d.get('invert')))     # kept, or Tk forgets it
            ttk.Checkbutton(fld('Print'), text='The light parts instead of the dark', variable=inv,
                            command=lambda: self.image_invert(d['id'])).pack(side='left')
            ttk.Button(box, text='Delete picture', command=lambda: (self.image_delete(d['id']), self.select(None))).pack(anchor='w', pady=(6, 0))
        elif kind == 'text':
            o = self.own_text(d['fid'])
            head.config(text='Your text')
            row = fld('Text')
            def sett(v):
                if o and v.strip() and v.strip() != o['text']:
                    o['text'] = v.strip(); self.persist_ui(); self.update_preview()
            entry(row, o['text'] if o else '', sett, width=27)
            row = fld('Size')
            def sets(v):
                x = num(v, 0.8, 30)
                if o and x and abs(x - float(o.get('size') or 0)) > 1e-6:
                    o['size'] = round(x, 2); self.persist_ui(); self.update_preview()
            entry(row, f"{float(d.get('h') or (o or {}).get('size') or 0):g}", sets); ttk.Label(row, text='mm').pack(side='left')
            self.box_choice(fld('Box'), o.get('box') if o else None, lambda v: (o.__setitem__('box', v) if v else o.pop('box', None),
                                                                         self.persist_ui(), self.update_preview()))
            row = fld('Direction')
            xdir = self._sel_xdir = tk.StringVar(value=next((k for k, x in TITLE_DIRS.items() if x == (o or {}).get('dir')), 'Across'))
            cbx = ttk.Combobox(row, textvariable=xdir, values=list(TITLE_DIRS), width=24, state='readonly'); cbx.pack(side='left')
            def setxdir(_=None):
                if o is None:
                    return
                dv = TITLE_DIRS[xdir.get()]
                if dv == 'off':
                    o.pop('dir', None)
                else:
                    if o.get('align') in ('left', 'right'):     # a line of a block: from now on held by its middle
                        L_ = next((L for L in self.pv.get('labels', []) if L.get('fid') == d['fid']), None)
                        if L_ is not None:
                            o['x'] = L_['x']
                        o.pop('align', None)
                    o['dir'] = dv
                self.persist_ui(); self.update_preview()
            cbx.bind('<<ComboboxSelected>>', setxdir)
            if (o or {}).get('dir') == 'stacked':
                ttk.Label(box, text='Stacked: each letter is a separate text in KiCad. Change it here, not in KiCad.',
                          style='Dim.TLabel', wraplength=440, justify='left').pack(anchor='w', pady=(4, 0))
            ttk.Button(box, text='Delete text', command=lambda: (self.text_delete(d['fid']), self.select(None))).pack(anchor='w', pady=(6, 0))
        elif kind == 'label':
            head.config(text=f"Label: {d.get('ref', '')}")
            fid = d['fid']
            if not fid.startswith('tabword:'):
                row = fld('Text')
                def setl(v):
                    if v.strip() and v != d.get('text'):
                        self.ui['label_edits'].setdefault(fid, {})['text'] = v; self.persist_ui(); self.update_preview()
                entry(row, d.get('text', ''), setl, width=27)
            if not fid.startswith('tabword:'):
                def setbox(v, fid=fid):
                    e = self.ui['label_edits'].setdefault(fid, {})
                    if v:
                        e['box'] = v
                    else:
                        e.pop('box', None)
                    self.persist_ui(); self.update_preview()
                self.box_choice(fld('Box'), self.ui['label_edits'].get(fid, {}).get('box'), setbox)
            row = ttk.Frame(box); row.pack(fill='x', pady=(6, 0))
            ttk.Button(row, text='Put back where it was', command=lambda: self.label_reset(fid)).pack(side='left')
            if not fid.startswith('tabword:'):
                ttk.Button(row, text='Hide', command=lambda: (self.label_hide(fid), self.select(None))).pack(side='left', padx=6)
                ttk.Button(row, text='Edit labels…', command=lambda: (self.edit_labels(), self.editor.focus_row(fid))).pack(side='left')
        elif kind == 'art' and str(d['key']).startswith('title:'):
            o = self.own_title(d['key'])
            head.config(text='Copy of the title')
            row = fld('Size')
            def setts(v):
                x = num(v, 1.5, 60)
                if o is not None and x is not None and x != o.get('size'):
                    o['size'] = x; self.persist_ui(); self.update_preview()
            entry(row, f"{float(d.get('h', 5)):g}", setts); ttk.Label(row, text='mm').pack(side='left')
            row = fld('Direction')
            tdir = self._sel_tdir = tk.StringVar(value=next((k for k, x in TITLE_DIRS.items() if x == d.get('vert')), 'Across'))
            cb = ttk.Combobox(row, textvariable=tdir, values=list(TITLE_DIRS), width=24, state='readonly'); cb.pack(side='left')
            def setdir(_=None):
                if o is not None:
                    o['dir'] = TITLE_DIRS[tdir.get()]; o['mirror'] = bool(tmir.get()); self.persist_ui(); self.update_preview()
            cb.bind('<<ComboboxSelected>>', setdir)
            tmir = self._sel_tmir = tk.BooleanVar(value=bool(d.get('mirror')))
            ttk.Checkbutton(fld('Mirror'), text='Mirror image', variable=tmir, command=setdir).pack(side='left')
            ttk.Label(box, text='It says what the title says. Drag it to move it; drag a corner to resize it.',
                      style='Dim.TLabel', wraplength=440, justify='left').pack(anchor='w', pady=(4, 0))
            ttk.Button(box, text='Delete this copy', command=lambda: self.title_delete(d['key'])).pack(anchor='w', pady=(6, 0))
        elif kind == 'art':
            head.config(text='Title' if d['key'] == 'title' else 'Maker name')
            ttk.Label(box, text=('Its text and size are just above. Or drag a corner of it in the preview to resize it.'
                                 if d['key'] == 'title' else 'Its text is just above.'),
                      style='Dim.TLabel', wraplength=440, justify='left').pack(anchor='w')
            b = ttk.Button(box, text='Put it back in its automatic place',
                           command=lambda: (self.ui['art_pos'].pop(d['key'], None), self.persist_ui(), self.update_preview()))
            b.pack(anchor='w', pady=(6, 0))
            if not d.get('pinned'):
                b.state(['disabled'])
        elif kind == 'tab' and d['kind'] == 'mark':
            o = self.own_mark(d['key'])
            head.config(text=f"Shape round {d.get('ref', 'a hole')}")
            if o is not None:
                self.remember_mark(o)
            ttk.Label(box, text='Change it with the Shape settings above: shape, filled, gap, line thickness and corners.',
                      wraplength=440, justify='left').pack(anchor='w')
            ttk.Label(box, text='Drag an edge in the preview to make it bigger or smaller. A box keeps its sides even (hold Shift to move '
                                'just one); pull its top or bottom over the label and a filled box cuts the label out.', style='Dim.TLabel', wraplength=440, justify='left').pack(anchor='w', pady=(4, 0))
            row = ttk.Frame(box); row.pack(anchor='w', pady=(6, 0))
            ttk.Button(row, text='Back to its own size', command=lambda: (self.ui['label_edits'].pop(d['key'], None), self.persist_ui(),
                                                                      self.update_preview())).pack(side='left')
            ttk.Button(row, text='Delete shape', command=lambda: self.mark_delete(d['key'])).pack(side='left', padx=6)
        elif kind == 'tab':
            head.config(text={'edge': 'Horizontal jack tab: ', 'output': 'Vertical output box: ', 'textbox': 'Box round ',
                              'group': 'Box round '}.get(d['kind'], '') + d.get('ref', ''))
            g = self.box_sides_now(d['key']) if d['kind'] in ('group', 'output') else self.ui['label_edits'].get(d['key'], {})
            group = d['kind'] == 'group'
            if d['kind'] == 'output' and d.get('hole'):
                # from the centre of the hole to each edge: easy to make even, and to match between boxes
                dist = self.output_dists(d)
                b = d['box']
                ttk.Label(fld('Box size'), text=f"{b[2] - b[0]:.2f} × {b[3] - b[1]:.2f} mm").pack(side='left')
                ttk.Label(fld('From the centre'), text='of the hole to each edge:', style='Dim.TLabel').pack(side='left')
                even = tk.BooleanVar(value=bool(self.cfg.get('even_outputs', False)))
                for edge in 'ltrb':
                    row = fld({'l': '   Left edge', 't': '   Top edge', 'r': '   Right edge', 'b': '   Bottom edge'}[edge])
                    def setd(v, edge=edge):
                        x = num(v, 0, 80)
                        if x is None or abs(x - self.output_dists(d)[edge]) < 1e-3:
                            return
                        self.set_output_dists(d, {k: x for k in 'ltrb'} if even.get() else {edge: x})
                    entry(row, f"{dist[edge]:.2f}", setd); ttk.Label(row, text='mm').pack(side='left')
                def set_even():
                    self.cfg['even_outputs'] = even.get(); self.save_cfg()
                    if even.get():                     # square it up now: every side as far out as the furthest side
                        dd = self.output_dists(d)      # that isn't reaching up (or down) for the label
                        x = round(max(dd['l'], dd['r'], min(dd['t'], dd['b'])), 2)
                        self.set_output_dists(d, {k: x for k in 'ltrb'})
                cb_ = ttk.Checkbutton(box, text='Same on all sides (a square, centred on the hole)', variable=even, command=set_even)
                cb_.pack(anchor='w', pady=(4, 0))
                if even.get() and max(dist.values()) - min(dist.values()) > 0.05:
                    ttk.Label(box, text="It can't be square at this size: one side would cut through the label, so the label "
                                        "stays in the box. Make the box smaller (the label is then printed outside it) or "
                                        "bigger (the label goes in it).", style='Dim.TLabel', wraplength=440,
                              justify='left').pack(anchor='w', pady=(2, 0))
                Tip(cb_, 'On: a size you type sets all four sides, and dragging any edge moves all four, so the box stays '
                         'square and centred on its hole. If the box then no longer reaches the label, the label is printed '
                         'above it.')
            for edge in ('' if d['kind'] == 'output' and d.get('hole') else 'ltb' if group else d['edges']):
                row = fld('Bigger on ' + ('both sides' if group and edge == 'l' else
                                          'the ' + {'l': 'left', 'r': 'right', 't': 'top', 'b': 'bottom'}[edge]))
                def setg(v, edge=edge):
                    x = num(v, -1.2 if group else 0, 50)
                    if x is None:
                        return
                    gg = self.ui['label_edits'].setdefault(d['key'], {})
                    if d['kind'] in ('group', 'output') and not any(k in gg for k in self.SIDES):
                        gg.update(self.box_sides_now(d['key']))
                    if abs(x - gg.get(edge, 0.0)) > 1e-6:
                        for k in ('lr' if group and edge == 'l' else edge):
                            if x != 0:
                                gg[k] = round(x, 2)
                            else:
                                gg.pop(k, None)
                        if not gg:
                            self.ui['label_edits'].pop(d['key'], None)
                        self.sync_boxes(d['key'])
                        self.persist_ui(); self.update_preview()
                entry(row, f"{g.get(edge, 0.0):g}", setg); ttk.Label(row, text='mm').pack(side='left')
            ttk.Label(box, text='Or drag an edge of it in the preview: it snaps to the edges of the other tabs and boxes'
                               + (', and to key labels and hole edges - stretch a bar over two keys. Drag the middle of the box '
                                  'to move it with everything in it; drag a text inside it to move just that text. Its top and bottom move together, and so '
                                  'do the ends of a bar with several labels in it when you nudge them (up to 6 mm). Pull an end further, or past '
                                  'another label, and only that end moves. Shift always moves just one edge.' if d['kind'] == 'textbox' else
                                  '. Pull a side and the other side follows, so the box stays centred on the controls.' if group else '.'),
                      style='Dim.TLabel', wraplength=390, justify='left').pack(anchor='w', pady=(4, 0))
            if d['kind'] in ('group', 'output'):
                lv = tk.BooleanVar(value=bool(self.cfg.get('link_boxes', True)))
                def link(lv=lv):
                    self.cfg['link_boxes'] = lv.get(); self.save_cfg()
                    if lv.get():                       # ticked again: all the others take this one's size
                        E = self.ui['label_edits']
                        E.setdefault(d['key'], {}).update(self.box_sides_now(d['key']))
                        if not E[d['key']]:
                            E.pop(d['key'])
                        self.sync_boxes(d['key']); self.persist_ui(); self.update_preview()
                kind_ = 'outputs' if d['kind'] == 'output' else \
                    'boxes round ' + {'pot': 'pots', 'button': 'buttons', 'jack': 'jacks'}.get(d.get('of'), 'controls')
                cb = ttk.Checkbutton(box, text=f'Keep all {kind_} the same size', variable=lv, command=link)
                cb.pack(anchor='w', pady=(6, 0))
                Tip(cb, 'When on, a change to one box (here or by dragging an edge) changes all boxes of this kind the same '
                        'way, also boxes you add or copy later, so the gaps round the controls and their labels are the same '
                        'in every box. Off: a change is for this box only.')
            def own_size():
                self.ui['label_edits'].pop(d['key'], None)
                self.sync_boxes(d['key'])
                self.persist_ui(); self.update_preview()
            ttk.Button(box, text='Back to its own size', command=own_size).pack(anchor='w', pady=(6, 0))

    # ------------------------------------------------------------------ holes, rectangles and slots you add
    def hole_dia(self):
        import re
        m = re.match(r'\s*(\d+(?:[.,]\d+)?)', self.hole_size.get())
        if not m or not 0.3 <= float(m.group(1).replace(',', '.')) <= 200:
            raise ValueError('Hole size: pick one from the list, or type a size in mm (e.g. 4.5)')
        return float(m.group(1).replace(',', '.'))

    OWN_SIZE = 'Your own size…'

    def hole_list(self):
        """The sizes in the list: your own (the ones you've typed before) first, then the usual ones."""
        mine = [f"{d:g}  ·  your size" for d in self.cfg.get('hole_sizes', [])]
        self.w_hole_size['values'] = mine + list(HOLE_SIZES) + [self.OWN_SIZE]

    def hole_size_picked(self):
        if self.hole_size.get() == self.OWN_SIZE:      # an empty box to type into
            self.hole_size.set('')
            self.w_hole_size.focus_set(); self.w_hole_size.icursor('end')
            self.hover.config(text='Type the hole size in mm (e.g. 4.5) and press Enter.')

    def keep_hole_size(self):
        """A size you typed that isn't in the list goes into it, so it's there next time."""
        try:
            d = round(self.hole_dia(), 3)
        except ValueError:
            return
        if any(abs(float(h.split()[0]) - d) < 1e-6 for h in HOLE_SIZES):
            return
        mine = [x for x in self.cfg.get('hole_sizes', []) if abs(x - d) > 1e-6]
        self.cfg['hole_sizes'] = ([d] + mine)[:6]
        self.save_cfg()
        self.hole_list()

    def hole_size_changed(self):
        """Hole size picked or typed: with one hole you added selected, it changes to that size."""
        if getattr(self, '_hole_sync', False) or len(getattr(self, 'shape_sel', [])) != 1:
            return
        o = next((o for o in self.ui.get('shapes', []) if o['id'] == self.shape_sel[0] and o['kind'] == 'hole'), None)
        try:
            d = self.hole_dia()
        except ValueError:
            return                                     # half-typed
        if o is not None and abs(d - o['d']) > 1e-6:
            o['d'] = d
            self.persist_ui(); self.settings_changed()     # a moment after the typing stops, not on every key

    def start_add(self, kind):
        if not self.pv or 'message' in self.pv:
            return
        if kind == 'hole':
            try:
                self.hole_dia()
            except ValueError as e:
                messagebox.showinfo('Panel Generator', str(e)); return
        self.end_measure()
        self.adding = kind
        self.canvas.config(cursor='crosshair')
        self.hover.config(text=f'Click on the panel where the middle of the {SHAPE_NAMES[kind]} goes. Esc to cancel.')

    def add_shape_at(self, kind, x, y, free=False):
        import uuid
        if kind == 'hole':
            try:
                d = self.hole_dia()
            except ValueError as e:
                messagebox.showinfo('Panel Generator', str(e)); return
            new, w, h = dict(d=d), d, d
        else:
            w, h = self.last_size[kind]
            new = dict(w=w, h=h)
        dx, dy, _, _ = self.snap(((x - w / 2, y - h / 2, x + w / 2, y + h / 2), 'newshape', None), 0, 0, free=free)
        new.update(id=uuid.uuid4().hex[:8], kind=kind, x=round(x + dx, 3), y=round(y + dy, 3))
        self.ui.setdefault('shapes', []).append(new)
        self.shape_sel, self.sel = [new['id']], None
        self.persist_ui(); self.update_preview()
        self.show_shapes(reveal=True)

    def own_shapes(self):
        return [o for o in self.ui.get('shapes', []) if o['id'] in self.shape_sel]

    def shapes_delete(self):
        if not self.shape_sel:
            return
        self.ui['shapes'] = [o for o in self.ui.get('shapes', []) if o['id'] not in self.shape_sel]
        self.shape_sel = []
        self.persist_ui(); self.update_preview()

    def shapes_duplicate(self):
        """Copy the selected holes, keeping their sizes and spacing: the copy goes alongside, selected, ready to drag."""
        sel = self.own_shapes()
        if not sel or not self.pv or 'message' in self.pv:
            return
        import uuid
        boxes = {a['id']: a['box'] for a in self.pv.get('added', [])}
        bs = [boxes[o['id']] for o in sel if o['id'] in boxes]
        if not bs:
            return
        x1, y1, x2, y2 = min(b[0] for b in bs), min(b[1] for b in bs), max(b[2] for b in bs), max(b[3] for b in bs)
        px1, py1, px2, py2 = self.pv['panel_box']
        cxs, cys = sorted(o['x'] for o in sel), sorted(o['y'] for o in sel)
        # carry the pattern on: two holes in a row are copied one more step along the row
        row = len(sel) > 1 and cys[-1] - cys[0] < 0.01
        col = len(sel) > 1 and cxs[-1] - cxs[0] < 0.01
        gap = 4.0
        if row:
            step = (cxs[-1] - cxs[0]) / (len(sel) - 1)
            dx, dy = cxs[-1] - cxs[0] + step, 0.0
        elif col:
            step = (cys[-1] - cys[0]) / (len(sel) - 1)
            dx, dy = 0.0, cys[-1] - cys[0] + step
        else:
            dx, dy = x2 - x1 + gap, 0.0
        if x2 + dx > px2 - 1 and not col:               # no room to the right: go underneath instead
            dx, dy = 0.0, y2 - y1 + gap
        if y2 + dy > py2 - 1:
            dx, dy = (-(x2 - x1 + gap), 0.0) if x1 - (x2 - x1 + gap) > px1 else (gap, gap)
        new = [dict(o, id=uuid.uuid4().hex[:8], x=round(o['x'] + dx, 3), y=round(o['y'] + dy, 3)) for o in sel]
        self.ui['shapes'] += new
        self.shape_sel = [o['id'] for o in new]
        self.persist_ui(); self.update_preview()
        self.hover.config(text='Copied - drag the copy where it goes; it snaps into line with the other holes.')

    def shapes_line_up(self, axis):
        sel = self.own_shapes()
        if len(sel) < 2:
            return
        first = min(sel, key=lambda o: (o['x'], o['y']) if axis == 'y' else (o['y'], o['x']))
        for o in sel:
            o[axis] = first[axis]
        self.persist_ui(); self.update_preview()

    def shapes_spacing(self):
        """(axis, spacing or None): the way the selected holes run, and their centre-to-centre spacing if it's even."""
        sel = self.own_shapes()
        if len(sel) < 2:
            return None, None
        axis = 'x' if max(o['x'] for o in sel) - min(o['x'] for o in sel) >= max(o['y'] for o in sel) - min(o['y'] for o in sel) else 'y'
        v = sorted(o[axis] for o in sel)
        steps = [b - a for a, b in zip(v, v[1:])]
        return axis, (steps[0] if max(steps) - min(steps) < 0.006 else None)

    def shapes_set_spacing(self, pitch):
        axis, _ = self.shapes_spacing()
        if axis is None:
            return
        sel = sorted(self.own_shapes(), key=lambda o: o[axis])
        for n, o in enumerate(sel):
            o[axis] = round(sel[0][axis] + n * pitch, 3)
        self.persist_ui(); self.update_preview()

    def show_shapes(self, reveal=False):
        box = getattr(self, 'hole_box', None)
        if box is None:
            return
        for w in box.winfo_children():
            w.destroy()
        added = {a['id']: a for a in (self.pv or {}).get('added', [])} if self.pv and 'message' not in self.pv else {}
        self.shape_sel = [i for i in self.shape_sel if i in added]
        sel = self.own_shapes()
        if not sel:
            n = len(added)
            ttk.Label(box, text=(f"{n} added. Click one in the preview to change it." if n else 'None added yet.'),
                      style='Dim.TLabel', wraplength=390, justify='left').pack(anchor='w')
            return
        px1, py1 = self.pv['panel_box'][:2]
        def entry(form, label, value, apply, note=None, tip=None):
            cell = self.field(form, label, tip)
            var = tk.StringVar(value=value)
            e = ttk.Entry(cell, textvariable=var, width=7); e.pack(side='left')
            def done(_=None):
                try:
                    x = float(var.get().replace('mm', '').replace(',', '.').strip())
                except ValueError:
                    return
                apply(x)
            e.bind('<Return>', done); e.bind('<FocusOut>', done)
            ttk.Label(cell, text='mm').pack(side='left', padx=(4, 0))
            if note:
                ttk.Label(cell, text=note, style='Dim.TLabel').pack(side='left', padx=(10, 0))
            return cell
        def change(o, key, x, lo=0.3, hi=500):
            x = round(max(lo, min(hi, x)), 3)
            if abs(x - float(o.get(key, 0) or 0)) > 1e-6:
                o[key] = x
                if o['kind'] != 'hole':
                    self.last_size[o['kind']] = (o['w'], o['h'])
                self.persist_ui(); self.update_preview()
        nice = lambda x: f"{x:.2f}".rstrip('0').rstrip('.')
        if len(sel) == 1:
            o = sel[0]
            ttk.Label(box, text=added[o['id']]['ref'], style='Head.TLabel').pack(anchor='w', pady=(0, 2))
            f = self.form(box)
            tip = 'Measured from the edge of the panel to the middle of it.'
            entry(f, 'From the left edge', nice(o['x'] - px1), lambda x: change(o, 'x', x + px1, -1e4, 1e4), 'to its middle', tip)
            entry(f, 'From the top edge', nice(o['y'] - py1), lambda x: change(o, 'y', x + py1, -1e4, 1e4), 'to its middle', tip)
            if o['kind'] == 'hole':
                self._hole_sync = True                 # Hole size above shows this hole's size; picking one changes it
                self.hole_size.set(next((h for h in HOLE_SIZES if abs(float(h.split()[0]) - o['d']) < 1e-6), f"{o['d']:g}"))
                self._hole_sync = False
                ttk.Label(f, text='Change its size with Hole size, above.').grid(row=f._rows, column=0, columnspan=2,
                                                                                  sticky='w', pady=3)
                f._rows += 1
            elif o['kind'] == 'rect':
                entry(f, 'Width', f"{o['w']:g}", lambda x: change(o, 'w', x))
                entry(f, 'Height', f"{o['h']:g}", lambda x: change(o, 'h', x))
                entry(f, 'Corner radius', f"{float(o.get('r', 0) or 0):g}", lambda x: change(o, 'r', x, 0, 100), '0 = square')
            else:
                entry(f, 'Length', f"{max(o['w'], o['h']):g}", lambda x: change(o, 'w' if o['w'] >= o['h'] else 'h', x), 'end to end')
                entry(f, 'Width', f"{min(o['w'], o['h']):g}", lambda x: change(o, 'h' if o['w'] >= o['h'] else 'w', x))
                def turn():
                    o['w'], o['h'] = o['h'], o['w']
                    self.last_size['slot'] = (o['w'], o['h'])
                    self.persist_ui(); self.update_preview()
                ttk.Button(self.field(f, 'Direction'), text='Turn 90°', command=turn).pack(side='left')
        else:
            ttk.Label(box, text=f'{len(sel)} selected', style='Head.TLabel').pack(anchor='w', pady=(0, 2))
            f = self.form(box)
            row = self.field(f, 'Line up')
            b = ttk.Button(row, text='In a row', command=lambda: self.shapes_line_up('y')); b.pack(side='left')
            Tip(b, 'Puts them all at the same height as the one furthest left.')
            b = ttk.Button(row, text='In a column', command=lambda: self.shapes_line_up('x')); b.pack(side='left', padx=6)
            Tip(b, 'Puts them all under the top one.')
            axis, pitch = self.shapes_spacing()
            entry(f, 'Spacing', '' if pitch is None else nice(pitch), lambda x: self.shapes_set_spacing(max(0.0, min(500.0, x))),
                  'middle to middle, ' + ('across' if axis == 'x' else 'down'),
                  'Empty = they are not evenly spaced. Type a spacing and the first one stays where it is.')
        f = self.form(box)
        row = self.field(f, 'This' if len(sel) == 1 else 'These')
        b = ttk.Button(row, text='Copy', command=self.shapes_duplicate); b.pack(side='left')
        Tip(b, 'Makes a copy alongside with the same sizes and spacing (Ctrl+D). Holes in a row are carried on along the row. '
               'Then drag the copy where it goes.')
        ttk.Button(row, text='Delete', command=self.shapes_delete).pack(side='left', padx=6)
        if reveal:
            self.reveal('holes', box)

    # ------------------------------------------------------------------ moving the view, and the ruler
    def pan_press(self, e):
        self.canvas.focus_set()
        self.pan = (e.x, e.y, False)

    def pan_motion(self, e):
        if not self.pan or not getattr(self, 'cur_view', None):
            return
        x0, y0, moved = self.pan
        if not moved and abs(e.x - x0) + abs(e.y - y0) < 4:
            return
        sc, ox, oy = self.cur_view
        self.view = (sc, ox + e.x - x0, oy + e.y - y0)
        self.pan = (e.x, e.y, True)
        self.canvas.config(cursor='fleur')
        self.draw()

    def pan_release(self, e):
        moved = self.pan and self.pan[2]
        self.pan = None
        self.canvas.config(cursor='crosshair' if (self.measuring or self.adding) else '')
        if not moved:
            if self.adding or self.measuring:
                self.escape()
            else:
                self.context_menu(e)

    def escape(self, _=None):
        if self.adding:
            self.adding, self.line_from = False, None
            self.canvas.delete('dragbox')
            self.canvas.config(cursor='')
            self.hover.config(text='Hover over a cutout to see what it is.')
        elif self.measuring:
            self.end_measure()
        elif self.shape_sel or self.sel or self.multi:
            self.select(None)
        elif self.measure:
            self.end_measure()

    def toggle_measure(self):
        if self.measuring or self.measure:
            return self.end_measure()
        self.start_measure()

    def start_measure(self):
        if not self.pv or 'message' in self.pv:
            return
        self.adding = False
        self.measuring, self.measure, self.len_buf = True, [], ''
        self.w_measure.config(text='Cancel')
        self.canvas.config(cursor='crosshair')
        self.draw()
        self.hover.config(text='Ruler: click where to measure from, then where to (or type a length). Hold Ctrl to keep it straight.')

    def set_ruler(self, p):
        """The second point is down: the ruler stays on the panel as a guide. Its ends and its middle are snap points for
        anything you drag, add or paste, until you clear it."""
        self.measure = [self.measure[0], (round(p[0], 4), round(p[1], 4))]
        self.measure_own = [self.ruler_owner(self.measure[0]), self.ruler_owner(self.measure[1])]
        self.measuring, self.len_buf = False, ''
        self.w_measure.config(text='Clear ruler')
        self.canvas.config(cursor='')
        self.draw()

    def ruler_points(self):
        """Where things snap to on a ruler that's been set: both ends and the middle."""
        if self.measuring or len(self.measure) != 2:
            return []
        (ax, ay), (bx, by) = self.measure
        return [(ax, ay), (bx, by), ((ax + bx) / 2, (ay + by) / 2)]

    @staticmethod
    def ruler_movable(t):
        """Things the ruler can move to an exact distance: labels, your texts, pictures, lines, title and art copies,
        holes you added, and boxes round text."""
        return t[1] in ('label', 'text', 'image', 'art', 'line', 'shape') or (t[1] == 'tab' and t[2].get('kind') == 'textbox')

    def ruler_key_of(self, t):
        return ('shape', t[2]['id']) if t[1] == 'shape' else self.sel_key(t)

    def ruler_owner(self, p):
        """The movable thing a ruler end sits on (on an edge of its box, or its middle), or None."""
        eps = 0.02
        x, y = p
        for t in reversed(getattr(self, 'targets', [])):
            if not self.ruler_movable(t):
                continue
            b = t[0]
            if t[1] == 'line':                         # a line: on the line itself
                d = t[2]
                ax, ay, bx, by = d['x1'], d['y1'], d['x2'], d['y2']
                L2 = (bx - ax) ** 2 + (by - ay) ** 2
                u = max(0.0, min(1.0, ((x - ax) * (bx - ax) + (y - ay) * (by - ay)) / L2)) if L2 > 1e-9 else 0.0
                if math.hypot(x - ax - u * (bx - ax), y - ay - u * (by - ay)) <= float(d.get('w', 0.5)) / 2 + eps:
                    return self.ruler_key_of(t)
                continue
            in_x, in_y = b[0] - eps <= x <= b[2] + eps, b[1] - eps <= y <= b[3] + eps
            on_v = in_y and (abs(x - b[0]) <= eps or abs(x - b[2]) <= eps)
            on_h = in_x and (abs(y - b[1]) <= eps or abs(y - b[3]) <= eps)
            mid = abs(x - (b[0] + b[2]) / 2) <= eps and abs(y - (b[1] + b[3]) / 2) <= eps
            if on_v or on_h or mid:
                return self.ruler_key_of(t)
        # not on an edge, but on the thing itself - the top of the letters of a label, say, which is a little inside
        # its box: that's what you see and aim at. It moves so the point you picked is at the new distance.
        # The letters on screen can reach a little past the label's box (the bottom of UP, say), so allow a small margin.
        pad = max(0.3, 6 / self.cur_view[0]) if getattr(self, 'cur_view', None) else 0.3
        best = None
        for t in reversed(getattr(self, 'targets', [])):
            if self.ruler_movable(t) and t[1] != 'line' and not (t[1] == 'tab'):
                b = t[0]
                if b[0] - pad <= x <= b[2] + pad and b[1] - pad <= y <= b[3] + pad:
                    out = max(b[0] - x, x - b[2], b[1] - y, y - b[3], 0.0)     # 0 inside the box
                    if best is None or out < best[0]:
                        best = (out, t)
        return self.ruler_key_of(best[1]) if best else None

    def ruler_target(self, key):
        if not key:
            return None
        return next((t for t in getattr(self, 'targets', []) if self.ruler_movable(t) and self.ruler_key_of(t) == key), None)

    def ruler_name(self, t):
        _, kind, d = t
        if kind in ('label', 'text'):
            return f"'{d.get('text', '')}'"
        return {'image': 'the picture', 'art': 'the title', 'line': 'the line', 'shape': 'the hole you added',
                'tab': 'the box'}.get(kind, 'it')

    def ruler_length(self, length):
        """A new length for a ruler that's set. If its far end is on something you can move (a label, a text, a hole
        you added...), that thing moves along the ruler to the new distance; else, if its first end is, that moves; else
        only the ruler changes."""
        if len(self.measure) != 2 or length <= 0:
            return
        (ax, ay), (bx, by) = self.measure
        dx, dy = bx - ax, by - ay
        d = (dx * dx + dy * dy) ** 0.5
        ux, uy = (dx / d, dy / d) if d > 1e-6 else (1.0, 0.0)
        step = length - d
        owners = getattr(self, 'measure_own', [None, None])
        tb, ta = self.ruler_target(owners[1]), self.ruler_target(owners[0])
        mover, sign = (tb, 1) if tb else (ta, -1) if ta else (None, 1)
        mx, my = round(ux * step * sign, 4), round(uy * step * sign, 4)
        if mover is None:
            self.measure = [(ax, ay), (round(bx + ux * step, 4), round(by + uy * step, 4))]
            self.draw()
            return
        if sign > 0:
            self.measure = [(ax, ay), (round(bx + mx, 4), round(by + my, 4))]
        else:
            self.measure = [(round(ax + mx, 4), round(ay + my, 4)), (bx, by)]
        self._ruler_said = None
        if mover[1] == 'shape':                        # holes you added move as the selection
            self.shape_sel = [mover[2]['id']]
        self.move_target(mover, mx, my)
        self.hover.config(text=f'Moved {self.ruler_name(mover)} {abs(step):.2f} mm: it is now {length:g} mm away. '
                               'Undo (Ctrl+Z) takes it back.')

    def edit_ruler(self):
        """Click the figure on a ruler: type the length it should be."""
        if len(self.measure) != 2 or not getattr(self, 'cur_view', None):
            return
        c = self.canvas
        c.delete('rulerbox')
        bb = c.bbox('rulerfig')
        if not bb:
            return
        (ax, ay), (bx, by) = self.measure
        var = tk.StringVar(value=f'{math.hypot(bx - ax, by - ay):.2f}')
        ent = tk.Entry(c, textvariable=var, width=8, font=self.f_head, justify='center', relief='solid', bd=1)
        c.create_window(bb[0], (bb[1] + bb[3]) / 2, window=ent, anchor='w', tags='rulerbox')
        owners = getattr(self, 'measure_own', [None, None])
        t = self.ruler_target(owners[1]) or self.ruler_target(owners[0])
        self.hover.config(text='Type the length in mm and press Enter' +
                               (f': {self.ruler_name(t)} moves along the ruler to that distance.' if t else
                                '. Nothing movable is at its ends, so only the ruler changes.') + '  Esc: cancel.')
        done = []
        def close(_=None):
            if not done:
                done.append(1)
                c.delete('rulerbox')
                ent.destroy()
            return 'break'
        def ok(_=None):
            try:
                v = float(var.get().replace(',', '.').replace('mm', '').strip())
            except ValueError:
                v = 0
            close()
            if v > 0:
                self.ruler_length(round(v, 3))
            return 'break'
        ent.bind('<Return>', ok); ent.bind('<KP_Enter>', ok)
        ent.bind('<Escape>', close); ent.bind('<FocusOut>', close)
        ent.focus_set(); ent.select_range(0, 'end'); ent.icursor('end')

    def ruler_key(self, e):
        """Typing a length: after the first point it sets the second that far away (towards the pointer, dead level or
        straight up if it's nearly so); on a ruler that's already set it changes its length."""
        if isinstance(self.focus_get(), (ttk.Entry, tk.Entry, ttk.Combobox)) or (e.state & (0x0004 | (0x0008 if MAC else 0))):
            return
        if e.keysym in ('m', 'M') and not self.adding:
            return self.start_measure()
        picking = self.measuring and len(self.measure) == 1
        if not picking and not (not self.measuring and len(self.measure) == 2):
            return
        buf = getattr(self, 'len_buf', '')
        ch = {'period': '.', 'comma': '.', 'KP_Decimal': '.'}.get(e.keysym, e.char if e.char and e.char in '0123456789.' else '')
        if e.keysym.startswith('KP_') and e.keysym[3:].isdigit():
            ch = e.keysym[3:]
        if ch:
            if ch != '.' or '.' not in buf:
                buf += ch
        elif e.keysym == 'BackSpace':
            buf = buf[:-1]
        elif e.keysym in ('Return', 'KP_Enter') and buf:
            try:
                length = float(buf)
            except ValueError:
                length = 0
            if length > 0 and not picking:             # a ruler that's set: what it measured to moves to fit
                self.len_buf = ''
                return self.ruler_length(length)
            if length > 0 and picking and self.mouse:   # pointing at a text, picture or line you can move: it moves to
                self.len_buf = ''                          # that distance, as if you'd clicked it and typed on the ruler
                p = self.measure_point(E_(self.mouse))     # (where the pointer is, not where the typed length reaches)
                if self.ruler_owner(p):
                    self.set_ruler(p)
                    return self.ruler_length(length)
            if length > 0:
                ax, ay = self.measure[0]
                if picking:
                    sc, ox, oy = self.cur_view
                    mx, my = ((self.mouse[0] - ox) / sc, (self.mouse[1] - oy) / sc) if self.mouse else (ax + 1, ay)
                else:
                    mx, my = self.measure[1]
                dx, dy = mx - ax, my - ay
                d = (dx * dx + dy * dy) ** 0.5
                dx, dy = (dx / d, dy / d) if d > 1e-6 else (1.0, 0.0)
                if picking and abs(dy) < 0.26:           # within 15 degrees of level: dead level
                    dx, dy = (1.0 if dx >= 0 else -1.0), 0.0
                elif picking and abs(dx) < 0.26:
                    dx, dy = 0.0, (1.0 if dy >= 0 else -1.0)
                self.set_ruler((ax + dx * length, ay + dy * length))
            return
        else:
            return
        self.len_buf = buf
        if picking:
            self.draw_measure(self.measure_point(E_(self.mouse)) if self.mouse else None)
        self.hover.config(text=f"Ruler length: {buf or '…'} mm  ·  Enter to set it")

    def end_measure(self):
        if not self.measuring and not self.measure:
            return
        self.measuring, self.measure, self.len_buf = False, [], ''
        self.measure_own = [None, None]
        self.canvas.delete('rulerbox')
        self.w_measure.config(text='Measure')
        self.canvas.config(cursor='')
        self.hover.config(text='Hover over a cutout to see what it is.')
        self.draw()

    def measure_point(self, e):
        """Where the ruler lands. Ctrl (or Shift) keeps the second point dead level with, or straight above, the first."""
        p = self.measure_snap(e)
        if getattr(e, 'state', 0) & STRAIGHT_MASK and len(self.measure) == 1:
            ax, ay = self.measure[0]
            p = (p[0], ay) if abs(p[0] - ax) >= abs(p[1] - ay) else (ax, p[1])
        return p

    def measure_snap(self, e):
        """The middle of a hole, the edge of a hole, a panel edge or corner - else just where the pointer is."""
        x, y = self.to_mm(e)
        if getattr(e, 'state', 0) & ALT_MASK:
            return x, y
        thr = 8 / self.cur_view[0]
        x1, y1, x2, y2 = self.pv['panel_box']
        pts = [(x1, y1), (x2, y1), (x1, y2), (x2, y2)]
        for sh in self.pv.get('shapes', []):
            b = sh['geom'].bounds
            pts.append(((b[0] + b[2]) / 2, (b[1] + b[3]) / 2))
        # labels, texts and other things you can move: the middle of each side and the middle. A ruler that ends on one
        # can then move it to an exact distance.
        boxes = [t[0] for t in getattr(self, 'targets', []) if self.ruler_movable(t) and t[1] != 'line']
        for b in boxes:
            mx_, my_ = (b[0] + b[2]) / 2, (b[1] + b[3]) / 2
            pts += [(mx_, my_), (mx_, b[1]), (mx_, b[3]), (b[0], my_), (b[2], my_)]
        near = min(pts, key=lambda p: (p[0] - x) ** 2 + (p[1] - y) ** 2)
        if (near[0] - x) ** 2 + (near[1] - y) ** 2 <= thr ** 2:
            return near
        try:
            from shapely.geometry import Point, box as sbox
            best = None
            rings = [g.exterior for sh in self.pv.get('shapes', [])
                     for g in (sh['geom'].geoms if hasattr(sh['geom'], 'geoms') else [sh['geom']])]
            rings += [sbox(*b).exterior for b in boxes]
            for ring in rings:
                q = ring.interpolate(ring.project(Point(x, y)))
                d = (q.x - x) ** 2 + (q.y - y) ** 2
                if d <= (thr * 0.75) ** 2 and (best is None or d < best[0]):
                    best = (d, (q.x, q.y))
            if best:
                return best[1]
        except ImportError:
            pass
        for edge in (x1, x2):
            if abs(x - edge) <= thr:
                x = edge
        for edge in (y1, y2):
            if abs(y - edge) <= thr:
                y = edge
        return x, y

    def measure_motion(self, e):
        self.mouse = (e.x, e.y)
        self.head_hover(e)
        if self.adding == 'line' and self.line_from is not None and getattr(self, 'cur_view', None):
            return self.rubber(self.line_from, self.line_point(e, self.line_from))
        if not self.measuring or len(self.measure) != 1 or not getattr(self, 'cur_view', None) or not self.pv or 'message' in self.pv:
            return
        self.draw_measure(self.measure_point(e))

    def draw_measure(self, live=None):
        c = self.canvas
        c.delete('ruler')
        pts = list(self.measure) + ([live] if live and len(self.measure) == 1 else [])
        if not pts or not getattr(self, 'cur_view', None) or not self.pv or 'message' in self.pv:
            return
        fixed = not self.measuring and len(self.measure) == 2
        sc, ox, oy = self.cur_view
        X = lambda v: ox + v * sc
        Y = lambda v: oy + v * sc
        col = '#ff4fd8'
        for px, py in pts:
            c.create_line(X(px) - 6, Y(py), X(px) + 6, Y(py), fill=col, tags='ruler')
            c.create_line(X(px), Y(py) - 6, X(px), Y(py) + 6, fill=col, tags='ruler')
        if len(pts) < 2:
            return
        (ax, ay), (bx, by) = pts
        dx, dy = bx - ax, by - ay
        dist = (dx * dx + dy * dy) ** 0.5
        c.create_line(X(ax), Y(ay), X(bx), Y(by), fill=col, width=2, tags='ruler')
        if fixed and dist > 1e-6:                      # the middle is a snap point too: a tick across the line
            mx, my, nx, ny = (X(ax) + X(bx)) / 2, (Y(ay) + Y(by)) / 2, -dy / dist * 6, dx / dist * 6
            c.create_line(mx - nx, my - ny, mx + nx, my + ny, fill=col, width=2, tags='ruler')
        txt = f'{dist:.2f} mm'
        if abs(dx) > 0.005 and abs(dy) > 0.005:
            txt += f'   ({abs(dx):.2f} across, {abs(dy):.2f} down)'
            c.create_line(X(ax), Y(ay), X(bx), Y(ay), X(bx), Y(by), fill=col, dash=(2, 3), tags='ruler')
        tx, ty = (X(ax) + X(bx)) / 2, (Y(ay) + Y(by)) / 2
        upright = abs(dy) > abs(dx)                    # keep the figure off the line and off what's being measured
        figtags = ('ruler', 'rulerfig') if fixed else 'ruler'
        i = c.create_text(tx + (10 if upright else 0), ty - (0 if upright else 14), text=txt, fill='#ffffff',
                          font=self.f_head, tags=figtags, anchor='w' if upright else 'center')
        r = c.create_rectangle(*[v + o for v, o in zip(c.bbox(i), (-4, -2, 4, 2))], fill='#7a1f6b', outline=col, tags=figtags)
        c.tag_raise(i, r)
        if fixed:
            for it in (i, r):
                c.tag_bind(it, '<Enter>', lambda _: c.config(cursor='xterm'))
                c.tag_bind(it, '<Leave>', lambda _: c.config(cursor=''))
        if getattr(self, 'len_buf', ''):
            return
        if fixed:
            if getattr(self, '_ruler_said', None) != self.measure:      # say it once, not on every redraw
                self._ruler_said = list(self.measure)
                owners = getattr(self, 'measure_own', [None, None])
                t = self.ruler_target(owners[1]) or self.ruler_target(owners[0])
                self.hover.config(text='Ruler: ' + txt + (f'  ·  click the figure to type an exact length: {self.ruler_name(t)} '
                                                          'moves to fit' if t else
                                                          '  ·  it stays as a guide: things snap to its ends and middle. '
                                                          'Click the figure to type a length') +
                                       '. Clear ruler (or M for a new one).')
        else:
            self.hover.config(text='Ruler: ' + txt + '  ·  click to set it, or type a length in mm and press Enter')

    def own_title(self, key):
        return next((o for o in self.ui.get('titles', []) if 'title:' + o['id'] == key), None)

    def title_delete(self, key):
        self.ui['titles'] = [o for o in self.ui.get('titles', []) if 'title:' + o['id'] != key]
        self.ui.get('art_pos', {}).pop(key, None)
        self.sel = None
        self.persist_ui(); self.update_preview()

    # ------------------------------------------------------------------ shapes round holes
    def own_mark(self, key):
        return next((o for o in self.ui.get('marks', []) if 'mark:' + o['id'] == key), None)

    def hole_at(self, x, y):
        """The cutout under a point in the preview, if any."""
        from shapely.geometry import Point
        p = Point(x, y)
        pad = 3 / self.cur_view[0]
        return next((sh for sh in reversed((self.pv or {}).get('shapes', [])) if sh['geom'].buffer(pad).contains(p)), None)

    def start_mark(self):
        if not self.pv or 'message' in self.pv:
            return
        self.end_measure()
        self.adding = 'mark'
        self.canvas.config(cursor='crosshair')
        self.hover.config(text='Click the hole the shape goes round (or right-click any hole). Esc to cancel.')

    def add_mark(self, sh, kind=None, fill=None):
        import uuid
        v = self.vars
        num = lambda k, d: float(v[k].get()) if v[k].get().strip() else d
        try:
            gap, w, r = num('mark_gap', 1.0), num('mark_w', 0.6), num('mark_r', 1.0)
        except ValueError:
            gap, w, r = 1.0, 0.6, 1.0
        new = dict(id=uuid.uuid4().hex[:8], on=sh['anchor'], kind=kind or MARKS.get(v['mark_kind'].get(), 'circle'),
                   fill=bool(v['mark_fill'].get()) if fill is None else fill, gap=max(0.0, gap), w=max(0.15, w), r=max(0.0, r))
        self.ui.setdefault('marks', []).append(new)
        self.shape_sel, self.sel = [], ('tab', 'mark:' + new['id'])
        self.persist_ui(); self.update_preview()
        self.hover.config(text='Shape added with the settings under Shapes - change it there, or drag its edges. '
                               'The next one you add gets the same.')
        self.reveal('shapes', self.sel_boxes['shapes'])

    def mark_vars_changed(self):
        """The Shape settings changed: if a shape is selected, it changes with them."""
        if self.loading or getattr(self, '_mark_sync', False):
            return
        t = self.selected_target() if self.pv else None
        if not (t and t[1] == 'tab' and t[2].get('kind') == 'mark'):
            return
        o = self.own_mark(t[2]['key'])
        if o is None:
            return
        v = self.vars
        o['kind'] = MARKS.get(v['mark_kind'].get(), o.get('kind', 'circle'))
        o['fill'] = bool(v['mark_fill'].get())
        for key, var, lo in (('gap', 'mark_gap', 0.0), ('w', 'mark_w', 0.15), ('r', 'mark_r', 0.0)):
            try:
                o[key] = max(lo, float(v[var].get().replace(',', '.')))
            except ValueError:
                pass                                   # half-typed: keep what it was
        self.persist_ui(record=False)

    def remember_mark(self, o):
        """Show a shape's own values in the Shape settings (without changing anything)."""
        v = self.vars
        self._mark_sync, was = True, self.loading
        self.loading = True
        self.fold_mark_sides(o)
        v['mark_kind'].set(next((k for k, x in MARKS.items() if x == o.get('kind')), 'Circle'))
        v['mark_fill'].set(bool(o.get('fill')))
        typing = self.focus_get()
        for key, var in (('gap', 'mark_gap'), ('w', 'mark_w'), ('r', 'mark_r')):
            # the box you are typing in keeps what you typed ('' or '1.' half-way through a number)
            if key in o and typing is not self.mark_entries.get(var):
                v[var].set(f"{float(o[key]):g}")
        self.loading, self._mark_sync = was, False

    def fold_mark_sides(self, o):
        """A box dragged out (or in) by the same amount on all four sides: that is a different gap, so it goes into the
        gap, and the Gap box shows the real gap."""
        e = self.ui['label_edits'].get('mark:' + o['id'])
        if not e:
            return
        vals = [e.get(k) for k in 'lrtb']
        if None in vals or max(vals) - min(vals) > 0.005:
            return
        o['gap'] = round(max(0.0, float(o.get('gap', 1.0)) + vals[0]), 3)
        for k in 'lrtb':
            e.pop(k, None)
        if not e:
            self.ui['label_edits'].pop('mark:' + o['id'], None)

    def mark_delete(self, key):
        self.ui['marks'] = [o for o in self.ui.get('marks', []) if 'mark:' + o['id'] != key]
        self.ui['label_edits'].pop(key, None)
        self.sel = None
        self.persist_ui(); self.update_preview()

    def mark_menu(self, m, sh):
        """'Add a shape round it', for the right-click menu of a hole: it uses what's set under Shapes, and opens it there."""
        m.add_command(label=f"Add a shape round {sh['label']}", command=lambda: self.add_mark(sh))

    # ------------------------------------------------------------------ lines you draw
    def line_w_changed(self):
        """Thickness changed: with a line selected, that line changes too."""
        if self.loading or getattr(self, '_line_sync', False):
            return
        t = self.selected_target() if self.pv else None
        o = self.own_line(t[2]['id']) if t and t[1] == 'line' else None
        try:
            w = max(0.15, min(10.0, float(self.vars['line_w'].get().replace(',', '.'))))
        except ValueError:
            return                                     # half-typed
        if o is not None and abs(w - float(o.get('w', 0.5))) > 1e-6:
            o['w'] = w
            self.persist_ui(record=False)

    def own_line(self, lid):
        return next((o for o in self.ui.get('lines', []) if o['id'] == lid), None)

    def start_line(self):
        if not self.pv or 'message' in self.pv:
            return
        self.end_measure()
        self.adding, self.line_from = 'line', None
        self.canvas.config(cursor='crosshair')
        self.hover.config(text='Click on the panel where the line starts. Esc to cancel.')

    def line_point(self, e, anchor=None, skip=None):
        """Where an end of a line lands: on another line's end or a ruler point if one is near, else as the ruler snaps.
        Ctrl (or Shift) keeps it dead level with, or straight above, its other end."""
        x, y = self.to_mm(e)
        p = None
        if not getattr(e, 'state', 0) & ALT_MASK:
            thr = 8 / self.cur_view[0]
            pts = [q for ln in self.pv.get('lines', []) if ln['id'] != skip for q in ((ln['x1'], ln['y1']), (ln['x2'], ln['y2']))]
            pts += self.ruler_points()
            near = min(pts, key=lambda q: (q[0] - x) ** 2 + (q[1] - y) ** 2, default=None)
            if near and (near[0] - x) ** 2 + (near[1] - y) ** 2 <= thr ** 2:
                p = near
        p = p or self.measure_snap(e)
        if anchor and getattr(e, 'state', 0) & STRAIGHT_MASK:
            p = (p[0], anchor[1]) if abs(p[0] - anchor[0]) >= abs(p[1] - anchor[1]) else (anchor[0], p[1])
        return p

    def rubber(self, a, b):
        sc, ox, oy = self.cur_view
        c = self.canvas
        c.delete('dragbox')
        c.create_line(ox + a[0] * sc, oy + a[1] * sc, ox + b[0] * sc, oy + b[1] * sc, fill='#ffd28a', width=2, dash=(4, 2), tags='dragbox')
        d = math.hypot(b[0] - a[0], b[1] - a[1])
        self.hover.config(text=f'Line: {d:.2f} mm long')

    def add_line(self, a, b):
        import uuid
        self.adding, self.line_from = False, None
        self.canvas.config(cursor=''); self.canvas.delete('dragbox')
        if math.hypot(b[0] - a[0], b[1] - a[1]) < 0.2:
            return
        try:
            w = max(0.15, min(10.0, float(self.vars['line_w'].get())))
        except ValueError:
            w = 0.5
        new = dict(id=uuid.uuid4().hex[:8], x1=round(a[0], 3), y1=round(a[1], 3), x2=round(b[0], 3), y2=round(b[1], 3), w=w, arrow='none')
        self.ui.setdefault('lines', []).append(new)
        self.shape_sel, self.sel = [], ('line', new['id'])
        self.persist_ui(); self.update_preview()

    def line_delete(self, lid):
        self.ui['lines'] = [o for o in self.ui.get('lines', []) if o['id'] != lid]
        self.sel = None
        self.persist_ui(); self.update_preview()

    # ------------------------------------------------------------------ part-size guides
    def body_menu(self, m, sh):
        """Right-click on a hole: show the size of the part that goes through it (a nut, a knob, a jack's body) as a dashed
        blue line, to judge the spacing by. Never cut or printed."""
        mine = [o for o in self.ui.get('bodies', []) if o['on'] == sh['anchor']]
        if mine:
            m.add_command(label="Remove the part's size", command=lambda: self.body_delete(mine[0]['id']))
            return
        sm = tk.Menu(m, tearoff=0)
        sm.add_command(label='Circle', command=lambda: self.add_body(sh, 'circle'))
        sm.add_command(label='Rectangle', command=lambda: self.add_body(sh, 'rect'))
        b = sh['geom'].bounds
        same = [x for x in self.pv.get('shapes', []) if x is not sh and abs((x['geom'].bounds[2] - x['geom'].bounds[0]) - (b[2] - b[0])) < 0.05
                and abs((x['geom'].bounds[3] - x['geom'].bounds[1]) - (b[3] - b[1])) < 0.05]
        if same:
            sm.add_separator()
            sm.add_command(label=f'Circle on every hole this size ({len(same) + 1})', command=lambda: self.add_body(sh, 'circle', same))
            sm.add_command(label=f'Rectangle on every hole this size ({len(same) + 1})', command=lambda: self.add_body(sh, 'rect', same))
        m.add_cascade(label="Show the part's size round it", menu=sm)

    def add_body(self, sh, kind, others=()):
        import uuid
        b = sh['geom'].bounds
        last = self.cfg.get('body_' + kind)
        if kind == 'circle':
            size = dict(d=float(last['d'])) if last and 'd' in last else dict(d=round(max(b[2] - b[0], b[3] - b[1]) + 1.3, 1))
        else:
            size = dict(w=float(last['w']), h=float(last['h'])) if last and 'w' in last else \
                dict(w=round(b[2] - b[0] + 2, 1), h=round(b[3] - b[1] + 2, 1))
        have = {o['on'] for o in self.ui.get('bodies', [])}
        for x in [sh] + list(others):
            if x['anchor'] not in have:
                self.ui.setdefault('bodies', []).append(dict(id=uuid.uuid4().hex[:8], on=x['anchor'], kind=kind, **size))
        self.persist_ui(); self.draw()
        self.hover.config(text="Part size shown (dashed blue - never cut or printed). Drag a side or corner to set the size; the gap to "
                               "the nearest part shows as you drag. Right-click the hole to remove it.")

    def body_delete(self, bid):
        self.ui['bodies'] = [o for o in self.ui.get('bodies', []) if o['id'] != bid]
        self.body_sel = None
        self.persist_ui(); self.draw()

    def body_shapes(self):
        """[(guide, shapely shape)] for every part-size guide whose hole is on the panel."""
        from shapely.geometry import Point, box
        holes = {sh.get('anchor'): sh for sh in (self.pv or {}).get('shapes', [])}
        out = []
        for o in self.ui.get('bodies', []):
            sh = holes.get(o['on'])
            if not sh:
                continue
            b = sh['geom'].bounds
            cx, cy = (b[0] + b[2]) / 2, (b[1] + b[3]) / 2
            if o['kind'] == 'circle':
                g = Point(cx, cy).buffer(float(o.get('d', 7.5)) / 2, quad_segs=48)
            else:                                      # a rectangle can sit off the hole's middle (a board with the hole at one end)
                mx, my = cx + float(o.get('ox', 0)), cy + float(o.get('oy', 0))
                g = box(mx - float(o['w']) / 2, my - float(o['h']) / 2, mx + float(o['w']) / 2, my + float(o['h']) / 2)
            out.append((o, g, sh))
        return out

    def body_at(self, e):
        """The part-size guide whose outline is under the pointer, if any."""
        if not self.pv or 'message' in self.pv or not getattr(self, 'cur_view', None) or not self.ui.get('bodies'):
            return None
        from shapely.geometry import Point
        x, y = self.to_mm(e)
        pad = 5 / self.cur_view[0]
        for o, g, sh in self.body_shapes():
            if g.exterior.distance(Point(x, y)) <= pad:
                return o, sh
        return None

    def body_gap(self, g, own):
        """The gap from a part-size guide to the nearest other guide, or hole if that's nearer."""
        others = [x for o, x, sh in self.body_shapes() if o['id'] != own['id']]
        ref = next((sh for o, x, sh in self.body_shapes() if o['id'] == own['id']), None)
        others += [sh['geom'] for sh in self.pv.get('shapes', []) if sh is not ref and
                   not any(oo['on'] == sh.get('anchor') for oo in self.ui.get('bodies', []))]
        return min((g.distance(x) for x in others), default=None)

    def body_drag(self, e):
        _, x0, y0, (o, sh), moved, _, edges = self.drag
        if not moved and abs(e.x - x0) + abs(e.y - y0) < 3:
            return
        from shapely.geometry import Point, box
        sc, ox, oy = self.cur_view
        x, y = self.to_mm(e)
        b = sh['geom'].bounds
        cx, cy = (b[0] + b[2]) / 2, (b[1] + b[3]) / 2
        step = 0.01 if getattr(e, 'state', 0) & ALT_MASK else 0.1
        rnd = lambda v: max(0.5, round(v / step) * step)
        if o['kind'] == 'circle':
            d = rnd(2 * math.hypot(x - cx, y - cy))
            new, g, txt = dict(d=round(d, 3)), Point(cx, cy).buffer(d / 2, quad_segs=48), f'{d:g} mm across'
        elif getattr(e, 'state', 0) & 0x0001:          # Shift: a rectangle grows evenly round the hole
            w, h = float(o['w']), float(o['h'])
            dx, dy = abs(x - cx), abs(y - cy)
            if 'l' in edges or 'r' in edges:
                w = rnd(2 * dx)
            if 't' in edges or 'b' in edges:
                h = rnd(2 * dy)
            new, g, txt = dict(w=round(w, 3), h=round(h, 3), ox=0.0, oy=0.0), box(cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2), \
                f'{w:g} × {h:g} mm'
        else:                                          # the side you pull moves; the opposite side stays where it is
            b0 = list(next(g for oo, g, s_ in self.body_shapes() if oo['id'] == o['id']).bounds)
            nb = list(b0)
            for k in edges:
                i, j = {'l': (0, 2), 'r': (2, 0), 't': (1, 3), 'b': (3, 1)}[k]
                v = x if i in (0, 2) else y
                size = rnd(abs(v - b0[j]))
                nb[i] = b0[j] + size if i > j else b0[j] - size
            nb = [min(nb[0], nb[2]), min(nb[1], nb[3]), max(nb[0], nb[2]), max(nb[1], nb[3])]
            w, h = round(nb[2] - nb[0], 3), round(nb[3] - nb[1], 3)
            new = dict(w=w, h=h, ox=round((nb[0] + nb[2]) / 2 - cx, 3), oy=round((nb[1] + nb[3]) / 2 - cy, 3))
            g, txt = box(*nb), f'{w:g} × {h:g} mm'
        gap = self.body_gap(g, o)
        if gap is not None:
            txt += f'   ·   {gap:.1f} mm to the nearest' if gap > 0.005 else '   ·   touching or overlapping'
        c = self.canvas
        c.delete('dragbox')
        gb = g.bounds
        if o['kind'] == 'circle':
            c.create_oval(ox + gb[0] * sc, oy + gb[1] * sc, ox + gb[2] * sc, oy + gb[3] * sc, outline='#0284c7', dash=(4, 3), width=2, tags='dragbox')
        else:
            c.create_rectangle(ox + gb[0] * sc, oy + gb[1] * sc, ox + gb[2] * sc, oy + gb[3] * sc, outline='#0284c7', dash=(4, 3), width=2, tags='dragbox')
        ti = c.create_text(ox + (gb[0] + gb[2]) / 2 * sc, oy + gb[1] * sc - 14, text=txt, fill='#ffffff', font=self.f_head, tags='dragbox')
        r = c.create_rectangle(*[v + o_ for v, o_ in zip(c.bbox(ti), (-4, -2, 4, 2))], fill='#075985', outline='#38bdf8', tags='dragbox')
        c.tag_raise(ti, r)
        self.hover.config(text="Part size: " + txt + '  (Alt for finer steps)')
        self.drag = ('body', x0, y0, (o, sh), True, new, edges)

    def draw_bodies(self):
        if not self.ui.get('bodies') or not getattr(self, 'cur_view', None):
            return
        sc, ox, oy = self.cur_view
        c = self.canvas
        for o, g, sh in self.body_shapes():
            gb = g.bounds
            sel = o['id'] == getattr(self, 'body_sel', None)
            kw = dict(outline='#38bdf8', dash=(4, 3), width=2 if sel else 1)
            if o['kind'] == 'circle':
                c.create_oval(ox + gb[0] * sc, oy + gb[1] * sc, ox + gb[2] * sc, oy + gb[3] * sc, **kw)
            else:
                c.create_rectangle(ox + gb[0] * sc, oy + gb[1] * sc, ox + gb[2] * sc, oy + gb[3] * sc, **kw)

    def delete_selected(self):
        """The Delete key: whatever is selected - holes you added, lines, your texts, pictures, shapes, title copies. A
        label from the PCB can't be deleted (it belongs to its part), so it's hidden: Edit labels brings it back."""
        if getattr(self, 'body_sel', None):
            return self.body_delete(self.body_sel)
        if self.multi:
            gone = {k for k in self.multi}
            ids = lambda kind: {k[1] for k in gone if k[0] == kind}
            self.ui['texts'] = [o for o in self.ui.get('texts', []) if 'text:' + o['id'] not in ids('text')]
            self.ui['lines'] = [o for o in self.ui.get('lines', []) if o['id'] not in ids('line')]
            self.ui['images'] = [o for o in self.ui.get('images', []) if o['id'] not in ids('image')]
            for fid in ids('label'):
                self.ui['label_edits'].setdefault(fid, {})['hide'] = True
            self.ui['shapes'] = [o for o in self.ui.get('shapes', []) if o['id'] not in self.shape_sel]
            hidden = len(ids('label'))
            self.multi, self.shape_sel, self.sel = [], [], None
            self.persist_ui(); self.update_preview()
            if hidden:
                self.hover.config(text=f'Deleted. {hidden} PCB label(s) hidden - Edit labels brings them back.')
            return
        if self.shape_sel:
            return self.shapes_delete()
        t = self.selected_target()
        if not t:
            return
        _, kind, d = t
        if kind == 'label' and not str(d['fid']).startswith('tabword:'):
            self.ui['label_edits'].setdefault(d['fid'], {})['hide'] = True
            self.sel = None
            self.persist_ui(); self.update_preview()
            self.hover.config(text='Label hidden - Edit labels (or Undo) brings it back.')
            return
        if kind == 'line':
            self.line_delete(d['id'])
        elif kind == 'tab' and d['kind'] == 'mark':
            self.mark_delete(d['key'])
        elif kind == 'art' and str(d['key']).startswith('title:'):
            self.title_delete(d['key'])
        elif kind == 'text':
            self.text_delete(d['fid']); self.select(None)
        elif kind == 'image':
            self.image_delete(d['id']); self.select(None)
        elif kind == 'tab' and d['kind'] == 'textbox':
            self.textbox_delete(d)
        elif kind == 'tab':                            # a box the artwork made (round outputs, an edge tab, a row of pots)
            self.ui['label_edits'][d['key']] = {'off': True}
            self.sel = None
            self.persist_ui(); self.update_preview()
            self.hover.config(text='Box deleted - Undo, or right-click the panel and choose Bring back deleted boxes.')
        elif kind == 'art' and d.get('key') in ('title', 'maker'):       # (the maker's item is called 'maker name')
            self.vars['art_title' if d['key'] == 'title' else 'art_maker'].set('')
            self.sel = None
            self.hover.config(text=f"{'Title' if d['key'] == 'title' else 'Maker name'} deleted - Undo brings it back.")

    def group_ticked(self, kind):
        """Ticking 'A box round a row of ...' again brings back the boxes of that kind that you deleted."""
        was = getattr(self, '_group_was', {}).get(kind, False)
        self._group_was = {**getattr(self, '_group_was', {}), kind: self.vars['art_groups_' + kind].get()}
        if getattr(self, 'loading', True) or was or not self._group_was[kind]:          # only when you tick it (off -> on)
            return
        gone = [k for k, of in getattr(self, 'gone_seen', {}).items() if of == kind]   # (the preview has none while it's unticked)
        if gone and getattr(self, 'ui', None):
            for key in gone:
                self.ui['label_edits'].pop(key, None)
            self.persist_ui()

    def textbox_delete(self, d):
        """A box you put round a label or text: the box goes, the text stays (and so do others it reached over)."""
        fid = (d.get('members') or [None])[0] or str(d['key'])[4:]
        o = self.own_text(fid) if str(fid).startswith('text:') else None
        if o is not None:
            o.pop('box', None)
        else:
            e = self.ui['label_edits'].get(fid, {})
            e.pop('box', None)
            if not e:
                self.ui['label_edits'].pop(fid, None)
        self.ui['label_edits'].pop(d['key'], None)
        self.sel = None
        self.persist_ui(); self.update_preview()
        self.hover.config(text='Box deleted - the text stays. Undo brings the box back.')

    # ------------------------------------------------------------------ copy and paste
    def clip_item(self, t):
        """One thing, ready to paste: (kind, its data with x, y as its middle), or None if it can't be copied."""
        _, kind, d = t
        if kind == 'text' and self.own_text(d['fid']):
            return 'text', dict(self.own_text(d['fid']))
        if kind == 'image' and self.own_image(d['id']):
            return 'image', dict(self.own_image(d['id']))
        if kind == 'line' and self.own_line(d['id']):
            o = self.own_line(d['id'])
            return 'line', dict(o, x=(o['x1'] + o['x2']) / 2, y=(o['y1'] + o['y2']) / 2)
        if kind == 'label' and not str(d['fid']).startswith('tabword:'):
            return 'text', dict(text=d.get('text', ''), x=d['x'], y=d['y'])       # a PCB label pastes as a text of yours
        if kind == 'art' and str(d['key']).startswith('title'):
            b = t[0]                                   # the title: the copy says the same, with its own place, size and direction
            return 'title', dict(dir=d.get('vert') or 'off', size=d.get('h'), mirror=bool(d.get('mirror')),
                                 x=(b[0] + b[2]) / 2, y=(b[1] + b[3]) / 2, ax=d['at'][0], ay=d['at'][1])
        return None

    def copy_selected(self):
        """Ctrl+C: remember what's selected - one thing or several: holes you added, texts, labels (as texts), lines,
        pictures, the title."""
        say = lambda t: self.hover.config(text=t)
        items = [('shape', dict(o)) for o in self.own_shapes()]
        picked = [t for t in self.group_targets() if t[1] != 'shape'] if self.multi else \
                 ([self.selected_target()] if self.selected_target() else [])
        items += [x for x in (self.clip_item(t) for t in picked) if x]
        if not items:
            if picked:
                return say("That can't be copied: it's drawn from the panel. Copy works on holes you added, texts, labels, "
                           "lines, pictures and the title.")
            return say('Nothing selected to copy. Click something, or drag a box round several, first.')
        self.clip = items
        say(f"Copied {len(items) if len(items) > 1 else ''} - Ctrl+V pastes at the pointer.".replace('Copied  -', 'Copied -'))

    def paste(self, at=None):
        if not self.clip or not self.pv or 'message' in self.pv or not getattr(self, 'cur_view', None):
            return
        import uuid
        items = self.clip
        cx = (min(o['x'] for _, o in items) + max(o['x'] for _, o in items)) / 2
        cy = (min(o['y'] for _, o in items) + max(o['y'] for _, o in items)) / 2
        c = self.canvas
        over = self.mouse and 0 <= self.mouse[0] <= c.winfo_width() and 0 <= self.mouse[1] <= c.winfo_height() \
            and c.winfo_containing(*self.winfo_pointerxy()) is c
        if at:
            tx, ty = at
            self.pasted_at, self.paste_n = None, 0
        elif over and self.mouse != self.pasted_at:        # at the pointer - or, pasting again without moving, a step along
            sc, ox, oy = self.cur_view
            tx, ty = (self.mouse[0] - ox) / sc, (self.mouse[1] - oy) / sc
            self.pasted_at, self.paste_n = self.mouse, 0
        else:
            self.paste_n = getattr(self, 'paste_n', 0) + 1
            base = getattr(self, 'paste_base', (cx, cy)) if self.mouse == self.pasted_at and over else (cx, cy)
            tx, ty = base[0] + 5 * self.paste_n, base[1] + 5 * self.paste_n
        if getattr(self, 'paste_n', 0) == 0:
            self.paste_base = (tx, ty)
        only_shapes = all(k == 'shape' for k, _ in items)
        dx, dy, _, _ = self.snap(((tx, ty, tx, ty), 'newshape' if only_shapes else 'new', None), 0, 0)
        mx, my = tx + dx - cx, ty + dy - cy
        shapes, keys = [], []
        for kind, o in items:
            o = dict(o, id=uuid.uuid4().hex[:8], x=round(o['x'] + mx, 3), y=round(o['y'] + my, 3))
            if kind == 'shape':
                self.ui.setdefault('shapes', []).append(o); shapes.append(o['id'])
            elif kind == 'title':
                self.ui.setdefault('titles', []).append(dict(id=o['id'], dir=o['dir'], size=o['size'], mirror=o.get('mirror', False)))
                self.ui.setdefault('art_pos', {})['title:' + o['id']] = [round(o['ax'] + mx, 2), round(o['ay'] + my, 2)]
                keys.append(('art', 'title:' + o['id']))
            elif kind == 'line':
                for k, m in (('x1', mx), ('y1', my), ('x2', mx), ('y2', my)):
                    o[k] = round(o[k] + m, 3)
                o.pop('x'); o.pop('y')
                self.ui.setdefault('lines', []).append(o); keys.append(('line', o['id']))
            elif kind == 'text':
                self.ui.setdefault('texts', []).append(o); keys.append(('text', 'text:' + o['id']))
                self.vars['texts_on'].set(True)
            else:
                self.ui.setdefault('images', []).append(o); keys.append(('image', o['id']))
                self.vars['pictures_on'].set(True)
        if len(keys) == 1 and not shapes:              # one thing: selected the usual way, its settings on the left
            self.sel, self.multi, self.shape_sel = keys[0], [], []
        else:
            self.sel, self.multi, self.shape_sel = None, [k for k in keys if k[0] in MULTI], shapes
        self.persist_ui(); self.update_preview()
        self.hover.config(text='Pasted - drag it into place.')

    def box_choice(self, parent, current, apply):
        """Box round a text or label: none, a line round it, or a filled bar with the text cut out."""
        names = {'No box': None, 'A line round it': 'outline', 'A filled bar, text cut out': 'filled'}
        row = parent
        var = self._sel_box = tk.StringVar(value=next((k for k, v in names.items() if v == current), 'No box'))
        cb = ttk.Combobox(row, textvariable=var, values=list(names), state='readonly', width=24)
        cb.pack(side='left')
        cb.bind('<<ComboboxSelected>>', lambda e: apply(names[var.get()]))
        Tip(cb, 'For a key with two jobs, or one that needs two keys pressed: put the text in a box, then click the box and '
                'drag its ends to stretch it over the keys. It snaps to key labels and to other boxes. Any text it reaches over goes into it too (one long bar under a row of keys).')

    def own_image(self, iid):
        return next((i for i in self.ui.get('images', []) if i['id'] == iid), None)

    def add_picture(self, at=None):
        b = self.board.get()
        if not b or not self.pv or 'message' in self.pv:
            messagebox.showinfo('Panel Generator', 'Choose your PCB first.'); return
        f = filedialog.askopenfilename(title='Add a picture', filetypes=[('Pictures', '*.png *.jpg *.jpeg *.gif *.bmp *.svg'),
                                                                         ('All files', '*.*')])
        if not f:
            return
        import shutil, uuid
        folder = self.pg.pictures_dir(panel_paths(b)[0])
        try:
            os.makedirs(folder, exist_ok=True)
            name = os.path.basename(f)
            dest = os.path.join(folder, name)
            if os.path.exists(dest) and os.path.abspath(dest) != os.path.abspath(f):
                stem, ext = os.path.splitext(name)
                n = 2
                while os.path.exists(os.path.join(folder, f'{stem} {n}{ext}')):
                    n += 1
                name = f'{stem} {n}{ext}'; dest = os.path.join(folder, name)
            if os.path.abspath(dest) != os.path.abspath(f):
                shutil.copyfile(f, dest)
        except OSError as e:
            messagebox.showerror('Panel Generator', f"Couldn't copy the picture into the Front Panel folder ({e})"); return
        x1, y1, x2, y2 = self.pv['panel_box']
        cx, cy = at or ((x1 + x2) / 2, (y1 + y2) / 2)
        self.vars['pictures_on'].set(True)
        self.ui.setdefault('images', []).append(dict(id=uuid.uuid4().hex[:8], file=name, x=round(cx, 2),
                                                     y=round(cy, 2), w=round(min(20.0, (x2 - x1) / 4), 1)))
        self.persist_ui(); self.update_preview()
        self.hover.config(text='Picture added - drag it into place; change its size and turn it on the left.')

    def image_size(self, iid):
        from tkinter import simpledialog
        o = self.own_image(iid)
        if not o:
            return
        v = simpledialog.askfloat('Picture size', 'Width in mm (the height follows):', initialvalue=float(o['w']),
                                  minvalue=1, maxvalue=500, parent=self)
        if v:
            o['w'] = round(v, 2); self.persist_ui(); self.update_preview()

    def image_turn(self, iid, deg):
        o = self.own_image(iid)
        if o:
            o['rot'] = round((float(o.get('rot', 0)) + deg) % 360, 2); self.persist_ui(); self.update_preview()

    def image_invert(self, iid):
        o = self.own_image(iid)
        if o:
            o['invert'] = not o.get('invert', False); self.persist_ui(); self.update_preview()

    def image_delete(self, iid):
        self.ui['images'] = [i for i in self.ui.get('images', []) if i['id'] != iid]
        self.persist_ui(); self.update_preview()

    def own_text(self, fid):
        return next((t for t in self.ui.get('texts', []) if 'text:' + t['id'] == fid), None)

    def move_target(self, t, dx, dy, save=True):
        _, kind, d = t
        if kind == 'text':
            o = self.own_text(d['fid'])
            if o:
                o['x'] = round(o['x'] + dx, 3); o['y'] = round(o['y'] + dy, 3)
        elif kind == 'art':
            self.ui.setdefault('art_pos', {})[d['key']] = [round(d['at'][0] + dx, 2), round(d['at'][1] + dy, 2)]
        elif kind == 'image':
            o = self.own_image(d['id'])
            if o:
                o['x'] = round(o['x'] + dx, 3); o['y'] = round(o['y'] + dy, 3)
        elif kind == 'shape':
            for o in self.ui.get('shapes', []):
                if o['id'] in self.shape_sel:
                    o['x'] = round(o['x'] + dx, 3); o['y'] = round(o['y'] + dy, 3)
        elif kind == 'line':
            o = self.own_line(d['id'])
            if o:
                for k, m in (('x1', dx), ('y1', dy), ('x2', dx), ('y2', dy)):
                    o[k] = round(o[k] + m, 3)
        elif kind == 'tab' and d['kind'] == 'mark':
            pass                                       # a shape stays round its hole
        elif kind == 'tab':                            # a box round text: everything in it moves with it
            for fid in d.get('members', []):
                o = self.own_text(fid)
                if o:
                    o['x'] = round(o['x'] + dx, 2); o['y'] = round(o['y'] + dy, 2)
                else:
                    e = self.ui['label_edits'].setdefault(fid, {})
                    e['dx'] = round(e.get('dx', 0.0) + dx, 3); e['dy'] = round(e.get('dy', 0.0) + dy, 3)
            if d.get('anchor') == 'auto':
                g = self.ui['label_edits'].setdefault(d['key'], {})
                g['ox'] = round(g.get('ox', 0.0) + dx, 3); g['oy'] = round(g.get('oy', 0.0) + dy, 3)
        else:
            e = self.ui['label_edits'].setdefault(d['fid'], {})
            e['dx'] = round(e.get('dx', 0.0) + dx, 3); e['dy'] = round(e.get('dy', 0.0) + dy, 3)
        if save:
            self.persist_ui(); self.update_preview()

    # ------------------------------------------------------------------ several things at once
    def in_group(self, t):
        return (t[1] == 'shape' and t[2]['id'] in self.shape_sel) or (t[1] in MULTI and self.sel_key(t) in self.multi)

    def group_size(self):
        return len(self.multi) + len(self.shape_sel)

    def group_targets(self):
        """Everything picked: each hole you added, and each text, label, line or picture in the multi-selection."""
        keys = set(self.multi)
        return [t for t in getattr(self, 'targets', []) if (t[1] in MULTI and self.sel_key(t) in keys)
                or (t[1] == 'shape' and t[2]['id'] in self.shape_sel)]

    def nudge(self, e, ax, ay):
        """Arrow keys: move what's selected 0.1 mm (1 mm with Shift), with no snapping."""
        if not self.pv or 'message' in self.pv:
            return
        step = 1.0 if getattr(e, 'state', 0) & 0x0001 else 0.1
        dx, dy = round(ax * step, 3), round(ay * step, 3)
        if self.group_size() > 1:
            self.move_group(dx, dy)
        elif self.shape_sel:
            t = next((t for t in self.targets if t[1] == 'shape' and t[2]['id'] in self.shape_sel), None)
            if t:
                self.move_target(t, dx, dy)
        else:
            t = self.selected_target()
            if not t or (t[1] == 'tab' and t[2].get('kind') == 'mark'):
                return
            self.move_target(t, dx, dy)
        self.hover.config(text=f"Moved {step:g} mm  ·  arrow keys: 0.1 mm, with Shift 1 mm")
        return 'break'

    def move_group(self, dx, dy):
        moved_shapes = False
        for t in self.group_targets():
            if t[1] == 'shape':
                if not moved_shapes:                   # (one call moves every hole you picked)
                    self.move_target(t, dx, dy, save=False); moved_shapes = True
            else:
                self.move_target(t, dx, dy, save=False)
        self.persist_ui(); self.update_preview()

    def context_menu(self, e):
        t = self.target_at(e)
        if t and t[1] == 'tab' and t[2].get('kind') != 'mark' and getattr(self, 'cur_view', None):
            if self.hole_at(*self.to_mm(e)):           # a hole inside a box round pots or a tab: the hole's own menu
                t = None
        if not t:
            if not self.pv or 'message' in self.pv or not getattr(self, 'cur_view', None):
                return
            x, y = self.to_mm(e)
            m = tk.Menu(self, tearoff=0)
            sh = self.hole_at(x, y)
            back = self.pv.get('side') == 'back'
            hid = self.back_hidden_at(x, y) if back and not sh else None
            if hid:                                    # a back panel: a hole of the PCB it hasn't got (yet)
                m.add_command(label=f"Add this hole to the back panel ({hid['ref']})",
                              command=lambda: self.back_hole(hid['key'], True))
                m.tk_popup(e.x_root, e.y_root)
                return
            if sh and back and not str(sh.get('key', '')).startswith('add:'):
                m.add_command(label=f"Take this hole off the back panel ({sh.get('label') or sh.get('ref', '')})",
                              command=lambda: self.back_hole(sh['key'], False))
                m.add_separator()
            mk = next((k for k in self.pv.get('markers', []) if k.get('centre')
                       and math.hypot(k['at'][0] - x, k['at'][1] - y) < 1.5), None)
            if mk and not sh:                          # the middle marker of a part (a PCB that is the panel)
                m.add_command(label=f"Hide this marker ({mk['ref']})", command=lambda: (
                    self.ui["label_edits"].__setitem__(f"marker:{mk['fid']}", {'hide': True}),
                    self.persist_ui(), self.update_preview()))
                m.tk_popup(e.x_root, e.y_root)
                return
            if sh:                                     # on a hole: shapes round it, and the part's size
                self.mark_menu(m, sh)
                self.body_menu(m, sh)
                m.tk_popup(e.x_root, e.y_root)
                return
            def here_text():
                dx, dy, _, _ = self.snap(((x, y, x, y), 'new', None), 0, 0)
                self.add_text_at(x + dx, y + dy)
            if self.clip:
                m.add_command(label='Paste here', command=lambda: self.paste(at=(x, y)))
                m.add_separator()
            m.add_command(label='Add text here…', command=lambda: self.after(20, here_text))   # once the menu has closed
            m.add_command(label='Add picture here…', command=lambda: self.add_picture(at=(x, y)))
            m.add_separator()
            try:
                m.add_command(label=f'Add {self.hole_dia():g} mm hole here', command=lambda: self.add_shape_at('hole', x, y))
            except ValueError:
                pass
            m.add_command(label='Add rectangle here', command=lambda: self.add_shape_at('rect', x, y))
            m.add_command(label='Add slot here', command=lambda: self.add_shape_at('slot', x, y))
            hidden = [k for k in self.ui['label_edits'] if str(k).startswith('marker:')]
            if hidden:
                m.add_separator()
                m.add_command(label=f'Show hidden markers ({len(hidden)})', command=lambda: (
                    [self.ui["label_edits"].pop(k, None) for k in hidden], self.persist_ui(), self.update_preview()))
            gone = [k for k, v in self.ui['label_edits'].items() if isinstance(v, dict) and v.get('off')]
            if gone:
                m.add_separator()
                m.add_command(label=f'Bring back deleted boxes ({len(gone)})', command=lambda: (
                    [self.ui['label_edits'].pop(k, None) for k in gone], self.persist_ui(), self.update_preview()))
            if self.undo_stack:
                m.add_separator(); m.add_command(label='Undo', command=self.undo)
            m.tk_popup(e.x_root, e.y_root)
            return
        _, kind, d = t
        m = tk.Menu(self, tearoff=0)
        if kind == 'shape':
            if d['id'] not in self.shape_sel:
                self.shape_sel = [d['id']]; self.sel = None
                self.draw(); self.show_selected(); self.show_shapes()
            n = len(self.shape_sel)
            sh = next((x for x in self.pv.get('shapes', []) if x.get('anchor') == 'add:' + d['id']), None)
            if sh and n == 1:
                self.mark_menu(m, sh); self.body_menu(m, sh); m.add_separator()
            m.add_command(label='Copy alongside' if n == 1 else f'Copy these {n} alongside', command=self.shapes_duplicate)
            m.add_command(label='Delete' if n == 1 else f'Delete these {n}', command=self.shapes_delete)
        elif kind == 'text':
            m.add_command(label='Change text…', command=lambda: self.text_change(d['fid']))
            m.add_command(label='Text size…', command=lambda: self.text_size(d['fid']))
            m.add_command(label='Delete', command=lambda: self.text_delete(d['fid']))
        elif kind == 'image':
            m.add_command(label='Size…', command=lambda: self.image_size(d['id']))
            m.add_command(label='Turn 90° clockwise', command=lambda: self.image_turn(d['id'], 90))
            m.add_command(label='Print the light parts instead' if not d.get('invert') else 'Print the dark parts',
                          command=lambda: self.image_invert(d['id']))
            m.add_command(label='Delete', command=lambda: self.image_delete(d['id']))
        elif kind == 'art' and str(d['key']).startswith('title:'):
            m.add_command(label='Delete this copy of the title', command=lambda: self.title_delete(d['key']))
        elif kind == 'art':
            m.add_command(label=f"Put the {d['what']} back in its automatic place", state='normal' if d.get('pinned') else 'disabled',
                          command=lambda: (self.ui['art_pos'].pop(d['key'], None), self.persist_ui(), self.update_preview()))
        elif kind == 'line':
            m.add_command(label='Delete line', command=lambda: self.line_delete(d['id']))
        elif kind == 'tab' and d['kind'] == 'mark':
            m.add_command(label='Back to its own size', command=lambda: (self.ui['label_edits'].pop(d['key'], None),
                                                                         self.persist_ui(), self.update_preview()))
            m.add_command(label='Delete shape', command=lambda: self.mark_delete(d['key']))
        elif kind == 'tab':
            m.add_command(label='Back to its own size', command=lambda: (self.ui['label_edits'].pop(d['key'], None),
                                                                         self.persist_ui(), self.update_preview()))
            m.add_command(label='Delete box', command=lambda: (self.select(t), self.delete_selected()))
        elif str(d['fid']).startswith('tabword:'):     # the title under the labels in an edge tab (MIDI under IN and OUT)
            m.add_command(label='Change title…', command=lambda: self.label_change(d))
            m.add_command(label='Put it back where it was', command=lambda: self.label_reset(d['fid']))
        else:
            m.add_command(label='Change text…', command=lambda: self.label_change(d))
            m.add_command(label='Edit labels…', command=lambda: (self.edit_labels(), self.editor.focus_row(d['fid'])))
            m.add_command(label='Put it back where it was', command=lambda: self.label_reset(d['fid']))
            m.add_command(label='Hide this label', command=lambda: self.label_hide(d['fid']))
        m.tk_popup(e.x_root, e.y_root)

    def label_change(self, d):
        """A label that came from the PCB: type what the panel should say instead (the PCB isn't changed)."""
        from tkinter import simpledialog
        txt = simpledialog.askstring('Change text', f"Text for {d.get('ref', 'this label')}:", initialvalue=d.get('text', ''), parent=self)
        if txt is not None and txt.strip() and txt.strip() != d.get('text'):
            self.ui['label_edits'].setdefault(d['fid'], {})['text'] = txt.strip()
            self.persist_ui(); self.update_preview()

    def text_change(self, fid):
        from tkinter import simpledialog
        o = self.own_text(fid)
        if not o:
            return
        txt = simpledialog.askstring('Change text', 'Text:', initialvalue=o['text'], parent=self)
        if txt is not None and txt.strip():
            o['text'] = txt.strip(); self.persist_ui(); self.update_preview()

    def text_size(self, fid):
        from tkinter import simpledialog
        o = self.own_text(fid)
        if not o:
            return
        cur = o.get('size') or self.vars['label_size'].get()
        v = simpledialog.askfloat('Text size', 'Height in mm (blank = the label size):', initialvalue=float(cur),
                                  minvalue=0.8, maxvalue=30, parent=self)
        if v:
            o['size'] = round(v, 2); self.persist_ui(); self.update_preview()

    def text_delete(self, fid):
        self.ui['texts'] = [t for t in self.ui.get('texts', []) if 'text:' + t['id'] != fid]
        self.persist_ui(); self.update_preview()

    def label_reset(self, fid):
        e = self.ui['label_edits'].get(fid, {})
        e.pop('dx', None); e.pop('dy', None)
        if not e:
            self.ui['label_edits'].pop(fid, None)
        self.persist_ui(); self.update_preview()

    def label_hide(self, fid):
        self.ui['label_edits'].setdefault(fid, {})['hide'] = True
        self.persist_ui(); self.update_preview()

    def show_hover(self, s):
        b = s['geom'].bounds
        w, h = b[2] - b[0], b[3] - b[1]
        size = f'⌀{w:.2f} mm' if abs(w - h) < 0.01 and s['rule'] not in ('slot',) and 'slot' not in s['rule'] else f'{w:.2f} × {h:.2f} mm'
        state = {'ok': '', 'warn': '  ·  too close to something (see Result)', 'error': '  ·  problem (see Result)'}[s['status']]
        who = 'your own cutout in the panel' if s['manual'] else s['rule']
        parts = [s['label']] + ([who] if who.lower() not in s['label'].lower() else []) + [size]
        if str(s.get('key') or '').startswith('add:'):
            parts.append('drag to move, click to change it on the left')
        self.hover.config(text='  ·  '.join(parts) + state)

    # ------------------------------------------------------------------ generate
    def generate(self, restore=(), gerbers=False, open_after=None):
        try:
            args = self.build_args(restore) + (['--gerbers'] if gerbers else [])
        except ValueError as e:
            messagebox.showerror('Panel Generator', str(e))
            return
        board = args[0]
        panel, _ = panel_paths(board)
        if os.path.exists(lock_file(panel)):
            if not messagebox.askyesno('Panel Generator',
                                       f"{os.path.basename(panel)} is open in KiCad.\n\n"
                                       "Close it there first - otherwise saving it in KiCad later will undo this.\n\n"
                                       "Generate anyway?"):
                return
        notes = []
        if os.path.exists(lock_file(board)):
            notes.append(('WARN', "The PCB is open in KiCad - only what's SAVED is used. If you changed it, save it and generate again.\n"))
        self.config(cursor='watch'); self.update()
        try:
            code, text = self.run_engine(args)
        finally:
            self.config(cursor='')
        self.result_is_preview = False
        self.show_result(text, notes, code)
        self.note_guides(text.splitlines())
        errs = [l.strip()[5:].strip() for l in text.splitlines() if l.strip().startswith('ERROR')]
        if errs:
            messagebox.showwarning('Panel Generator',
                                   f"{len(errs)} problem(s) to fix before sending this panel to the fab:\n\n"
                                   + '\n\n'.join('- ' + e for e in errs[:6]) + ('\n\n…and more, see Result.' if len(errs) > 6 else ''))
        mem = load_json(panel_paths(board)[1])
        if mem:
            self.ui = {'ignore': dict(mem.get('ignore_uncut', {})), 'label_edits': dict(mem.get('label_edits', {})),
                       'texts': [dict(t) for t in mem.get('texts', [])], 'art_pos': dict(mem.get('art_pos', {})),
                       'images': [dict(i) for i in mem.get('images', [])],
                       'shapes': [dict(i) for i in mem.get('shapes', [])],
                       'lines': [dict(i) for i in mem.get('lines', [])],
                       'marks': [dict(i) for i in mem.get('marks', [])],
                       'bodies': [dict(i) for i in mem.get('bodies', [])],
                       'titles': [dict(i) for i in mem.get('titles', [])],
                       **({'side': 'back', 'back_on': list(mem.get('back_on', [])), 'back_off': list(mem.get('back_off', []))}
                          if mem.get('side') == 'back' else {})}
            self.state_prev = self.snapshot()          # keep the history; changes made in KiCad become the new start
        self.fill_restore()
        panel, _ = panel_paths(board)
        self.stamp = (mtime(board), mtime(panel), mtime(self.art_file()))
        if code in (0, 1):
            self.cfg.setdefault('generated', {})[os.path.normpath(board)] = self.fingerprint()
        self.cfg['last_board'] = board
        self.cfg['open_after'] = self.vars['open'].get()
        self.save_cfg()
        keep = self.result_is_preview
        self.update_preview()
        self.result_is_preview = keep
        zipped = next((l.split('->', 1)[1].strip() for l in text.splitlines() if l.strip().startswith('gerb ')), None)
        if gerbers and zipped:
            if messagebox.askyesno('Panel Generator', f"Gerbers are ready:\n\n{os.path.basename(zipped)}\n\n"
                                                      "Upload that zip to your PCB maker. Show the folder now?"):
                self.open_folder()
            return
        if code in (0, 1) and (self.vars['open'].get() if open_after is None else open_after) and os.path.exists(panel):
            self.open_panel(panel)

    def show_result(self, text, notes, code, preview=False):
        lines = []
        for line in text.splitlines():
            line = re.sub(r'(?:[A-Za-z]:)?[\\/].*[\\/]([^\\/]+?\.(?:kicad_pcb|svg))', r'\1', line)
            s = line.strip()
            if preview and not s.startswith(('ERROR', 'WARN', 'CHECK', 'NOTE')):
                continue
            tag = next((t for t in ('ERROR', 'WARN', 'CHECK', 'NOTE') if s.startswith(t)), None)
            if s.startswith('panelgen '):
                tag = 'head'
            elif s.startswith(('gone', 'edit', 'restore', 'drawn', 'slot', 'eurorack', 'gerb', 'drc')):
                tag = 'ok'
            lines.append((tag, line.strip() + '\n' if preview else line + '\n'))
        warned = any(t == 'WARN' for t, _ in lines)
        unc = any(l.strip().startswith('CHECK no cutout') for _, l in lines)
        if preview:
            head = ('dim', 'Checks on the preview (the panel file only changes when you click Generate panel):\n\n')
            tail = [] if lines else [('ok', 'No problems.\n')]
            self.write([head] + lines + tail, clear=True)
            return
        summary = ('WARN', 'Done, with warnings above - check them, but the panel can still be made.\n') if code == 0 and warned else \
                  ('WARN', 'Done - but some parts have no cutout (CHECK above). Make sure none of them go through the panel.\n') if code == 0 and unc else \
                  ('ok', 'Done. No problems.\n') if code == 0 else \
                  ('ERROR', 'Done, but there are ERRORs above - fix those before sending the panel to the fab.\n') if code == 1 else \
                  ('ERROR', 'Could not generate the panel.\n')
        self.write(notes + lines + [(None, '\n'), summary], clear=True)

    def toggle_notes(self):
        self.notes_open = not self.notes_open
        self.write(self.last_parts, clear=True)

    def write(self, parts, clear=False):
        if clear:
            self.last_parts = list(parts)
        else:
            self.last_parts += list(parts)
        notes = [p for p in self.last_parts if p[0] == 'NOTE']
        self.out.configure(state='normal')
        self.out.delete('1.0', 'end')
        shown_fold = False
        for tag, text in self.last_parts:
            if tag == 'NOTE':
                if not shown_fold:
                    shown_fold = True
                    label = (f"▾ hide {len(notes)} note{'s' if len(notes) > 1 else ''}" if self.notes_open
                             else f"▸ {len(notes)} note{'s' if len(notes) > 1 else ''} (nothing to fix - click to read)")
                    self.out.insert('end', label + '\n', 'fold')
                if self.notes_open:
                    self.out.insert('end', text, 'NOTE')
                continue
            self.out.insert('end', text, tag or ())
        self.out.see('1.0' if clear else 'end')
        self.out.configure(state='disabled')

    def restore(self):
        sel = [self.restore_refs[i] for i in self.restore_list.curselection() if i < len(self.restore_refs)]
        if not sel:
            messagebox.showinfo('Panel Generator', 'Select one or more items in the list first.')
            return
        for kind, fid in sel:
            if kind == 'ignore':
                self.ui['ignore'].pop(fid, None)
        self.persist_ui()
        holes = [ref for kind, ref in sel if kind == 'hole']
        if holes:
            self.generate(restore=holes)
        else:
            self.fill_restore(); self.update_preview()

    # ------------------------------------------------------------------ undo: settings on the left and changes in the preview
    def snapshot(self):
        import copy
        return copy.deepcopy(self.ui), {k: v.get() for k, v in self.vars.items()}

    def reset_undo(self):
        self.undo_stack, self.state_prev, self.restoring = [], self.snapshot(), False
        if hasattr(self, 'w_undo'):
            self.w_undo.state(['disabled'])

    def record_state(self):
        """Remember how things were before this change, so Undo can put them back."""
        if getattr(self, 'restoring', False) or self.loading or getattr(self, 'state_prev', None) is None:
            return
        cur = self.snapshot()
        if cur != self.state_prev:
            self.undo_stack.append(self.state_prev)
            del self.undo_stack[:-50]
            if hasattr(self, 'w_undo'):
                self.w_undo.state(['!disabled'])
        self.state_prev = cur

    def undo(self, _=None):
        """Take back the last change: a setting on the left, or a move, text, picture, box or label edit in the preview."""
        if _ is not None and isinstance(self.focus_get(), (ttk.Entry, tk.Entry, ttk.Combobox)):
            return                                     # Ctrl+Z in a text box undoes the typing, not this
        self.record_state()                            # a change still waiting for the preview counts too
        if not getattr(self, 'undo_stack', None):
            return
        import copy
        ui, vals = self.undo_stack.pop()
        self.restoring, self.loading = True, True
        try:
            for k, val in vals.items():
                if k in self.vars and self.vars[k].get() != val:
                    self.vars[k].set(val)
            self.ui = copy.deepcopy(ui)
        finally:
            self.loading = False
        self.state_prev = self.snapshot()
        self.persist_ui(record=False)
        if not self.undo_stack:
            self.w_undo.state(['disabled'])
        self.sel = None; self.shape_sel = []; self.body_sel = None
        if self.after_id:
            self.after_cancel(self.after_id); self.after_id = None
        self.refresh_states()
        self.update_preview()
        self.restoring = False

    def save_settings(self, settings):
        """The settings on the left, saved into the panel's memory file as you change them - not only when you generate -
        so closing the window never loses them."""
        b = self.board.get()
        if not settings or not b:
            return
        mem_path = panel_paths(b)[1]
        mem = load_json(mem_path)
        if not mem:
            if not getattr(self, 'settings_touched', False):
                return           # only looked at, nothing changed yet: no files made next to your PCB
            mem = self.new_memory()
        if mem.get('settings') == settings:
            return               # nothing changed
        mem['settings'] = settings
        try:
            os.makedirs(os.path.dirname(mem_path), exist_ok=True)
            with open(mem_path, 'w', encoding='utf-8') as f:
                json.dump(mem, f, indent=1)
        except OSError:
            pass

    def persist_ui(self, record=True):
        """Save ignored parts and label edits into the panel's memory file straight away (if there is one yet)."""
        if record:
            self.record_state()
        b = self.board.get()
        if not b:
            return
        mem_path = panel_paths(b)[1]
        mem = load_json(mem_path) or self.new_memory()     # no panel yet: start its memory file now, so nothing is lost
        mem['ignore_uncut'] = self.ui['ignore']; mem['label_edits'] = self.ui['label_edits']
        mem['texts'] = self.ui.get('texts', []); mem['art_pos'] = self.ui.get('art_pos', {}); mem['images'] = self.ui.get('images', [])
        mem['shapes'] = self.ui.get('shapes', [])
        mem['lines'] = self.ui.get('lines', [])
        mem['titles'] = self.ui.get('titles', [])
        mem['marks'] = self.ui.get('marks', [])
        mem['bodies'] = self.ui.get('bodies', [])
        mem['fresh'] = bool(self.ui.get('fresh'))
        if self.ui.get('side') == 'back':
            mem.update(side='back', back_on=self.ui.get('back_on', []), back_off=self.ui.get('back_off', []))
        try:
            os.makedirs(os.path.dirname(mem_path), exist_ok=True)
            with open(mem_path, 'w', encoding='utf-8') as f:
                json.dump(mem, f, indent=1)
        except OSError:
            pass

    def new_memory(self):
        """The memory file of a design that has no panel yet: its settings now, and its name (Generate adds the rest)."""
        mem = {'settings': dict((getattr(self, 'pv', None) or {}).get('settings') or {})}
        nm = DESIGN_OF.get(board_key(self.board.get()), '')
        if nm:
            mem['design'] = nm
        return mem

    def ignore_part(self, ref, fid):
        if messagebox.askyesno('Panel Generator',
                               f"{ref} has no cutout.\n\nIs that right - it stays behind the panel?\n\n"
                               "Yes stops the warning for this part. It's listed under 'Holes you removed or changed', "
                               "so you can bring the warning back."):
            self.ui['ignore'][fid] = ref
            self.persist_ui(); self.fill_restore(); self.update_preview()

    def edit_labels(self):
        if not self.vars['labels_on'].get():
            self.vars['labels_on'].set(True); self.refresh_states(); self.update_preview()
        if self.editor and self.editor.winfo_exists():
            self.editor.lift(); self.editor.refresh(); return
        self.editor = LabelEditor(self)

    def open_saved_panel(self):
        b = self.board.get()
        panel = panel_paths(b)[0] if b else None
        if not (panel and os.path.exists(panel)):
            if messagebox.askyesno('Panel Generator', 'There is no panel yet. Generate it now and open it in KiCad?'):
                self.generate(open_after=True)
            return
        if self.out_of_date():
            ans = messagebox.askyesnocancel(
                'Panel Generator',
                "The panel is out of date - a setting, the PCB or the artwork has changed since it was generated.\n\n"
                "Generate it first?\n\n"
                "Yes - generate the panel, then open it\n"
                "No - open the old panel as it is\n"
                "Cancel - do nothing")
            if ans is None:
                return
            if ans:
                self.generate(open_after=True)
                return
        self.open_panel(panel)

    def out_of_date(self):
        """True when the saved panel was made from different settings, PCB or artwork than now."""
        b = self.board.get()
        rec = self.cfg.get('generated', {}).get(os.path.normpath(b)) if b else None
        return bool(rec) and rec != self.fingerprint()

    def open_panel(self, panel):
        try:
            kicad = find_kicad()
            if kicad and MAC:
                subprocess.Popen(['open', '-a', kicad, panel])
            elif kicad:
                subprocess.Popen([kicad, panel])
            else:
                open_path(panel)
        except OSError as e:
            self.write([('WARN', f"Couldn't open KiCad automatically ({e}). Open {panel} yourself.\n")])

    def fingerprint(self):
        """What the panel depends on: the settings, and the saved PCB and artwork files."""
        try:
            args = self.build_args()
        except ValueError:
            return None
        return json.dumps([args[1:], mtime(args[0]), mtime(self.art_file()) if self.vars['art_on'].get() else None])

    def show_status(self):
        b = self.board.get()
        if not b or not os.path.exists(b):
            self.status.config(text=''); return
        panel = panel_paths(b)[0]
        if not os.path.exists(panel):
            self.status.config(text='No panel yet', fg=C_DIM); return
        import time
        rec = self.cfg.get('generated', {}).get(os.path.normpath(b))
        when = time.strftime('%H:%M', time.localtime(mtime(panel)))
        if time.strftime('%d%m%y', time.localtime(mtime(panel))) != time.strftime('%d%m%y'):
            when += time.strftime(' %d %b', time.localtime(mtime(panel)))
        if not rec:
            self.status.config(text=f'Panel saved {when}', fg=C_DIM)
        elif rec == self.fingerprint():
            self.status.config(text=f'✓ Up to date  ·  {when}', fg=C_OK_TXT)
        else:
            self.status.config(text='● Changed - generate again', fg=C_WARN_TXT)

    def kicad_button(self):
        """Put the 'Open Panel Generator' button into KiCad."""
        if not kicad_versions():
            messagebox.showinfo('Panel Generator', "KiCad 7 or later isn't set up on this computer yet - open KiCad once, "
                                                   "then try again.")
            return
        done, errors = add_button_to_kicad()
        self.show_kicad_link()
        if done:
            messagebox.showinfo('Panel Generator',
                                f"The button is added to KiCad {', '.join(done)}.\n\n"
                                "Close KiCad's PCB editor and open it again. The button is at the right-hand end of the top "
                                "toolbar: a dark panel with a knob, a jack and an orange LED. Click it with your board open "
                                "and Panel Generator opens with that board.\n\n"
                                "(Save the board in KiCad first - Panel Generator reads the saved file.)"
                                + (('\n\nNot done: ' + '; '.join(errors)) if errors else ''))
        else:
            messagebox.showerror('Panel Generator', "The button couldn't be added:\n" + '\n'.join(errors))

    def show_kicad_link(self):
        """'Add the button' while a KiCad version doesn't have it; 'Remove' when this app put it in."""
        if not self.kicad_row.winfo_manager():
            self.kicad_row.pack(anchor='w', after=self.mode_hint)
        self.kicad_link.pack_forget(); self.kicad_off.pack_forget()
        vers = kicad_versions()
        if button_source() and any(not button_installed(v, p) for v, p in vers):
            self.kicad_link.pack(side='left', pady=(2, 0))
        elif button_added_here(vers):
            self.kicad_off.pack(side='left', pady=(2, 0))

    def kicad_button_remove(self):
        if not messagebox.askyesno('Panel Generator', 'Remove the "Open Panel Generator" button from KiCad?\n\n'
                                   'Panel Generator itself stays. You can add the button again here at any time.', parent=self):
            return
        done, errors, pcm = remove_button_from_kicad()
        self.show_kicad_link()
        msg = (f"The button is removed from KiCad {', '.join(done)}. Close KiCad's PCB editor and open it again." if done else
               'The button was not found in KiCad.')
        if pcm:
            msg += ('\n\nKiCad ' + ', '.join(pcm) + ' also has the button from the Plugin and Content Manager. To remove that '
                    'one: in KiCad, open the Plugin and Content Manager, click the Installed tab, click Uninstall on '
                    'Panel Generator button, then click Apply Pending Changes.')
        if errors:
            msg += '\n\nNot done: ' + '; '.join(errors)
        (messagebox.showwarning if errors else messagebox.showinfo)('Panel Generator', msg, parent=self)

    def save_cfg(self):
        try:
            os.makedirs(os.path.dirname(CONFIG), exist_ok=True)
            with open(CONFIG, 'w', encoding='utf-8') as f:
                json.dump(self.cfg, f, indent=1)
        except OSError:
            pass


class LabelEditor(tk.Toplevel):
    """Table of every label: show/hide, change the text, put it above or below, undo a move."""
    COLS = ('show', 'part', 'text', 'pos', 'gap', 'art', 'moved', 'src')

    def __init__(self, app):
        super().__init__(app)
        self.app = app
        self.title('Edit labels'); self.geometry('1150x520'); self.transient(app)
        f = ttk.Frame(self, padding=12); f.pack(fill='both', expand=True)
        ttk.Label(f, text='Labels', style='Head.TLabel').pack(anchor='w')
        ttk.Label(f, text='Click the tick to show or hide a label  ·  double-click the text to change it  ·  click Position to '
                          'switch above/below  ·  double-click Gap to set the gap for one label (blank = the main setting)  ·  click Artwork to change the scale of a pot or mark a jack as output or input  ·  labels you move in KiCad keep their place: click Moved to put one back',
                  style='Dim.TLabel', wraplength=1120, justify='left').pack(anchor='w', pady=(2, 8))
        tf = ttk.Frame(f); tf.pack(fill='both', expand=True)
        t = self.tree = ttk.Treeview(tf, columns=self.COLS, show='headings', selectmode='browse')
        for col, txt, w, anchor in (('show', 'Show', 50, 'center'), ('part', 'Part', 120, 'w'), ('text', 'Label text', 220, 'w'),
                                    ('pos', 'Position', 90, 'center'), ('gap', 'Gap', 80, 'center'), ('art', 'Artwork', 110, 'center'), ('moved', 'Moved', 90, 'center'), ('src', 'Text came from', 330, 'w')):
            t.heading(col, text=txt); t.column(col, width=w, anchor=anchor, stretch=(col == 'text'))
        sb = ttk.Scrollbar(tf, command=t.yview); t.configure(yscrollcommand=sb.set)
        sb.pack(side='right', fill='y'); t.pack(fill='both', expand=True)
        t.bind('<Button-1>', self.click); t.bind('<Double-1>', self.dclick)
        b = ttk.Frame(f); b.pack(fill='x', pady=(10, 0))
        ttk.Button(b, text='Undo all my label changes', command=self.reset_all).pack(side='left')
        ttk.Button(b, text='Close', command=self.destroy).pack(side='right')
        self.refresh()

    def rows(self):
        return {r['fid']: r for r in (self.app.pv or {}).get('label_rows', [])}

    def refresh(self):
        t = self.tree
        sel = t.selection()
        t.delete(*t.get_children())
        for r in sorted(self.rows().values(), key=lambda r: self.app.pg.natkey(r['ref'])):
            moved = 'moved ↺' if (r['dx'] or r['dy']) else ''
            pos = {'': 'auto', 'above': 'above', 'below': 'below'}[r['pos'] or '']
            text = r['text'] if r['text'].strip() else '(no text - double-click to add)'
            src = 'you' if r['text'] != r['guess'] else (r['source'] or '-')
            sk = r.get('skipped') or ('', '')
            if src == '-' and sk[0]:
                src = f'not used: "{sk[0]}" {sk[1]}'
            gap = f"{r['gap']:g} mm" if r.get('gap') is not None else 'auto'
            art = ''
            if r.get('kind') == 'pot':
                art = {None: 'scale: auto', 'none': 'no scale', 'ticks': 'ticks', 'numbers': '0-10',
                       'bipolar': '- 0 +'}.get(r.get('scale'), 'scale: auto')
            elif r.get('kind') == 'jack':
                art = {None: 'auto', 'out': 'output', 'in': 'input'}.get(r.get('io'), 'auto')
            t.insert('', 'end', iid=r['fid'], values=('☐' if r['hide'] else '☑', r['ref'], text, pos, gap, art, moved, src))
        if sel and t.exists(sel[0]):
            t.selection_set(sel[0])

    def focus_row(self, fid):
        self.refresh()
        if self.tree.exists(fid):
            self.tree.selection_set(fid); self.tree.see(fid)

    def edit(self, fid, **changes):
        e = dict(self.app.ui['label_edits'].get(fid, {}))
        for k, val in changes.items():
            if k in ('gap', 'scale', 'io'):
                if val is None:
                    e.pop(k, None)
                else:
                    e[k] = val
            elif val in (None, '', False, 0, 0.0) and k != 'text':
                e.pop(k, None)
            elif k == 'text' and val is None:
                e.pop('text', None)
            else:
                e[k] = val
        if e:
            self.app.ui['label_edits'][fid] = e
        else:
            self.app.ui['label_edits'].pop(fid, None)
        self.app.persist_ui(); self.app.update_preview()

    def click(self, ev):
        t = self.tree
        fid, col = t.identify_row(ev.y), t.identify_column(ev.x)
        if not fid:
            return
        r = self.rows()[fid]
        if col == '#1':
            self.edit(fid, hide=not r['hide'])
        elif col == '#4':
            nxt = {'': 'above', 'above': 'below', 'below': ''}[r['pos'] or '']
            self.edit(fid, pos=nxt)
        elif col == '#6' and r.get('kind') == 'pot':
            seq = [None, 'ticks', 'numbers', 'bipolar', 'none']
            self.edit(fid, scale=seq[(seq.index(r.get('scale')) + 1) % len(seq)] if r.get('scale') in seq else 'ticks')
        elif col == '#6' and r.get('kind') == 'jack':
            seq = [None, 'out', 'in']
            self.edit(fid, io=seq[(seq.index(r.get('io')) + 1) % len(seq)] if r.get('io') in seq else 'out')
        elif col == '#7' and (r['dx'] or r['dy']):
            self.edit(fid, dx=0, dy=0)

    def dclick(self, ev):
        t = self.tree
        fid, col = t.identify_row(ev.y), t.identify_column(ev.x)
        if not fid or col not in ('#3', '#5'):
            return
        r = self.rows()[fid]
        x, y, w, h = t.bbox(fid, col)
        e = ttk.Entry(t); e.place(x=x, y=y, width=w, height=h)
        e.insert(0, r['text'] if col == '#3' else ('' if r.get('gap') is None else f"{r['gap']:g}"))
        e.select_range(0, 'end'); e.focus_set()
        def done(_=None, save=True):
            if save and col == '#3':
                new = e.get()
                self.edit(fid, text=None if new == r['guess'] else new)
            elif save:
                v = e.get().strip().replace('mm', '').strip()
                try:
                    self.edit(fid, gap=None if v in ('', 'auto') else max(-20.0, min(50.0, float(v))))
                except ValueError:
                    messagebox.showerror('Edit labels', f"'{v}' isn't a number. Type a gap in mm, or leave it blank "
                                         "to use the main Gap setting.", parent=self)
            e.destroy()
        e.bind('<Return>', done); e.bind('<FocusOut>', done); e.bind('<Escape>', lambda _: done(save=False))

    def reset_all(self):
        if messagebox.askyesno('Edit labels', 'Undo every label change - text, hidden, position, gap, artwork and moves - for this board?', parent=self):
            self.app.ui['label_edits'] = {}
            self.app.persist_ui(); self.app.update_preview()


# ---------------------------------------------------------------- the 'Open Panel Generator' button in KiCad
BUTTON_DIR = 'panel_generator_button'                           # its folder in KiCad's own scripting/plugins
PCM_DIR = 'com_github_lonesoulsurfer_panel-generator-button'    # its folder when installed by the Plugin and Content Manager


def button_source():
    """The plugin's files that came with this app (the kicad-plugin folder next to it), or None."""
    base = os.path.dirname(sys.executable) if getattr(sys, 'frozen', False) else os.path.dirname(os.path.abspath(__file__))
    places = [os.path.join(base, 'kicad-plugin', 'plugins'), os.path.join(base, '_internal', 'kicad-plugin', 'plugins')]
    if MAC and getattr(sys, 'frozen', False):        # next to PanelGenerator.app, or packed inside it
        places = [os.path.join(HERE, 'kicad-plugin', 'plugins'),
                  os.path.join(getattr(sys, '_MEIPASS', base), 'kicad-plugin', 'plugins')] + places
    for p in places:
        if os.path.isfile(os.path.join(p, '__init__.py')):
            return p
    return None


def kicad_versions():
    """KiCad 7 and later on this computer, from its settings folders: [(version, settings folder)], newest first."""
    if sys.platform == 'win32':
        root = os.path.join(os.environ.get('APPDATA') or os.path.expanduser('~'), 'kicad')
    elif sys.platform == 'darwin':
        root = os.path.expanduser('~/Library/Preferences/kicad')
    else:
        root = os.path.join(os.environ.get('XDG_CONFIG_HOME') or os.path.expanduser('~/.config'), 'kicad')
    out = []
    try:
        for n in os.listdir(root):
            m = re.fullmatch(r'(\d+)\.(\d+)', n)
            if m and int(m.group(1)) >= 7 and os.path.isdir(os.path.join(root, n)):
                out.append(((int(m.group(1)), int(m.group(2))), n, os.path.join(root, n)))
    except OSError:
        pass
    return [(n, p) for _, n, p in sorted(out, reverse=True)]


def documents_folder():
    """Windows' own Documents folder (it may be moved into OneDrive), or ~/Documents."""
    if sys.platform == 'win32':
        try:
            import ctypes
            from ctypes import wintypes
            class GUID(ctypes.Structure):
                _fields_ = [('a', wintypes.DWORD), ('b', wintypes.WORD), ('c', wintypes.WORD), ('d', ctypes.c_ubyte * 8)]
            fid = GUID(0xFDD39AD0, 0x238F, 0x46AF, (ctypes.c_ubyte * 8)(0xAD, 0xB4, 0x6C, 0x85, 0x48, 0x03, 0x69, 0xC7))
            p = ctypes.c_wchar_p()
            if ctypes.windll.shell32.SHGetKnownFolderPath(ctypes.byref(fid), 0, None, ctypes.byref(p)) == 0:
                path = p.value
                ctypes.windll.ole32.CoTaskMemFree(p)
                return path
        except Exception:
            pass
    return os.path.join(os.path.expanduser('~'), 'Documents')


def button_installed(ver, settings):
    """Is the button in this KiCad version - added by this app, or from the Plugin and Content Manager?"""
    docs = os.environ.get('KICAD_DOCUMENTS_HOME') or documents_folder()
    kicad = 'KiCad' if sys.platform in ('win32', 'darwin') else 'kicad'
    return (os.path.isfile(os.path.join(settings, 'scripting', 'plugins', BUTTON_DIR, '__init__.py')) or
            os.path.isdir(os.path.join(docs, kicad, ver, '3rdparty', 'plugins', PCM_DIR)))


def pcm_button_dir(ver):
    docs = os.environ.get('KICAD_DOCUMENTS_HOME') or documents_folder()
    return os.path.join(docs, 'KiCad' if sys.platform in ('win32', 'darwin') else 'kicad', ver, '3rdparty', 'plugins', PCM_DIR)


def button_added_here(vers=None):
    """Did this app put the button into any KiCad version (not the Plugin and Content Manager)?"""
    return any(os.path.isdir(os.path.join(p, 'scripting', 'plugins', BUTTON_DIR)) for _, p in (vers or kicad_versions()))


def remove_button_from_kicad():
    """Take out the copies this app put in. Returns (versions done, errors, versions that also have a PCM copy)."""
    import shutil
    done, errors, pcm = [], [], []
    for ver, settings in kicad_versions():
        dest = os.path.join(settings, 'scripting', 'plugins', BUTTON_DIR)
        if os.path.isdir(dest):
            try:
                shutil.rmtree(dest)
                done.append(ver)
            except OSError as e:
                errors.append(f'KiCad {ver}: {e}')
        if os.path.isdir(pcm_button_dir(ver)):
            pcm.append(ver)
    return done, errors, pcm


def add_button_to_kicad():
    """Copy the button into every KiCad version's own plugins folder. Returns (versions done, errors)."""
    import shutil
    src = button_source()
    if not src:
        return [], ["the button's files aren't with this copy of Panel Generator"]
    done, errors = [], []
    for ver, settings in kicad_versions():
        dest = os.path.join(settings, 'scripting', 'plugins', BUTTON_DIR)
        try:
            if os.path.isdir(dest):
                shutil.rmtree(dest)
            shutil.copytree(src, dest, ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
            done.append(ver)
        except OSError as e:
            errors.append(f'KiCad {ver}: {e}')
    return done, errors


def note_where_i_am():
    """Write how to start this app into <APPDATA>/panelgen/app.json, so the 'Open Panel Generator' button in KiCad can
    open it with the board you're working on, wherever you unzipped it."""
    if getattr(sys, 'frozen', False):
        cmd = [sys.executable]
    else:
        py = sys.executable
        w = os.path.join(os.path.dirname(py), 'pythonw.exe')
        cmd = [w if os.path.exists(w) else py, os.path.abspath(__file__)]
    try:
        import panelgen
        ver = panelgen.VERSION
    except Exception:
        ver = ''
    try:
        os.makedirs(os.path.dirname(CONFIG), exist_ok=True)
        with open(os.path.join(os.path.dirname(CONFIG), 'app.json'), 'w', encoding='utf-8') as f:
            json.dump({'cmd': cmd, 'version': ver}, f, indent=1)
    except OSError:
        pass


if __name__ == '__main__':
    if '--selftest' in sys.argv:         # used by the build: does the packaged app start, with its proper look?
        os.environ['APPDATA'] = os.path.abspath('selftest_appdata')
        CONFIG = os.path.join(os.environ['APPDATA'], 'panelgen', 'gui.json')
        try:
            app = App(None); app.update()
            ok, why = app.themed, getattr(app, 'theme_error', '')
            app.destroy()
        except Exception:
            ok, why = False, traceback.format_exc()
        open('selftest.txt', 'w', encoding='utf-8').write(('ok' if ok else 'FAIL') + '\n' + why)
        sys.exit(0 if ok else 3)
    note_where_i_am()
    App(sys.argv[1] if len(sys.argv) > 1 else None).mainloop()
