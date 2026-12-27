#!/usr/bin/env python3
"""panelgen - generate a front panel .kicad_pcb from a synth PCB.

Reads the PCB, finds panel-facing parts (pots, switches, TFTs, ...) by rule,
and writes a panel board with the outline, margins, case screw holes and every
cutout on Edge.Cuts. Re-running only replaces what panelgen generated, so parts
you placed by hand in the panel file (jacks, charge slot, extra screws) are kept.

Usage:
  python panelgen.py Synth.kicad_pcb -o Synth_panel.kicad_pcb --margin 10 --margin-top 21.5

Footprint field "Panel" (optional; select the part in KiCad, press E, add a field):
  skip            ignore this part
  circle:6.0      override: round hole, diameter 6.0
  square:19.05    override: square
  rect:56x41      override: rectangle, width x height as seen on the panel (exact, no clearance added)
"""
import argparse, fnmatch, json, math, os, re, sys, uuid

# where panel_rules.json and the libraries live: next to the .exe when packaged, next to this file otherwise
def app_dir():
    """The Panel Generator folder: next to PanelGenerator.exe, or next to PanelGenerator.app on a Mac (the app runs
    from .../PanelGenerator.app/Contents/MacOS). A Mac can also run the app from a hidden copy (an app downloaded from
    the internet and not yet moved), so then it's the copy of panel_rules.json packed inside the app."""
    if not getattr(sys, 'frozen', False):
        return os.path.dirname(os.path.abspath(__file__))
    d = os.path.dirname(sys.executable)
    if sys.platform == 'darwin' and d.endswith(os.path.join('.app', 'Contents', 'MacOS')):
        outside = os.path.dirname(os.path.dirname(os.path.dirname(d)))
        if os.path.exists(os.path.join(outside, 'panel_rules.json')):
            return outside
        return getattr(sys, '_MEIPASS', outside)
    return d

APP_DIR = app_dir()
from shapely.geometry import Point, Polygon, box, MultiPolygon, LineString
from shapely.ops import unary_union
from shapely import affinity

GROUP_NAME = "panelgen"
VERSION = "0.36.2"

# ---------------------------------------------------------------- s-expressions
class Sym(str):
    """Bare (unquoted) token."""

_TOK = re.compile(r'\s*(?:(\()|(\))|"((?:[^"\\]|\\.)*)"|([^\s()"]+))', re.S)

_NUM = re.compile(r'-?\d+(\.\d+)?(e-?\d+)?')

def parse(text):
    stack, cur = [], []
    pos = 0
    while True:
        m = _TOK.match(text, pos)
        if not m or m.end() == pos:
            break
        pos = m.end()
        lp, rp, s, a = m.groups()
        if lp:
            stack.append(cur); cur = []
        elif rp:
            done = cur; cur = stack.pop(); cur.append(done)
        elif s is not None:
            cur.append(s.replace('\\"', '"').replace('\\\\', '\\'))
        else:
            cur.append(float(a) if _NUM.fullmatch(a) else Sym(a))
    return cur[0]

def kids(node, name):
    return [c for c in node if isinstance(c, list) and c and c[0] == name]

def kid(node, name):
    r = kids(node, name)
    return r[0] if r else None

def top_level_spans(text):
    """(start, end) character spans of each top-level child of (kicad_pcb ...)."""
    spans, depth, start, i, n = [], 0, None, 0, len(text)
    in_str = False
    while i < n:
        c = text[i]
        if in_str:
            if c == '\\': i += 1
            elif c == '"': in_str = False
        elif c == '"':
            in_str = True
        elif c == '(':
            depth += 1
            if depth == 2: start = i
        elif c == ')':
            if depth == 2: spans.append((start, i + 1))
            depth -= 1
        i += 1
    return spans

# ---------------------------------------------------------------- geometry
def rot(x, y, a):
    """KiCad footprint-local -> board offset. Y points down, +angle is CCW on screen."""
    r = math.radians(a)
    return (x * math.cos(r) + y * math.sin(r), -x * math.sin(r) + y * math.cos(r))

def fmt(v):
    s = f"{v:.6f}".rstrip('0').rstrip('.')
    return '0' if s in ('-0', '') else s

def new_uuid():
    return str(uuid.uuid4())

# ---------------------------------------------------------------- reading the PCB
_footprints = {}

def footprint(node):
    """The Footprint for a footprint in the PCB, made once per read of the file (the board is kept while it's unchanged)."""
    hit = _footprints.get(id(node))
    if hit and hit[0] is node:
        return hit[1]
    fp = Footprint(node)
    _footprints[id(node)] = (node, fp)
    return fp

class Footprint:
    def __init__(self, node):
        self.node = node
        self.lib = node[1]
        at = kid(node, 'at')[1:]
        self.x, self.y = at[0], at[1]
        self.angle = at[2] if len(at) > 2 and isinstance(at[2], float) else 0.0
        self.layer = kid(node, 'layer')[1]
        self.props = {p[1]: p[2] for p in kids(node, 'property') if len(p) > 2}
        self.ref = self.props.get('Reference', '?')
        self.uuid = (kid(node, 'uuid') or [None, None])[1]

    def world(self, lx, ly):
        dx, dy = rot(lx, ly, self.angle)
        return (self.x + dx, self.y + dy)

    def npth(self):
        """Round NPTH holes as (local x, local y, drill)."""
        return [(x, y, w) for x, y, ang, w, h in self.npth_all() if h is None]

    def npth_all(self):
        """Every NPTH hole: (local x, local y, absolute angle, drill w, drill h or None if round)."""
        out = []
        for p in kids(self.node, 'pad'):
            if len(p) > 2 and p[2] == 'np_thru_hole':
                d = kid(p, 'drill') or []
                at = kid(p, 'at')
                ang = at[3] if len(at) > 3 and isinstance(at[3], float) else 0.0
                nums = [v for v in d[1:] if isinstance(v, float)]
                if len(d) > 1 and d[1] == 'oval' and len(nums) >= 2:
                    out.append((at[1], at[2], ang, nums[0], nums[1]))
                elif nums:
                    out.append((at[1], at[2], ang, nums[0], None))
        return out

    def fab_box_centre(self):
        """Centre of the F.Fab outline's bounding box (local coords), or None."""
        pts = []
        for g in self.node:
            if isinstance(g, list) and g and g[0] in ('fp_line', 'fp_rect', 'fp_poly', 'fp_arc'):
                lay = kid(g, 'layer')
                if not lay or lay[1] not in ('F.Fab', 'B.Fab'):
                    continue
                if g[0] == 'fp_poly':
                    pts += [(p[1], p[2]) for p in kid(g, 'pts')[1:] if p[0] == 'xy']
                for k in ('start', 'end', 'mid'):
                    v = kid(g, k)
                    if v: pts.append((v[1], v[2]))
        if len(pts) < 2:
            return None
        xs = [p[0] for p in pts]; ys = [p[1] for p in pts]
        return ((min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2)

    def body_circle(self, layers=('F.Fab', 'B.Fab')):
        best = None
        for c in kids(self.node, 'fp_circle'):
            if kid(c, 'layer')[1] in layers:
                cx, cy = kid(c, 'center')[1:3]
                ex, ey = kid(c, 'end')[1:3]
                r = math.hypot(ex - cx, ey - cy)
                if best is None or r > best[2]:
                    best = (cx, cy, r)
        return best

_board_cache = {}
_dup_refs = {}

def unique_footprint_ids(tree):
    """Two footprints with the same ID (a PCB file edited by hand or by a script) would share labels, shapes and memory.
    The second gets an ID made from the first and its reference - the same every time, so what's saved still matches.
    Returns the references changed. Only the copy read here changes, never the file."""
    seen, changed = set(), []
    for node in kids(tree, 'footprint'):
        u = kid(node, 'uuid')
        if not u or len(u) < 2:
            continue
        if u[1] in seen:
            ref = next((p[2] for p in kids(node, 'property') if len(p) > 2 and p[1] == 'Reference'), '?')
            u[1] = str(uuid.uuid5(uuid.NAMESPACE_URL, f'{u[1]}/{ref}'))
            changed.append(ref)
        seen.add(u[1])
    return changed

def read_board(path):
    """(text, tree) of a .kicad_pcb. Kept while the file is unchanged: the preview reads the same PCB every time a setting
    changes, and reading it is most of the time a preview takes. Nothing changes the tree it returns."""
    try:
        st = os.stat(path)
        key = (os.path.abspath(path), st.st_mtime_ns, st.st_size)
    except OSError:
        key = None
    hit = _board_cache.get(os.path.abspath(path))
    if key and hit and hit[0] == key:
        return hit[1], hit[2]
    text = open(path, encoding='utf-8').read()
    tree = parse(text)
    _dup_refs[os.path.abspath(path)] = unique_footprint_ids(tree)
    if key:
        _board_cache[key[0]] = (key, text, tree)
        _courtyards.clear(); _footprints.clear()
    return text, tree

def board_outline(tree):
    """Bounding box of everything on Edge.Cuts (board-level graphics)."""
    pts = []
    for g in tree:
        if not (isinstance(g, list) and g and str(g[0]).startswith('gr_')):
            continue
        lay = kid(g, 'layer')
        if not lay or lay[1] != 'Edge.Cuts':
            continue
        if g[0] == 'gr_circle':
            cx, cy = kid(g, 'center')[1:3]; ex, ey = kid(g, 'end')[1:3]
            r = math.hypot(ex - cx, ey - cy)
            pts += [(cx - r, cy - r), (cx + r, cy + r)]
        elif g[0] == 'gr_poly':
            pts += [(p[1], p[2]) for p in kid(g, 'pts') if p[0] == 'xy']
        else:
            for k in ('start', 'end', 'mid'):
                v = kid(g, k)
                if v: pts.append((v[1], v[2]))
    if not pts:
        sys.exit("No Edge.Cuts outline found on the PCB.")
    xs = [p[0] for p in pts]; ys = [p[1] for p in pts]
    return min(xs), min(ys), max(xs), max(ys)

def pcb_corner_radius(tree, bbox, tol=0.05):
    """The radius of the PCB's rounded corners: arcs on Edge.Cuts that join a side edge to a top or bottom edge.
    Returns the radius when all four corners are rounded the same, else None (square, chamfered, mixed)."""
    bx1, by1, bx2, by2 = bbox
    on_v = lambda p: abs(p[0] - bx1) < tol or abs(p[0] - bx2) < tol
    on_h = lambda p: abs(p[1] - by1) < tol or abs(p[1] - by2) < tol
    radii = []
    for g in tree:
        if not (isinstance(g, list) and g and g[0] == 'gr_arc'):
            continue
        lay = kid(g, 'layer')
        if not lay or lay[1] != 'Edge.Cuts' or not all(kid(g, k) for k in ('start', 'mid', 'end')):
            continue
        (ax, ay), (mx, my), (ex, ey) = [tuple(kid(g, k)[1:3]) for k in ('start', 'mid', 'end')]
        if not ((on_v((ax, ay)) and on_h((ex, ey))) or (on_h((ax, ay)) and on_v((ex, ey)))):
            continue
        d = 2 * (ax * (my - ey) + mx * (ey - ay) + ex * (ay - my))   # the circle through the three points
        if abs(d) < 1e-9:
            continue
        ux = ((ax**2 + ay**2) * (my - ey) + (mx**2 + my**2) * (ey - ay) + (ex**2 + ey**2) * (ay - my)) / d
        uy = ((ax**2 + ay**2) * (ex - mx) + (mx**2 + my**2) * (ax - ex) + (ex**2 + ey**2) * (mx - ax)) / d
        radii.append(math.hypot(ax - ux, ay - uy))
    if len(radii) == 4 and max(radii) - min(radii) < tol:
        return sum(radii) / 4
    return None

# ---------------------------------------------------------------- Eurorack
# Panel and PCB sizes: Doepfer A-100 widths, and Marcus's 4/8/14HP PCB drawing
# (PCB 0.5 mm in from each side, 11 mm rail zones top and bottom, holes 3 mm from top/bottom, 7.5 mm from left).
ER_HEIGHT, ER_RAIL, ER_PCB_INSET, ER_HOLE_Y, ER_HOLE_X, ER_HOLE_DIA, ER_HP = 128.5, 11.0, 0.5, 3.0, 7.5, 3.2, 5.08
ER_DOEPFER_WIDTH = {1: 5.0, 2: 9.8, 4: 20.0, 6: 30.0, 8: 40.3, 10: 50.5, 12: 60.6, 14: 70.8, 16: 80.9,
                    18: 91.3, 20: 101.3, 21: 106.3, 22: 111.4, 28: 141.9, 42: 213.0}
ER_SIZES = list(range(2, 21)) + [21, 22, 24, 26, 28, 32, 36, 42]

def eurorack_spec(hp):
    """Panel width, rail holes [(x, 't'|'b')] measured from the panel's top-left, and where the width came from."""
    if hp in ER_DOEPFER_WIDTH:
        w, src = ER_DOEPFER_WIDTH[hp], 'Doepfer'
    else:   # not in Doepfer's table: their widths run about 0.3 mm under HP x 5.08
        w, src = math.floor((hp * ER_HP - 0.3) * 10) / 10, 'estimated'
    if hp <= 3:                          # too narrow for 7.5 mm in: one hole top and bottom, centred
        holes = [(round(w / 2, 2), 't'), (round(w / 2, 2), 'b')]
    elif hp <= 5:                        # 4HP drawing: both holes on the left
        holes = [(ER_HOLE_X, 't'), (ER_HOLE_X, 'b')]
    elif hp <= 9:                        # 8HP drawing: top right, bottom left, on the 5.08 grid
        holes = [(round(ER_HOLE_X + (hp - 3) * ER_HP, 2), 't'), (ER_HOLE_X, 'b')]
    else:                                # 14HP drawing: four holes, right pair (HP-4) x 5.08 from the left pair
        xr = round(ER_HOLE_X + (hp - 4) * ER_HP, 2)
        holes = [(ER_HOLE_X, 't'), (xr, 't'), (ER_HOLE_X, 'b'), (xr, 'b')]
    return w, holes, src

def eurorack_template(pcb):
    """(footprint, HP) for a Eurorack_<N>HP template footprint on the PCB, or (None, None)."""
    found = [(fp, int(m.group(1))) for fp in map(Footprint, kids(pcb, 'footprint'))
             for m in [re.search(r'Eurorack_(\d+)HP', fp.lib)] if m]
    if len(found) > 1:
        sys.exit(f"Found {len(found)} Eurorack templates on the PCB ({', '.join(fp.ref for fp, _ in found)}) - keep one.")
    return found[0] if found else (None, None)

# ---------------------------------------------------------------- rules
def parse_override(text):
    """Panel field: 'skip' | 'circle:D' | 'square:S' | 'rect:WxH', then optional 'holes', 'holes=D', 'offset=X,Y'."""
    tokens = text.strip().lower().split()
    if tokens == ['skip']:
        return 'skip'
    if not tokens:
        return None
    m = re.fullmatch(r'(circle|square|rect):([\d.]+)(?:x([\d.]+))?', tokens[0])
    if not m:
        return None
    shape, a, b = m.group(1), float(m.group(2)), m.group(3)
    out = {'shape': 'rect', 'size': [a, float(b) if b else a]} if shape == 'rect' else {'shape': shape, 'size': a}
    for t in tokens[1:]:
        h = re.fullmatch(r'holes(?:=([\d.]+))?', t)
        o = re.fullmatch(r'offset=(-?[\d.]+),(-?[\d.]+)', t)
        if h:
            out['npth_holes'] = True
            if h.group(1):
                out['hole_size'] = float(h.group(1))
        elif o:
            out['offset'] = (float(o.group(1)), float(o.group(2)))
        else:
            return None
    return out

def find_centre(fp, method, log):
    if method == 'origin':
        return (0.0, 0.0)
    if method in ('body_circle', 'fab_circle'):
        c = fp.body_circle()
        if c:
            return (c[0], c[1])
        c = fp.body_circle(('F.SilkS', 'B.SilkS'))
        if c:
            log.append(f"CHECK {fp.ref}: no F.Fab circle in {fp.lib}, centred on its silkscreen circle instead")
            return (c[0], c[1])
        return None
    if method == 'circle_or_box':         # the round button on F.Fab if it's drawn, else the middle of the part
        c = fp.body_circle()
        if c:
            return (c[0], c[1])
        method = 'fab_box'
    if method == 'fab_box':
        c = fp.fab_box_centre()
        if c is None:
            log.append(f"CHECK {fp.ref}: no F.Fab outline in {fp.lib}, centred on the footprint origin")
        return c or (0.0, 0.0)
    if method == 'npth_centre':           # middle of the footprint's mounting holes (e.g. a screen module)
        h = fp.npth()
        if h:
            return (sum(x for x, _, _ in h) / len(h), sum(y for _, y, _ in h) / len(h))
        log.append(f"CHECK {fp.ref}: no mounting holes in {fp.lib}, centred on its F.Fab outline instead")
        return fp.fab_box_centre() or (0.0, 0.0)
    if method.startswith('npth:'):
        d = float(method.split(':')[1])
        for x, y, drill in fp.npth():
            if abs(drill - d) < 0.01:
                return (x, y)
        return None
    raise ValueError(f"unknown centre method {method}")

def cutout_geom(fp, shape, size, local_centre, panel_frame=False, offset=(0, 0)):
    lx, ly = local_centre
    if shape == 'circle':
        wx, wy = fp.world(lx, ly)
        wx, wy = wx + offset[0], wy + offset[1]
        return Point(wx, wy).buffer(size / 2, quad_segs=64), (wx, wy, size / 2)
    if panel_frame:   # width x height as seen on the panel, whatever the footprint rotation
        w, h = (size, size) if shape == 'square' else size
        wx, wy = fp.world(lx, ly)
        wx, wy = wx + offset[0], wy + offset[1]
        return box(wx - w / 2, wy - h / 2, wx + w / 2, wy + h / 2), None
    else:
        w, h = (size, size) if shape == 'square' else size
        g = box(lx - w / 2, ly - h / 2, lx + w / 2, ly + h / 2)
    # rotate about footprint origin, then move to board position (KiCad rotation, y-down)
    g = affinity.affine_transform(g, [
        math.cos(math.radians(fp.angle)),  math.sin(math.radians(fp.angle)),
        -math.sin(math.radians(fp.angle)), math.cos(math.radians(fp.angle)),
        fp.x, fp.y])
    return g, None

def matches(lib, pattern):
    pats = pattern if isinstance(pattern, list) else [pattern]
    return any(fnmatch.fnmatch(lib, p) for p in pats)

def with_clearance(size, c):
    if not c:
        return size
    return [v + c for v in size] if isinstance(size, list) else size + c

def drawn_cutouts(tree, layer, log):
    """Shapes drawn on the panel layer (on the board, or inside footprints) become cutouts as drawn."""
    out = []
    for n, (g, circ, uid) in enumerate(edge_shapes(tree, 'gr_', layer=layer, detail=True)):
        key = f'drawn:{uid or n}'
        out.append({'id': key, 'key': key, 'ref': f'{layer} drawing', 'rule': f'drawn on {layer}',
                    'merge': False, 'geom': g, 'circle': circ, 'drawn': True})
    for idx, node in enumerate(kids(tree, 'footprint')):
        fp = footprint(node)
        fid = fp.uuid or f'fp{idx}'
        if fp.props.get('Panel', '').strip().lower() == 'skip':
            continue
        for n, (g, circ, uid) in enumerate(edge_shapes(node, 'fp_', fp.world, layer=layer, detail=True)):
            key = f'{fid}:drawn{n}'
            out.append({'id': fid, 'key': key, 'ref': fp.ref, 'rule': f'drawn on {layer}',
                        'merge': False, 'geom': g, 'circle': circ, 'drawn': True})
    return out

BACK_KEEP_RULES = ('Mounting hole',)

def back_default(c):
    """A hole a back panel has at the start: the PCB's mounting holes, and the screw holes of a screen or module."""
    return c.get('rule') in BACK_KEEP_RULES or str(c.get('rule', '')).endswith(' mount') or str(c['id']).startswith('CASE')

def back_cutouts(cutouts, pcb_box, back_on, back_off, log):
    """For a back panel: mirror every cutout left to right (the panel is seen from behind), and keep only the holes it
    has (its defaults, plus the ones you added, less the ones you took off). The others are returned to show as guides."""
    from shapely import affinity
    cx = (pcb_box[0] + pcb_box[2]) / 2
    keep, hidden = [], []
    for c in cutouts:
        c = dict(c, geom=affinity.scale(c['geom'], xfact=-1, yfact=1, origin=(cx, 0)))
        if c.get('circle'):
            x, y, rr = c['circle']; c['circle'] = (2 * cx - x, y, rr)
        on = (back_default(c) and c['key'] not in back_off) or c['key'] in back_on
        (keep if on else hidden).append(c)
    log.append(f"back  a back panel, seen from behind: {len(keep)} holes kept, {len(hidden)} left off "
               f"(right-click one in the preview to add it). Fit it with the printed side out")
    return keep, hidden

def drop_markers(cutouts, log, layer):
    """Drawings on the panel layer that sit on a part panelgen already cuts are old markup, not holes.
    Nested or overlapping outlines are never valid on a panel, so they're ignored and reported."""
    solid = [c for c in cutouts if not c.get('drawn') and not c.get('shadow')]
    shadows = [c for c in cutouts if c.get('shadow')]
    cutouts = [c for c in cutouts if not c.get('shadow')]
    keep, inside, over = [], [], {}
    for c in cutouts:
        if not c.get('drawn'):
            keep.append(c); continue
        g = c['geom']
        hits = [o for o in solid if o['geom'].intersects(g)]
        if hits and all(o['geom'].buffer(0.01).contains(g) for o in hits[:1]) and len(hits) == 1:
            inside.append(c)                      # small centre marker inside a hole
        elif hits:
            over[id(c)] = (c, hits)               # outline marker around / over generated cutouts
        elif any(s['geom'].buffer(0.01).contains(g) and g.area < 0.25 * s['geom'].area for s in shadows):
            inside.append(c)                      # marker on a part you skipped
        else:
            keep.append(c)
    if inside:
        log.append(f"NOTE  ignored {len(inside)} {layer} drawing(s) that sit inside other cutouts (old markers?)")
    for c, hits in over.values():
        b = c['geom'].bounds
        refs = sorted({o['ref'] for o in hits}, key=natkey)
        names = refs[0] if len(refs) == 1 else f"{refs[0]}..{refs[-1]} ({len(refs)} parts)"
        log.append(f"NOTE  ignored a {layer} drawing {b[2]-b[0]:.2f} x {b[3]-b[1]:.2f} mm @({c['geom'].centroid.x:.2f}, "
                   f"{c['geom'].centroid.y:.2f}) - it sits on {names}, which panelgen already cuts (old markup?). "
                   f"To use the drawing as the cutout instead, add Panel=skip to {refs[0] if len(refs) == 1 else 'those parts'}")
    for c in keep:
        if c.get('drawn'):
            b = c['geom'].bounds
            log.append(f"drawn {c['ref']}: {b[2]-b[0]:.2f} x {b[3]-b[1]:.2f} mm @({c['geom'].centroid.x:.2f}, {c['geom'].centroid.y:.2f})")
    return keep

def collect_cutouts(tree, cfg, log):
    """Returns list of dicts: ref, rule, geom, merge."""
    out = []
    for idx, node in enumerate(kids(tree, 'footprint')):
        fp = footprint(node)
        fid = fp.uuid or f'fp{idx}'
        override = parse_override(fp.props['Panel']) if 'Panel' in fp.props else None
        if 'Panel' in fp.props and override is None:
            log.append(f"WARN  {fp.ref}: Panel field '{fp.props['Panel']}' not understood, ignored")
        rule = next((r for r in cfg['rules'] if matches(fp.lib, r['match'])), None)
        if override == 'skip':
            log.append(f"skip  {fp.ref} (Panel=skip)")
            if rule:   # keep its footprint area as a 'shadow' so old markers on it are recognised
                c = find_centre(fp, rule['centre'], [])
                g, _ = cutout_geom(fp, rule['shape'], with_clearance(rule['size'], rule.get('clearance', 0)), c or (0.0, 0.0))
                out.append({'id': fid, 'key': f'{fid}:shadow', 'ref': fp.ref, 'rule': 'skipped', 'geom': g, 'shadow': True})
            continue
        if rule is None and override is None:
            continue
        if override is None and rule.get('shape') == 'none':     # a known part that stays behind the panel
            cfg.setdefault('_none_ids', set()).add(fid)
            continue
        rule = dict(rule or {'name': 'override', 'centre': 'fab_box'})
        if override:
            rule.update(override); rule['name'] += ' (Panel override)'
            rule['clearance'] = 0          # override is the exact final size
            rule['panel_frame'] = True
        if fp.layer != 'F.Cu':
            log.append(f"WARN  {fp.ref}: {rule['name']} is on the back of the board - check the panel side")
        centre = find_centre(fp, rule['centre'], log)
        if centre is None:
            log.append(f"WARN  {fp.ref}: couldn't find centre ({rule['centre']}) in {fp.lib}, using origin")
            centre = (0.0, 0.0)
        size = with_clearance(rule['size'], rule.get('clearance', 0))
        if cfg.get('grow') and not override and rule.get('name') != 'Mounting hole':
            size = with_clearance(size, cfg['grow'])
            cfg['_grown'] = cfg.get('_grown', 0) + 1
        geom, circ = cutout_geom(fp, rule['shape'], size, centre, rule.get('panel_frame', False), rule.get('offset', (0, 0)))
        out.append({'id': fid, 'key': f'{fid}:main', 'ref': fp.ref, 'rule': rule['name'],
                    'merge': rule.get('merge', False), 'geom': geom, 'circle': circ})
        if rule.get('npth_holes'):
            for n, (x, y, _) in enumerate(fp.npth()):
                wx, wy = fp.world(x, y)
                r = rule.get('hole_size', cfg['panel_hole_for_npth']) / 2
                out.append({'id': fid, 'key': f'{fid}:mount{n}', 'ref': fp.ref, 'rule': rule['name'] + ' mount', 'merge': False,
                            'geom': Point(wx, wy).buffer(r, quad_segs=64), 'circle': (wx, wy, r)})
    return out

# ---------------------------------------------------------------- shapes drawn by hand
def arc_points(s, m, e, step_deg=5):
    """Points along a 3-point arc."""
    (ax, ay), (bx, by), (cx, cy) = s, m, e
    d = 2 * (ax * (by - cy) + bx * (cy - ay) + cx * (ay - by))
    if abs(d) < 1e-12:
        return [s, e]
    ux = ((ax**2 + ay**2) * (by - cy) + (bx**2 + by**2) * (cy - ay) + (cx**2 + cy**2) * (ay - by)) / d
    uy = ((ax**2 + ay**2) * (cx - bx) + (bx**2 + by**2) * (ax - cx) + (cx**2 + cy**2) * (bx - ax)) / d
    r = math.hypot(ax - ux, ay - uy)
    a0, a1, am = (math.atan2(p[1] - uy, p[0] - ux) for p in (s, e, m))
    def ccw(a, b):
        return (b - a) % (2 * math.pi)
    sweep = ccw(a0, a1)
    if ccw(a0, am) > sweep:          # mid point says go the other way round
        sweep -= 2 * math.pi
    n = max(2, int(abs(math.degrees(sweep)) / step_deg) + 1)
    pts = [(ux + r * math.cos(a0 + sweep * i / n), uy + r * math.sin(a0 + sweep * i / n)) for i in range(n + 1)]
    pts[0], pts[-1] = s, e          # ends exactly where KiCad says, so outlines close
    return pts

def slot_geom(cx, cy, ang, w, h):
    """Obround slot w x h (KiCad oval drill), rotated by the pad's absolute angle."""
    from shapely.geometry import LineString
    if abs(w - h) < 1e-9:
        return Point(cx, cy).buffer(w / 2, quad_segs=64)
    half = (max(w, h) - min(w, h)) / 2
    seg = LineString([(-half, 0), (half, 0)] if w > h else [(0, -half), (0, half)])
    g = seg.buffer(min(w, h) / 2, quad_segs=32)
    r = math.radians(ang)
    return affinity.affine_transform(g, [math.cos(r), math.sin(r), -math.sin(r), math.cos(r), cx, cy])

def snap(p):
    return (round(p[0], 6), round(p[1], 6))

def edge_shapes(items, prefix, to_world=lambda x, y: (x, y), layer='Edge.Cuts', detail=False):
    """Closed shapes on a layer from circles, rects, polys and chains of lines/arcs.
    detail=True returns (geom, circle-or-None, uuid-or-None) tuples."""
    from shapely.geometry import LineString
    from shapely.ops import polygonize
    shapes, segs, seg_ids = [], [], []
    for g in items:
        if not (isinstance(g, list) and g and str(g[0]).startswith(prefix)):
            continue
        lay = kid(g, 'layer')
        if not lay or lay[1] != layer:
            continue
        uid = kid(g, 'uuid'); uid = uid[1] if uid else None
        kind = str(g[0])[len(prefix):]
        if kind == 'circle':
            cx, cy = kid(g, 'center')[1:3]; ex, ey = kid(g, 'end')[1:3]
            wx, wy = to_world(cx, cy); r = math.hypot(ex - cx, ey - cy)
            shapes.append((Point(wx, wy).buffer(r, quad_segs=64), (wx, wy, r), uid))
        elif kind == 'rect':
            (x1, y1), (x2, y2) = kid(g, 'start')[1:3], kid(g, 'end')[1:3]
            shapes.append((Polygon([to_world(x, y) for x, y in ((x1, y1), (x2, y1), (x2, y2), (x1, y2))]), None, uid))
        elif kind == 'poly':
            pts = [to_world(p[1], p[2]) for p in kid(g, 'pts')[1:] if p[0] == 'xy']
            if len(pts) >= 3:
                shapes.append((Polygon(pts), None, uid))
        elif kind == 'line':
            segs.append(LineString([snap(to_world(*kid(g, 'start')[1:3])), snap(to_world(*kid(g, 'end')[1:3]))])); seg_ids.append(uid)
        elif kind == 'arc':
            pts = arc_points(tuple(kid(g, 'start')[1:3]), tuple(kid(g, 'mid')[1:3]), tuple(kid(g, 'end')[1:3]))
            segs.append(LineString([snap(to_world(x, y)) for x, y in pts])); seg_ids.append(uid)
    if segs:
        tag = min(i for i in seg_ids if i) if any(seg_ids) else None
        for n, p in enumerate(polygonize(unary_union(segs))):
            shapes.append((p, None, f'{tag}#{n}' if tag else None))
    return shapes if detail else [g for g, _, _ in shapes]

# ---------------------------------------------------------------- a PCB that is itself the panel
def board_shape(tree):
    """The PCB's own shape from Edge.Cuts: its outside edge, and the cutouts inside it (a screen window, strap slots,
    holes), largest first. Returns (outside polygon, [inside polygons])."""
    loops = sorted(edge_shapes(tree, 'gr_'), key=lambda g: -g.area)
    if not loops:
        return None, []
    outer = Polygon(loops[0].exterior)          # (lines and arcs give the outside with the cutouts as holes in it)
    return outer, [g for g in loops[1:] if outer.contains(g.representative_point())]

def pad_shapes(tree, side='F'):
    """Copper pads that are bare on one side of the board (in a mask opening): silkscreen must stay off them."""
    out = []
    for node in kids(tree, 'footprint'):
        fp = footprint(node)
        for p in kids(node, 'pad'):
            lays = kid(p, 'layers') or []
            lays = [str(v) for v in lays[1:]]
            if not any(l in (f'{side}.Mask', '*.Mask', 'F&B.Mask') for l in lays):
                continue
            at = kid(p, 'at'); sz = kid(p, 'size')
            if not at or not sz:
                continue
            ang = at[3] if len(at) > 3 and isinstance(at[3], float) else fp.angle
            w, h = sz[1], sz[2]
            shp = str(p[3]) if len(p) > 3 else 'rect'
            cx, cy = fp.world(at[1], at[2])
            if shp == 'circle':
                g = Point(cx, cy).buffer(w / 2, quad_segs=16)
            elif shp == 'oval':
                r = min(w, h) / 2; dx, dy = (w / 2 - r, 0) if w >= h else (0, h / 2 - r)
                (ax, ay), (bx, by) = rot(-dx, -dy, ang), rot(dx, dy, ang)
                g = LineString([(cx + ax, cy + ay), (cx + bx, cy + by)]).buffer(r, quad_segs=16)
            else:
                g = Polygon([(cx + x, cy + y) for x, y in (rot(-w / 2, -h / 2, ang), rot(w / 2, -h / 2, ang),
                                                            rot(w / 2, h / 2, ang), rot(-w / 2, h / 2, ang))])
            out.append(g)
    return out

def mask_shapes(tree, side='F'):
    """Shapes drawn on the solder mask layer (lines, arcs, rectangles, circles, polygons, text): openings in the mask,
    so bare copper (gold) where there is copper under them - a ring round a screen, arrows, text in copper. Silkscreen
    must stay off them too."""
    out, lay = [], f'{side}.Mask'
    for g in tree:
        if not (isinstance(g, list) and g and str(g[0]).startswith('gr_')):
            continue
        l_ = kid(g, 'layer')
        if not l_ or l_[1] != lay:
            continue
        kind = str(g[0])[3:]
        st = kid(g, 'stroke'); w = kid(st, 'width') if st else kid(g, 'width')
        w = float(w[1]) if w and isinstance(w[1], float) else 0.0
        fill = kid(g, 'fill'); filled = bool(fill) and str(fill[1]) in ('yes', 'solid')
        try:
            if kind == 'line':
                out.append(LineString([tuple(kid(g, 'start')[1:3]), tuple(kid(g, 'end')[1:3])]).buffer(max(w, 0.05) / 2, cap_style=1))
            elif kind == 'arc':
                pts = arc_points(tuple(kid(g, 'start')[1:3]), tuple(kid(g, 'mid')[1:3]), tuple(kid(g, 'end')[1:3]))
                out.append(LineString(pts).buffer(max(w, 0.05) / 2, cap_style=1))
            elif kind in ('rect', 'poly', 'circle'):
                if kind == 'rect':
                    (x1, y1), (x2, y2) = kid(g, 'start')[1:3], kid(g, 'end')[1:3]
                    shp = box(min(x1, x2), min(y1, y2), max(x1, x2), max(y1, y2))
                elif kind == 'poly':
                    shp = Polygon([(p[1], p[2]) for p in kid(g, 'pts')[1:] if p[0] == 'xy'])
                else:
                    cx, cy = kid(g, 'center')[1:3]; ex, ey = kid(g, 'end')[1:3]
                    shp = Point(cx, cy).buffer(math.hypot(ex - cx, ey - cy), quad_segs=32)
                out.append(shp.buffer(w / 2) if filled else shp.exterior.buffer(max(w, 0.05) / 2))
            elif kind == 'text':
                at = kid(g, 'at'); eff = kid(g, 'effects'); fnt = kid(eff, 'font') if eff else None
                sz = kid(fnt, 'size') if fnt else None; th = kid(fnt, 'thickness') if fnt else None
                h = float(sz[2]) if sz else 1.0
                ang = at[3] if len(at) > 3 and isinstance(at[3], float) else 0.0
                for q in text_shapes(str(g[1]), 0, 0, h):
                    q = affinity.rotate(q, -ang, origin=(0, 0))
                    out.append(shapely_translate(q, at[1], at[2]).buffer((float(th[1]) if th else 0.15) / 2))
        except (TypeError, IndexError, ValueError):
            continue
    return [q for q in out if not q.is_empty]

def track_shapes(tree, side='F'):
    """Copper tracks on one side, for the preview only (they're under the solder mask, so print can go over them)."""
    out = []
    for g in kids(tree, 'segment'):
        lay = kid(g, 'layer'); w = kid(g, 'width')
        if lay and lay[1] == f'{side}.Cu' and w:
            st, en = kid(g, 'start'), kid(g, 'end')
            out.append(LineString([tuple(st[1:3]), tuple(en[1:3])]).buffer(w[1] / 2, quad_segs=4))
    for g in kids(tree, 'via'):
        at, sz = kid(g, 'at'), kid(g, 'size')
        if at and sz:
            out.append(Point(at[1], at[2]).buffer(sz[1] / 2, quad_segs=8))
    return out

# ---------------------------------------------------------------- hand-placed panel items
PRINT_LAYER = 'F.SilkS'

def _stroke_w(g):
    st = kid(g, 'stroke')
    w = kid(st, 'width') if st else kid(g, 'width')
    try:
        return max(0.0, float(w[1])) if w else 0.1
    except (TypeError, ValueError):
        return 0.1

def _filled(g):
    f = kid(g, 'fill')
    return bool(f) and str(f[1]) in ('yes', 'solid', 'hatch')

def kicad_print_items(tree):
    """What you added yourself in KiCad on the panel's printed side (F.SilkS): texts, lines, arcs, circles, boxes,
    shapes, and the drawings of footprints such as a logo. Panel Generator keeps them but didn't make them, so the
    preview shows them and Result checks them. Each: dict(kind='text'|'shape', geom=the area it prints, ...)."""
    from shapely.geometry import LineString
    from shapely import affinity
    out = []
    def shape(g, prefix, to_world):
        kind = str(g[0])[len(prefix):]
        w = _stroke_w(g)
        try:
            if kind == 'line':
                return LineString([to_world(*kid(g, 'start')[1:3]), to_world(*kid(g, 'end')[1:3])]).buffer(max(w, 0.05) / 2)
            if kind == 'arc':
                pts = arc_points(tuple(kid(g, 'start')[1:3]), tuple(kid(g, 'mid')[1:3]), tuple(kid(g, 'end')[1:3]))
                return LineString([to_world(x, y) for x, y in pts]).buffer(max(w, 0.05) / 2)
            if kind == 'circle':
                cx, cy = kid(g, 'center')[1:3]; ex, ey = kid(g, 'end')[1:3]
                disk = Point(*to_world(cx, cy)).buffer(math.hypot(ex - cx, ey - cy), quad_segs=32)
            elif kind == 'rect':
                (x1, y1), (x2, y2) = kid(g, 'start')[1:3], kid(g, 'end')[1:3]
                disk = Polygon([to_world(x, y) for x, y in ((x1, y1), (x2, y1), (x2, y2), (x1, y2))])
            elif kind == 'poly':
                pts = [to_world(q[1], q[2]) for q in kid(g, 'pts')[1:] if isinstance(q, list) and q[0] == 'xy']
                if len(pts) < 3:
                    return None
                disk = Polygon(pts).buffer(0)
            else:
                return None
            if _filled(g):
                return disk.buffer(w / 2) if w > 0 else disk
            return disk.boundary.buffer(max(w, 0.05) / 2)
        except (TypeError, ValueError, IndexError):
            return None
    for g in tree[1:] if tree else []:
        if not (isinstance(g, list) and g):
            continue
        head = str(g[0])
        lay = kid(g, 'layer')
        if head == 'footprint':                         # a logo or a symbol placed from a library
            fp = footprint(g)
            for it in g[1:]:
                if isinstance(it, list) and it and str(it[0]).startswith('fp_') and str(it[0]) != 'fp_text':
                    ly = kid(it, 'layer')
                    if ly and ly[1] == PRINT_LAYER:
                        geo = shape(it, 'fp_', fp.world)
                        if geo is not None and not geo.is_empty:
                            out.append(dict(kind='shape', geom=geo, what=f"{fp.ref or 'a footprint'}'s drawing"))
            continue
        if not lay or lay[1] != PRINT_LAYER:
            continue
        if head == 'gr_text':
            eff = kid(g, 'effects') or []
            if kid(g, 'hide') or kid(eff, 'hide') or (len(g) > 3 and 'hide' in g):
                continue
            fnt = kid(eff, 'font') or []
            sz = kid(fnt, 'size'); face = kid(fnt, 'face'); bold = kid(fnt, 'bold')
            just = kid(eff, 'justify') or []
            try:
                h = float(sz[2] if sz and len(sz) > 2 else (sz[1] if sz else 1.0))
                at = kid(g, 'at'); x, y = float(at[1]), float(at[2]); ang = float(at[3]) if len(at) > 3 else 0.0
            except (TypeError, ValueError, IndexError):
                continue
            txt = str(g[1]).replace('\\n', '\n'); lines = txt.split('\n') or ['']   # KiCad writes a new line as \n
            face = face[1] if face else ''
            isbold = bool(bold) and str(bold[1]) != 'no'
            w = max((text_width(ln, h, isbold, face) for ln in lines), default=0.0)
            tall = h + (len(lines) - 1) * h * 1.62
            hj = 'left' if 'left' in just else 'right' if 'right' in just else 'center'
            vj = 'top' if 'top' in just else 'bottom' if 'bottom' in just else 'center'
            x0 = {'left': x, 'right': x - w}.get(hj, x - w / 2)
            y0 = {'top': y, 'bottom': y - tall}.get(vj, y - tall / 2)
            geo = affinity.rotate(box(x0, y0, x0 + w, y0 + tall), -ang, origin=(x, y))
            out.append(dict(kind='text', geom=geo, text=txt, x=x, y=y, h=h, angle=ang, hj=hj, vj=vj, face=face,
                            bold=isbold, what=f"'{txt.splitlines()[0] if txt else ''}'"))
        elif head.startswith('gr_'):
            geo = shape(g, 'gr_', lambda x, y: (x, y))
            if geo is not None and not geo.is_empty:
                out.append(dict(kind='shape', geom=geo, what='a ' + {'line': 'line', 'arc': 'line', 'circle': 'circle',
                                'rect': 'box', 'poly': 'shape'}.get(head[3:], 'drawing')))
    return out

def check_print_items(items, groups, outline, keeps, log):
    """WARN for what you added in KiCad that runs into a hole, under a screw head or over the panel's edge."""
    holes = unary_union([g['geom'] for g in groups]) if groups else None
    rings = [(k.difference(g['geom']), g) for g, k, _ in keeps]
    inside = outline.buffer(-0.5)
    bad = []
    for it in items:
        why = []
        geo = it['geom']
        if holes is not None and geo.intersection(holes).area > 0.01:
            why.append('runs into a hole')
        hit = [g for ring, g in rings if geo.intersection(ring).area > 0.01]
        if hit:
            why.append(f'is under the screw head at {fmt_refs_plain(hit[0])}')
        if not inside.contains(geo):
            why.append('is too near the edge, or over it')
        it['status'] = 'warn' if why else 'ok'
        if why:
            bad.append(f"{it['what']} {' and '.join(why)}")
    for b in bad[:8]:
        log.append(f"WARN  added in KiCad: {b} - move it in KiCad")
    if len(bad) > 8:
        log.append(f"WARN  added in KiCad: {len(bad) - 8} more like that (shown in orange in the preview)")
    if items:
        log.append(f"yours {len(items)} item{'s' if len(items) != 1 else ''} you added in KiCad on the printed side - "
                   f"shown in the preview in blue, checked, and kept")
    return len(bad)

def manual_cutouts(tree, names=None):
    """Cutouts you added in the panel file: PanelParts footprints and anything drawn on Edge.Cuts."""
    out = []
    for idx, node in enumerate(kids(tree, 'footprint')):
        fp = footprint(node)
        fid = 'manual:' + (fp.uuid or f'fp{idx}')
        parts = []
        for x, y, ang, w, h in fp.npth_all():
            wx, wy = fp.world(x, y)
            parts.append((Point(wx, wy).buffer(w / 2, quad_segs=64), (wx, wy, w / 2)) if h is None
                         else (slot_geom(wx, wy, ang, w, h), None))
        parts += [(g, None) for g in edge_shapes(node, 'fp_', fp.world)]
        for g, circ in parts:
            out.append({'id': fid, 'ref': fp.ref, 'rule': 'hand-placed', 'merge': False, 'geom': g, 'manual': True, 'fp': fp,
                        'circle': circ})
    # shapes drawn straight onto the panel's Edge.Cuts (not part of the panelgen group)
    names = names or {}
    for n, (g, _, uid) in enumerate(edge_shapes(tree, 'gr_', detail=True)):
        base = (uid or '').split('#')[0]
        ref = names.get(base, 'drawn shape')
        out.append({'id': f'edited:{ref}' if base in names else f'drawn{n}', 'ref': ref,
                    'rule': 'edited in panel' if base in names else 'hand-drawn', 'merge': False,
                    'geom': g, 'manual': True})
    return out

def added_cutouts(shapes):
    """Holes, rectangles and slots you added in the window. x, y is the middle, in the PCB's own coordinates."""
    out, n = [], {}
    for sh in shapes:
        try:
            kind, x, y = sh.get('kind', 'hole'), float(sh['x']), float(sh['y'])
            if kind == 'hole':
                d = max(0.3, float(sh.get('d', 3.2)))
                geom, circ, what = Point(x, y).buffer(d / 2, quad_segs=64), (x, y, d / 2), 'hole'
            elif kind == 'slot':
                w, h = max(0.3, float(sh.get('w', 10))), max(0.3, float(sh.get('h', 3.2)))
                geom, circ, what = slot_geom(x, y, 0, w, h), None, 'slot'
                if abs(w - h) < 1e-9:
                    circ = (x, y, w / 2)
            else:
                w, h = max(0.3, float(sh.get('w', 20))), max(0.3, float(sh.get('h', 10)))
                geom, circ, what = rounded_box(x - w / 2, y - h / 2, x + w / 2, y + h / 2, float(sh.get('r', 0) or 0)), None, 'rectangle'
        except (KeyError, TypeError, ValueError):
            continue
        n[what] = n.get(what, 0) + 1
        out.append({'id': f"add:{sh['id']}", 'key': f"add:{sh['id']}", 'ref': f"Added {what} {n[what]}", 'rule': f'added {what}',
                    'merge': False, 'geom': geom, 'circle': circ})
    return out

# ---------------------------------------------------------------- checks
def merge_and_check(cutouts, outline, min_web, log, merge_tol=None):
    """Merge touching mergeable cutouts; flag overlaps, thin webs, cutouts off the panel."""
    mergeable = [c for c in cutouts if c['merge']]
    others = [c for c in cutouts if not c['merge']]
    groups = []
    if merge_tol is None:
        merge_tol = max(0.1, min_web)   # a sliver thinner than the minimum web can't be made: join it
    if mergeable:
        # gaps under merge_tol are treated as touching (morphological close, square corners kept)
        h = merge_tol / 2
        slivers = []
        for i, c1 in enumerate(mergeable):
            for c2 in mergeable[i + 1:]:
                if far_apart(c1['geom'], c2['geom'], merge_tol):
                    continue
                d = c1['geom'].distance(c2['geom'])
                if 0.001 < d < 0.1:
                    log.append(f"NOTE  {c1['ref']} and {c2['ref']} miss touching by {d:.3f} mm - "
                               f"merged anyway (one is probably off-grid on the PCB)")
                elif 0.1 <= d < merge_tol:
                    slivers.append(d)
        if slivers:
            log.append(f"NOTE  {len(slivers)} gaps of {min(slivers):.2f}-{max(slivers):.2f} mm between switches are thinner "
                       f"than the {min_web} mm minimum web - joined into one slot")
        u = unary_union([c['geom'].buffer(h, join_style='mitre') for c in mergeable]).buffer(-h, join_style='mitre')
        for poly in (u.geoms if isinstance(u, MultiPolygon) else [u]):
            members = [c for c in mergeable if c['geom'].intersects(poly)]
            refs = {c['ref'] for c in members}
            groups.append({'ids': {c['id'] for c in members}, 'refs': refs,
                           'key': 'slot:' + '+'.join(sorted(c['key'] for c in members)),
                           'member_keys': sorted(c['key'] for c in members), 'geom': poly.simplify(1e-3), 'circle': None, 'manual': False})
            if len(members) > 1:
                b = poly.bounds
                log.append(f"slot  {len(members)} switches merged -> {b[2]-b[0]:.2f} x {b[3]-b[1]:.2f} mm "
                           f"({', '.join(sorted(refs, key=natkey))})")
    groups += [{'ids': {c['id']}, 'refs': {c['ref']}, 'key': c.get('key'), 'member_keys': [c.get('key')],
                'rule': c['rule'], 'geom': c['geom'], 'drawn': c.get('drawn', False), 'circle': c.get('circle'),
                'manual': c.get('manual', False)} for c in others]

    problems = 0
    for g in groups:
        if not outline.contains(g['geom']):
            log.append(f"ERROR {fmt_refs(g)} cutout crosses or sits outside the panel edge"); problems += 1
        else:
            d = outline.exterior.distance(g['geom'])
            if d < min_web:
                log.append(f"WARN  {fmt_refs(g)} only {d:.2f} mm from the panel edge"); problems += 1
    clash = {}
    for i, a in enumerate(groups):
        for b in groups[i + 1:]:
            if a['ids'] & b['ids']:
                continue  # same footprint: spacing is by design
            if far_apart(a['geom'], b['geom'], min_web):
                continue
            d = a['geom'].distance(b['geom'])
            if d == 0 and (a.get('drawn') or b.get('drawn')):
                dr, other = (a, b) if a.get('drawn') else (b, a)
                clash.setdefault(id(dr), (dr, []))[1].append(other)
                continue
            if d == 0:
                log.append(f"ERROR {fmt_refs(a)} overlaps {fmt_refs(b)}"); problems += 1
            elif d < min_web:
                log.append(f"WARN  {d:.2f} mm web between {fmt_refs(a)} and {fmt_refs(b)} (min {min_web})"); problems += 1
    for dr, others in clash.values():
        b = dr['geom'].bounds
        names = sorted({r for o in others for r in o['refs']}, key=natkey)
        what = names[0] if len(names) == 1 else f"{names[0]}..{names[-1]} ({len(names)} parts)"
        log.append(f"ERROR {fmt_refs(dr)} ({b[2]-b[0]:.2f} x {b[3]-b[1]:.2f} mm) overlaps {what}. "
                   f"Old markup? move it off the panel layer. Meant as the cutout? add Panel=skip to the parts it replaces")
        problems += 1
    return groups, problems

def far_apart(g1, g2, d):
    """True when two shapes' boxes are more than d apart, so they can't be closer than d. A quick test before the slow one."""
    a, b = g1.bounds, g2.bounds
    return a[0] - b[2] > d or b[0] - a[2] > d or a[1] - b[3] > d or b[1] - a[3] > d

def natkey(s):
    return [int(t) if t.isdigit() else t for t in re.split(r'(\d+)', s)]

def fmt_refs(g):
    r = sorted(g['refs'], key=natkey)
    c = g['geom'].centroid
    name = r[0] if len(r) == 1 else f"{r[0]}..{r[-1]} slot"
    return f"{name} @({c.x:.2f}, {c.y:.2f})"

# ---------------------------------------------------------------- writing
STROKE = '(stroke (width 0.05) (type solid)) (fill no) (layer "Edge.Cuts")'

def stable_uuid(key, n=0):
    """Same source part -> same ID on every run, so deletions in the panel can be detected."""
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f'panelgen:{key}#{n}'))

def emit_geom(grp, uuids):
    """Cutout group -> list of KiCad Edge.Cuts items. Circles stay true circles."""
    items = []
    g = grp['geom']
    seq = iter(range(1000))
    new_uuid = lambda: stable_uuid(grp['key'], next(seq))
    if grp.get('circle'):
        cx, cy, r = grp['circle']
        u = new_uuid(); uuids.append(u)
        items.append(f'\t(gr_circle (center {fmt(cx)} {fmt(cy)}) (end {fmt(cx + r)} {fmt(cy)}) {STROKE} (uuid "{u}"))')
        return items
    if isinstance(g, Polygon) and not g.interiors and abs(g.area - g.envelope.area) < 1e-6:
        x1, y1, x2, y2 = g.bounds
        u = new_uuid(); uuids.append(u)
        items.append(f'\t(gr_rect (start {fmt(x1)} {fmt(y1)}) (end {fmt(x2)} {fmt(y2)}) {STROKE} (uuid "{u}"))')
        return items
    polys = g.geoms if isinstance(g, MultiPolygon) else [g]
    for p in polys:
        for ring in [p.exterior] + list(p.interiors):
            pts = list(ring.coords)[:-1]
            u = new_uuid(); uuids.append(u)
            xy = ' '.join(f'(xy {fmt(x)} {fmt(y)})' for x, y in pts)
            items.append(f'\t(gr_poly (pts {xy}) {STROKE} (uuid "{u}"))')
    return items

def outline_items(x1, y1, x2, y2, radius, uuids):
    seq = iter(range(100))
    new_uuid = lambda: stable_uuid('outline', next(seq))
    u = new_uuid(); uuids.append(u)
    if radius <= 0:
        return [f'\t(gr_rect (start {fmt(x1)} {fmt(y1)}) (end {fmt(x2)} {fmt(y2)}) {STROKE} (uuid "{u}"))']
    uuids.pop()
    r = radius; items = []
    def line(a, b):
        u = new_uuid(); uuids.append(u)
        items.append(f'\t(gr_line (start {fmt(a[0])} {fmt(a[1])}) (end {fmt(b[0])} {fmt(b[1])}) {STROKE.replace(" (fill no)", "")} (uuid "{u}"))')
    def arc(s, m, e):
        u = new_uuid(); uuids.append(u)
        items.append(f'\t(gr_arc (start {fmt(s[0])} {fmt(s[1])}) (mid {fmt(m[0])} {fmt(m[1])}) (end {fmt(e[0])} {fmt(e[1])}) {STROKE.replace(" (fill no)", "")} (uuid "{u}"))')
    k = r * (1 - math.sqrt(0.5))
    line((x1 + r, y1), (x2 - r, y1)); arc((x2 - r, y1), (x2 - k, y1 + k), (x2, y1 + r))
    line((x2, y1 + r), (x2, y2 - r)); arc((x2, y2 - r), (x2 - k, y2 - k), (x2 - r, y2))
    line((x2 - r, y2), (x1 + r, y2)); arc((x1 + r, y2), (x1 + k, y2 - k), (x1, y2 - r))
    line((x1, y2 - r), (x1, y1 + r)); arc((x1, y1 + r), (x1 + k, y1 + k), (x1 + r, y1))
    return items

def guide_layer(file_text):
    """The layer for guides in the panel file: User.2 if the file has it, otherwise Dwgs.User (every board has it).
    Neither is sent to the manufacturer: Make gerbers plots only GERBER_LAYERS."""
    m = re.search(r'\(layers\b(.*?)\n\t\)', file_text, re.S)
    return 'User.2' if m and '"User.2"' in m.group(1) else 'Dwgs.User'

def body_guides(bodies, groups, anchors):
    """The part-size guides drawn in the window (a jack's nut, a knob, a board), as (shape, name)."""
    at = {an: g for an, g in zip(anchors, groups)}
    out = []
    for o in bodies or []:
        g = at.get(o.get('on'))
        if not g:
            continue
        b = g['geom'].bounds
        cx, cy = (b[0] + b[2]) / 2, (b[1] + b[3]) / 2
        try:
            if o.get('kind') == 'circle':
                d = float(o.get('d', 7.5))
                geom, size = Point(cx, cy).buffer(d / 2, quad_segs=48), f'{d:g} mm'
            else:
                w, h = float(o['w']), float(o['h'])
                mx, my = cx + float(o.get('ox', 0)), cy + float(o.get('oy', 0))
                geom, size = box(mx - w / 2, my - h / 2, mx + w / 2, my + h / 2), f'{w:g} x {h:g} mm'
        except (KeyError, TypeError, ValueError):
            continue
        out.append((geom, f"{fmt_refs_plain(g).split(' @')[0]} part size {size}"))
    return out

def guide_items(guides, layer, uuids):
    """Part markers and part-size guides as dashed outlines with their names, on a layer that is never made into gerbers:
    where an edge jack, a module with no hole, or a jack's nut sits, when you open the panel in KiCad."""
    out, seq = [], iter(range(100000))
    for geom, name in guides:
        polys = geom.geoms if hasattr(geom, 'geoms') else [geom]
        for p in polys:
            if p.is_empty or not hasattr(p, 'exterior'):
                continue
            u = stable_uuid('guide', next(seq)); uuids.append(u)
            xy = ' '.join(f'(xy {fmt(x)} {fmt(y)})' for x, y in list(p.exterior.coords)[:-1])
            out.append(f'\t(gr_poly (pts {xy}) (stroke (width 0.1) (type dash)) (fill no) (layer "{layer}") (uuid "{u}"))')
        if name:
            b = geom.bounds
            u = stable_uuid('guide', next(seq)); uuids.append(u)
            txt = str(name).replace('\\', '\\\\').replace('"', '\\"')
            out.append(f'\t(gr_text "{txt}" (at {fmt(b[0])} {fmt(b[1] - 0.4)} 0) (layer "{layer}") (uuid "{u}") '
                       f'(effects (font (size 1 1) (thickness 0.15)) (justify left bottom)))')
    return out

def header_from(pcb_text, pcb_tree):
    """New board header: copy layers and setup from the source PCB so the stack-up matches."""
    spans = top_level_spans(pcb_text)
    keep = []
    for s, e in spans:
        head = pcb_text[s + 1:s + 20].split()[0]
        if head in ('layers', 'setup'):
            keep.append('\t' + pcb_text[s:e])
    # The file version must match the setup block copied from the PCB: KiCad 10 writes that block in a new way, and a
    # file that says KiCad 9 but has KiCad 10's setup can't be opened by either. So use the PCB's version (never older
    # than KiCad 9's).
    ver, gen = 20241229, '9.0'
    v_ = kid(pcb_tree, 'version')
    try:
        if v_ and int(v_[1]) > ver:
            ver = int(v_[1])
            g_ = kid(pcb_tree, 'generator_version')
            gen = g_[1] if g_ else gen
    except (TypeError, ValueError):
        pass
    return (f'(kicad_pcb\n\t(version {ver})\n\t(generator "panelgen")\n\t(generator_version "{gen}")\n'
            '\t(general\n\t\t(thickness 1.6)\n\t\t(legacy_teardrops no)\n\t)\n\t(paper "A4")\n'
            + '\n'.join(keep) + '\n\t(net 0 "")\n')

def strip_generated(panel_text, panel_tree, extra_uuids=(), keep_uuids=()):
    """Remove items panelgen made last time; keep everything else byte-for-byte."""
    members = set(extra_uuids)
    for g in kids(panel_tree, 'group'):
        if g[1] == GROUP_NAME:
            members |= set(kid(g, 'members')[1:])
    members -= set(keep_uuids)
    spans = top_level_spans(panel_text)
    out, last, n = [], 0, 0
    for s, e in spans:
        chunk = panel_text[s:e]
        m = re.search(r'\(uuid "([^"]+)"\)\s*\)?\s*$', chunk)
        uid = m.group(1) if m else None
        if uid is None and chunk.startswith('(gr_'):
            try:
                u = kid(parse(chunk), 'uuid'); uid = u[1] if u else None
            except Exception:
                uid = None
        is_our_group = chunk.startswith('(group') and f'"{GROUP_NAME}"' in chunk[:40]
        if is_our_group or (uid and uid in members):
            n += 0 if is_our_group else 1
            out.append(panel_text[last:s].rstrip(' \t'))
            last = e
            # swallow trailing newline
            if panel_text[last:last + 1] == '\n': last += 1
    out.append(panel_text[last:])
    body = ''.join(out).rstrip()
    assert body.endswith(')'), "unexpected panel file ending"
    return body[:-1].rstrip() + '\n', n

# ---------------------------------------------------------------- memory of deletions
def item_boxes(tree):
    """(uuid, bbox) of every board-level Edge.Cuts item in a panel file."""
    out = []
    for g in tree:
        if not (isinstance(g, list) and g and str(g[0]).startswith('gr_')):
            continue
        lay = kid(g, 'layer')
        if not lay or lay[1] != 'Edge.Cuts':
            continue
        u = kid(g, 'uuid'); u = u[1] if u else None
        if g[0] == 'gr_circle':
            cx, cy = kid(g, 'center')[1:3]; ex, ey = kid(g, 'end')[1:3]
            r = math.hypot(ex - cx, ey - cy); b = (cx - r, cy - r, cx + r, cy + r)
        elif g[0] == 'gr_poly':
            pts = [(p[1], p[2]) for p in kid(g, 'pts')[1:] if p[0] == 'xy']
            b = (min(p[0] for p in pts), min(p[1] for p in pts), max(p[0] for p in pts), max(p[1] for p in pts))
        elif g[0] == 'gr_rect':
            (ax, ay), (bx, by) = kid(g, 'start')[1:3], kid(g, 'end')[1:3]
            b = (min(ax, bx), min(ay, by), max(ax, bx), max(ay, by))
        else:
            continue
        out.append((u, b))
    return out

def same_box(a, b, tol=0.01):
    return all(abs(p - q) <= tol for p, q in zip(a, b))

def find_deletions(memory, panel_tree, groups, log):
    """Keys of generated cutouts the user deleted in the panel since the last run."""
    present = item_boxes(panel_tree)
    uuids = {u for u, _ in present}
    deleted = {}
    if memory.get('generated'):
        for key, info in memory['generated'].items():
            gone_id = not (set(info['uuids']) & uuids)
            gone_shape = not any(same_box(b, info['box']) for _, b in present)
            if gone_id and gone_shape:
                deleted[key] = info
        return deleted
    # first run on a panel made before this feature: match by shape only
    had_group = any(g[1] == GROUP_NAME for g in kids(panel_tree, 'group'))
    if not had_group:
        return deleted
    missing = [g for g in groups if not any(same_box(b, g['geom'].bounds) for _, b in present)]
    if groups and len(missing) <= max(1, len(groups) // 5):
        for g in missing:
            deleted[g['key']] = describe(g)
        if missing:
            log.append(f"NOTE  first run with deletion memory: matched the panel by shape")
    elif missing:
        log.append(f"NOTE  {len(missing)} cutouts changed since this panel was made; not treating any as deleted")
    return deleted

def find_edits(memory, panel_tree):
    """Generated cutouts whose ID is still in the panel but whose shape you changed (resized/moved)."""
    boxes = {u: b for u, b in item_boxes(panel_tree) if u}
    edited = {}
    for key, info in memory.get('generated', {}).items():
        present = [u for u in info['uuids'] if u in boxes]
        if present and not same_box(boxes[present[0]], info['box']):
            edited[key] = dict(info, box_now=[round(v, 4) for v in boxes[present[0]]])
    return edited

def describe(g):
    b = g['geom'].bounds
    c = g['geom'].centroid
    return {'ref': fmt_refs_plain(g), 'refs': sorted(g['refs'], key=natkey), 'what': g.get('rule', 'slot'),
            'at': [round(c.x, 3), round(c.y, 3)],
            'box': [round(v, 4) for v in b], 'member_keys': g['member_keys']}

def fmt_refs_plain(g):
    r = sorted(g['refs'], key=natkey)
    return r[0] if len(r) == 1 else f"{r[0]}..{r[-1]} slot"

def load_memory(path):
    try:
        return json.load(open(path, encoding='utf-8'))
    except (OSError, ValueError):
        return {}

# ---------------------------------------------------------------- svg template
MARKER_LAYER = 'User.2'

def part_markers(pcb, ids, outline):
    """Where parts that don't get a cutout are (edge-mounted jacks and the like), plus shapes drawn on User.2:
    guides for lining up artwork. Never cut, never printed."""
    out = []
    for fp in map(Footprint, kids(pcb, 'footprint')):
        if fp.uuid not in ids:
            continue
        b = courtyard_box(fp) or (fp.x - 2, fp.y - 2, fp.x + 2, fp.y + 2)
        name = guess_label(fp)[0]
        out.append(dict(geom=box(*b), text=fp.ref + (f' {name}' if name else ''), at=(fp.x, fp.y)))
    for g in edge_shapes(pcb, 'gr_', layer=MARKER_LAYER):
        out.append(dict(geom=g, text='', at=None))
    for node in kids(pcb, 'footprint'):                 # User.2 inside a footprint: a module's outline that moves with it
        fp = footprint(node)
        for g in edge_shapes(node, 'fp_', fp.world, layer=MARKER_LAYER):
            name = guess_label(fp)[0]
            out.append(dict(geom=g, text=fp.ref + (f' {name}' if name else ''), at=(fp.x, fp.y), fid=fp.uuid, ref=fp.ref))
    return [m for m in out if m['geom'].intersects(outline.buffer(5))]

def centre_markers(pcb, edits, outline):
    """A PCB that is the panel: a small circle in the middle of each part on its front (a switch), to line text up with.
    A guide only, never printed; right-click hides one ('marker:<part id>' in the label edits)."""
    out = []
    for fp in map(Footprint, kids(pcb, 'footprint')):
        if fp.layer != 'F.Cu' or (edits.get(f'marker:{fp.uuid}') or {}).get('hide'):
            continue
        b = courtyard_box(fp)
        cx, cy = ((b[0] + b[2]) / 2, (b[1] + b[3]) / 2) if b else (fp.x, fp.y)
        name = guess_label(fp)[0]
        out.append(dict(geom=Point(cx, cy).buffer(0.75, quad_segs=16), text=fp.ref + (f' {name}' if name else ''),
                        at=(cx, cy), fid=fp.uuid, ref=fp.ref, centre=True))
    return [m for m in out if outline.buffer(1).contains(Point(m['at']))]

def write_svg(path, x1, y1, x2, y2, shapes, labels=(), a=None):
    markers = getattr(a, '_markers', []) if a is not None else []
    """1:1 template for Inkscape. 1 unit = 1 mm, and the page sits at the panel's own KiCad coordinates, so anything
    drawn on the Artwork layer lands exactly there when it's imported back."""
    w, h = x2 - x1, y2 - y1
    L = lambda i, label, extra='': (f'<g inkscape:groupmode="layer" id="{i}" inkscape:label="{label}"{extra}>')
    parts = ['<?xml version="1.0" encoding="UTF-8"?>',
             '<svg xmlns="http://www.w3.org/2000/svg" xmlns:inkscape="http://www.inkscape.org/namespaces/inkscape" '
             'xmlns:sodipodi="http://sodipodi.sourceforge.net/DTD/sodipodi-0.dtd" '
             f'width="{fmt(w)}mm" height="{fmt(h)}mm" viewBox="{fmt(x1)} {fmt(y1)} {fmt(w)} {fmt(h)}">',
             '<sodipodi:namedview inkscape:document-units="mm" pagecolor="#d4d8dc" inkscape:pageopacity="1" '
             'inkscape:pagecheckerboard="false" showgrid="true">'
             '<inkscape:grid id="grid1" type="xygrid" units="mm" spacingx="1" spacingy="1" empspacing="5" '
             f'originx="0" originy="0" visible="true" enabled="true"/></sodipodi:namedview>',
             L('artwork', 'Artwork') + '</g>',
             L('panel', 'Panel cutouts (guide - rebuilt every Generate)', ' fill="none" stroke="#d40000" stroke-width="0.15"'),
             f'<rect x="{fmt(x1)}" y="{fmt(y1)}" width="{fmt(w)}" height="{fmt(h)}"/>']
    for grp in shapes:
        g = grp['geom']
        if grp.get('circle'):
            cx, cy, r = grp['circle']
            parts.append(f'<circle cx="{fmt(cx)}" cy="{fmt(cy)}" r="{fmt(r)}"/>')
        else:
            for p in (g.geoms if isinstance(g, MultiPolygon) else [g]):
                d = 'M' + ' L'.join(f'{fmt(x)},{fmt(y)}' for x, y in list(p.exterior.coords)[:-1]) + ' Z'
                parts.append(f'<path d="{d}"/>')
    parts += ['</g>']
    if markers:
        parts.append(L('markers', 'Part markers (guide - not printed or cut)',
                       ' fill="none" stroke="#1f6feb" stroke-width="0.2" stroke-dasharray="0.8,0.5"'))
        for mk in markers:
            g = mk['geom']
            for p in (g.geoms if hasattr(g, 'geoms') else [g]):
                d = 'M' + ' L'.join(f'{fmt(x)},{fmt(y)}' for x, y in list(p.exterior.coords)[:-1]) + ' Z'
                parts.append(f'<path d="{d}"/>')
            if mk['at']:
                x, y = mk['at']
                parts.append(f'<path d="M{fmt(x - 1.5)},{fmt(y)} L{fmt(x + 1.5)},{fmt(y)} M{fmt(x)},{fmt(y - 1.5)} L{fmt(x)},{fmt(y + 1.5)}" stroke-dasharray="none"/>')
            if mk['text']:
                bx = g.bounds
                t = mk['text'].replace('&', '&amp;').replace('<', '&lt;')
                parts.append(f'<text x="{fmt((bx[0] + bx[2]) / 2)}" y="{fmt(bx[3] + 2.2)}" font-family="sans-serif" '
                             f'font-size="1.8" text-anchor="middle" fill="#1f6feb" stroke="none">{t}</text>')
        parts.append('</g>')
    auto = getattr(a, '_auto', []) if a is not None else []
    if auto:
        parts.append(L('auto', 'Auto artwork (made by Panel Generator - not imported)', ' style="display:inline;opacity:0.5"'))
        for p in auto:
            d = 'M' + ' L'.join(f'{fmt(x)},{fmt(y)}' for x, y in list(p.exterior.coords)[:-1]) + ' Z'
            parts.append(f'<path d="{d}" fill="#000" stroke="none"/>')
        parts.append('</g>')
    if labels:
        fam = (a.label_font or 'sans-serif').replace('"', '')
        parts.append(L('labels', 'Labels (made by Panel Generator - not imported)', ' style="display:inline;opacity:0.5"'))
        parts.append(f'<g font-family="{fam}" text-anchor="middle" dominant-baseline="central" fill="#000"'
                     + (' font-weight="bold"' if a.label_bold == 'on' else '') + '>')
        for lb in labels:
            t = lb['text'].replace('&', '&amp;').replace('<', '&lt;')
            parts.append(f'<text x="{fmt(lb["x"])}" y="{fmt(lb["y"])}" font-size="{fmt(lb["h"] * 1.4)}">{t}</text>')
        parts += ['</g>', '</g>']
    # the red cutouts go on top, so filled artwork can't hide them
    pi = next(i for i, p in enumerate(parts) if 'id="panel"' in p)
    pe = parts.index('</g>', pi) + 1
    panel_layer = parts[pi:pe]; del parts[pi:pe]
    parts += panel_layer + ['</svg>']
    guide = re.compile(r'^<(rect|circle|ellipse|path|polygon|polyline|line|text|g)\b(?![^>]*inkscape:groupmode="layer")')
    parts = [guide.sub(lambda m: f'<{m.group(1)} class="{GUIDE_CLASS}"', p, count=1) if i > 3 else p for i, p in enumerate(parts)]
    open(path, 'w', encoding='utf-8').write('\n'.join(parts))

def artwork_path_for(out_path):
    return side_path(out_path, '_artwork.svg')

_courtyards = {}

def courtyard_box(fp):
    """World bounding box of a footprint's courtyard, or None."""
    hit = _courtyards.get(id(fp.node))
    if hit and hit[0] is fp.node:
        return hit[1]
    res = _courtyard_box(fp)
    _courtyards[id(fp.node)] = (fp.node, res)
    return res

def _courtyard_box(fp):
    pts = []
    for g in fp.node:
        if not (isinstance(g, list) and g and str(g[0]).startswith('fp_')):
            continue
        lay = kid(g, 'layer')
        if not lay or not str(lay[1]).endswith('CrtYd'):
            continue
        if g[0] == 'fp_circle':
            cx, cy = kid(g, 'center')[1:3]; ex, ey = kid(g, 'end')[1:3]
            r = math.hypot(ex - cx, ey - cy)
            local = [(cx - r, cy - r), (cx + r, cy - r), (cx + r, cy + r), (cx - r, cy + r)]
        elif g[0] == 'fp_poly':
            local = [(p[1], p[2]) for p in kid(g, 'pts') if p[0] == 'xy']
        elif g[0] == 'fp_rect':
            (sx, sy), (ex, ey) = kid(g, 'start')[1:3], kid(g, 'end')[1:3]
            local = [(sx, sy), (ex, sy), (ex, ey), (sx, ey)]
        else:
            local = [tuple(kid(g, k)[1:3]) for k in ('start', 'mid', 'end') if kid(g, k)]
        pts += [fp.world(x, y) for x, y in local]
    if not pts:
        return None
    xs, ys = zip(*pts)
    return min(xs), min(ys), max(xs), max(ys)

def check_rails(pcb, tpl, x1, y1, x2, y2, log, bad=None):
    """Eurorack: nothing may sit in the rail zones behind the panel. Returns the number of problems."""
    top, bottom = y1 + ER_RAIL, y2 - ER_RAIL
    n = 0
    try:   # a PCB outline drawn on the board itself (the template's own outline is always clear)
        bx1, by1, bx2, by2 = board_outline(pcb)
        if by1 < top - 1e-3 or by2 > bottom + 1e-3 or bx1 < x1 - 1e-3 or bx2 > x2 + 1e-3:
            log.append(f"ERROR the PCB outline goes outside the area between the rails "
                       f"({x2 - x1 - 2 * ER_PCB_INSET:g} x {bottom - top:g} mm) - it won't fit in a case"); n += 1
    except SystemExit:
        pass
    for fp in map(Footprint, kids(pcb, 'footprint')):
        if fp.uuid == tpl.uuid:
            continue
        b = courtyard_box(fp)
        if not b:
            if not fp.props.get('Reference', '').startswith(('PNL', '#')):
                log.append(f"NOTE  {fp.ref} has no courtyard, so it wasn't checked against the rails")
            continue
        over = max(top - b[1], b[3] - bottom)
        if over > 1e-3:
            where = 'top' if top - b[1] >= b[3] - bottom else 'bottom'
            log.append(f"ERROR {fp.ref} @({fp.x:.2f}, {fp.y:.2f}) reaches {over:.2f} mm into the {where} rail zone - it will hit the rail"); n += 1
            if bad is not None:
                bad.append((fp.ref, b))
    return n

SCREW_RULES = ('Mounting hole', 'case screw', 'case slot', 'rail hole', 'rail slot')

def screw_keepouts(groups, a):
    """Where screw heads will sit on the front of the panel: [(group, keep-out shape, head size)]. A screw's head is
    wider than its hole, so text or artwork right next to a mounting hole ends up under the head."""
    mode = str(a.screw_head or 'auto').strip().lower()
    if mode in ('off', 'none', '0', ''):
        return []
    try:
        fixed = None if mode == 'auto' else float(mode)
    except ValueError:
        fixed = None
    out = []
    for g in groups:
        keys = [str(k) for k in (g.get('member_keys') or [g.get('key')]) if k]
        if not (g.get('rule') in SCREW_RULES or any(':mount' in k for k in keys)):
            continue
        b = g['geom'].bounds
        hole = min(b[2] - b[0], b[3] - b[1])
        head = fixed if fixed else 2 * hole
        if head <= hole + 0.01:
            continue
        out.append((g, g['geom'].buffer((head - hole) / 2, quad_segs=32), head))
    return out

def check_keepouts(keeps, placed, art, log):
    """WARN for labels and artwork under a screw head. Returns [(shape, covered?)] for the preview."""
    res = []
    for g, k, head in keeps:
        ring = k.difference(g['geom'])
        hit = []
        for L in placed:
            if box(*label_rect(L)).intersection(ring).area > 0.01:
                L['status'] = 'warn'
                hit.append(f"'{L['text']}'")
        if any(p.intersection(ring).area > 0.05 for p in art if hasattr(p, 'intersection')):
            hit.append('artwork')
        if hit:
            log.append(f"WARN  screw head at {fmt_refs_plain(g)} ({head:g} mm) would cover {', '.join(hit)} - move it, "
                       f"or set Screw heads in the Panel tab")
        res.append((k, bool(hit)))
    return res

def fill_preview(pv, groups, outline, panel_box, a, log, problems, eurorack, pcb_box, rail_bad, uncut=(), cutouts=(), fps=None, **extra):
    """Geometry for the window's live preview, each cutout marked ok / warn / error."""
    status = ['ok'] * len(groups)
    def mark(i, st):
        if status[i] != 'error':
            status[i] = st
    edge = outline.exterior
    for i, g in enumerate(groups):
        if not outline.buffer(1e-6).contains(g['geom']):
            mark(i, 'error')
        elif edge.distance(g['geom']) < a.min_web - 1e-6:
            mark(i, 'warn')
        elif str(g.get('key') or '').startswith('case:') and edge.distance(g['geom']) < a.screw_dia - 1e-6:
            mark(i, 'warn')
    for i in range(len(groups)):
        for j in range(i + 1, len(groups)):
            gi, gj = groups[i]['geom'], groups[j]['geom']
            if far_apart(gi, gj, a.min_web):
                continue
            if gi.intersects(gj):
                mark(i, 'error'); mark(j, 'error')
            elif gi.distance(gj) < a.min_web - 1e-6:
                mark(i, 'warn'); mark(j, 'warn')
    for i, g in enumerate(groups):             # a PCB that is the panel: its own cutouts are as you made them
        if str(g.get('key') or '').startswith('board:'):
            status[i] = 'ok'
    pv.update(outline=outline, panel_box=panel_box, pcb_box=pcb_box, eurorack=eurorack, rail=ER_RAIL,
              rail_bad=rail_bad, uncut=list(uncut), log=list(log), problems=problems, label_font=a.label_font,
              label_bold=a.label_bold == 'on', **extra,
              shapes=[dict(geom=g['geom'], label=fmt_refs_plain(g), rule=g.get('rule') or 'slot', key=g.get('key'), anchor=an,
                           manual=g.get('manual', False), status=st, points=part_points(g, cutouts, fps))
                      for g, st, an in zip(groups, status, group_anchors(groups))])

# footprint names that usually mean "this pokes through the panel"
PANEL_HINTS = re.compile(r'jack|audio|potentiometer|(^|[_\W])pot|encoder|switch|(^|[_\W])sw[_\W]|button|toggle|tact|'
                         r'(^|[_\W])led|tft|oled|lcd|display|screen|din[_-]?5|midi|slider|fader|knob')

def parts_without_cutouts(pcb, cutouts, tpl, log, found=None, ignore=None, none_ids=frozenset()):
    """CHECK lines for parts that look like they go through the panel but got no cutout."""
    covered_ids = {c['id'] for c in cutouts}
    geoms = [c['geom'] for c in cutouts if c.get('geom') is not None]
    missing = {}
    for fp in map(Footprint, kids(pcb, 'footprint')):
        if (tpl and fp.uuid == tpl.uuid) or fp.uuid in covered_ids or 'Panel' in fp.props:
            continue
        if ignore and fp.uuid in ignore:
            continue
        if fp.uuid in none_ids:
            continue
        name = fp.lib.split(':')[-1]
        if not PANEL_HINTS.search(name.lower()) or 'mountinghole' in name.lower():
            continue
        b = courtyard_box(fp)
        spot = box(*b) if b else Point(fp.x, fp.y).buffer(1)
        if any(g.intersects(spot) for g in geoms):      # e.g. a window drawn over it on User.1
            continue
        missing.setdefault(name, []).append(fp)
        if found is not None:
            found.append((fp.ref, b or (fp.x - 2, fp.y - 2, fp.x + 2, fp.y + 2), fp.uuid))
    for name, fps in sorted(missing.items()):
        log.append(f"CHECK no cutout for {', '.join(sorted((f.ref for f in fps), key=natkey))} ({name}) - there's no rule for this footprint")
    if missing:
        log.append("NOTE  if a part above pokes through the panel, give it a cutout: draw it on User.1, add a Panel field "
                   "(e.g. circle:6.2), or add a rule to panel_rules.json. If it doesn't need one, click it in the preview "
                   "(or add Panel=skip to it)")
    return missing

# ---------------------------------------------------------------- labels
COMPONENT_VALUE = re.compile(r'^\d+([.,]\d+)?\s*[pnuµmkKMGR]\d*[a-zA-ZΩ]{0,3}$')       # 10K, 100nF, 4K7, 220R
PART_NUMBER = re.compile(r'^[A-Z]{2,}[A-Z0-9-]*\d{2,}[A-Z0-9-]*$')                       # ILI9341, NE5532, TL072
GENERIC_VALUE = re.compile(r'^(~|led|pot(entiometer)?|jack|switch|encoder|button|display|screen|tft|oled|lcd|'
                           r'audiojack\w*|conn\w*|sw|rotary\w*|r_pot\w*|toggle|push|spdt|dpdt)$', re.I)
DESIGNATOR = re.compile(r'^[A-Z]{1,4}\d+[A-Z]?$')                                         # SW3, RV1, J2, TFT1
# standard reference prefixes: 'RV1' is a designator, but 'AMT1' or 'FX1' is a name someone gave the part
REF_PREFIXES = {'A', 'B', 'BT', 'BAT', 'BZ', 'C', 'CN', 'CON', 'CP', 'D', 'DS', 'DISP', 'E', 'ENC', 'F', 'FB', 'FL',
                'H', 'HS', 'IC', 'J', 'JP', 'K', 'L', 'LCD', 'LED', 'LS', 'M', 'MH', 'MK', 'MOD', 'NT', 'OLED', 'P',
                'POT', 'PS', 'Q', 'R', 'RN', 'RV', 'S', 'SW', 'T', 'TFT', 'TH', 'TP', 'U', 'VR', 'X', 'Y', 'Z'}

def guess_label(fp):
    """(text, where it came from): a Label field, else a Value that reads like a name, else a named Reference."""
    for k in ('Label', 'Panel Label', 'label'):
        if fp.props.get(k, '').strip():
            return fp.props[k].strip(), 'Label field'
    v = fp.props.get('Value', '').strip()
    if v and '_' not in v and not GENERIC_VALUE.match(v) and not COMPONENT_VALUE.match(v) and not PART_NUMBER.match(v):
        return v, 'Value'
    r = fp.ref.strip()
    prefix = re.sub(r'\d+[A-Z]?$', '', r)
    if r and not any(ch in r for ch in '*?') and prefix and (not DESIGNATOR.match(r) or prefix not in REF_PREFIXES):
        return re.sub(r'(?<=[A-Za-z])\d+$', '', r), 'Reference'
    return '', ''

def skipped_label(fp):
    """When guess_label finds nothing: (the text it passed over, why), so the window can say so."""
    v = fp.props.get('Value', '').strip()
    if v and v != '~':
        why = ('is a component value' if COMPONENT_VALUE.match(v) else 'is a generic name' if GENERIC_VALUE.match(v)
               else 'looks like a part name')
        return v, why
    if fp.ref.strip():
        return fp.ref.strip(), 'is a standard reference'
    return '', ''

KICAD_EM = 1.4      # KiCad draws TrueType text with an em square 1.4 x the text size (outline_font.h)
_font_files = {}

def font_file(family, bold=False):
    """Path of an installed TrueType/OpenType font, or None."""
    key = (family.lower(), bold)
    if key in _font_files:
        return _font_files[key]
    path = None
    if sys.platform == 'darwin':
        _font_files[key] = mac_font_file(family, bold)
        return _font_files[key]
    try:
        import winreg
        hits = []
        for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
            try:
                k = winreg.OpenKey(hive, r'SOFTWARE\Microsoft\Windows NT\CurrentVersion\Fonts')
            except OSError:
                continue
            i = 0
            while True:
                try:
                    name, val, _ = winreg.EnumValue(k, i)
                except OSError:
                    break
                i += 1
                base = re.sub(r'\s*\((TrueType|OpenType)\)$', '', name).strip().lower()
                if base == family.lower() or base == family.lower() + (' bold' if bold else ' regular'):
                    if not os.path.isabs(val):
                        val = os.path.join(os.environ.get('WINDIR', r'C:\Windows'), 'Fonts', val)
                    hits.append((('bold' in base) == bold, val))
        if hits:
            path = sorted(hits, reverse=True)[0][1]
    except ImportError:
        import subprocess
        try:
            r = subprocess.run(['fc-match', '-f', '%{file}', f'{family}:bold' if bold else family],
                               capture_output=True, text=True, timeout=10)
            if r.returncode == 0 and r.stdout and family.lower().split()[0] in r.stdout.lower().replace('-', ' ').replace('_', ' '):
                path = r.stdout.strip()
        except (OSError, subprocess.TimeoutExpired):
            pass
    _font_files[key] = path if path and os.path.exists(path) else None
    return _font_files[key]

_mac_fonts = None

def mac_font_file(family, bold):
    """A Mac font by its family name: the font folders are read once, with each file's own family and style names."""
    global _mac_fonts
    if _mac_fonts is None:
        _mac_fonts = []
        try:
            from PIL import ImageFont
        except ImportError:
            return None
        dirs = [os.path.expanduser('~/Library/Fonts'), '/Library/Fonts', '/System/Library/Fonts',
                '/System/Library/Fonts/Supplemental']
        for d in dirs:
            for root, _, files in os.walk(d):
                for fn in files:
                    if not fn.lower().endswith(('.ttf', '.otf', '.ttc')):
                        continue
                    f = os.path.join(root, fn)
                    for index in range(4 if fn.lower().endswith('.ttc') else 1):
                        try:
                            fam, style = ImageFont.truetype(f, 12, index=index).getname()
                        except Exception:
                            break
                        _mac_fonts.append(((fam or '').lower(), (style or '').lower(), f, index))
    fam = family.lower()
    hits = [(('bold' in st) == bold, st in ('regular', 'bold', 'book', 'roman', 'medium'), f) for fa, st, f, i in _mac_fonts
            if fa == fam and i == 0]
    return sorted(hits, reverse=True)[0][2] if hits else None

def text_width(text, h, bold=False, font=''):
    """Width of a label in mm. Measured from the real font when it can be found; KiCad's own font runs about
    0.8 x the text size per character (an estimate)."""
    if font:
        f = font_file(font, bold)
        if f:
            try:
                from PIL import ImageFont
                return ImageFont.truetype(f, 1000).getlength(text) / 1000 * h * KICAD_EM
            except Exception:
                pass
        return max(1, len(text)) * h * KICAD_EM * 0.75          # unknown font: assume a wide-ish one
    return max(1, len(text)) * h * (0.9 if bold else 0.8)

def make_labels(pcb, cutouts, groups, outline, a, edits, log, no_hole=(), clear=None, texts=(), pcb_labels=True):
    """Labels for every part that has a cutout, and for parts marked as needing none (edge jacks, a reset button
    behind the panel): (labels to place, table rows for the window)."""
    fps = {fp.uuid: fp for fp in map(Footprint, kids(pcb, 'footprint')) if fp.uuid}
    fps.update({c['id']: c['fp'] for c in cutouts if c.get('fp')})      # parts placed on the panel itself
    own = {}
    for c in cutouts:
        if c.get('shadow') or c['id'] not in fps or ':mount' in c.get('key', '') or c['rule'] == 'Mounting hole':
            continue
        own.setdefault(c['id'], []).append(c)
    if not pcb_labels:
        own = {}
    ob_px, pb = {}, outline.bounds
    for fp in map(Footprint, kids(pcb, 'footprint')) if pcb_labels else []:
        if fp.uuid in no_hole and fp.uuid not in own:
            b = courtyard_box(fp) or (fp.x - 2, fp.y - 2, fp.x + 2, fp.y + 2)
            if not box(*b).intersects(outline):
                continue
            own[fp.uuid], fps[fp.uuid] = [], fp
            ob_px[fp.uuid] = (max(b[0], pb[0]), max(b[1], pb[1]), min(b[2], pb[2]), min(b[3], pb[3]), b[1] < pb[1], b[3] > pb[3])
    key_group = {k: g for g in groups for k in (g.get('member_keys') or []) if k}
    h, gap, bold = a.label_size, a.label_gap, a.label_bold == 'on'
    placed, rows = [], []
    for fid, cs in own.items():
        fp, e = fps[fid], edits.get(fid, {})
        guess, src = guess_label(fp)
        text = e['text'] if e.get('text') is not None else guess
        row = dict(fid=fid, ref=fp.ref + (' (panel)' if fid.startswith('manual:') else ' (no hole)' if fid in ob_px else ''), guess=guess, source=src, text=text, hide=bool(e.get('hide')),
                   skipped=skipped_label(fp) if not guess else ('', ''),
                   pos=e.get('pos', ''), dx=e.get('dx', 0.0), dy=e.get('dy', 0.0),
                   gap=e.get('gap') if isinstance(e.get('gap'), (int, float)) else None,
                   kind=part_kind(cs[0], fp) if cs else 'no hole', scale=e.get('scale'), io=e.get('io'))
        rows.append(row)
        if not text.strip() and not row['hide'] and row['skipped'][0]:
            log.append(f"CHECK no label for {fp.ref}: \"{row['skipped'][0]}\" {row['skipped'][1]}, so it isn't used. "
                       f"Type one in Edit labels, or add a Label field to the part in KiCad")
        if row['hide'] or not text.strip():
            continue
        if a.label_caps == 'on':
            text = text.upper()
        pos = e.get('pos') if e.get('pos') in ('above', 'below') else a.label_pos
        if fid in ob_px:                          # no hole: label the part's outline, on the side inside the panel
            *ob, off_top, off_bottom = ob_px[fid]
            if not e.get('pos') and off_top != off_bottom:
                pos = 'below' if off_top else 'above'
            grp, gb = None, ob
        else:
            ob = unary_union([c['geom'] for c in cs]).bounds
            grp = next((key_group[c['key']] for c in cs if c.get('key') in key_group), None)
            gb = grp['geom'].bounds if grp else ob
            circ = next((c['circle'] for c in cs if c.get('circle')), None)
            if clear and fid in clear and circ:       # a pot: start the gap outside its knob and scale
                R = clear[fid]
                ob = gb = (circ[0] - R, circ[1] - R, circ[0] + R, circ[1] + R)
        if grp and len(grp.get('member_keys') or []) > 1 and not e.get('pos'):
            at_top, at_bottom = abs(ob[1] - gb[1]) < 0.05, abs(ob[3] - gb[3]) < 0.05
            if at_top != at_bottom:               # a key in a merged slot: label on its own side of the slot
                pos = 'above' if at_top else 'below'
        g_ = gap if row['gap'] is None else row['gap']
        ax = (ob[0] + ob[2]) / 2
        ay = gb[1] - g_ - h / 2 if pos == 'above' else gb[3] + g_ + h / 2
        if fid in ob_px:                          # a part running off the panel edge: that side's label sits inside the edge
            if pos == 'above' and off_top:
                ay = pb[1] + g_ + h / 2
            elif pos == 'below' and off_bottom:
                ay = pb[3] - g_ - h / 2
        if fid in ob_px and not e.get('pos'):     # no hole: the first of this side, the other side, or on the part
            w0 = text_width(text, h, bold, a.label_font)
            other = gb[3] + g_ + h / 2 if pos == 'above' else gb[1] - g_ - h / 2
            fits = lambda y: outline.contains(box(ax - w0 / 2, y - h / 2, ax + w0 / 2, y + h / 2)) and \
                not any(box(ax - w0 / 2, y - h / 2, ax + w0 / 2, y + h / 2).intersects(g['geom']) for g in groups)
            ay = next((y for y in (ay, other, (gb[1] + gb[3]) / 2) if fits(y)), ay)
        elif not e.get('pos') and not (grp and len(grp.get('member_keys') or []) > 1):
            # the usual side runs into a cutout or off the panel: use the other side if that's clear
            w0 = text_width(text, h, bold, a.label_font)
            bx_ = lambda y: box(ax - w0 / 2, y - h / 2, ax + w0 / 2, y + h / 2)
            bad = lambda y: not outline.contains(bx_(y)) or any(bx_(y).intersects(g['geom']) for g in groups)
            other = gb[3] + g_ + h / 2 if pos == 'above' else gb[1] - g_ - h / 2
            if bad(ay) and not bad(other):
                ay = other
        x, y = ax + row['dx'], ay + row['dy']
        placed.append(dict(fid=fid, ref=fp.ref, text=text, x=round(x, 4), y=round(y, 4), auto=(round(ax, 4), round(ay, 4)),
                           h=h, w=text_width(text, h, bold, a.label_font), status='ok'))
    for t in texts:                               # text you added in the preview
        if not str(t.get('text', '')).strip():
            continue
        tx = t['text'].upper() if a.label_caps == 'on' else t['text']
        th = float(t.get('size') or h)
        tw = text_width(tx, th, bold, a.label_font)
        # a text in a block of lines is held by its left (or right) end, so the lines start exactly level in KiCad
        # whatever the real width of each line is; its middle (for checks and boxes) is worked out from the width
        al = t.get('align') if t.get('align') in ('left', 'right') else None
        mx = t['x'] + (tw / 2 if al == 'left' else -tw / 2 if al == 'right' else 0)
        dr = t.get('dir') if t.get('dir') in TEXT_DIRS else None
        extra = dict(align=al, ax=round(t['x'], 4)) if al else {}
        if dr:                                    # stacked or on its side: held by its middle, like the title
            extra = dict(dir=dr)
            if dr == 'stacked':
                tw = max([text_width(ch, th, bold, a.label_font) for ch in tx if ch.strip()] or [th])
                extra['bh'] = round((len(tx) - 1) * th * STACK_PITCH + th, 4)
            else:
                tw, extra['bh'] = th, round(tw, 4)
        placed.append(dict(fid='text:' + t['id'], ref='your text', text=tx, x=round(mx, 4), y=round(t['y'], 4),
                           auto=(round(mx, 4), round(t['y'], 4)), h=th, w=tw, status='ok', own=True, **extra))
    # checks: over a cutout, off the panel, on top of another label (sizes are estimates)
    holes = [g['geom'] for g in groups]
    boxes = [box(*label_rect(L)) for L in placed]
    for i, (L, b) in enumerate(zip(placed, boxes)):
        if any(b.intersects(g) for g in holes):
            L['status'] = 'warn'; log.append(f"WARN  label '{L['text']}' ({L['ref']}) runs into a cutout - move it, or set it above/below in Edit labels")
        elif not outline.contains(b):
            L['status'] = 'warn'; log.append(f"WARN  label '{L['text']}' ({L['ref']}) goes off the edge of the panel")
        for j in range(i + 1, len(placed)):
            if b.intersects(boxes[j]):
                L['status'] = placed[j]['status'] = 'warn'
                log.append(f"WARN  labels '{L['text']}' ({L['ref']}) and '{placed[j]['text']}' ({placed[j]['ref']}) overlap")
    rows.sort(key=lambda r: natkey(r['ref']))
    return placed, rows

def label_items(placed, a, uuids, log=None):
    font = f'(face "{a.label_font}") ' if a.label_font else ''
    bold = ' (bold yes)' if a.label_bold == 'on' else ''
    out = []
    for L in placed:
        if L.get('dir') == 'stacked':
            # one KiCad text for each letter, so the letters are exactly where the preview shows them. KiCad can't
            # give them back as one text, so change a stacked text in Panel Generator, not in KiCad.
            L['split'] = True
            for n, (ch, x, y) in enumerate(stacked_letters(L)):
                one = dict(L, text=ch, x=x, y=y, fid=f"{L['fid']}#{n}"); one.pop('dir', None); one.pop('bh', None)
                out += label_items([one], a, uuids, log)
            continue
        miss = missing_chars(L['text'], a.label_font, a.label_bold == 'on') if a.label_font else set()
        if miss:
            # KiCad would print an empty box for each character the font hasn't got: put the text on as shapes, with
            # those characters from a font that has them. It can't be retyped in KiCad, but it moves as a group.
            polys = (label_shapes(L, a.label_font, a.label_bold == 'on') if L.get('dir') else
                     _text_shapes(L['text'], L.get('ax', L['x']), L['y'], L['h'], a.label_font,
                                  a.label_bold == 'on', align=L.get('align')))
            if polys:
                L['drawn'] = True
                for n, p in enumerate(q for poly in polys for q in fracture(poly)):
                    u = stable_uuid('labelpoly:' + L['fid'], n); uuids.append(u)
                    xy = ' '.join(f'(xy {fmt(x)} {fmt(y)})' for x, y in list(p.exterior.coords)[:-1])
                    out.append(f'\t(gr_poly (pts {xy}) (stroke (width 0) (type solid)) (fill yes) (layer "F.SilkS") (uuid "{u}"))')
                if log is not None:
                    log.append(f"NOTE  '{L['text']}': {a.label_font} has no {' '.join(sorted(miss))} - put on as shapes, "
                               f"with those from another font (change it in Panel Generator, not in KiCad)")
                continue
        u = stable_uuid('label:' + L['fid'], 0); uuids.append(u); L['uuid'] = u
        txt = L['text'].replace('\\', '\\\\').replace('"', '\\"')
        al = L.get('align')
        just = f' (justify {al})' if al else ''
        out.append(f'\t(gr_text "{txt}" (at {fmt(L.get("ax", L["x"]))} {fmt(L["y"])} {KICAD_ANGLE.get(L.get("dir"), 0)}) (layer "F.SilkS") (uuid "{u}") '
                   f'(effects (font {font}(size {fmt(L["h"])} {fmt(L["h"])}) (thickness {fmt(L["h"] * (0.2 if a.label_bold == "on" else 0.15))}){bold}){just}))')
    return out

def label_changes_in_panel(tree, memory, edits, log):
    """Labels you moved, retyped or deleted in KiCad since the last run: folded into the label edits."""
    if memory.get('settings', {}).get('labels') != 'on':
        return
    texts = {kid(g, 'uuid')[1]: g for g in kids(tree, 'gr_text') if kid(g, 'uuid')}
    for fid, info in memory.get('labels_generated', {}).items():
        g = texts.get(info['uuid'])
        e = edits.setdefault(fid, {})
        if g is None:
            if not e.get('hide'):
                e['hide'] = True
                log.append(f"label {info['ref']} '{info['text']}' deleted in the panel - now hidden (tick it in Edit labels to bring it back)")
            continue
        at = kid(g, 'at')
        if abs(at[1] - info['at'][0]) > 0.01 or abs(at[2] - info['at'][1]) > 0.01:
            e['dx'] = round(at[1] - info['auto'][0], 4); e['dy'] = round(at[2] - info['auto'][1], 4)
            log.append(f"label {info['ref']} '{info['text']}' moved in the panel - kept where you put it")
        if g[1] != info['text']:
            e['text'] = g[1]
            log.append(f"label {info['ref']} changed to '{g[1]}' in the panel - kept")
    for fid in [f for f, e in edits.items() if not e]:
        edits.pop(fid)

def text_changes_in_panel(tree, memory, texts, log):
    """Your own texts moved, retyped or deleted in KiCad since the last run: kept."""
    have = {kid(g, 'uuid')[1]: g for g in kids(tree, 'gr_text') if kid(g, 'uuid')}
    by_id = {t['id']: t for t in texts}
    for tid, info in memory.get('texts_generated', {}).items():
        t = by_id.get(tid)
        if t is None:
            continue
        g = have.get(info['uuid'])
        if g is None:
            texts.remove(t)
            log.append(f"text  '{info['text']}' deleted in the panel - removed")
            continue
        at = kid(g, 'at')
        if abs(at[1] - info['at'][0]) > 0.01 or abs(at[2] - info['at'][1]) > 0.01:
            t['x'], t['y'] = round(at[1], 4), round(at[2], 4)
            log.append(f"text  '{info['text']}' moved in the panel - kept where you put it")
        if g[1] != info['text']:
            t['text'] = g[1]

# ---------------------------------------------------------------- artwork from Inkscape
ART_LAYER_NAMES = ('artwork', 'silkscreen', 'silk')

def find_inkscape():
    """Inkscape's command-line program, or None."""
    import shutil
    for p in (os.environ.get('PANELGEN_INKSCAPE'), r'C:\Program Files\Inkscape\bin\inkscape.com',
              r'C:\Program Files\Inkscape\bin\inkscape.exe', r'C:\Program Files (x86)\Inkscape\bin\inkscape.exe',
              '/Applications/Inkscape.app/Contents/MacOS/inkscape', shutil.which('inkscape')):
        if p and os.path.exists(p):
            return p
    return None

def svg_page(text):
    """(page x, page y, width, height) in the SVG's own units, and mm per unit."""
    head = text[:text.find('>', text.find('<svg')) + 1]
    def attr(n):
        m = re.search(r'\s' + n + r'="([^"]*)"', head)
        return m.group(1) if m else None
    unit_mm = {'mm': 1, 'cm': 10, 'in': 25.4, 'pt': 25.4 / 72, 'pc': 25.4 / 6, 'px': 25.4 / 96, '': 25.4 / 96}
    def length(v):
        m = re.fullmatch(r'\s*([\d.]+)\s*([a-z%]*)\s*', v or '')
        if not m or m.group(2) == '%':
            return None
        return float(m.group(1)) * unit_mm.get(m.group(2), 25.4 / 96)
    w_mm, h_mm = length(attr('width')), length(attr('height'))
    vb = [float(x) for x in re.split(r'[\s,]+', attr('viewBox').strip())] if attr('viewBox') else None
    if not vb:
        vb = [0, 0, w_mm / (25.4 / 96), h_mm / (25.4 / 96)] if w_mm else None
    if not vb or not w_mm:
        return None, None
    return vb, w_mm / vb[2]

def art_layer(text):
    """(id, label) of the Inkscape layer to import: one called Artwork, or else Silkscreen."""
    layers = []
    for m in re.finditer(r'<g\b[^>]*>', text):
        t = m.group(0)
        if 'inkscape:groupmode="layer"' not in t:
            continue
        i = re.search(r'\sid="([^"]+)"', t); lab = re.search(r'inkscape:label="([^"]+)"', t)
        if i and lab and 'display:none' not in t.replace(' ', ''):
            layers.append((i.group(1), lab.group(1)))
    for want in ART_LAYER_NAMES:
        for i, lab in layers:
            if lab.strip().lower() == want:
                return i, lab, layers
    return None, None, layers

GUIDE_LAYERS = ('panel', 'labels', 'markers', 'auto')    # layers Panel Generator draws as guides: never printed

def svg_element_span(text, el_id, tag='g'):
    """(start, end) of the <g ... id="el_id"> element in raw SVG text, or None. Keeps everything else byte-for-byte."""
    m = re.search(r'<' + tag + r'\b[^>]*\bid="' + re.escape(el_id) + r'"[^>]*>', text)
    if not m:
        return None
    if m.group(0).endswith('/>'):
        return m.start(), m.end()
    depth, pos = 1, m.end()
    pat = re.compile(r'<' + tag + r'(?=[\s>/])[^>]*?(/?)>|</' + tag + r'\s*>')
    while depth:
        n = pat.search(text, pos)
        if not n:
            return None
        if n.group(0).startswith('</'):
            depth -= 1
        elif n.group(1) != '/':
            depth += 1
        pos = n.end()
    return m.start(), pos

GUIDE_CLASS = 'panelgen-guide'

def rescue_from_guides(art, log):
    """Things you drew or pasted on a guide layer (easy to do: clicking a red cutout to line something up makes that
    layer the current one) would be lost when the layer is rebuilt. Move them onto your own top layer instead.
    Returns the SVG text, changed or not."""
    import xml.etree.ElementTree as ET
    head = re.search(r'<svg\b[^>]*>', art)
    if not head:
        return art
    ns_decl = ' '.join(re.findall(r'xmlns(?::\w+)?="[^"]*"', head.group(0)))
    for pfx, uri in (('', 'http://www.w3.org/2000/svg'), ('inkscape', 'http://www.inkscape.org/namespaces/inkscape'),
                     ('sodipodi', 'http://sodipodi.sourceforge.net/DTD/sodipodi-0.dtd'), ('xlink', 'http://www.w3.org/1999/xlink')):
        ET.register_namespace(pfx, uri)
    rescued, n = [], 0
    for lid in GUIDE_LAYERS:
        span = svg_element_span(art, lid)
        if not span:
            continue
        try:
            root = ET.fromstring(f'<wrap {ns_decl}>{art[span[0]:span[1]]}</wrap>')
        except ET.ParseError:
            continue
        layer = root[0]
        def mine(el):                       # Panel Generator's own: tagged, or (older files) no style of its own
            return GUIDE_CLASS in (el.get('class') or '') or (el.get('style') is None and el.get('class') is None)
        def walk(el):
            out = []
            for ch in list(el):
                tag = ch.tag.split('}')[-1]
                if tag in ('title', 'desc', 'defs', 'metadata'):
                    continue
                if not mine(ch):
                    out.append(ch)
                elif tag == 'g':
                    out += walk(ch)
            return out
        found = walk(layer)
        if found:
            n += len(found)
            tf = layer.get('transform')
            body = ''.join(ET.tostring(el, encoding='unicode') for el in found)
            body = re.sub(r'\sxmlns(?::\w+)?="[^"]*"', '', body)
            rescued.append(f'<g transform="{tf}">{body}</g>' if tf else body)
    if not n:
        return art
    # into the top of your topmost visible layer (normally Artwork), so white that cuts out of black stays above it
    layers = []
    for m in re.finditer(r'<g\b[^>]*inkscape:groupmode="layer"[^>]*>', art):
        lid = re.search(r'\bid="([^"]+)"', m.group(0))
        if not lid or lid.group(1) in GUIDE_LAYERS:
            continue
        sp = svg_element_span(art, lid.group(1))
        if sp and not any(o[0] < sp[0] < o[1] for o in layers) and not re.search(r'display\s*:\s*none', m.group(0)):
            layers.append(sp)
    body = ''.join(rescued)
    if layers:
        st, en = max(layers, key=lambda sp: sp[0])
        el = art[st:en]
        name = re.search(r'inkscape:label="([^"]*)"', el)
        name = name.group(1) if name else 'your top layer'
        el = re.sub(r'\s*/>$', '>' + body + '</g>', el) if el.rstrip().endswith('/>') else el[:el.rfind('</g>')] + body + '</g>'
        art = art[:st] + el + art[en:]
    else:
        name = 'Artwork'
        at = art.rfind('</svg>')
        art = art[:at] + f'<g inkscape:groupmode="layer" id="artwork" inkscape:label="Artwork">{body}</g>\n' + art[at:]
    log.append(f"CHECK {n} thing{'s' if n > 1 else ''} you drew on a guide layer (the red cutouts, labels or markers) "
               f"would have been wiped when it was rebuilt, so {'they were' if n > 1 else 'it was'} moved to the top of "
               f"your '{name}' layer. If the file is open in Inkscape: File > Revert to see it there")
    return art

def refresh_artwork_guides(art_svg, template_svg, log):
    """Bring the red cutout layer, the labels guide and the page size in the artwork file up to date with the panel.
    Your drawing isn't touched: its coordinates are the panel's own, so it stays lined up."""
    try:
        art, tpl = open(art_svg, encoding='utf-8').read(), open(template_svg, encoding='utf-8').read()
    except OSError:
        return
    new = rescue_from_guides(art, log)
    for lid in ('auto', 'labels', 'markers', 'panel'):   # auto artwork, labels and marker guides, then the red cutouts on top
        t_span, a_span = svg_element_span(tpl, lid), svg_element_span(new, lid)
        fresh = tpl[t_span[0]:t_span[1]] if t_span else ''
        if a_span:
            old_tag = re.match(r'<g\b[^>]*>', new[a_span[0]:a_span[1]]).group(0)
            style = re.search(r'\sstyle="([^"]*)"', old_tag)
            if fresh and style:             # keep your choice of showing or hiding the layer
                fresh = re.sub(r'(<g\b[^>]*?)(\sstyle="[^"]*")?(\s*/?>)', lambda m: f'{m.group(1)} style="{style.group(1)}"{m.group(3)}', fresh, count=1)
            if fresh and 'sodipodi:insensitive="true"' in old_tag and lid != 'panel':   # ...and of locking it
                fresh = fresh.replace('<g ', '<g sodipodi:insensitive="true" ', 1)
            end = a_span[1] + (1 if new[a_span[1]:a_span[1] + 1] == '\n' else 0)
            new = new[:a_span[0]] + new[end:]                 # take it out, and put it back on top below
        if fresh:
            close = new.rfind('</svg>')
            new = new[:close] + fresh + '\n' + new[close:]
    # page = the panel as it is now
    head = re.search(r'<svg\b[^>]*>', new)
    thead = re.search(r'<svg\b[^>]*>', tpl)
    if head and thead:
        h = head.group(0)
        for attr in ('width', 'height', 'viewBox'):
            v = re.search(r'\s' + attr + r'="([^"]*)"', thead.group(0))
            if v:
                h = re.sub(r'\s' + attr + r'="[^"]*"', f' {attr}="{v.group(1)}"', h) if re.search(r'\s' + attr + '=', h) \
                    else h[:-1] + f' {attr}="{v.group(1)}">'
        new = new[:head.start()] + h + new[head.end():]
    # a light grey page, so white artwork (which cuts out of black) is visible while you draw; it isn't printed
    nv = re.search(r'<sodipodi:namedview\b[^>]*>', new)
    if nv and re.search(r'pagecolor="#(?:fff|ffffff|FFFFFF)"', nv.group(0)):
        t = re.sub(r'pagecolor="#[0-9a-fA-F]{3,6}"', 'pagecolor="#d4d8dc"', nv.group(0))
        t = re.sub(r'inkscape:pageopacity="[^"]*"', 'inkscape:pageopacity="1"', t)
        new = new[:nv.start()] + t + new[nv.end():]
    if new != art:
        open(art_svg, 'w', encoding='utf-8').write(new)
        log.append(f"art   updated the cutout and label guides in {os.path.basename(art_svg)} (your artwork wasn't touched)")
        return True
    return False

def fracture(poly):
    """KiCad polygons can't have holes: cut a polygon with holes into pieces that have none (same area). The pieces
    overlap by 0.01 mm where they were cut, so no seam shows between them (gerber viewers drew a hairline there)."""
    if not poly.interiors:
        return [poly]
    out = []
    for piece in _fracture(poly):
        q = piece.buffer(0.01, join_style=2).intersection(poly)
        parts = [g for g in (q.geoms if hasattr(q, 'geoms') else [q]) if g.geom_type == 'Polygon' and g.area > 1e-9]
        out += parts if parts and not any(g.interiors for g in parts) else [piece]
    return out

def _fracture(poly):
    from shapely.ops import split
    if not poly.interiors:
        return [poly]
    hx = poly.interiors[0].centroid.x
    _, y1, _, y2 = poly.bounds
    out = []
    for piece in split(poly, LineString([(hx, y1 - 1), (hx, y2 + 1)])).geoms:
        if piece.geom_type == 'Polygon' and piece.area > 1e-9:
            out += _fracture(piece)
    return out

def trace_png(png, dpi, x0, y0, mm_per_unit=1.0):
    """Dark areas of a rendered PNG -> shapely polygons in panel mm (edges found to sub-pixel accuracy)."""
    import numpy as np
    from PIL import Image
    import contourpy
    from shapely.ops import polygonize
    im = Image.open(png).convert('L')
    z = np.asarray(im, dtype=np.float32) / 255.0
    z = np.pad(z, 1, constant_values=1.0)                 # white border so every outline closes
    px = 25.4 / dpi                                        # mm per pixel
    lines = contourpy.contour_generator(z=z, line_type=contourpy.LineType.Separate).lines(0.5)
    rings = [LineString([(x0 + (c - 1 + 0.5) * px, y0 + (r - 1 + 0.5) * px) for c, r in ln])
             for ln in lines if len(ln) >= 4]
    polys = []
    for face in polygonize(rings):
        p = face.representative_point()
        c = int(round((p.x - x0) / px - 0.5)) + 1; r = int(round((p.y - y0) / px - 0.5)) + 1
        if 0 <= r < z.shape[0] and 0 <= c < z.shape[1] and z[r, c] < 0.5:
            polys.append(face.simplify(px * 0.4, preserve_topology=True))
    return [p for p in polys if p.is_valid and p.area > px * px]

def import_artwork(svg_path, outline, log, cache_dir, dpi=600):
    """Inkscape renders the Artwork layer; its dark parts become silkscreen polygons (holes fractured for KiCad)."""
    import hashlib, subprocess, tempfile
    try:
        raw = open(svg_path, 'rb').read()
    except OSError:
        log.append(f"ERROR can't read the artwork file {svg_path}"); return []
    text = raw.decode('utf-8', 'replace')
    _, _, layers = art_layer(text)
    shown = [lab for i, lab in layers if i not in GUIDE_LAYERS]
    label = ', '.join(shown) or 'the page'
    vb, mmpu = svg_page(text)
    if not vb or abs(mmpu - 1) > 1e-3:
        log.append(f"ERROR {os.path.basename(svg_path)}: the page isn't 1 unit = 1 mm, so it can't be lined up. "
                   "Start from the panel's _template.svg (and don't change the page size in Inkscape)"); return []
    page = box(vb[0], vb[1], vb[0] + vb[2], vb[1] + vb[3])
    if 'id="panel"' not in text or not page.intersects(outline):
        log.append(f"ERROR {os.path.basename(svg_path)} wasn't made from this panel's template, so it can't be lined up with the "
                   "holes. Click 'Create artwork file', then copy your artwork into its Artwork layer and line it up with "
                   "the red cutouts"); return []
    if not page.equals_exact(box(*outline.bounds), 0.01):
        log.append("NOTE  the page in the artwork file is the panel's old size. The preview already uses the new size; "
                   "Generate updates the file too (then File > Revert in Inkscape if it's open)")
    px1, py1, px2, py2 = outline.bounds                      # always render the panel as it is now, whatever the file's page
    drawn = text
    for lid in GUIDE_LAYERS:
        sp = svg_element_span(drawn, lid)
        if sp:
            drawn = drawn[:sp[0]] + drawn[sp[1]:]
    key = hashlib.sha1(drawn.encode() + f'{dpi}:all-but-guides:{px1:.3f},{py1:.3f},{px2:.3f},{py2:.3f}'.encode()).hexdigest()
    cache = os.path.join(cache_dir, '.artwork_cache.json') if cache_dir else None
    if cache and os.path.exists(cache):
        try:
            c = json.load(open(cache))
            if c.get('key') == key:
                polys = [Polygon(p) for p in c['polys']]
                log.append(f"art   {len(polys)} shapes from {os.path.basename(svg_path)} (unchanged since last time)")
                return polys
        except (OSError, ValueError):
            pass
    try:
        import numpy, contourpy, PIL  # noqa: F401
    except ImportError:
        log.append("ERROR reading artwork needs three extra packages. In Command Prompt run:  py -m pip install contourpy numpy pillow")
        return []
    ink = find_inkscape()
    if not ink:
        log.append("ERROR Inkscape isn't installed (or wasn't found), and it's needed to read the artwork. "
                   "Install it from inkscape.org, or set PANELGEN_INKSCAPE to inkscape.exe"); return []
    # a copy with the guide layers switched off, next to the original so linked images still resolve
    hidden = text
    for gid in GUIDE_LAYERS:
        sp = svg_element_span(hidden, gid)
        if sp:
            tag = re.match(r'<g\b[^>]*?(/?)>', hidden[sp[0]:]).group(0)
            tag2 = re.sub(r'\sstyle="[^"]*"', '', tag)
            tag2 = tag2[:-2] + ' style="display:none"/>' if tag2.endswith('/>') else tag2[:-1] + ' style="display:none">'
            hidden = hidden[:sp[0]] + tag2 + hidden[sp[0] + len(tag):]
    head = re.search(r'<svg\b[^>]*>', hidden)
    if head:
        h = head.group(0)
        for attr, val in (('width', f'{fmt(px2 - px1)}mm'), ('height', f'{fmt(py2 - py1)}mm'),
                          ('viewBox', f'{fmt(px1)} {fmt(py1)} {fmt(px2 - px1)} {fmt(py2 - py1)}')):
            h = re.sub(r'\s' + attr + r'="[^"]*"', f' {attr}="{val}"', h) if re.search(r'\s' + attr + '=', h) else h[:-1] + f' {attr}="{val}">'
        hidden = hidden[:head.start()] + h + hidden[head.end():]
    tmp_svg = os.path.join(os.path.dirname(os.path.abspath(svg_path)), '.panelgen_render.svg')
    with tempfile.TemporaryDirectory() as tmp:
        open(tmp_svg, 'w', encoding='utf-8').write(hidden)
        png = os.path.join(tmp, 'art.png')
        cmd = [ink, tmp_svg, '--export-area-page', f'--export-dpi={dpi}',
               '--export-background=white', '--export-background-opacity=1', '--export-type=png', f'--export-filename={png}']
        try:
            subprocess.run(cmd, capture_output=True, timeout=180,
                           creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        except (OSError, subprocess.TimeoutExpired) as e:
            log.append(f"ERROR Inkscape couldn't render the artwork ({e})"); return []
        finally:
            try:
                os.remove(tmp_svg)
            except OSError:
                pass
        if not os.path.exists(png):
            log.append("ERROR Inkscape didn't produce an image of the artwork"); return []
        shapes = trace_png(png, dpi, px1, py1)
    pieces = []
    for s in shapes:
        s = s.intersection(outline)                         # nothing off the panel
        for g in (s.geoms if hasattr(s, 'geoms') else [s]):
            if g.geom_type == 'Polygon' and g.area > 1e-6:
                pieces += fracture(g)
    if cache:
        try:
            json.dump({'key': key, 'polys': [[(round(x, 4), round(y, 4)) for x, y in p.exterior.coords] for p in pieces]},
                      open(cache, 'w'))
        except OSError:
            pass
    log.append(f"art   {len(pieces)} shapes from {os.path.basename(svg_path)} (layers: {label})")
    if not pieces:
        log.append("WARN  the artwork is empty, or only white - nothing to put on the silkscreen")
    return pieces

def copper_items(outline, groups, uuids, log, gap=0.5):
    """Copper over the back of the panel, gap mm in from the edge and from every cutout. Board houses (JLCPCB, say) work
    out a board's size from its copper: with none, they can take a cutout for the board. It also makes the panel stiffer."""
    cu = outline.buffer(-gap, join_style=2)
    if groups:
        cu = cu.difference(unary_union([g['geom'] for g in groups]).buffer(gap))
    out = []
    for p in (cu.geoms if hasattr(cu, 'geoms') else [cu]):
        if p.geom_type != 'Polygon' or p.area < 1.0:
            continue
        for q in fracture(p):
            u = stable_uuid('copper', len(out)); uuids.append(u)
            xy = ' '.join(f'(xy {fmt(x)} {fmt(y)})' for x, y in list(q.exterior.coords)[:-1])
            out.append(f'\t(gr_poly (pts {xy}) (stroke (width 0) (type solid)) (fill yes) (layer "B.Cu") (uuid "{u}"))')
    if out:
        log.append(f"copper on the back, {gap:g} mm in from the edges and cutouts ({len(out)} pieces)")
    return out

def artwork_items(polys, uuids):
    out = []
    for n, p in enumerate(polys):
        u = stable_uuid('art', n); uuids.append(u)
        xy = ' '.join(f'(xy {fmt(x)} {fmt(y)})' for x, y in list(p.exterior.coords)[:-1])
        out.append(f'\t(gr_poly (pts {xy}) (stroke (width 0) (type solid)) (fill yes) (layer "F.SilkS") (uuid "{u}"))')
    return out

# ---------------------------------------------------------------- auto artwork
SANS_FONTS = ('Arial', 'Helvetica', 'DejaVu Sans', 'Liberation Sans', 'Segoe UI', 'Verdana')

def part_kind(c, fp=None):
    """What a cutout is for: pot, encoder, jack, led, toggle, button, key, screen or other."""
    t = ' '.join([c.get('rule') or '', getattr(fp, 'lib', '') or '', getattr(fp, 'props', {}).get('Value', '')]).lower()
    if re.search(r'encoder', t):
        return 'encoder'
    if re.search(r'(^|[\W_])pot|potentiometer|r_pot|rv\d', t):
        return 'pot'
    if re.search(r'jack|thonk|audiojack|pj-?3', t):
        return 'jack'
    if re.search(r'(^|[\W_])led', t):
        return 'led'
    if re.search(r'toggle|spdt|dpdt', t):
        return 'toggle'
    if re.search(r'(^|[\W_])mx([\W_]|$)|cherry', t):
        return 'key'
    if re.search(r'tft|oled|lcd|screen|display', t):
        return 'screen'
    if re.search(r'switch|button|push|alps|skrc|tact', t):
        return 'button'
    return 'other'

_text_cache = {}

def text_shapes(text, cx, cy, h, font='', bold=False):
    """Text as silkscreen polygons centred on (cx, cy), as KiCad draws it: in your font, an em square KICAD_EM x h with
    the baseline h/2 below cy; in KiCad's own font (no font set), capital letters h mm tall. Uses the font's own shapes,
    so it can be cut out of a filled shape (KiCad's text can't). The same words at the same size are drawn once and kept:
    the preview asks for them every time anything changes."""
    key = (text, round(h, 4), font, bool(bold))
    if key not in _text_cache:
        if len(_text_cache) > 400:
            _text_cache.clear()
        _text_cache[key] = _text_shapes(text, 0.0, 0.0, h, font, bold)
    polys = _text_cache[key]
    return [shapely_translate(p, cx, cy) for p in polys] if (cx or cy) else list(polys)

_missing_cache = {}

TEXT_DIRS = ('stacked', 'on', 'on-mirror')   # a text of your own can go as the title can: stacked, or on its side
STACK_PITCH = 1.35                           # stacked letters: one under the other, this x the text size apart
KICAD_ANGLE = {'on': 90, 'on-mirror': 270}   # on its side: read from the bottom (90), or from the top (270)

def label_rect(L):
    """The box a label (or a text of your own) takes on the panel: (x1, y1, x2, y2)."""
    hh = L.get('bh', L['h'])
    return (L['x'] - L['w'] / 2, L['y'] - hh / 2, L['x'] + L['w'] / 2, L['y'] + hh / 2)

def stacked_letters(L):
    """(letter, x, y) of each letter of a stacked text, top to bottom (spaces leave a gap)."""
    n = len(L['text'])
    return [(ch, L['x'], L['y'] + (i - (n - 1) / 2) * L['h'] * STACK_PITCH) for i, ch in enumerate(L['text']) if ch.strip()]

def label_shapes(L, font='', bold=False):
    """A label as polygons, in its direction: across, stacked, or on its side."""
    d = L.get('dir')
    if d == 'stacked':
        return [p for ch, x, y in stacked_letters(L) for p in text_shapes(ch, x, y, L['h'], font, bold)]
    if d in KICAD_ANGLE:
        return [shapely_translate(affinity.rotate(p, -KICAD_ANGLE[d], origin=(0, 0)), L['x'], L['y'])
                for p in text_shapes(L['text'], 0, 0, L['h'], font, bold)]
    return text_shapes(L['text'], L['x'], L['y'], L['h'], font, bold)

def missing_chars(text, font, bold=False):
    """The characters of a text that your font hasn't got (a pixel font with no arrows, say). KiCad prints an empty
    box for each of them, so a text with any is put on the panel as shapes instead. Empty when the font can't be found
    (KiCad's own font, or a font that isn't installed): nothing is changed then."""
    path = font_file(font, bold) if font else None
    if not path:
        return set()
    out = set()
    try:
        from PIL import ImageFont
        f = _missing_cache.get(path)
        if f is None:
            ft = ImageFont.truetype(path, 48)
            nd = ft.getmask('\uffff')                     # never a real character: the font's "no glyph" shape
            f = _missing_cache[path] = (ft, (nd.size, bytes(nd)))
        ft, nd = f
        for ch in set(text):
            if ch.isspace():
                continue
            m = ft.getmask(ch)
            if (m.size, bytes(m)) == nd:
                out.add(ch)
    except Exception:
        return set()
    return out

def fallback_font(chars, bold=False):
    """A font that has all of these characters (Arial has the arrows ▲ ▼ ◀ ▶), or None."""
    from PIL import ImageFont
    for fam in SANS_FONTS + ('Segoe UI Symbol', 'Arial Unicode MS', 'DejaVu Sans'):
        path = font_file(fam, bold) or font_file(fam, False)
        if not path:
            continue
        try:
            ft = ImageFont.truetype(path, 48)
            nd = ft.getmask('\uffff'); nd = (nd.size, bytes(nd))
            if all((m.size, bytes(m)) != nd for m in (ft.getmask(c) for c in chars)):
                return path
        except Exception:
            continue
    return None

def _text_shapes(text, cx, cy, h, font='', bold=False, align=None):
    from PIL import Image, ImageDraw, ImageFont
    import tempfile
    path = font_file(font, bold) if font else None
    for fam in ([] if path else SANS_FONTS):
        path = font_file(fam, bold) or font_file(fam, False)
        if path:
            break
    def load(size):
        if path:
            return ImageFont.truetype(path, size)
        try:
            return ImageFont.load_default(size=size)
        except TypeError:
            return ImageFont.load_default()
    ppm = 40                                                    # pixels per mm: 0.025 mm steps
    if path and font:
        # your font: drawn as KiCad draws it, so cut-out text matches the printed labels and a box round it is centred
        # on the letters KiCad prints - an em square KICAD_EM x the size, the baseline half the size below the middle
        f = load(max(4, round(h * KICAD_EM * ppm)))
    else:
        f0 = load(200)                                          # KiCad's own font: capitals the size tall
        cap = f0.getbbox('H', anchor='ls')
        cap_px = max(1, cap[3] - cap[1])
        f = load(max(4, round(200 * h * ppm / cap_px)))
    # characters your font hasn't got are drawn in a font that has them, at the same size, in line
    miss = missing_chars(text, font, bold) if path and font else set()
    fb = fallback_font(miss, bold) if miss else None
    runs = []
    for ch in text:
        use = fb if (fb and ch in miss) else None
        if runs and runs[-1][0] == use:
            runs[-1][1] += ch
        else:
            runs.append([use, ch])
    fonts = {None: f}
    if fb:
        fonts[fb] = ImageFont.truetype(fb, f.size)
    pen, boxes = 0, []
    for use, part in runs:
        bb = fonts[use].getbbox(part, anchor='ls')
        boxes.append((pen + bb[0], bb[1], pen + bb[2], bb[3]))
        pen += fonts[use].getlength(part)
    l, t = min(b_[0] for b_ in boxes), min(b_[1] for b_ in boxes)
    r, b = max(b_[2] for b_ in boxes), max(b_[3] for b_ in boxes)
    pad = 4
    im = Image.new('L', (math.ceil(r - l) + 2 * pad, math.ceil(b - t) + 2 * pad), 255)
    dr, x = ImageDraw.Draw(im), pad - l
    for use, part in runs:
        dr.text((x, pad - t), part, font=fonts[use], fill=0, anchor='ls')
        x += fonts[use].getlength(part)
    cap_s = f.getbbox('H', anchor='ls')
    base_row = pad - t                                         # the baseline, in image rows
    # where the pen starts, in image columns: a text held by its left end starts there, one held by its right end
    # ends where the pen stops (as KiCad lines up left and right text)
    x0 = {'left': cx - (pad - l) / ppm, 'right': cx - (pad - l + pen) / ppm}.get(align, cx - im.width / ppm / 2)
    y0 = cy + (h if path and font else (cap_s[3] - cap_s[1]) / ppm) / 2 - base_row / ppm
    fd, png = tempfile.mkstemp(suffix='.png'); os.close(fd)
    try:
        im.save(png)
        polys = trace_png(png, ppm * 25.4, x0, y0)
    finally:
        os.remove(png)
    return polys

def box_sides(edits, key, shared):
    """How much bigger a made box is on each side: its own sides if it has any, else the size shared by every box of
    its kind (so a box that's new, or copied, gets the same size as the others)."""
    own = {k: v for k, v in edits.get(key, {}).items() if k in ('l', 'r', 't', 'b')}
    return own if own else {k: v for k, v in edits.get(shared, {}).items() if k in ('l', 'r', 't', 'b')}


def rounded_box(x1, y1, x2, y2, r):
    r = max(0.0, min(r, (x2 - x1) / 2 - 1e-3, (y2 - y1) / 2 - 1e-3))
    b = box(x1, y1, x2, y2)
    return b.buffer(-r, join_style=2).buffer(r, quad_segs=16) if r > 0 else b

def auto_label_clearance(cutouts, fps, a):
    """How far from a pot's centre its label must start, so the knob and scale don't hide it."""
    if a.auto_art != 'on':
        return {}
    out = {}
    for c in cutouts:
        if c.get('shadow') or not c.get('circle') or ':mount' in c.get('key', ''):
            continue
        kind = part_kind(c, fps.get(c['id']))
        if kind in ('pot', 'encoder'):
            out[c['id']] = auto_scale_radius(a, c['id']) + 0.4
        elif kind == 'button' and a.art_rings == 'on':
            out[c['id']] = c['circle'][2] + a.ring_gap + a.ring_width + 0.3
    return out

def border_inset(a):
    """How far the border sits in from the panel edge: what you set, or just inside the case screws."""
    if a.art_border_gap > 0:
        return a.art_border_gap
    return max(1.5, a.screw_inset + a.screw_dia / 2 + 1.0) if a.screws != 'none' else 1.5

def auto_scale_radius(a, fid=None):
    """Outer radius of a pot's knob plus its scale."""
    mode = (a._art_edits.get(fid, {}).get('scale') if fid else None) or a.art_scale
    r = a.knob_size / 2 + 0.6
    if mode in ('ticks', 'numbers', 'bipolar'):
        r += 1.5
    if mode in ('numbers', 'bipolar'):
        r += 0.5 + a.scale_text
    return r

def own_tabs(a, placed, fps, no_hole, edits, edge_parts, pb, tab_edge, font, sbold, holes, keep_out, outline, shapes,
             tab_areas, knocked, log):
    """Edge tabs from your own texts: a jack at the PCB edge whose PCB label isn't shown, with texts you added over it
    (between the border and the bottom of the jack). The texts stay where you put them and are cut out of a tab drawn
    round them. Jacks that share a text (MIDI over IN and OUT) share one tab; a jack with a text of its own gets its own."""
    done = {p[2]['fid'] for p in edge_parts}
    jacks = []
    for fid, fp in fps.items():
        if fid not in no_hole or fid in done:
            continue
        cb = courtyard_box(fp)
        if not cb:
            continue
        side = 'top' if cb[1] < pb[1] + 1.0 else 'bottom' if cb[3] > pb[3] - 1.0 else None
        if side:
            jacks.append((side, cb, fid, fp.ref))
    # a module with its jack drawn on User.2 (a DAC board with a line out at the edge) and no cutout: the jack is the
    # shape drawn there
    live = getattr(a, '_live_ids', set())
    for m in getattr(a, '_markers', []):
        fid = m.get('fid')
        if not fid or fid in done or fid in live or any(j[2] == fid for j in jacks):
            continue
        cb = m['geom'].bounds                   # a module's jack can sit a little further in: 2.5 mm
        side = 'top' if cb[1] < pb[1] + 2.5 else 'bottom' if cb[3] > pb[3] - 2.5 else None
        if side:
            jacks.append((side, cb, fid, m.get('ref') or m['text']))
    if not jacks:
        return
    texts = []
    for T in placed:
        if not T.get('own'):
            continue
        ts = text_shapes(T['text'], T['x'], T['y'], T['h'], font, sbold)
        if ts:
            texts.append((T, ts, unary_union(ts).bounds))
    for side in ('top', 'bottom'):
        js = [j for j in jacks if j[0] == side]
        if not js:
            continue
        top, floating = tab_edge(side)
        # a text belongs to the jacks it sits over: across, it overlaps them; up and down, it is between the tab's
        # edge and the far side of the jack
        claims = []
        row = sorted(js, key=lambda j: j[1][0])
        for T, ts, tb in texts:
            near = lambda j: (tb[1] >= top - 0.5 and (tb[1] + tb[3]) / 2 <= j[1][3] if side == 'top'
                              else tb[3] <= top + 0.5 and (tb[1] + tb[3]) / 2 >= j[1][1])
            over = {j[2] for j in row if near(j) and tb[2] > j[1][0] - 1.5 and tb[0] < j[1][2] + 1.5}
            cx = (tb[0] + tb[2]) / 2               # a text over the gap between two jacks (MIDI over IN and OUT): both
            for j1, j2 in zip(row, row[1:]):
                if j1[1][2] <= cx <= j2[1][0] and near(j1) and near(j2) and j2[1][0] - j1[1][2] < 10:
                    over |= {j1[2], j2[2]}
            if over:
                claims.append((T, ts, tb, over))
        if not claims:
            continue
        group = {j[2]: j[2] for j in js}            # jacks that share a text are one group
        def root(f):
            while group[f] != f:
                f = group[f]
            return f
        for *_, fids in claims:
            fl = sorted(fids)
            for f in fl[1:]:
                group[root(f)] = root(fl[0])
        for rid in sorted({root(next(iter(c[3]))) for c in claims}):
            members = [j for j in js if root(j[2]) == rid]
            if edits.get('tab:' + rid, {}).get('off'):         # deleted in the window
                continue
            cl = [c for c in claims if root(next(iter(c[3]))) == rid]
            xs = [b for c in cl for b in (c[2][0], c[2][2])]
            ys = [b for c in cl for b in (c[2][1], c[2][3])]
            g_ = edits.get('tab:' + rid, {})
            # centred on its jacks (MIDI over IN and OUT: the same margin each side), and wide enough for its texts
            jx = ((min(j[1][0] for j in members) + max(j[1][2] for j in members)) / 2)
            half = max(jx - min(xs), max(xs) - jx) + 1.5
            l_, r_ = jx - half - g_.get('l', 0.0), jx + half + g_.get('r', 0.0)
            if side == 'top':
                y0 = top if floating else top - 3
                y1 = max(ys) + 1.4 + g_.get('b', 0.0)
            else:
                y0 = min(ys) - 1.4 - g_.get('t', 0.0)
                y1 = top if floating else top + 3
            tab = rounded_box(l_, y0, r_, y1, 1.2)
            tab_areas.append(tab)
            refs = ', '.join(j[3] for j in sorted(members, key=lambda j: j[1][0]))
            a._tab_boxes.append(dict(key='tab:' + rid, kind='edge', edges='lrb' if side == 'top' else 'lrt',
                                     box=tab.intersection(outline).bounds, ref=refs))
            cut = unary_union([t for c in cl for t in c[1]])
            for T, ts, tb, _f in cl:
                knocked.add(T['fid'])
                a._knock_boxes[T['fid']] = dict(box=tb, ref='edge tab', text=T['text'], h=T['h'])
            tab = tab.difference(cut)
            if tab.intersects(keep_out):
                log.append(f"NOTE  the edge tab for {refs} runs into a hole - it's trimmed there")
            shapes.append(tab.difference(keep_out))


def auto_artwork(cutouts, fps, groups, outline, placed, a, edits, log, no_hole=()):
    """Artwork made from the panel itself: pot scales, rings round buttons, outputs in filled boxes, a border and a
    title. Returns silkscreen polygons; labels that get cut out of an output box are taken off the plain labels."""
    from shapely.ops import unary_union
    from shapely.geometry import Point
    font, bold = a.label_font, a.label_bold == 'on'
    sbold = bold or not font            # KiCad's own font has no file: use a bold sans, thin strokes don't survive silkscreen
    holes = unary_union([g['geom'] for g in groups]) if groups else Point(0, 0).buffer(0)
    keep_out = holes.buffer(0.4)
    inside = outline.buffer(-0.6)
    label_box = {L['fid']: box(*label_rect(L))
                 for L in placed}
    parts = {}
    for c in cutouts:
        if c.get('shadow') or ':mount' in c.get('key', '') or c['rule'] in ('Mounting hole',) or c['id'] not in fps:
            continue
        parts.setdefault(c['id'], []).append(c)
    shapes, dropped = [], 0
    a._knock_boxes = {}                       # labels cut out of a box or tab: where their text is, for dragging
    a._gone_boxes = []                        # boxes round rows that you deleted in the window
    a._tab_boxes = []                         # output boxes and edge tabs, for lining things up in the window
    def other_labels(fid):
        return unary_union([b for f, b in label_box.items() if f != fid]) if len(label_box) > 1 else None

    # 1. pot scales
    for fid, cs in parts.items():
        c = next((x for x in cs if x.get('circle')), None)
        if not c or part_kind(c, fps.get(fid)) != 'pot':
            continue
        mode = edits.get(fid, {}).get('scale') or a.art_scale
        if mode not in ('ticks', 'numbers', 'bipolar'):
            continue
        cx, cy, _ = c['circle']
        r0 = a.knob_size / 2 + 0.6
        others = holes.difference(c['geom'].buffer(0.01)).buffer(0.5)
        lab = other_labels(fid)
        sweep = math.radians(a.pot_sweep)
        for i in range(11):
            th = -sweep / 2 + sweep * i / 10                      # clockwise from 12 o'clock
            dx, dy = math.sin(th), -math.cos(th)
            major = i in (0, 10) or (i == 5 and mode == 'bipolar')
            ln = 1.5 if major else 0.9
            tick = LineString([(cx + dx * r0, cy + dy * r0), (cx + dx * (r0 + ln), cy + dy * (r0 + ln))]).buffer(
                0.15 if not major else 0.2, cap_style=2)
            if tick.intersects(others) or not inside.contains(tick) or (lab and tick.intersects(lab)):
                dropped += 1; continue
            shapes.append(tick)
            word = None
            if mode == 'numbers':
                word = str(i)
            elif mode == 'bipolar' and i in (0, 5, 10):
                word = {0: '-', 5: '0', 10: '+'}[i]
            if word:
                rr = r0 + 1.5 + 0.5 + a.scale_text / 2 + (0.3 if len(word) > 1 else 0)
                ts = text_shapes(word, cx + dx * rr, cy + dy * rr, a.scale_text, font, True)
                u = unary_union(ts) if ts else None
                if u is None or u.intersects(others) or not inside.contains(u) or (lab and u.intersects(lab)):
                    dropped += 1; continue
                shapes += ts

    # 2. rings round buttons
    if a.art_rings == 'on':
        for fid, cs in parts.items():
            c = next((x for x in cs if x.get('circle')), None)
            if not c or part_kind(c, fps.get(fid)) != 'button':
                continue
            cx, cy, r = c['circle']
            ring = Point(cx, cy).buffer(r + a.ring_gap + a.ring_width, quad_segs=48).difference(Point(cx, cy).buffer(r + a.ring_gap, quad_segs=48))
            clash = holes.difference(c['geom'].buffer(0.01)).buffer(0.4)
            ring = ring.difference(clash).intersection(inside)
            if not ring.is_empty:
                shapes.append(ring)

    # 3. outputs in a filled box, the label cut out of it
    knocked = set()
    if a.art_outputs == 'on':
        tabs = []
        jacks = {fid: next(x for x in cs if x.get('circle'))['circle'] for fid, cs in parts.items()
                 if any(x.get('circle') for x in cs) and part_kind(next(x for x in cs if x.get('circle')), fps.get(fid)) == 'jack'}
        # a round hole you added in the window is a jack too, as far as outputs go (a wired jack isn't on the PCB)
        added = {c['id']: [c] for c in cutouts if str(c.get('key', '')).startswith('add:') and c.get('circle')}
        jacks.update({fid: cs[0]['circle'] for fid, cs in added.items()})
        ref_of = lambda fid: fps[fid].ref if fid in fps else added[fid][0]['ref']
        own_out = {}                              # text you added saying OUT, next to a jack: that jack's label
        for T in placed:
            if not T.get('own') or not re.search(r'\bOUT\b', T['text'], re.I) or not jacks:
                continue
            jf, (jx, jy, jr) = min(jacks.items(), key=lambda kv: math.hypot(kv[1][0] - T['x'], kv[1][1] - T['y']))
            d_ = math.hypot(jx - T['x'], jy - T['y'])
            if d_ <= jr + 10 and (jf not in own_out or d_ < own_out[jf][0]):
                own_out[jf] = (d_, T)
        for fid, cs in list(parts.items()) + list(added.items()):
            c = next((x for x in cs if x.get('circle')), None)
            if not c or (fid not in added and part_kind(c, fps.get(fid)) != 'jack'):
                continue
            L = next((x for x in placed if x['fid'] == fid), None)
            io = edits.get(fid, {}).get('io')
            if io != 'in' and fid in own_out and (L is None or not re.search(r'\bOUT', L['text'], re.I)):
                L = own_out[fid][1]
            out = io == 'out' or (io != 'in' and L is not None and re.search(r'\bOUT', L['text'], re.I))
            if not out or edits.get('tab:' + fid, {}).get('off'):     # deleted in the window
                continue
            own = unary_union([x['geom'] for x in cs])
            hb = list(own.buffer(1.2).bounds)                              # round the hole only
            bx = list(hb)
            txt = label_shapes(L, font, sbold) if L else []
            if txt:
                lb = unary_union(txt).buffer(0.8, join_style=2).bounds     # the real text, not the estimate
                bx = [min(bx[0], lb[0]), min(bx[1], lb[1]), max(bx[2], lb[2]), max(bx[3], lb[3])]
            tkey = 'tab:' + fid
            g_ = box_sides(edits, tkey, 'tab:*output')                    # made bigger (or smaller) in the window
            base = tuple(bx)                                               # its first size, before your changes
            bx = [bx[0] - g_.get('l', 0.0), bx[1] - g_.get('t', 0.0), bx[2] + g_.get('r', 0.0), bx[3] + g_.get('b', 0.0)]
            # Pulled in past the label (top edge down under a label above, or bottom edge up over a label below), the
            # box goes round the hole only and the label is printed outside it. It never goes into the hole itself.
            if txt:
                tt = unary_union(txt).bounds
                above = (tt[1] + tt[3]) / 2 < (hb[1] + hb[3]) / 2
                if above and bx[1] > tt[3]:
                    bx[1] = min(max(bx[1], tt[3] + 0.6), hb[1]); txt = []
                elif not above and bx[3] < tt[1]:
                    bx[3] = max(min(bx[3], tt[1] - 0.6), hb[3]); txt = []
                elif above:
                    bx[1] = min(bx[1], lb[1])                              # part way: the whole label stays in
                else:
                    bx[3] = max(bx[3], lb[3])
                if txt:
                    bx[0], bx[2] = min(bx[0], lb[0]), max(bx[2], lb[2])
            bx = [min(bx[0], hb[0]), min(bx[1], hb[1]), max(bx[2], hb[2]), max(bx[3], hb[3])]
            tab = rounded_box(*bx, 1.0)
            if txt:
                tab = tab.difference(unary_union(txt))
                knocked.add(L['fid'])
                a._knock_boxes[L['fid']] = dict(box=unary_union(txt).bounds, ref=L['ref'], text=L['text'], h=L['h'])
            others = holes.difference(own.buffer(0.01)).buffer(0.5)
            if tab.intersection(others).area > 0.05:
                log.append(f"NOTE  the output box for {ref_of(fid)} runs into a nearby hole - it's trimmed there. "
                           "Move the label or the part if it looks odd")
            tabs.append(tab.difference(own.buffer(0.3)).difference(others))
            a._tab_boxes.append(dict(key=tkey, kind='output', edges='ltrb', box=tab.bounds, ref=ref_of(fid), hole=tuple(hb), base=base))
        if tabs:
            shapes.append(unary_union(tabs).intersection(inside))
        else:
            log.append("NOTE  outputs in filled boxes: none found. A jack counts as an output when its label says OUT, when a "
                       "text you added next to it says OUT, or when you set it to Output in Edit labels"
                       + ('' if jacks else ". No jacks were found on this panel either: a hole only counts as a jack if its part "
                                           "is one, or if you added the hole under Extra holes"))

    tab_areas = []
    # 4. tabs for jacks on the panel edge (no hole, the plug goes in from the side): a filled tab hanging from the edge
    if a.art_tabs == 'on':
        px1, py1, px2, py2 = outline.bounds
        # a jack on the edge of the PCB counts, also when the panel is bigger than the PCB. The tab then floats: it
        # starts just inside the border (or at the PCB edge if there's no border) instead of hanging from the panel edge
        pb = getattr(a, '_pcb_box', None) or (px1, py1, px2, py2)
        inset = border_inset(a) + a.art_border_width + 1.2 if a.art_border == 'on' else None
        def tab_edge(side):
            pe, ce = (py1, pb[1]) if side == 'top' else (py2, pb[3])
            if abs(ce - pe) < 0.5:
                return pe, False                 # the panel edge is the PCB edge: the tab hangs from it, as before
            if inset is not None:
                return (py1 + inset if side == 'top' else py2 - inset), True
            return ce, True
        edge_parts = []
        for L in placed:
            fp = fps.get(L['fid'])
            if L['fid'] not in no_hole or fp is None:
                continue
            cb = courtyard_box(fp)
            if not cb:
                continue
            # at the edge: within 1 mm of it (a jack's outline often stops a little short of the PCB edge)
            side = 'top' if cb[1] < pb[1] + 1.0 else 'bottom' if cb[3] > pb[3] - 1.0 else None
            if side:
                edge_parts.append((side, cb, L))
        a._live_ids = {c['id'] for c in cutouts if not c.get('shadow')}
        own_tabs(a, placed, fps, no_hole, edits, edge_parts, pb, tab_edge, font, sbold, holes, keep_out,
                 outline, shapes, tab_areas, knocked, log)
        for side in ('top', 'bottom'):
            row = sorted([p for p in edge_parts if p[0] == side], key=lambda p: p[1][0])
            runs = []
            first = lambda p: (p[2]['text'].split() or [''])[0].lower()
            for p in row:                         # neighbours less than 10 mm apart, whose labels start with the same
                if runs and p[1][0] - runs[-1][-1][1][2] < 10 and first(p) == first(runs[-1][-1]):   # word, share a tab
                    runs[-1].append(p)
                else:
                    runs.append([p])
            for run in runs:
                if edits.get('tab:' + run[0][2]['fid'], {}).get('off'):  # deleted in the window
                    continue
                h = run[0][2]['h']
                sgn = 1 if side == 'top' else -1
                edge_y, floating = tab_edge(side)
                ys = edge_y + sgn * (1.4 + h / 2)
                # labels sharing a first word (MIDI IN, MIDI OUT): the rest over each jack, the shared word once underneath
                words = [L['text'].split() for _, _, L in run]
                shared = words[0][0] if len(run) > 1 and all(len(w) > 1 and w[0].lower() == words[0][0].lower() for w in words) else ''
                txts, xs = [], []
                for (_, cb, L), w in zip(run, words):
                    e_ = edits.get(L['fid'], {})
                    cx = (cb[0] + cb[2]) / 2
                    ts = text_shapes(' '.join(w[1:]) if shared else L['text'], cx + e_.get('dx', 0.0), ys + e_.get('dy', 0.0),
                                     L['h'], font, sbold)
                    if ts:
                        txts += ts
                        tb = unary_union(ts).bounds
                        xs += [tb[0], tb[2]]
                        a._knock_boxes[L['fid']] = dict(box=tb, ref=L['ref'], text=L['text'], h=L['h'])
                    xs += [cx - 3.5, cx + 3.5]
                    knocked.add(L['fid'])
                far = max([ys + sgn * (h / 2 + 1.4)] + [(b['box'][3] + 1.4) if side == 'top' else (b['box'][1] - 1.4)
                                                         for f, b in a._knock_boxes.items() if f in {p[2]['fid'] for p in run}],
                          key=lambda v: sgn * v)
                if shared:
                    wkey = 'tabword:' + run[0][2]['fid']            # the shared word can be dragged too
                    ew = edits.get(wkey, {})
                    y2_ = ys + sgn * (h * 1.7 + 0.8) + ew.get('dy', 0.0)
                    shared = (ew.get('text') or shared).strip() or shared          # you can type your own title
                    ts = text_shapes(shared, (min(xs) + max(xs)) / 2 + ew.get('dx', 0.0), y2_, h * 1.15, font, sbold)
                    if ts:
                        txts += ts
                        tb = unary_union(ts).bounds
                        xs += [tb[0], tb[2]]
                        far = max(far, (tb[3] + 1.4) if side == 'top' else (tb[1] - 1.4), key=lambda v: sgn * v)
                        a._knock_boxes[wkey] = dict(box=tb, ref='edge tab', text=shared)
                tkey = 'tab:' + run[0][2]['fid']
                g_ = edits.get(tkey, {})                                  # made bigger in the window
                # centred on its jacks, and wide enough for its texts
                jx = (min(p[1][0] for p in run) + max(p[1][2] for p in run)) / 2
                half = max(jx - min(xs), max(xs) - jx) + 1.5
                l_, r_ = jx - half - g_.get('l', 0.0), jx + half + g_.get('r', 0.0)
                if side == 'top':
                    tab = rounded_box(l_, edge_y if floating else py1 - 3, r_, far + g_.get('b', 0.0), 1.2)
                else:
                    tab = rounded_box(l_, far - g_.get('t', 0.0), r_, edge_y if floating else py2 + 3, 1.2)
                tab_areas.append(tab)
                vis = tab.intersection(outline).bounds
                a._tab_boxes.append(dict(key=tkey, kind='edge', edges='lrb' if side == 'top' else 'lrt', box=vis,
                                         ref=', '.join(p[2]['ref'] for p in run)))
                if txts:
                    tab = tab.difference(unary_union(txts))
                if tab.intersects(keep_out):
                    log.append(f"NOTE  the edge tab for {', '.join(p[2]['ref'] for p in run)} runs into a hole - it's trimmed there")
                shapes.append(tab.difference(keep_out))

    # 5. boxes round rows (or columns) of the same kind of control
    group_kinds = {'pot', 'button', 'jack'} if a.art_groups == 'on' else set(str(a.art_groups).split(',')) - {'off', ''}
    if group_kinds:
        items = []
        for fid, cs in parts.items():
            c = next((x for x in cs if x.get('circle')), None)
            k = part_kind(c, fps.get(fid)) if c else None
            if k in ('pot', 'encoder', 'button', 'toggle', 'jack') and {'encoder': 'pot', 'toggle': 'button'}.get(k, k) in group_kinds:
                items.append(dict(fid=fid, kind='pot' if k == 'encoder' else k, c=c['circle'], geom=unary_union([x['geom'] for x in cs])))
        def runs_of(axis):
            out = []
            for kind in {i['kind'] for i in items}:
                same = [i for i in items if i['kind'] == kind]
                used = set()
                for i in same:
                    if i['fid'] in used:
                        continue
                    line = sorted([j for j in same if abs(j['c'][1 - axis] - i['c'][1 - axis]) < 1.0], key=lambda j: j['c'][axis])
                    run = [line[0]]
                    for j in line[1:]:
                        if j['c'][axis] - run[-1]['c'][axis] <= 32:
                            run.append(j)
                        else:
                            if len(run) >= 3:
                                out.append(run)
                            run = [j]
                    if len(run) >= 3:
                        out.append(run)
                    used |= {j['fid'] for j in line}
            return out
        boxes_done = []
        for run in sorted(runs_of(0) + runs_of(1), key=len, reverse=True):
            ids = {i['fid'] for i in run}
            if any(ids & d for d in boxes_done):
                continue
            if edits.get('group:' + min(ids), {}).get('off'):            # deleted in the window: say so, or it looks like a fault
                names = ', '.join(fps[i['fid']].ref for i in run)
                of_ = {'toggle': 'button'}.get(run[0]['kind'], run[0]['kind'])
                a._gone_boxes.append(dict(key='group:' + min(ids), of=of_, ref=names))
                boxes_done.append(ids)
                log.append(f"NOTE  you deleted the box round {names}. To bring it back, untick and tick its Box tick box, "
                           "or right-click the panel and choose Bring back deleted boxes")
                continue
            parts_geo = []
            for i in run:
                cx, cy, r = i['c']
                rr = auto_scale_radius(a, i['fid']) if i['kind'] == 'pot' else r + (a.ring_gap + a.ring_width if i['kind'] == 'button' and a.art_rings == 'on' else 0.6)
                parts_geo.append(Point(cx, cy).buffer(rr))
                if i['fid'] in label_box:               # where the label would be by itself: nudging it doesn't shift the frame
                    e_ = edits.get(i['fid'], {})
                    parts_geo.append(shapely_translate(label_box[i['fid']], -e_.get('dx', 0.0), -e_.get('dy', 0.0)))
            bb = unary_union(parts_geo).bounds
            room = box(bb[0] - 0.6, bb[1] - 0.6, bb[2] + 0.6, bb[3] + 0.6)
            far = [label_box[i['fid']] for i in run if i['fid'] in label_box and not room.contains(label_box[i['fid']])]
            if far:                                     # ...unless it's been moved right out of the frame
                bb = unary_union(parts_geo + far).bounds
            others = holes.difference(unary_union([i['geom'] for i in run]).buffer(0.01))
            other_labels = [b for f, b in label_box.items() if f not in ids and f not in knocked]
            names = ', '.join(fps[i['fid']].ref for i in run)
            gkey = 'group:' + min(ids)
            of_ = {'toggle': 'button'}.get(run[0]['kind'], run[0]['kind'])
            g0 = box_sides(edits, gkey, 'group:*' + of_)                  # made bigger (or a little smaller) in the window
            g_ = dict(g0)
            def framed(g):
                fb = (bb[0] - 1.5 - g.get('l', 0.0), bb[1] - 1.5 - g.get('t', 0.0), bb[2] + 1.5 + g.get('r', 0.0), bb[3] + 1.5 + g.get('b', 0.0))
                frame = rounded_box(*fb, 2.0)
                line = frame.difference(frame.buffer(-0.6, join_style=1))
                bad = line.intersects(others.buffer(0.5)) or any(line.intersects(b) for b in other_labels) or not inside.contains(line)
                return fb, line, bad
            fb, line, bad = framed(g_)
            if bad and g_:                                               # too big: as big as fits
                for f in (0.9, 0.8, 0.7, 0.6, 0.5, 0.4, 0.3, 0.2, 0.1, 0.0):
                    g_ = {k: (round(v * f, 2) if v > 0 else v) for k, v in g0.items()}
                    fb, line, bad = framed(g_)
                    if not bad:
                        log.append(f"NOTE  the box round {names} can't be that big: it would run into another part, a label or "
                                   "the edge. It's shown as big as fits")
                        break
            if bad:
                log.append(f"NOTE  no box round {names}: it would run into another part, a label or the edge")
                continue
            boxes_done.append(ids)
            shapes.append(line)
            a._tab_boxes.append(dict(key=gkey, kind='group', edges='lrtb', box=fb, ref=names, grow=dict(g_), of=of_))

    # 6. border
    if a.art_border == 'on':
        inner = outline.buffer(-border_inset(a), join_style=1)
        if a.art_border_radius > 0 and not inner.is_empty:       # its own rounded corners
            R = a.art_border_radius
            inner = inner.buffer(-R, join_style=2).buffer(R, quad_segs=16)
        if not inner.is_empty:
            band = inner.difference(inner.buffer(-max(0.1, a.art_border_width), join_style=1))
            band = band.difference(holes.buffer(0.8))
            for t in tab_areas:                                      # broken round the edge tabs
                band = band.difference(t.buffer(0.8))
            for f, b in label_box.items():
                if f not in knocked:
                    band = band.difference(b.buffer(0.6))
            shapes.append(band)

    # 7. title along the top, maker along the bottom: the first spot that's free
    taken = unary_union([holes.buffer(0.8)] + [b.buffer(0.6) for f, b in label_box.items() if f not in knocked]
                        + [g.buffer(0.6) for g in shapes])
    x1, y1, x2, y2 = outline.bounds
    border_in = border_inset(a) + (a.art_border_width if a.art_border == 'on' else 0.6)
    edge = border_in + 1.2 if a.art_border == 'on' else 2.0
    region = outline.buffer(-edge + 0.01)
    a._art_items = []
    def place(text, h, spots, what, key, vert=None, mirror=None):
        if not text.strip():
            return
        vert = vert or a.title_vertical
        mirror = (a.title_mirror == 'on' and what == 'title') if mirror is None else mirror
        tf, tbold = a.title_font or font, a.title_bold == 'on' if what == 'title' else sbold
        if what == 'title' and vert == 'stacked':  # letters one under another, each the right way up
            pitch = h * 1.35
            n = len(text)
            sh = []
            for i, ch in enumerate(text):
                if ch.strip():
                    sh += text_shapes(ch, 0, (i - (n - 1) / 2) * pitch, h, tf, tbold)
        else:
            sh = text_shapes(text, 0, 0, h, tf, tbold)
        if not sh:
            return
        if mirror:                                             # the letters flipped left to right, as in a mirror
            sh = [affinity.scale(p, xfact=-1, yfact=1, origin=(0, 0)) for p in sh]
        if what == 'title' and vert in ('on', 'on-mirror'):    # turned on its side: read from the bottom, or from the top
            sh = [affinity.rotate(p, -90 if vert == 'on' else 90, origin=(0, 0)) for p in sh]
        u = unary_union(sh); bx = u.bounds; w = bx[2] - bx[0]; hh = bx[3] - bx[1]
        pin = (a._art_pos or {}).get(key)
        def put(sx, sy):
            moved = [shapely_translate(p, sx, sy) for p in sh]
            shapes.extend(moved)
            a._art_items.append(dict(key=key, what=what, text=text, at=[round(sx, 3), round(sy, 3)], pinned=bool(pin),
                                     box=unary_union(moved).bounds, h=h, vert=vert, mirror=bool(mirror)))
            return unary_union(moved)
        if pin:                                   # where you dragged it
            mu = put(*pin)
            if not region.contains(mu) or mu.intersects(taken):
                log.append(f"WARN  the {what} '{text}' runs into a hole, a label or the edge where you put it - drag it somewhere clear")
            return
        for sx, sy in spots(w, hh):
            mu = unary_union([shapely_translate(p, sx, sy) for p in sh])
            if region.contains(mu) and not mu.intersects(taken):
                put(sx, sy); return
        first = next(iter(spots(w, hh)), None)
        if first is not None:                     # shown anyway, so you can drag it somewhere clear
            put(*first)
        log.append(f"WARN  no free space for the {what} '{text}' - it's put where it overlaps something: drag it in the "
                   f"preview, make the text smaller, or turn it off")
    m = edge + 0.4
    th = a.title_size
    if a.title_vertical in ('on', 'on-mirror', 'stacked'):
        title_spots = lambda w, hh: [(x1 + m + w / 2, (y1 + y2) / 2), (x2 - m - w / 2, (y1 + y2) / 2),
                                     (x1 + m + w / 2, y1 + m + hh / 2), (x2 - m - w / 2, y1 + m + hh / 2)]
    else:
        title_spots = lambda w, hh: [((x1 + x2) / 2, y1 + m + hh / 2), (x1 + m + w / 2, y1 + m + hh / 2),
                                     (x2 - m - w / 2, y1 + m + hh / 2), ((x1 + x2) / 2, y2 - m - hh / 2)]
    place(a.art_title, th, title_spots, 'title', 'title')
    for t in getattr(a, '_titles', []):           # copies of the title: the same words, each with its own place, size and direction
        if ('title:' + t['id']) in (a._art_pos or {}):
            place(a.art_title, float(t.get('size') or th), lambda w, hh: [], 'title', 'title:' + t['id'], vert=t.get('dir'),
                  mirror=bool(t.get('mirror')))
    ms = max(1.5, a.label_size * 0.8)
    place(a.art_maker, ms, lambda w, hh: [(x2 - m - w / 2, y2 - m - ms / 2), (x1 + m + w / 2, y2 - m - ms / 2),
                                      ((x1 + x2) / 2, y2 - m - ms / 2)], 'maker name', 'maker')

    if dropped:
        log.append(f"NOTE  auto artwork: left out {dropped} scale mark{'s' if dropped > 1 else ''} that would hit a hole, a label "
                   "or the edge")
    polys = []
    for g in shapes:
        g = g.intersection(inside)
        for p in (g.geoms if hasattr(g, 'geoms') else [g]):
            if p.geom_type == 'Polygon' and p.area > 1e-4:
                polys += fracture(p)
    return polys, knocked

_image_cache = {}

def image_shapes(path, cx, cy, w_mm, invert=False):
    """A picture (PNG, JPG, SVG...) as silkscreen polygons, w_mm wide and centred on (cx, cy): its dark parts print
    (its light parts with invert). Transparent parts never print. Returns (polygons, height in mm)."""
    from PIL import Image, ImageOps
    import tempfile
    key = (path, os.path.getmtime(path), round(w_mm, 3), bool(invert))
    if key in _image_cache:
        polys, h_mm = _image_cache[key]
    else:
        if path.lower().endswith('.svg'):
            ink = find_inkscape()
            if not ink:
                raise RuntimeError("SVG pictures need Inkscape to read them - install it, or use a PNG")
            import subprocess
            fd, png = tempfile.mkstemp(suffix='.png'); os.close(fd)
            subprocess.run([ink, path, '--export-type=png', f'--export-filename={png}', '--export-width=1200',
                            '--export-background=#ffffff', '--export-background-opacity=0'], capture_output=True, timeout=120)
            im = Image.open(png); im.load(); os.remove(png)
        else:
            im = Image.open(path); im.load()
        im = im.convert('RGBA')
        if max(im.size) > 1200:
            f = 1200 / max(im.size)
            im = im.resize((max(1, round(im.width * f)), max(1, round(im.height * f))), Image.LANCZOS)
        bg = Image.new('RGBA', im.size, (0, 0, 0, 255) if invert else (255, 255, 255, 255))
        g = Image.alpha_composite(bg, im).convert('L')
        if invert:
            g = ImageOps.invert(g)
        mm_px = w_mm / im.width
        h_mm = im.height * mm_px
        fd, png = tempfile.mkstemp(suffix='.png'); os.close(fd)
        try:
            g.save(png)
            polys = trace_png(png, 25.4 / mm_px, 0.0, 0.0)
        finally:
            os.remove(png)
        _image_cache[key] = (polys, h_mm)
    return [affinity.translate(p, cx - w_mm / 2, cy - h_mm / 2) for p in polys], h_mm

def image_items(images, folder, outline, groups, log):
    """Your pictures, placed: silkscreen polygons (holes left clear)."""
    out = []
    holes = unary_union([g['geom'] for g in groups]).buffer(0.3) if groups else None
    inside = outline.buffer(-0.6)
    for im in images:
        path = os.path.join(folder, im['file'])
        if not os.path.exists(path):
            log.append(f"WARN  picture {im['file']} is missing from the Front Panel\\{os.path.basename(folder)} folder - add it again"); continue
        try:
            polys, h = image_shapes(path, im['x'], im['y'], float(im['w']), im.get('invert', False))
        except Exception as e:
            log.append(f"WARN  couldn't read the picture {im['file']} ({e})"); continue
        rot = float(im.get('rot', 0) or 0) % 360
        frame = box(im['x'] - im['w'] / 2, im['y'] - h / 2, im['x'] + im['w'] / 2, im['y'] + h / 2)
        if rot:                                   # turned clockwise, about its middle
            polys = [affinity.rotate(p, rot, origin=(im['x'], im['y'])) for p in polys]
            frame = affinity.rotate(frame, rot, origin=(im['x'], im['y']))
        im['_box'] = frame.bounds
        if not polys:
            log.append(f"NOTE  picture {im['file']} has nothing dark enough to print - try 'White parts print' (right-click it)")
            continue
        u = unary_union(polys)
        if holes is not None and u.intersects(holes):
            log.append(f"NOTE  picture {im['file']} runs over a hole - that part is left off")
        if not inside.contains(u):
            log.append(f"NOTE  picture {im['file']} runs past the panel edge - that part is left off")
        u = u.intersection(inside)
        if holes is not None:
            u = u.difference(holes)
        for p in (u.geoms if hasattr(u, 'geoms') else [u]):
            if p.geom_type == 'Polygon' and p.area > 1e-4:
                out += fracture(p)
    return out

def text_boxes(placed, texts, edits, a, groups, outline, log, keys=()):
    """Boxes round texts or labels you asked for one (a double-function key: SAVE/LOAD over two keys): 'outline' draws a
    line round the text, 'filled' a solid bar with the text cut out of it. Each can be made longer in the window.
    Returns (silkscreen polygons, labels now cut out of a bar)."""
    font, bold = a.label_font, a.label_bold == 'on'
    sbold = bold or not font
    own = {'text:' + t['id']: t for t in texts}
    holes = unary_union([g['geom'] for g in groups]).buffer(0.3) if groups else None
    inside = outline.buffer(-0.6)
    polys, knocked = [], set()
    spec_of = lambda L: own.get(L['fid'], {}).get('box') if L['fid'] in own else edits.get(L['fid'], {}).get('box')
    taken = set()                                # texts already inside another bar
    band_of = {}
    def band(M, mb):
        """Top and bottom of a text for its box: the height of its capitals, so a '/' or a 'Q' doesn't make one box
        taller than the next. Only letters that reach well past that (a 'g' that is not in capitals) make it bigger."""
        if M['h'] not in band_of:
            hs = text_shapes('H', 0, 0, M['h'], font, sbold)
            band_of[M['h']] = unary_union(hs).bounds[1::2] if hs else (-M['h'] / 2, M['h'] / 2)
        b0, b1 = band_of[M['h']]; y0, y1 = M['y'] + b0, M['y'] + b1
        slack = max(0.45, M['h'] * 0.25) * 0.6
        return (mb[0], mb[1] if mb[1] < y0 - slack else y0, mb[2], mb[3] if mb[3] > y1 + slack else y1)
    def reach(L):                                # the longest bar goes first, so it takes in the shorter ones it covers
        g = edits.get('box:' + L['fid'], {})
        return -(L['w'] + g.get('l', 0.0) + g.get('r', 0.0)) * (L['h'] + g.get('t', 0.0) + g.get('b', 0.0))
    for L in sorted(placed, key=reach):
        spec = spec_of(L)
        if spec not in ('outline', 'filled') or L['fid'] in taken:
            continue
        key = 'box:' + L['fid']
        g = edits.get(key, {})
        pad_x, pad_y = max(0.8, L['h'] * 0.35), max(0.45, L['h'] * 0.25)
        txt = label_shapes(L, font, sbold)
        tb = unary_union(txt).bounds if txt else label_rect(L)
        if txt and not L.get('dir'):
            tb = band(L, tb)
        if L.get('dir'):
            # stacked or on its side: the ends of the text get the end room and its sides the side room, as across,
            # and a stacked box is as wide as the same text's box across is tall (wider only for letters wider than that)
            pad_x, pad_y = pad_y, pad_x
            if L['dir'] == 'stacked' and txt:
                ac = text_shapes(L['text'], 0, 0, L['h'], font, sbold)
                if ac:
                    b_ = band(dict(L, y=0.0), unary_union(ac).bounds); half = (b_[3] - b_[1]) / 2
                    tb = (min(tb[0], L['x'] - half), tb[1], max(tb[2], L['x'] + half), tb[3])
        def around(tb, ox=0.0, oy=0.0):
            return (tb[0] - pad_x - g.get('l', 0.0) + ox, tb[1] - pad_y - g.get('t', 0.0) + oy,
                    tb[2] + pad_x + g.get('r', 0.0) + ox, tb[3] + pad_y + g.get('b', 0.0) + oy)
        # other texts the box now reaches over (one long bar under a row of keys): they go in it, where they are
        def inside_of(bx):
            return [M for M in placed if M is not L and M['fid'] not in knocked and M['fid'] not in taken
                    and bx[0] <= M['x'] <= bx[2] and bx[1] <= M['y'] <= bx[3]]
        bx, anchor = around(tb), 'text'
        inner = inside_of(bx)
        if L['fid'] not in own:
            # a bar shared by several labels sits where the label would be by itself (plus wherever you dragged the bar),
            # so moving one label inside it - to centre it, say - doesn't drag the bar along
            e = edits.get(L['fid'], {})
            mx, my = e.get('dx', 0.0), e.get('dy', 0.0)
            fixed = around((tb[0] - mx, tb[1] - my, tb[2] - mx, tb[3] - my), g.get('ox', 0.0), g.get('oy', 0.0))
            if inside_of(fixed):
                bx, inner, anchor = fixed, inside_of(fixed), 'auto'
        if not inner:                            # just this text: keep it in the middle of a stretched box
            sx, sy = (g.get('r', 0.0) - g.get('l', 0.0)) / 2, (g.get('b', 0.0) - g.get('t', 0.0)) / 2
            if sx or sy:
                L['x'], L['y'] = round(L['x'] + sx, 4), round(L['y'] + sy, 4)
                txt = label_shapes(L, font, sbold)
                tb = band(L, unary_union(txt).bounds) if txt and not L.get('dir') else unary_union(txt).bounds if txt else tb
        # an end can come in past its first size (to line up with a key, say), but the box always holds its texts
        need = [tb] + [band(M, unary_union(mt).bounds) if not M.get('dir') else unary_union(mt).bounds
                       for M, mt in ((M, label_shapes(M, font, sbold)) for M in inner) if mt]
        bx = (min(bx[0], min(q[0] for q in need) - pad_x), min(bx[1], min(q[1] for q in need) - pad_y),
              max(bx[2], max(q[2] for q in need) + pad_x), max(bx[3], max(q[3] for q in need) + pad_y))
        if not L.get('dir'):
            # one height for every box (Box height), the box's middle on the middle of its capitals
            bh = getattr(a, 'box_height', 0.0) or 0.0
            if bh > 0:
                ys = [q for q in need]
                mid = (min(q[1] for q in ys) + max(q[3] for q in ys)) / 2
                bx = (bx[0], mid - bh / 2 - g.get('t', 0.0), bx[2], mid + bh / 2 + g.get('b', 0.0))
            # over a row of keys: the ends a set gap in from the outer keys it covers (pull an end over the next key to
            # take that one in too), so every bar lines up with its keys the same way
            if getattr(a, 'box_key_ends', 'off') == 'on' and keys:
                kg = getattr(a, 'box_key_gap', 1.0)
                ov = lambda k: min(bx[2], k[2]) - max(bx[0], k[0])
                over = [k for k in keys if ov(k) > 0.4 * (k[2] - k[0]) or ov(k) > 0.4 * (bx[2] - bx[0])]   # a short box: its keys
                near = [(max(k[1] - bx[3], bx[1] - k[3]), k) for k in over]
                near = [(d, k) for d, k in near if -0.5 < d < 12]
                if near:
                    d0 = min(d for d, k in near)
                    row = [k for d, k in near if d <= d0 + 2]
                    x0, x1 = min(k[0] for k in row) + kg, max(k[2] for k in row) - kg
                    if x1 - x0 > 1:
                        bx = (x0, bx[1], x1, bx[3])
                        inner = inside_of(bx)
                        if not inner and L.get('align') not in ('left', 'right'):   # one text: in the middle of its bar
                            L['x'] = round((x0 + x1) / 2, 4)
                            txt = label_shapes(L, font, sbold)
                            tb = band(L, unary_union(txt).bounds) if txt else tb
                        if tb[0] < x0 or tb[2] > x1:
                            log.append(f"NOTE  '{L['text']}' is longer than its box over the keys - make the gap at the "
                                       "ends smaller, or the text smaller")
        shape = rounded_box(*bx, min(0.8, (bx[3] - bx[1]) / 3))
        if spec == 'filled':
            for M in [L] + inner:
                mt = txt if M is L else label_shapes(M, font, sbold)
                if mt:
                    shape = shape.difference(unary_union(mt))
                    knocked.add(M['fid'])
                    a._knock_boxes[M['fid']] = dict(box=unary_union(mt).bounds, ref=M['ref'], text=M['text'], h=M['h'])
        else:
            shape = shape.difference(shape.buffer(-0.3, join_style=1))
            # the text goes on the panel as the same outlines the box was measured from, not as KiCad text: KiCad puts
            # TrueType text a little higher than its size says (about 0.07 x the size with some fonts), which left it
            # off centre in its box
            for M in [L] + inner:
                mt = txt if M is L else label_shapes(M, font, sbold)
                if mt:
                    polys += mt
                    knocked.add(M['fid'])
                    a._knock_boxes[M['fid']] = dict(box=unary_union(mt).bounds, ref=M['ref'], text=M['text'], h=M['h'])
        taken |= {M['fid'] for M in inner}
        a._tab_boxes.append(dict(key=key, kind='textbox', edges='lrtb', box=bx, ref=f"'{L['text']}'", anchor=anchor,
                                 members=[L['fid']] + [M['fid'] for M in inner]))
        if holes is not None and shape.intersects(holes):
            log.append(f"NOTE  the box round '{L['text']}' runs over a hole - that part is left off")
            shape = shape.difference(holes)
        shape = shape.intersection(inside)
        for p in (shape.geoms if hasattr(shape, 'geoms') else [shape]):
            if p.geom_type == 'Polygon' and p.area > 1e-4:
                polys += fracture(p)
    return polys, knocked

def line_shapes(lines, groups, outline, log):
    """Lines you drew in the window (a divider, a signal-flow arrow, a bracket): silkscreen polygons, broken round holes.
    Each also gets '_box', its bounding box, for the window."""
    from shapely.geometry import LineString
    holes = unary_union([g['geom'] for g in groups]) if groups else None      # a line runs right up to the hole's edge
    inside = outline.buffer(-0.3)
    polys = []
    for ln in lines:
        try:
            ax, ay, bx, by = (float(ln[k]) for k in ('x1', 'y1', 'x2', 'y2'))
            w = max(0.15, float(ln.get('w', 0.5)))
        except (KeyError, TypeError, ValueError):
            continue
        ln['_box'] = (min(ax, bx), min(ay, by), max(ax, bx), max(ay, by))
        d = math.hypot(bx - ax, by - ay)
        if d < 0.05:
            continue
        ux, uy = (bx - ax) / d, (by - ay) / d
        head = min(max(3.2 * w, 1.6), d / 2)               # arrowhead: as long as it is wide, never more than half the line
        ends = ln.get('arrow', 'none')
        sx, sy = (ax + ux * head * 0.8, ay + uy * head * 0.8) if ends == 'both' else (ax, ay)
        ex, ey = (bx - ux * head * 0.8, by - uy * head * 0.8) if ends in ('end', 'both') else (bx, by)
        parts = [LineString([(sx, sy), (ex, ey)]).buffer(w / 2, cap_style=2 if ends != 'none' else 1)]
        def tip(px, py, dx, dy):
            return Polygon([(px, py), (px - dx * head - dy * head / 2, py - dy * head + dx * head / 2),
                            (px - dx * head + dy * head / 2, py - dy * head - dx * head / 2)])
        if ends in ('end', 'both'):
            parts.append(tip(bx, by, ux, uy))
        if ends == 'both':
            parts.append(tip(ax, ay, -ux, -uy))
        shape = unary_union(parts)
        if holes is not None and shape.intersects(holes):
            shape = shape.difference(holes)
        if not inside.contains(shape):
            log.append(f"NOTE  a line you drew runs off the panel - that part is left off")
            shape = shape.intersection(inside)
        for p in (shape.geoms if hasattr(shape, 'geoms') else [shape]):
            if p.geom_type == 'Polygon' and p.area > 1e-4:
                polys += fracture(p)
    return polys

MARK_KINDS = ('circle', 'box', 'triangle', 'hexagon', 'diamond')

def part_points(g, cutouts, fps=None):
    """The parts you can see through a cutout, so a label can be put over each: the keys merged into one slot, and any part
    sitting under a window (Cherry switches under one big opening, say). Returns [(ref, (x, y), box)]."""
    out = {}
    if len(g.get('ids', ())) > 1:
        for c in cutouts:
            if c['id'] in g['ids']:
                b = c['geom'].bounds
                out[c['id']] = (c['ref'], ((b[0] + b[2]) / 2, (b[1] + b[3]) / 2), b)
    geom = g['geom']
    for uid, fp in (fps or {}).items():
        if uid in g['ids'] or uid in out or not str(fp.layer).startswith('F.'):
            continue
        box = courtyard_box(fp)
        # the middle of the part's outline - not its origin, which is often on pin 1 (Cherry MX switches, say)
        mid = ((box[0] + box[2]) / 2, (box[1] + box[3]) / 2) if box else (fp.world(*fp.fab_box_centre()) if fp.fab_box_centre() else (fp.x, fp.y))
        if geom.contains(Point(*mid)):
            out[uid] = (fp.ref, mid, box or (mid[0] - 2.5, mid[1] - 2.5, mid[0] + 2.5, mid[1] + 2.5))
    return sorted(((r, (round(p[0], 3), round(p[1], 3)), tuple(round(v, 3) for v in b)) for r, p, b in out.values()),
                  key=lambda t: (t[1][1], t[1][0]))

def group_anchors(groups):
    """A name for each cutout that stays the same while the part moves: what a shape you put round a hole is attached to."""
    seen, out = {}, []
    for g in groups:
        if g.get('key'):
            out.append(g['key'])
        else:
            base = sorted(str(i) for i in g['ids'])[0]
            seen[base] = seen.get(base, -1) + 1
            out.append(f'{base}#{seen[base]}')
    return out

def mark_shapes(marks, groups, anchors, placed, a, edits, outline, log):
    """Shapes you put round a hole (a ring, a box, a triangle, a hexagon, a diamond), as an outline or filled. A filled one
    has any label inside it cut out of it. Returns (polygons, labels cut out)."""
    font, bold = a.label_font, a.label_bold == 'on'
    sbold = bold or not font
    by_anchor = dict(zip(anchors, groups))
    inside = outline.buffer(-0.6)
    polys, knocked = [], set()
    for m in marks:
        g = by_anchor.get(m.get('on'))
        if g is None:
            log.append(f"NOTE  a shape you added was round a hole that isn't on the panel any more - it's left off")
            continue
        kind = m.get('kind', 'circle') if m.get('kind') in MARK_KINDS else 'circle'
        gap, w = float(m.get('gap', 1.0)), max(0.15, float(m.get('w', 0.6)))
        # an outline: the gap is from the hole to the line's inside edge, and a thicker line grows outwards
        if not m.get('fill'):
            gap += w
        e = edits.get('mark:' + m['id'], {})
        b = g['geom'].bounds
        if g.get('circle'):
            cx, cy, r0 = g['circle']
        else:
            cx, cy = (b[0] + b[2]) / 2, (b[1] + b[3]) / 2
            r0 = math.hypot(b[2] - b[0], b[3] - b[1]) / 2
        if kind == 'box':
            fb = (b[0] - gap - e.get('l', 0.0), b[1] - gap - e.get('t', 0.0), b[2] + gap + e.get('r', 0.0), b[3] + gap + e.get('b', 0.0))
            if fb[2] - fb[0] < 0.5 or fb[3] - fb[1] < 0.5:
                continue
            shape = rounded_box(*fb, max(0.0, float(m.get('r', 0.0) or 0.0)))
        else:
            R = r0 + gap + max([e.get(k, 0.0) for k in 'lrtb'] or [0.0])
            if R < 0.3:
                continue
            if kind == 'circle':
                shape = Point(cx, cy).buffer(R, quad_segs=48)
            else:
                n, rot = {'triangle': (3, -90), 'hexagon': (6, 0), 'diamond': (4, -90)}[kind]
                Rc = R / math.cos(math.pi / n)         # the hole fits inside: R is how far the flat sides are from the middle
                shape = Polygon([(cx + Rc * math.cos(math.radians(rot + 360 * k / n)),
                                  cy + Rc * math.sin(math.radians(rot + 360 * k / n))) for k in range(n)])
        other = unary_union([x['geom'] for x in groups if x is not g])
        if m.get('fill'):
            ink = shape.difference(g['geom'].buffer(0.3))
            for L in placed:                           # labels inside a filled shape are cut out of it
                if L['fid'] in knocked or not shape.contains(Point(L['x'], L['y'])):
                    continue
                txt = label_shapes(L, font, sbold)
                if txt:
                    ink = ink.difference(unary_union(txt))
                    knocked.add(L['fid'])
                    a._knock_boxes[L['fid']] = dict(box=unary_union(txt).bounds, ref=L['ref'], text=L['text'], h=L['h'])
        else:
            ink = shape.difference(shape.buffer(-w, join_style=2))
        if not other.is_empty:
            ink = ink.difference(other.buffer(0.4))
        if ink.is_empty:
            log.append(f"NOTE  the shape round {fmt_refs_plain(g)} is inside the hole (its gap is too small) - it's left off")
            continue
        if not inside.contains(ink):
            log.append(f"NOTE  the shape round {fmt_refs_plain(g)} runs off the panel - that part is left off")
            ink = ink.intersection(inside)
        for p in (ink.geoms if hasattr(ink, 'geoms') else [ink]):
            if p.geom_type == 'Polygon' and p.area > 1e-4:
                polys += fracture(p)
        a._tab_boxes.append(dict(key='mark:' + m['id'], kind='mark', edges='lrtb', box=shape.bounds, ref=fmt_refs_plain(g),
                                 shape=kind, hole=list(b), id=m['id']))
    return polys, knocked

def shapely_translate(g, dx, dy):
    from shapely.affinity import translate
    return translate(g, dx, dy)

# ---------------------------------------------------------------- gerbers
GERBER_LAYERS = 'F.Cu,B.Cu,F.Mask,B.Mask,F.SilkS,B.SilkS,Edge.Cuts'

def mac_kicad_dirs():
    """Folders on a Mac that hold KiCad.app (and pcbnew.app), the usual place first. People often leave the
    KiCad folder on the Desktop or in Downloads, or run it from the disk image, so look there too, and then
    ask Spotlight. A folder with 'KiCad 9' or '10' in its name sorts by that number, newest first."""
    import glob, subprocess
    home = os.path.expanduser('~')
    pats = ['/Applications/KiCad', '/Applications/KiCad*', home + '/Applications/KiCad*',
            home + '/Desktop/KiCad*', home + '/Downloads/KiCad*', home + '/Documents/KiCad*', '/Volumes/KiCad*']
    found = []
    for pat in pats:
        found += sorted(glob.glob(pat), reverse=True)
    try:
        r = subprocess.run(['mdfind', "kMDItemFSName == 'KiCad.app'"], capture_output=True, text=True, timeout=10)
        found += [os.path.dirname(x) for x in r.stdout.splitlines() if x.endswith('/KiCad.app')]
    except (OSError, subprocess.TimeoutExpired):
        pass
    out = []
    for d in found:
        d = os.path.realpath(d)
        if d not in out and os.path.isdir(os.path.join(d, 'KiCad.app')):
            out.append(d)
    return out

def find_kicad_cli():
    """KiCad's command-line tool, newest version first, or None."""
    import glob, shutil
    def ver(p):
        m = re.search(r'KiCad[\\/]([\d.]+)[\\/]', p)
        return [int(x) for x in m.group(1).split('.') if x.isdigit()] if m else [0]
    hits = sorted(glob.glob(r'C:\Program Files\KiCad\*\bin\kicad-cli.exe'), key=ver, reverse=True)
    if sys.platform == 'darwin':
        hits = [os.path.join(d, 'KiCad.app', 'Contents', 'MacOS', 'kicad-cli') for d in mac_kicad_dirs()]
    for p in hits + [shutil.which('kicad-cli')]:
        if p and os.path.exists(p):
            return p
    return None

def make_gerbers(panel_path, log):
    """Gerbers, drill files and a KiCad DRC check for the saved panel, zipped ready for the PCB maker.
    Returns the zip's path, or None."""
    import subprocess, zipfile, shutil
    cli = find_kicad_cli()
    if not cli:
        log.append("ERROR couldn't find KiCad's command-line tool (kicad-cli). It comes with KiCad 8 or later - "
                   "is KiCad installed in the usual place?"); return None
    if not os.path.exists(panel_path):
        log.append("ERROR there's no panel yet - generate it first"); return None
    try:
        v = subprocess.run([cli, 'version'], capture_output=True, text=True, timeout=60,
                           creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0)).stdout.strip()
        if v and int(v.split('.')[0]) < 9:
            log.append(f"ERROR the KiCad found here is version {v}, which can't read the panel (it's saved in KiCad 9 format). "
                       "Install KiCad 9 or 10"); return None
    except (OSError, ValueError, subprocess.TimeoutExpired):
        pass
    base = re.sub(r'\.kicad_pcb$', '', os.path.basename(panel_path))
    folder = os.path.dirname(os.path.abspath(panel_path))
    out = side_path(panel_path, '_gerbers')
    os.makedirs(os.path.dirname(out), exist_ok=True)
    if os.path.isdir(out):
        shutil.rmtree(out)                    # only ever our own output folder: no stale layers left behind
    os.makedirs(out)
    flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
    def run(args, what, fail='ERROR'):
        try:
            r = subprocess.run([cli] + args, capture_output=True, text=True, timeout=300, creationflags=flags)
        except (OSError, subprocess.TimeoutExpired) as e:
            log.append(f"{fail} KiCad couldn't make the {what} ({e})"); return False
        if r.returncode not in (0, 5):
            msg = (r.stderr or r.stdout or '').strip().splitlines()
            log.append(f"{fail} KiCad couldn't make the {what}: {msg[-1] if msg else 'exit code %d' % r.returncode}"
                       + (" (KiCad's DRC from the command line needs KiCad 8 or later)" if fail != 'ERROR' else ''))
            return False
        return True
    if not run(['pcb', 'export', 'gerbers', '-o', out + os.sep, '-l', GERBER_LAYERS, panel_path], 'gerbers'):
        return None
    # no drill map: it's a drawing for people, and board houses can take it for a layer of the board
    if not run(['pcb', 'export', 'drill', '-o', out + os.sep, '--excellon-separate-th', panel_path], 'drill files'):
        return None
    files = sorted(f for f in os.listdir(out) if os.path.isfile(os.path.join(out, f)))
    zpath = side_path(panel_path, '_gerbers.zip')
    with zipfile.ZipFile(zpath, 'w', zipfile.ZIP_DEFLATED) as z:
        for f in files:
            z.write(os.path.join(out, f), f)
    log.append(f"gerb  {len(files)} files -> {zpath}")
    # KiCad's own design rule check, as a second opinion (the report stays next to the panel)
    rpt = side_path(panel_path, '_drc.json')
    if run(['pcb', 'drc', '--format', 'json', '--severity-error', '--severity-warning', '-o', rpt, panel_path], 'DRC check', 'NOTE '):
        try:
            d = json.load(open(rpt, encoding='utf-8'))
            items = d.get('violations', []) + d.get('unconnected_items', []) + d.get('schematic_parity', [])
            errs = [v for v in items if v.get('severity') == 'error']
            warns = [v for v in items if v.get('severity') == 'warning']
            kinds = {}
            for v in errs + warns:
                kinds[v.get('description') or v.get('type', '?')] = kinds.get(v.get('description') or v.get('type', '?'), 0) + 1
            summary = '; '.join(f"{n} x {k}" for k, n in sorted(kinds.items(), key=lambda kv: -kv[1])[:4])
            if errs:
                log.append(f"WARN  KiCad's DRC found {len(errs)} error(s) and {len(warns)} warning(s): {summary}. "
                           f"Open the panel in KiCad and run Inspect > Design Rules Checker to see where")
            elif warns:
                log.append(f"NOTE  KiCad's DRC: no errors, {len(warns)} warning(s) ({summary})")
            else:
                log.append("drc   KiCad's DRC: no errors or warnings")
        except (OSError, ValueError):
            log.append("NOTE  KiCad's DRC ran, but its report couldn't be read")
    return zpath

# ---------------------------------------------------------------- where the panel lives
PANEL_DIR = 'Front Panel'
PANEL_SIDE_FILES = ('.kicad_pcb', '.panelgen.json', '_template.svg', '_artwork.svg', '.kicad_pro', '.kicad_prl', '.kicad_dru')

def design_slug(name):
    """The part of the file names for a design: '' for the first one (Front), so its files keep their old names."""
    s = re.sub(r'[^A-Za-z0-9]+', '_', (name or '').strip()).strip('_').lower()
    return '' if s in ('', 'front') else s

# Front Panel/<design>/ holds one design: its panel and KiCad files, with Inkscape/, Gerbers/ and Backups/ inside.
# Pictures/ (shared by the designs) and Deleted designs/ sit next to the design folders.
SUBFOLDERS = {'_artwork.svg': 'Inkscape', '_template.svg': 'Inkscape', '_gerbers.zip': 'Gerbers', '_gerbers': 'Gerbers',
              '_drc.json': 'Gerbers', '.before-reset.kicad_pcb': 'Backups'}
RESERVED_FOLDERS = ('pictures', 'images', 'deleted designs', 'inkscape', 'gerbers', 'backups')

def design_folder_name(design):
    """The folder of a design: 'Front' for the first one, else its name (without characters Windows can't have)."""
    if not design_slug(design):
        return 'Front'
    return re.sub(r'[\\/:*?"<>|]+', ' ', design).strip(' .') or design_slug(design)

def panel_root(pcb):
    return os.path.join(os.path.dirname(os.path.abspath(pcb)), PANEL_DIR)

def panel_file_name(pcb, design=''):
    slug = design_slug(design)
    return re.sub(r'\.kicad_pcb$', '', os.path.basename(pcb)) + ('_' + slug if slug else '') + '_panel.kicad_pcb'

def default_panel_path(pcb, design=''):
    """<board folder>/Front Panel/<design folder>/<board>_panel.kicad_pcb (<board>_<design>_panel... for other designs)"""
    return os.path.join(panel_root(pcb), design_folder_name(design), panel_file_name(pcb, design))

def flat_panel_path(pcb, design=''):
    """Where a design's panel was from v0.8 to v0.31: straight in the Front Panel folder."""
    return os.path.join(panel_root(pcb), panel_file_name(pcb, design))

def in_design_folder(panel_path):
    return os.path.basename(os.path.dirname(os.path.dirname(os.path.abspath(panel_path)))) == PANEL_DIR

def side_path(panel_path, end):
    """A file that goes with a panel, by its ending ('_artwork.svg', '_gerbers.zip', ...): in its subfolder in the new
    layout, next to the panel in the old one (or for a panel written somewhere else with -o)."""
    stem = re.sub(r'\.kicad_pcb$', '', os.path.abspath(panel_path))
    d, base = os.path.split(stem)
    sub = SUBFOLDERS.get(end) if in_design_folder(panel_path) else None
    return os.path.join(d, sub, base + end) if sub else stem + end

def pictures_dir(panel_path):
    """Pictures you add: Front Panel/Pictures (shared by all designs; 'images' in older versions)."""
    d = os.path.dirname(os.path.abspath(panel_path))
    root = os.path.dirname(d) if in_design_folder(panel_path) else d
    new, old = os.path.join(root, 'Pictures'), os.path.join(root, 'images')
    return old if (os.path.isdir(old) and not os.path.isdir(new)) else new

def tidy_panel_folder(pcb, force=False):
    """Move a PCB's panels from the flat Front Panel folder (v0.8 to v0.31) into one folder per design.
    Returns (moved: list of 'file -> folder', blocked: designs left alone because a KiCad lock file says they're open).
    force: the lock files are left over (KiCad is closed): delete them and move."""
    import glob, shutil
    root = panel_root(pcb)
    moved, blocked = [], []
    if not os.path.isdir(root):
        return moved, blocked
    board = re.sub(r'\.kicad_pcb$', '', os.path.basename(pcb))
    designs = [('', board + '_panel')]
    for mp in glob.glob(os.path.join(glob.escape(root), glob.escape(board) + '_*_panel.panelgen.json')):
        nm = load_memory(mp).get('design')
        stem = os.path.basename(mp)[:-len('.panelgen.json')]
        if nm and design_slug(nm) and stem == board + '_' + design_slug(nm) + '_panel':
            designs.append((nm, stem))
    for nm, stem in designs:
        mine = [f for f in os.listdir(root) if f.startswith(stem) and f[len(stem):len(stem) + 1] in ('.', '_', '-')]
        if not any(f in (stem + '.kicad_pcb', stem + '.panelgen.json') for f in mine):
            continue
        locks = glob.glob(os.path.join(glob.escape(root), '~' + glob.escape(stem) + '*'))
        if locks and not force:
            blocked.append(nm or 'Front'); continue
        for l in locks:
            try:
                os.remove(l)
            except OSError:
                pass
        dest = os.path.join(root, design_folder_name(nm))
        for f in mine:
            sub = SUBFOLDERS.get(f[len(stem):], '')
            to = os.path.join(dest, sub, f)
            if os.path.exists(to):
                continue
            os.makedirs(os.path.dirname(to), exist_ok=True)
            shutil.move(os.path.join(root, f), to)
            moved.append(f"{f} -> {design_folder_name(nm)}{('/' + sub) if sub else ''}")
    if os.path.isdir(os.path.join(root, 'images')) and not os.path.exists(os.path.join(root, 'Pictures')):
        os.rename(os.path.join(root, 'images'), os.path.join(root, 'Pictures'))
        moved.append('images -> Pictures')
    cache = os.path.join(root, '.artwork_cache.json')         # made again where it's needed now
    if moved and os.path.exists(cache):
        try:
            os.remove(cache)
        except OSError:
            pass
    return moved, blocked

def panel_path_now(pcb, design=''):
    """Where a design's panel is now: its own folder, or (not moved yet) the flat Front Panel folder, or next to the board."""
    new, flat = default_panel_path(pcb, design), flat_panel_path(pcb, design)
    if os.path.exists(new):
        return new
    if os.path.exists(flat) or os.path.exists(flat[:-len('.kicad_pcb')] + '.panelgen.json'):
        return flat
    if not design_slug(design) and os.path.exists(old_panel_path(pcb)):
        return old_panel_path(pcb)
    return new

def old_panel_path(pcb):
    """Where panels went before v0.8: next to the board."""
    return re.sub(r'\.kicad_pcb$', '', os.path.abspath(pcb)) + '_panel.kicad_pcb'

def lock_path(path):
    d, f = os.path.split(path)
    return os.path.join(d, '~' + f + '.lck')

def move_old_panel(pcb, new_path, log):
    """Move a panel made next to the board (older versions) into the Front Panel folder, memory and all."""
    old = old_panel_path(pcb)
    if not os.path.exists(old) or os.path.exists(new_path):
        if os.path.exists(old) and os.path.exists(new_path):
            log.append(f"NOTE  an older panel is still next to the board ({os.path.basename(old)}) - "
                       f"the one in '{PANEL_DIR}' is used; delete the old one when you're happy")
        return
    if os.path.exists(lock_path(old)):
        print(f"panelgen {VERSION}: nothing done")
        print(f"  ERROR {os.path.basename(old)} is open in KiCad, so it can't be moved into the '{PANEL_DIR}' folder. "
              f"Close it in KiCad and generate again")
        raise SystemExit(1)
    import shutil
    old_stem, new_stem = old[:-len('.kicad_pcb')], new_path[:-len('.kicad_pcb')]
    moved = []
    for ext in PANEL_SIDE_FILES:
        src = old_stem + ext
        if os.path.exists(src) and not os.path.exists(new_stem + ext):
            shutil.move(src, new_stem + ext)
            moved.append(os.path.basename(src))
    log.append(f"moved {', '.join(moved)} into the '{PANEL_DIR}' folder")

# ---------------------------------------------------------------- main
def main(argv=None, preview=None):
    """preview: pass a dict to get the panel geometry back without writing or moving any files."""
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('pcb', help='synth .kicad_pcb to read')
    ap.add_argument('-o', '--out', help="panel .kicad_pcb to write (default: 'Front Panel' folder next to the PCB)")
    ap.add_argument('--panel-type', choices=['separate', 'pcb'],
                    help="separate: a new panel board over your PCB (the default); pcb: your PCB is the panel - only artwork is added")
    ap.add_argument('--design', default='', help="which of the PCB's panel designs (default: the first one, Front)")
    ap.add_argument('--rules', default=os.path.join(APP_DIR, 'panel_rules.json'))
    ap.add_argument('--margin', type=float, help='extra panel beyond the PCB outline on every side, mm (default 0: panel = PCB outline)')
    for side in ('top', 'right', 'bottom', 'left'):
        ap.add_argument(f'--margin-{side}', type=float, help=f'override margin on the {side}')
    ap.add_argument('--corner-radius', type=float, help='rounded panel corners, mm (default 0)')
    ap.add_argument('--screw-dia', type=float, help='case screw hole diameter (default 2.2)')
    ap.add_argument('--screw-slot', type=float, help='make case holes slots this long, end to end, running along the edge (0 = round, default). --screw-inset is measured to the centre of the slot end nearest each edge')
    ap.add_argument('--rail-slot', type=float, help='Eurorack: make the rail holes horizontal slots this long, end to end (0 = round, default)')
    ap.add_argument('--screw-head', help="keep-out round screw holes for the screw's head: 'auto' (twice the hole, the default), "
                    "'off', or the head's size in mm. Labels and artwork inside it are warned about")
    ap.add_argument('--screw-inset', type=float, help='case screw centre distance from panel edges (default 3.5)')
    ap.add_argument('--screws', choices=['none', 'corners', 'corners+mid'], help='case screw holes around the panel edge (default none)')
    ap.add_argument('--min-web', type=float, help='warn when material between cutouts is thinner (default 1.0 mm)')
    ap.add_argument('--svg', action='store_true', default=None, help='also write a 1:1 SVG template for Inkscape')
    ap.add_argument('--grow', type=float,
                    help='make every opening (screens, switches, pots, jacks, LEDs) this much bigger, in mm; screw holes unchanged')
    ap.add_argument('--panel-layer',
                    help='shapes drawn on this PCB layer become cutouts exactly as drawn (default User.1)')
    ap.add_argument('--restore', action='append', default=[], metavar='REF',
                    help='bring back a cutout you deleted in the panel (e.g. H1, CASE-tl, or "all"); repeatable')
    ap.add_argument('--no-uncut-check', dest='check_uncut', action='store_const', const='off', default=None,
                    help="don't list parts that look like they go through the panel but got no cutout")
    ap.add_argument('--copper', choices=['back', 'off'],
                    help="copper over the back of the panel, 0.5 mm in from every edge and cutout (default back): board houses "
                         "work out the panel's size from it, and it stiffens the panel. 'off' for a panel with no copper")
    ap.add_argument('--labels', choices=['on', 'off'], help='add text labels from the PCB to the panel silkscreen (default off)')
    ap.add_argument('--label-size', type=float, help='label text height, mm (default 2.0)')
    ap.add_argument('--label-gap', type=float, help='gap between a cutout and its label, mm (default 1.5)')
    ap.add_argument('--label-pos', choices=['above', 'below'], help='labels above or below their cutout (default above)')
    ap.add_argument('--label-font', help='a font installed on your computer, e.g. Arial ("" = KiCad\'s own font, default)')
    ap.add_argument('--label-bold', choices=['on', 'off'])
    ap.add_argument('--label-caps', choices=['on', 'off'], help='ALL CAPS labels')
    ap.add_argument('--extras', choices=['on', 'off', 'texts', 'pictures'],
                    help='put your own text and pictures on the panel: on (default), off, or just texts or just pictures')
    ap.add_argument('--auto-art', choices=['on', 'off'], help='make artwork for you: pot scales, rings, output boxes, border, title')
    ap.add_argument('--art-style', help=argparse.SUPPRESS)   # the window's style name, kept with the settings
    ap.add_argument('--art-scale', choices=['none', 'ticks', 'numbers', 'bipolar'], help='pot scales (default ticks)')
    ap.add_argument('--art-rings', choices=['on', 'off'], help='rings round push buttons')
    ap.add_argument('--art-outputs', choices=['on', 'off'], help="jacks whose label says OUT get a filled box, the label cut out of it")
    ap.add_argument('--art-border', choices=['on', 'off'], help='a line round the panel, inside the case screws')
    ap.add_argument('--art-border-radius', type=float, help='round the corners of the border, mm (0 = follow the panel)')
    ap.add_argument('--art-border-width', type=float, help='thickness of the border line, mm (default 0.6)')
    ap.add_argument('--art-border-gap', type=float, help='panel edge to the border, mm (0 = automatic: 1.5, or just inside the case screws)')
    ap.add_argument('--ring-width', type=float, help='line thickness of the rings round buttons, mm (default 0.8)')
    ap.add_argument('--box-height', type=float, help='height of every box round a text, mm (0 = from the text, the default)')
    ap.add_argument('--box-key-ends', choices=['on', 'off'], help='a box round a text over keys ends a set gap in from its outer keys')
    ap.add_argument('--box-key-gap', type=float, help='that gap, mm (default 1)')
    ap.add_argument('--ring-gap', type=float, help='gap between a button hole and its ring, mm (default 0.8)')
    ap.add_argument('--art-groups', help="a box round rows or columns of 3+ of the same control: on, off, or which kinds, e.g. pot,button,jack")
    ap.add_argument('--art-tabs', choices=['on', 'off'], help='a filled tab, labels cut out, for jacks on the panel edge')
    ap.add_argument('--art-title', help='title along the top of the panel')
    ap.add_argument('--art-maker', help='your name or brand, small, along the bottom')
    ap.add_argument('--title-size', type=float, help='title height, mm (default 5)')
    ap.add_argument('--title-font', help='font for the title ("" = the label font)')
    ap.add_argument('--title-bold', choices=['on', 'off'])
    ap.add_argument('--title-mirror', choices=['on', 'off'], help='the title as a mirror image (letters flipped left to right)')
    ap.add_argument('--title-vertical', choices=['off', 'stacked', 'on', 'on-mirror'],
                    help='title down a side: stacked = letters one under another; on = turned on its side, read from the bottom')
    ap.add_argument('--knob-size', type=float, help='knob diameter, mm: the pot scale starts outside it (default 13)')
    ap.add_argument('--pot-sweep', type=float, help='how far the pots turn, degrees (default 300)')
    ap.add_argument('--scale-text', type=float, help='size of the numbers on pot scales, mm (default 1.4)')
    ap.add_argument('--artwork', choices=['on', 'off'],
                    help="import the 'Artwork' layer of <panel>_artwork.svg (made in Inkscape from the template) onto the silkscreen")
    ap.add_argument('--artwork-file', help='a different artwork SVG to import (default: <panel>_artwork.svg in the Front Panel folder)')
    ap.add_argument('--make-artwork-file', action='store_true',
                    help='start <panel>_artwork.svg from the template (only if it does not exist yet)')
    ap.add_argument('--gerbers', action='store_true',
                    help="after writing the panel, make gerbers + drill files (zipped) and run KiCad's DRC, using kicad-cli")
    ap.add_argument('--ui-state', help=argparse.SUPPRESS)   # JSON from the window: ignored parts and label edits
    ap.add_argument('--again', action='store_true',
                    help='reuse the settings from the last run on this panel (any option you also give still wins)')
    a = ap.parse_args(argv)

    early = []
    if a.out:
        out_path = a.out
    elif preview is not None:   # read-only: use wherever the panel is now
        out_path = panel_path_now(a.pcb, a.design)
    else:
        if not design_slug(a.design):
            move_old_panel(a.pcb, flat_panel_path(a.pcb), early)
        moved, blocked = tidy_panel_folder(a.pcb)          # one folder per design (from v0.32)
        if moved:
            early.append(f"tidy  moved {len(moved)} files into a folder for each design: " + '; '.join(moved))
        out_path = panel_path_now(a.pcb, a.design)
        if blocked:
            early.append(f"NOTE  {', '.join(blocked)} is open in KiCad, so its files stay where they are for now - close it "
                         f"in KiCad, and they move into their own folder next time")
        os.makedirs(os.path.dirname(out_path), exist_ok=True)
    mem_path = re.sub(r'\.kicad_pcb$', '', out_path) + '.panelgen.json'
    saved = load_memory(mem_path).get('settings', {}) if a.again else {}
    defaults = dict(panel_type='separate', margin=0.0, corner_radius=0.0, screw_dia=2.2, screw_inset=3.5, screw_slot=0.0, rail_slot=0.0, screws='none', screw_head='auto',
                    min_web=1.0, svg=False, grow=0.0, panel_layer='User.1', check_uncut='on', copper='back',
                    artwork='off', artwork_file='',
                    labels='off', label_size=2.0, label_gap=1.5, label_pos='above', label_font='', label_bold='off', label_caps='off',
                    extras='on', auto_art='off', art_style='', art_scale='ticks', art_rings='on', art_outputs='off', art_border='off', art_border_radius=0.0, art_border_gap=0.0, art_border_width=0.6, ring_width=0.8, ring_gap=0.8, box_height=0.0, box_key_ends='off', box_key_gap=1.0,
                    art_groups='off', art_tabs='off', art_title='',
                    art_maker='', title_size=5.0, title_font='', title_bold='on', title_vertical='off', title_mirror='off', knob_size=13.0, pot_sweep=300.0, scale_text=1.4)
    for k, d in defaults.items():          # explicit option > saved (with --again) > built-in default
        if getattr(a, k) is None:
            setattr(a, k, saved.get(k, d))
    for side in ('top', 'right', 'bottom', 'left'):
        k = f'margin_{side}'
        if getattr(a, k) is None and a.margin == saved.get('margin', a.margin) and k in saved:
            setattr(a, k, saved[k])
    if a.again and not saved:
        print("note: no saved settings for this panel yet - using defaults")

    mem0 = load_memory(mem_path)
    ui = json.loads(a.ui_state) if a.ui_state else {}
    ignore_uncut = ui.get('ignore', mem0.get('ignore_uncut', {}))
    label_edits = ui.get('label_edits', mem0.get('label_edits', {}))
    # a back panel: made as you see it from behind (mirrored), printed on its top side, fitted printed side out.
    # It has only the holes you keep: at the start the PCB's mounting holes and the screws of screens.
    a._back = ui.get('side', mem0.get('side')) == 'back'
    back_on = set(ui.get('back_on', mem0.get('back_on', [])))
    back_off = set(ui.get('back_off', mem0.get('back_off', [])))
    texts = [dict(t) for t in ui.get('texts', mem0.get('texts', []))]
    images = [dict(i) for i in ui.get('images', mem0.get('images', []))]
    lines = [dict(i) for i in ui.get('lines', mem0.get('lines', []))]
    marks = [dict(i) for i in ui.get('marks', mem0.get('marks', []))]
    a._titles = [dict(i) for i in ui.get('titles', mem0.get('titles', []))]
    a._art_pos = dict(ui.get('art_pos', mem0.get('art_pos', {})))
    added = [dict(s) for s in ui.get('shapes', mem0.get('shapes', []))]
    cfg = json.load(open(a.rules))
    cfg['grow'] = a.grow
    pcb_text, pcb = read_board(a.pcb)
    log = early
    if _dup_refs.get(os.path.abspath(a.pcb)):
        log.append(f"NOTE  {', '.join(_dup_refs[os.path.abspath(a.pcb)])} had the same ID in the PCB file as another part (a copied "
                   f"footprint?) - each is given its own here. Updating the footprints in KiCad fixes it in the file")
    m = {s: getattr(a, f'margin_{s}') if getattr(a, f'margin_{s}') is not None else a.margin
         for s in ('top', 'right', 'bottom', 'left')}
    tpl, hp = eurorack_template(pcb)
    a._is_pcb = a.panel_type == 'pcb' and not tpl
    if a._is_pcb:                             # your PCB is the panel: its own size and edge, printed on its front
        m = dict(top=0.0, right=0.0, bottom=0.0, left=0.0)
        a._back, a.screws = False, 'none'
    if a._back and tpl:
        log.append("NOTE  a back panel isn't made for a Eurorack module - this design is made as a front panel")
        a._back = False
    if a._back:                               # seen from behind, the left margin is on the right
        m['left'], m['right'] = m['right'], m['left']
    rail_holes, rail_warn, rail_bad = [], 0, []
    if tpl:
        if abs(tpl.angle) > 0.01:
            print(f"panelgen {VERSION}: nothing done")
            print(f"  ERROR the Eurorack template {tpl.ref} is rotated {tpl.angle:g} degrees. Set it back to 0 and generate again")
            return 1
        ew, rail_holes, src = eurorack_spec(hp)
        x1, y1 = tpl.x, tpl.y
        x2, y2 = x1 + ew, y1 + ER_HEIGHT
        log.append(f"eurorack {hp}HP panel {ew:g} x {ER_HEIGHT:g} mm" +
                   ("" if src == 'Doepfer' else f"  (CHECK: {hp}HP isn't in Doepfer's width table, {ew:g} mm is estimated)"))
        if any(m.values()) or a.screws != 'none':
            log.append("NOTE  Eurorack panel: the panel size and holes are standard, so expand-panel and case-hole settings are ignored")
        a.screws = 'none'
        a._pcb_box = None                         # Eurorack: tabs hang from the panel edge, as before
        rail_bad = []
        rail_warn = check_rails(pcb, tpl, x1, y1, x2, y2, log, rail_bad)
    else:
        bx1, by1, bx2, by2 = board_outline(pcb)
        a._pcb_box = (bx1, by1, bx2, by2)
        x1, y1, x2, y2 = bx1 - m['left'], by1 - m['top'], bx2 + m['right'], by2 + m['bottom']
        log.append(f"pcb   {bx2-bx1:.2f} x {by2-by1:.2f} mm")
        log.append(f"panel {x2-x1:.2f} x {y2-y1:.2f} mm  (margins T{m['top']} R{m['right']} B{m['bottom']} L{m['left']})")
        # the panel's corners come from Corner radius, not from the PCB: say so when the PCB's own corners differ
        pr = None if a.panel_type == 'pcb' else pcb_corner_radius(pcb, (bx1, by1, bx2, by2))
        if pr:
            same = len(set(m[k] for k in ('top', 'right', 'bottom', 'left'))) == 1
            want = pr + m['top'] if same else None             # even margins: the PCB's curve, the margin further out
            if want is None or abs(a.corner_radius - want) > 0.05:
                tip = (f" - set it to {want:g} for corners that follow the PCB's" + (f" (its {pr:g} + the {m['top']:g} mm margin)" if m['top'] else '')
                       if want is not None else '')
                log.append(f"NOTE  your PCB has {pr:g} mm round corners; the panel uses Corner radius {a.corner_radius:g}"
                           f" (Panel tab){tip}")
    outline = box(x1, y1, x2, y2)
    if a.corner_radius > 0:
        outline = outline.buffer(-a.corner_radius).buffer(a.corner_radius, quad_segs=32)
    board_holes = []
    if a._is_pcb:
        own, board_holes = board_shape(pcb)
        if own is not None:
            outline = own
        log.append(f"pcb is the panel: its own edge and {len(board_holes)} cutout{'s' if len(board_holes) != 1 else ''} are kept as they "
                   "are, no holes are added for parts, and only artwork is added (on F.SilkS, kept off bare pads)")
        if a.labels == 'on':
            log.append("NOTE  labels from the PCB need holes to sit next to, so there are none here - add your own texts instead")

    if a._is_pcb:
        cutouts = [{'id': f'board{n}', 'key': f'board:{n}', 'ref': 'PCB cutout', 'rule': 'PCB cutout', 'merge': False,
                    'geom': g, 'circle': None, 'board': True} for n, g in enumerate(board_holes)]
    else:
        cutouts = collect_cutouts(pcb, cfg, log)
        cutouts = drop_markers(cutouts + drawn_cutouts(pcb, a.panel_layer, log), log, a.panel_layer)
    a._back_hidden = []
    if a._back:
        cutouts, a._back_hidden = back_cutouts(cutouts, a._pcb_box, back_on, back_off, log)
    uncut = []
    if a.check_uncut == 'on' and not a._back and not a._is_pcb:      # a back panel leaves the parts off on purpose
        parts_without_cutouts(pcb, cutouts, tpl, log, uncut, ignore_uncut, cfg.get('_none_ids', set()))

    # case screws
    case_warn = 0
    i = a.screw_inset
    spots = []
    if a.screws != 'none':
        spots += [('tl', x1 + i, y1 + i), ('tr', x2 - i, y1 + i), ('br', x2 - i, y2 - i), ('bl', x1 + i, y2 - i)]
    if a.screws == 'corners+mid':
        mx, my = (x1 + x2) / 2, (y1 + y2) / 2
        spots += [('t', mx, y1 + i), ('b', mx, y2 - i), ('l', x1 + i, my), ('r', x2 - i, my)]
    slot = a.screw_slot > a.screw_dia + 1e-6
    if spots and 0 < a.screw_slot <= a.screw_dia:
        log.append(f"NOTE  case hole slot length {a.screw_slot:g} mm isn't longer than the {a.screw_dia:g} mm hole - using round holes")
    case_geoms = []
    for name, sx, sy in spots:
        if slot:
            # Runs along the edge: left/right sides vertical, top/bottom and corners horizontal.
            # Distance from edge is to the centre of the slot's end radius, so a slot is never closer to
            # any edge than a round hole would be: side slots are centred, corner slots grow inwards.
            n = a.screw_slot - a.screw_dia
            if name in ('l', 'r'):
                seg = [(sx, sy - n / 2), (sx, sy + n / 2)]
            elif name in ('t', 'b'):
                seg = [(sx - n / 2, sy), (sx + n / 2, sy)]
            else:
                inward = 1 if name in ('tl', 'bl') else -1
                seg = [(sx, sy), (sx + inward * n, sy)]
            geom, circ = LineString(seg).buffer(a.screw_dia / 2, quad_segs=32), None
        else:
            geom, circ = Point(sx, sy).buffer(a.screw_dia / 2, quad_segs=64), (sx, sy, a.screw_dia / 2)
        case_geoms.append(geom)
        cutouts.append({'id': f'CASE-{name}', 'key': f'case:{name}', 'ref': f'CASE-{name}', 'rule': 'case slot' if slot else 'case screw',
                        'merge': False, 'geom': geom, 'circle': circ})
    # Eurorack rail holes (standard positions; edge distance is fixed by the standard, so no case-hole warning)
    rslot = (a.rail_slot or 0) > ER_HOLE_DIA + 1e-6
    for x, side in rail_holes:
        name = side + ('c' if abs(x - (x2 - x1) / 2) < 0.01 else 'l' if x < (x2 - x1) / 2 else 'r')
        hx, hy = x1 + x, (y1 + ER_HOLE_Y if side == 't' else y2 - ER_HOLE_Y)
        if rslot:
            n = a.rail_slot - ER_HOLE_DIA
            geom, circ = LineString([(hx - n / 2, hy), (hx + n / 2, hy)]).buffer(ER_HOLE_DIA / 2, quad_segs=32), None
        else:
            geom, circ = Point(hx, hy).buffer(ER_HOLE_DIA / 2, quad_segs=64), (hx, hy, ER_HOLE_DIA / 2)
        cutouts.append({'id': f'RAIL-{name}', 'key': f'rail:{name}', 'ref': f'RAIL-{name}', 'rule': 'rail slot' if rslot else 'rail hole',
                        'merge': False, 'geom': geom, 'circle': circ})
    cutouts += added_cutouts(added)
    if spots:
        # rule of thumb: keep at least one hole-width of panel between a screw hole and the edge
        edge = min(outline.exterior.distance(g) for g in case_geoms)
        if a.min_web <= edge < a.screw_dia - 1e-6:
            if edge >= a.screw_inset - a.screw_dia / 2 - 0.01:
                fix = f"edge to hole centre {1.5 * a.screw_dia:g} mm or more"
            else:
                fix = "the rounded corners bring the corner holes closer - increase edge to hole centre, or reduce the corner radius"
            log.append(f"WARN  case holes: only {edge:.2f} mm of panel between hole and edge - easy to crack when tightening. "
                       f"Aim for at least {a.screw_dia:g} mm ({fix})")
            case_warn = 1

    # memory of what panelgen made last time, and what you deleted
    memory = load_memory(mem_path)
    # started again (Reset in the window): the panel file in KiCad is left out - its hand-placed parts, drawn cutouts and
    # edited holes - and the next panel file is made from the PCB alone. The old one is kept as a backup when it's replaced.
    fresh = bool(ui.get('fresh', mem0.get('fresh', False)))
    suppressed = {} if fresh else dict(memory.get('suppressed', {}))
    kept = {} if fresh else dict(memory.get('kept', {}))
    restored_ids = []
    def wanted(v):
        return any(w.lower() == 'all' or v['ref'].lower() == w.lower() or w.lower() in (r.lower() for r in v.get('refs', []))
                   for w in a.restore)
    for want in a.restore:
        w = want.lower()
        match = lambda v: w == 'all' or v['ref'].lower() == w or w in (r.lower() for r in v.get('refs', []))
        hits = [k for k, v in suppressed.items() if match(v)]
        for k in hits:
            log.append(f"restore {suppressed.pop(k)['ref']} (was deleted)")
        khits = [k for k, v in kept.items() if match(v)]
        for k in khits:
            v = kept.pop(k); restored_ids += v['uuids']
            log.append(f"restore {v['ref']} (your edit replaced by a fresh cutout)")
        if not hits and not khits:
            names = [v['ref'] for v in list(suppressed.values()) + list(kept.values())]
            log.append(f"WARN  --restore {want}: nothing by that name was deleted or edited"
                       + (f" (yours: {', '.join(names)})" if names else ""))

    existing_text, removed, manual = None, 0, []
    a._print_items = []
    if fresh and os.path.exists(out_path):
        log.append("NOTE  started again from the PCB: parts and cutouts placed in the panel file in KiCad are left out"
                   + (" - the old panel file is kept as a backup when you generate" if preview is not None else ""))
    if os.path.exists(out_path) and not fresh and a._is_pcb:
        t, tree = read_board(out_path)               # only your text and labels moved or retyped in KiCad are taken back
        label_changes_in_panel(tree, memory, label_edits, log)
        text_changes_in_panel(tree, memory, texts, log)
    elif os.path.exists(out_path) and not fresh:
        t, tree = read_board(out_path)
        live = [c for c in cutouts if c['key'] not in {k for v in suppressed.values() for k in v['member_keys']}]
        trial, _ = merge_and_check(live, outline, a.min_web, [])
        for k, info in find_deletions(memory, tree, trial, log).items():
            if wanted(info):
                continue
            suppressed[k] = info
            log.append(f"gone  {info['ref']} - deleted in the panel, will stay off")
        for k, info in find_edits(memory, tree).items():
            if wanted(info):
                restored_ids += info['uuids']; continue
            kept[k] = info
            b = info['box_now']
            log.append(f"edit  {info['ref']} - changed in the panel to {b[2]-b[0]:.2f} x {b[3]-b[1]:.2f} mm, your version is kept")
        present_ids = {u for u, _ in item_boxes(tree)}
        for k in [k for k, v in kept.items() if not set(v['uuids']) & present_ids]:
            v = kept.pop(k); suppressed[k] = v
            log.append(f"gone  {v['ref']} - your edited cutout was deleted in the panel, will stay off")
        # an edited cutout whose part has since moved or changed on the PCB
        now = {g['key']: g['geom'].bounds for g in trial}
        for k, info in kept.items():
            if k in now and not same_box(now[k], info['box']):
                log.append(f"WARN  {info['ref']} moved or changed on the PCB since you edited its panel cutout - "
                           f"your edited version stays where it was (--restore {info['ref']} to regenerate it)")
        if memory.get('outline_box'):
            ob = [b for u, b in item_boxes(tree) if u in set(memory.get('outline', []))]
            if ob and not same_box(ob[0], memory['outline_box']):
                log.append("NOTE  the panel outline was changed in KiCad - it is always rebuilt from the margins; "
                           "use --margin / --margin-top etc. to change the size")
        label_changes_in_panel(tree, memory, label_edits, log)
        text_changes_in_panel(tree, memory, texts, log)
        keep_ids = [u for v in kept.values() for u in v['uuids']]
        last_ids = [u for v in memory.get('generated', {}).values() for u in v['uuids']] + memory.get('outline', []) + restored_ids
        existing_text, removed = strip_generated(t, tree, last_ids, keep_ids)
        names = {u: v['ref'] for v in kept.values() for u in v['uuids']}
        kept_tree = parse(existing_text + ')')
        manual = manual_cutouts(kept_tree, names)
        a._print_items = kicad_print_items(kept_tree)
    if a._is_pcb:
        existing_text, manual = None, []            # the panel is your PCB as it is now, with the artwork added
        a._print_items = kicad_print_items(pcb)

    # a hole you added here and then deleted in KiCad is simply gone (nothing to bring back)
    for k in [k for k, v in suppressed.items() if all(str(m).startswith('add:') for m in v['member_keys'])]:
        gone = {str(m)[4:] for m in suppressed.pop(k)['member_keys']}
        added = [s for s in added if s['id'] not in gone]
    off = {k for v in list(suppressed.values()) + list(kept.values()) for k in v['member_keys']}
    for v in suppressed.values():
        log.append(f"off   {v['ref']} @({v['at'][0]:.2f}, {v['at'][1]:.2f}) - deleted in panel (--restore {v['ref']} to bring back)")
    for v in kept.values():
        log.append(f"yours {v['ref']} - edited in panel, kept as you left it (--restore {v['ref']} to regenerate)")
    if cfg.get('_grown'):
        log.append(f"grow  +{a.grow:g} mm on {cfg['_grown']} openings (screw and mounting holes unchanged)")
    cutouts = [c for c in cutouts if c['key'] not in off]

    groups, problems = merge_and_check(cutouts + manual, outline, a.min_web, log)
    problems += case_warn + rail_warn
    shapes = [g for g in groups if not g['manual']]
    placed, label_rows = [], []
    a._art_edits = label_edits
    part_fps = {fp.uuid: fp for fp in map(Footprint, kids(pcb, 'footprint')) if fp.uuid}
    part_fps.update({c['id']: c['fp'] for c in cutouts + manual if c.get('fp')})
    # your own text and pictures can be left off the panel without losing them
    shown_texts = texts if a.extras in ('on', 'texts') else []
    shown_images = images if a.extras in ('on', 'pictures') else []
    if a.labels == 'on' or shown_texts:
        n0 = len(log)
        placed, label_rows = make_labels(pcb, cutouts + manual, groups, outline, a, label_edits, log,
                                         no_hole=set(cfg.get('_none_ids', set())) | set(ignore_uncut),
                                         clear=auto_label_clearance(cutouts + manual, part_fps, a),
                                         texts=shown_texts, pcb_labels=a.labels == 'on')
        problems += sum(1 for l in log[n0:] if l.startswith('WARN'))
        log.append(f"labels {len(placed)} on the silkscreen ({sum(1 for r in label_rows if r['hide'])} hidden, "
                   f"{sum(1 for r in label_rows if not r['hide'] and not r['text'].strip())} with no text)")
    a._markers = centre_markers(pcb, label_edits, outline) if a._is_pcb else [] if a._back else part_markers(pcb, set(cfg.get('_none_ids', set())) | set(ignore_uncut), outline)
    a._auto, knocked, a._art_items, a._knock_boxes, a._tab_boxes = [], set(), [], {}, []
    a._gone_boxes = []
    if a.auto_art == 'on':
        n0 = len(log)
        a._auto, knocked = auto_artwork(cutouts + manual, part_fps, groups, outline, placed, a, label_edits, log,
                                        no_hole=set(cfg.get('_none_ids', set())) | set(ignore_uncut))
        problems += sum(1 for l in log[n0:] if l.startswith('WARN'))
        log.append(f"auto  {len(a._auto)} shapes of artwork made for you"
                   + (f" ({len(knocked)} label{'s' if len(knocked) > 1 else ''} cut out of output boxes)" if knocked else ''))
    anchors = group_anchors(groups)
    mk_polys, mk_knocked = mark_shapes(marks, groups, anchors, [L for L in placed if L['fid'] not in knocked], a, label_edits, outline, log)
    a._auto += mk_polys
    knocked |= mk_knocked
    tb_polys, tb_knocked = text_boxes([L for L in placed if L['fid'] not in knocked], shown_texts, label_edits, a, groups, outline, log,
                                        keys=[c['geom'].bounds for c in cutouts + manual if c.get('merge')])
    a._auto += tb_polys
    a._auto += line_shapes(lines, groups, outline, log)
    knocked |= tb_knocked
    placed = [L for L in placed if L['fid'] not in knocked]     # those are in the artwork now, cut out of their box
    # the template and the artwork file's guides first, so the artwork is rendered on the panel's current page
    if preview is None and (a.svg or a.make_artwork_file or os.path.exists(artwork_path_for(out_path))):
        os.makedirs(os.path.dirname(out_path), exist_ok=True)
        svg_path = side_path(out_path, '_template.svg'); os.makedirs(os.path.dirname(svg_path), exist_ok=True)
        write_svg(svg_path, x1, y1, x2, y2, groups, placed, a)
        log.append(f"svg   {svg_path}")
        art_svg = artwork_path_for(out_path)
        if os.path.exists(art_svg):
            refresh_artwork_guides(art_svg, svg_path, log)
        if a.make_artwork_file:
            if os.path.exists(art_svg):
                log.append(f"NOTE  {os.path.basename(art_svg)} already exists - left as it is, so your artwork is safe")
            else:
                import shutil
                os.makedirs(os.path.dirname(art_svg), exist_ok=True)
                shutil.copyfile(svg_path, art_svg)
                log.append(f"art   started {art_svg} - open it in Inkscape and draw on the 'Artwork' layer")
    if preview is not None and not a.artwork_file and os.path.exists(artwork_path_for(out_path)):
        import tempfile
        fd, tmp = tempfile.mkstemp(suffix='.svg'); os.close(fd)
        try:
            write_svg(tmp, x1, y1, x2, y2, groups, placed, a)
            refresh_artwork_guides(artwork_path_for(out_path), tmp, log)
        finally:
            os.remove(tmp)
    art = []
    if a.artwork == 'on':
        art_svg = a.artwork_file or artwork_path_for(out_path)
        if not os.path.exists(art_svg):
            log.append(f"ERROR no artwork file yet ({os.path.basename(art_svg)}). Click 'Create artwork file' in the window "
                       f"(or use --make-artwork-file), draw on its Artwork layer in Inkscape, save, then generate")
        else:
            art = import_artwork(art_svg, outline, log, os.path.dirname(art_svg) if os.path.isdir(os.path.dirname(art_svg)) else None)
    art = art + a._auto
    if shown_images:
        art = art + image_items(shown_images, pictures_dir(out_path), outline, groups, log)
    pads = pad_shapes(pcb) + mask_shapes(pcb) if a._is_pcb else []
    if pads and (art or placed):
        bare = unary_union(pads).buffer(0.2)                  # 0.2 mm between print and a bare pad
        cut = []
        for p in art:
            q = p.difference(bare) if p.intersects(bare) else p
            for r in (q.geoms if hasattr(q, 'geoms') else [q]):
                if r.geom_type == 'Polygon' and r.area > 0.01:
                    cut += fracture(r) if r.interiors else [r]
        art = cut
        over = [L['text'] for L in placed if box(*label_rect(L)).intersects(bare)]
        if over:
            log.append(f"WARN  {', '.join(over)} is over bare copper (a pad, or a shape on F.Mask) - move it, or it is not printed there")
            problems += 1
    keep_res = check_keepouts(screw_keepouts(groups, a), placed, art, log)
    problems += sum(1 for _, bad in keep_res if bad)
    problems += check_print_items(a._print_items, groups, outline, screw_keepouts(groups, a), log)
    if preview is not None and a.make_artwork_file:      # the window's 'Create artwork file' button: no panel written
        os.makedirs(os.path.dirname(out_path), exist_ok=True)
        svg_path = side_path(out_path, '_template.svg'); os.makedirs(os.path.dirname(svg_path), exist_ok=True)
        write_svg(svg_path, x1, y1, x2, y2, groups, placed, a)
        if not os.path.exists(artwork_path_for(out_path)):
            import shutil
            shutil.copyfile(svg_path, artwork_path_for(out_path))
    def settings_now():
        """Every setting, as saved in the panel's memory file (and given to the window with each preview)."""
        return dict(panel_type=a.panel_type, margin=a.margin, **{f'margin_{k}': v for k, v in m.items()},
                                       screws=a.screws, screw_dia=a.screw_dia, screw_inset=a.screw_inset, screw_head=a.screw_head, screw_slot=a.screw_slot, rail_slot=a.rail_slot,
                                       corner_radius=a.corner_radius, grow=a.grow, min_web=a.min_web,
                                       panel_layer=a.panel_layer, svg=bool(a.svg), check_uncut=a.check_uncut, copper=a.copper,
                                       labels=a.labels, label_size=a.label_size, label_gap=a.label_gap, label_pos=a.label_pos,
                                       label_font=a.label_font, label_bold=a.label_bold, label_caps=a.label_caps,
                                       artwork=a.artwork, artwork_file=a.artwork_file,
                                       **{k: getattr(a, k) for k in ('extras', 'auto_art', 'art_style', 'art_scale', 'art_rings', 'art_outputs', 'art_border',
                                                                     'art_border_radius', 'art_border_gap', 'art_border_width', 'ring_width', 'ring_gap', 'art_groups', 'art_tabs',
                                                                     'art_title', 'art_maker', 'title_size', 'title_font', 'title_bold', 'title_vertical', 'title_mirror',
                                                                     'knob_size', 'pot_sweep', 'scale_text', 'box_height', 'box_key_ends', 'box_key_gap')})

    if preview is not None:
        preview['settings'] = settings_now()
        preview['side'] = 'back' if a._back else 'front'
        preview['kicad_items'] = a._print_items
        preview['back_hidden'] = [dict(key=c['key'], ref=c['ref'], rule=c['rule'], geom=c['geom'], circle=c.get('circle'))
                                  for c in a._back_hidden]
        fill_preview(preview, groups, outline, (x1, y1, x2, y2), a, log, problems, cutouts=cutouts + manual, fps=part_fps,
                     eurorack=hp if tpl else None,
                     pcb_box=((x1 + ER_PCB_INSET, y1 + ER_RAIL, x2 - ER_PCB_INSET, y2 - ER_RAIL) if tpl else (bx1, by1, bx2, by2)),
                     rail_bad=rail_bad, uncut=uncut, labels=placed, label_rows=label_rows,
                     label_edits=label_edits, ignore_uncut=ignore_uncut, artwork=art, markers=a._markers,
                     art_items=a._art_items, texts=texts, art_pos=a._art_pos,
                     added=[dict(s, box=list(c['geom'].bounds), ref=c['ref']) for s in added
                            for c in cutouts if c['key'] == f"add:{s['id']}"],
                     keepouts=[dict(geom=k, bad=bad) for k, bad in keep_res],
                     pads=pads, tracks=track_shapes(pcb) if a._is_pcb else [], is_pcb=a._is_pcb,
                     knocked=[dict(fid=f, **v) for f, v in a._knock_boxes.items()], tab_boxes=a._tab_boxes, gone_boxes=a._gone_boxes,
                     lines=[dict(i, box=i['_box']) for i in lines if '_box' in i],
                     images=[dict(id=i['id'], box=i['_box'], w=i['w'], invert=i.get('invert', False), rot=i.get('rot', 0))
                             for i in shown_images if '_box' in i])
        return 1 if any(l.startswith('ERROR') for l in log) else 0

    uuids, items, generated = [], [], {}
    if not a._is_pcb:
        items += outline_items(x1, y1, x2, y2, a.corner_radius, uuids)
    outline_ids = list(uuids)
    for g in ([] if a._is_pcb else shapes):
        start = len(uuids)
        items += emit_geom(g, uuids)
        generated[g['key']] = dict(describe(g), uuids=uuids[start:])
    items += label_items(placed, a, uuids, log)
    items += artwork_items(art, uuids)
    if a.copper == 'back' and not a._is_pcb:
        items += copper_items(outline, groups, uuids, log)
    # guides only, never manufactured: parts with no hole (an edge jack, a module), User.2 drawings, part sizes
    guides = [(m['geom'], m.get('text') or '') for m in getattr(a, '_markers', [])]
    guides += body_guides(ui.get('bodies', mem0.get('bodies', [])), groups, anchors)
    if guides and not a._is_pcb:
        layer = guide_layer(existing_text or header_from(pcb_text, pcb))
        items += guide_items(guides, layer, uuids)
        log.append(f"guide {len(guides)} marker{'s' if len(guides) > 1 else ''} on {layer} (dashed outlines: not cut, not printed)")
    group = (f'\t(group "{GROUP_NAME}" (uuid "{stable_uuid("group")}") (members '
             + ' '.join(f'"{u}"' for u in uuids) + '))')

    if a._is_pcb:
        base, _ = strip_generated(pcb_text, pcb)
        text = base + '\n'.join(items) + '\n' + group + '\n)\n'
        log.append(f"{'update' if os.path.exists(out_path) else 'new  '} {out_path}: a copy of your PCB with the artwork added "
                   "(change copper and parts in your PCB, then generate again)")
    elif existing_text:
        text = existing_text + '\n'.join(items) + '\n' + group + '\n)\n'
        log.append(f"update {out_path}: replaced {removed} generated items, kept {len(manual)} hand-placed cutouts")
    else:
        text = header_from(pcb_text, pcb) + '\n'.join(items) + '\n' + group + '\n)\n'
        log.append(f"new   {out_path}")
    if fresh and os.path.exists(out_path):
        backup = side_path(out_path, '.before-reset.kicad_pcb')
        os.makedirs(os.path.dirname(backup), exist_ok=True)
        import shutil
        shutil.copyfile(out_path, backup)
        log.append(f"saved your old panel file as {os.path.basename(backup)} (it had the parts placed by hand in KiCad)")
    open(out_path, 'w', encoding='utf-8').write(text)
    json.dump({'panelgen': VERSION, 'note': 'panelgen memory: what it generated last run, and what you deleted or edited. Keep next to the panel.',
               'outline': outline_ids, 'outline_box': [round(v, 4) for v in (x1, y1, x2, y2)],
               'generated': generated, 'suppressed': suppressed, 'kept': kept,
               'texts_generated': {L['fid'][5:]: dict(uuid=L['uuid'], at=[L.get('ax', L['x']), L['y']], text=L['text'])
                                   for L in placed if L.get('own') and not L.get('drawn') and not L.get('split')},
               'labels_generated': {L['fid']: dict(uuid=L['uuid'], at=[L['x'], L['y']], auto=list(L['auto']), text=L['text'],
                                                    ref=L['ref']) for L in placed if not L.get('own') and not L.get('drawn')},
               'label_edits': label_edits, 'ignore_uncut': ignore_uncut, 'texts': texts, 'art_pos': a._art_pos,
               'images': [{k: v for k, v in i.items() if not k.startswith('_')} for i in images], 'shapes': added,
               'lines': [{k: v for k, v in i.items() if not k.startswith('_')} for i in lines], 'titles': a._titles, 'marks': marks,
               'bodies': ui.get('bodies', mem0.get('bodies', [])),   # part-size guides drawn in the window (never cut or printed)
               'settings': settings_now(),
               # which design this is (its name as you typed it), and a back panel's own kind: kept from run to run
               **{k: mem0[k] for k in ('design', 'side', 'back_on', 'back_off') if k in mem0},
               **{k: ui[k] for k in ('side', 'back_on', 'back_off') if k in ui},
               **({'design': a.design.strip()} if design_slug(a.design) else {})},
              open(mem_path, 'w', encoding='utf-8'), indent=1)


    if a.gerbers:
        if any(l.startswith('ERROR') for l in log):
            log.append("NOTE  no gerbers made - fix the ERRORs first")
        else:
            make_gerbers(out_path, log)

    n_parts = len({c['id'] for c in cutouts if not c['id'].startswith('CASE')})
    spots = [c for c in cutouts if c['id'].startswith('CASE')]
    extra = f"{len(rail_holes)} rail holes" if tpl else f"{len(spots)} case screws"
    print(f"panelgen {VERSION}: {n_parts} parts + {extra} -> {len(shapes)} cutouts, {problems} problem(s)")
    for line in log:
        print('  ' + line)
    return 1 if any(l.startswith('ERROR') for l in log) else 0

if __name__ == '__main__':
    sys.exit(main())
