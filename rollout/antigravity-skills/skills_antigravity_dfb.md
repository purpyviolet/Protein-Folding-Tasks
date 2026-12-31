# Protein-Folding-Skills (Closed-Book Folding Instructions)

# Module 1: Modular Folding Workflow (Official Dream-Folding-Bench Antigravity CLI Adaptation)

*(Source: `purpyviolet/Protein-Folding-Skills` @ `5fe7bae`, adapted for the official Dream-Folding-Bench Antigravity CLI `solo` agent.)*

**Tool & workspace contract (critical):** Use your 5 native tools (`read_file`, `write_file`, `edit_file`, `run_command`, `manage_task`) strictly inside the **current working directory** (`.`). Write the final deliverable to `./model.pdb` (relative path in the current working directory).

Maintain 6 small reusable files in the current working directory instead of one-off scripts:
1. `sequence.txt` — raw single-line uppercase 20-AA sequence (save in turn 1).
2. `core.py` — thread limits, `nerf`, `l_cb`, `dih`, `predict_ss_domains`, `init_ang`, `make_sse_contacts`, `@njit` `build_bb6`, and `self_test()`.
3. `fold.py` — `@njit` `score_dom`, `fold_domain`, and `assemble_linkers`, saving `.npy` torsions and JSON summaries.
4. `side.py` — full heavy-atom builder (`CB` via `l_cb`), rotamer packer, C-terminal `OXT`, OpenMM PDB export.
5. `refine.py` — two-stage restrained OpenMM 8.6.1 CPU cleanup (`refine_pdb` + retry, with true `omega` `CA-C-N-CA` restraint).
6. `validate.py` — fixed-column geometry **and** fold-quality checker (`check_pdb`).

- **Line 1 of every Python script** (before importing `numpy`/`scipy`/`openmm`/`numba`): set `OMP_NUM_THREADS`, `OPENBLAS_NUM_THREADS`, `MKL_NUM_THREADS`, `BLIS_NUM_THREADS`, `NUMEXPR_NUM_THREADS`, `VECLIB_MAXIMUM_THREADS`, `OPENMM_CPU_THREADS`, `NUMBA_NUM_THREADS` to `"1"`, and keep `os.environ.setdefault("NUMBA_CACHE_DIR", os.path.abspath(".numba"))` (keep `@njit(cache=True)` inside saved `.py` files, never `python -c` stdin).
- **OpenMM import in official Dream-Folding-Bench:** Under `--evaluator geometry,physics`, OpenMM 8.6.1 is installed under `/opt/dfb/evaluators/openmm` (also exposed via `EVALUATE_PYTHONPATH_PHYSICS` and `PYTHONPATH`). Always include the 3-line `sys.path` guard from Module 3 before `import openmm`.
- **Mandatory self-test (before folding):** Immediately after writing `core.py`, run `python -c "import core; core.self_test()"` via `run_command` and confirm it prints `SELF_TEST_OK`. This catches wrong `ss` integer mappings (`0=C, 1=H, 2=E`), dropped `phi`/`psi` arguments in `build_bb6`, inverted `CB` handedness, and broken H-bond geometry before spending a single second folding.
- **Native async background execution (never poll `manage_task(status)` or `sleep`):** When launching a heavy script (`python fold.py`, `python refine.py`, `python evaluate/evaluate.py model.pdb`) via `run_command`, pass `WaitMsBeforeAsync=10000` and `NotificationTimeoutSeconds=300` (5 minutes). If it returns `Tool is running as a background task with task id ...`:
  - **While at least one background task is running** and you have no independent work to do in parallel, **end your turn without calling any tool** — Antigravity keeps the session alive (`root agent idle`) and wakes you automatically via `<SYSTEM_MESSAGE>` as soon as the task finishes (or at `NotificationTimeoutSeconds`). **Never** poll `manage_task(Action="status")` in a loop and never launch `cmd &` + `sleep` polling loops (polling wastes turns, bloats trajectories, and burns tokens); use `manage_task` only to inspect after a notification timeout or to `kill` a genuinely stuck task.
  - **When zero background tasks are running**, never send a message without a tool call until your final `./model.pdb` has passed both `validate.py` and `evaluate/evaluate.py model.pdb` (otherwise the session terminates immediately).
  - Keep printed stdout concise (`<= 15` lines per command), check `time_left` periodically, and ensure all background tasks are finished or killed via `manage_task` before stopping.
- **Early *folded* baseline:** Save `sequence.txt`, write the 6 modules, pass `core.self_test()`, and run 1 full `fold_domain` (+ `assemble_linkers` if `L > 240`) + `side.py` + `refine.py` pass to write an initial valid `./model.pdb`. **Never** keep an extended/unfolded chain just because it has zero clashes.
- **Multi-topology search:** Do **not** stop right after the first `PASS` from a single seed! Per domain, explore **4 hypotheses x 4 seeds** (`30000–45000` steps each; see Module 2), rank strictly by **restraint-free physical energy `e_phys`** (never raw restrained energy) among candidates passing fold-quality metrics (`rg_r <= 1.25`, `w80 <= 1.45`, `lr12 >= 0.55`, `H_R >= 0.65 * pred_H`), then run one targeted 4-seed polish wave on the top 2 topologies before final OpenMM cleanup.
- **Anti-loop:** Never re-run an identical read-only check unless a file changed on disk. On error or timeout, run one tiny 10–16 residue or 200-step probe, patch the `.py` module with `edit_file`, and advance. Never alter `model.pdb` using ad-hoc per-residue torsion hacks for 1–4 isolated turn residues; promote only via `os.replace` after running `refine.py` and `validate.py`.
- **Promote & official verification before stopping:** Log winning metrics in `state.json`. Before ending the session, verify `./model.pdb` passes **both** `validate.py` (`check_pdb` prints `PASS` for geometry and fold-quality gates, with `H_R` intact) **and** the official benchmark evaluator `python evaluate/evaluate.py model.pdb` (geometry + Amber14 physics; `view/view.py model.pdb` is also available to inspect folds and contact maps via `read_file`).

---

# Module 2: Torsion-Space Domain Folding (`torsion-domain-folding`)

Never fold a noisy `CA`-only Cartesian/lattice walk and refit `N/C/O/CB`, and never extract global torsions from a rigid scaffold without verifying `ca_rmsd < 5 A` and `w80 <= 1.55` (lever-arm amplification explodes long chains). Fold directly in right-handed internal coordinates (`omega = pi`) using the copy-ready verified code below. **Copy verbatim and run `self_test()` before folding.**

## 1. Helpers, Consensus SS/Domains & `init_ang` (`core.py`)

Integer encoding is strictly **`0 = C` (coil/PPII), `1 = H` (alpha-helix), `2 = E` (beta-strand)**. Always call `init_ang(ss, pro)` — never hand-write `if ss[i] == ...` maps.

```python
import math
import numpy as np
from numba import njit

AA = "ARNDCQEGHILKMFPSTWYV"
# Chou-Fasman (1978) helix/strand/turn propensities
PA = dict(zip(AA, [1.42,.98,.67,1.01,.70,1.11,1.51,.57,1.00,1.08,1.21,1.16,1.45,1.13,.57,.77,.83,1.08,.69,1.06]))
PB = dict(zip(AA, [.83,.93,.89,.54,1.19,1.10,.37,.75,.87,1.60,1.30,.74,1.05,1.38,.55,.75,1.19,1.37,1.47,1.70]))
PT = dict(zip(AA, [.66,.95,1.56,1.46,1.19,.98,.74,1.56,.95,.47,.59,1.01,.60,.60,1.52,1.43,.96,.96,1.14,.50]))
# Pace-Scholtz (1998) experimental helix propensity ddG (kcal/mol; lower = stronger helix)
PS = dict(zip(AA, [.00,.21,.65,.69,.68,.39,.40,1.00,.61,.41,.21,.26,.24,.54,3.16,.50,.66,.49,.53,.61]))
# Fauchere-Pliska (1983) octanol-water hydrophobicity (G=0.00; keeps W/Y/F/M hydrophobic)
FP = dict(zip(AA, [.31,-1.01,-.60,-.77,1.54,-.22,-.64,.00,.13,1.80,1.70,-.99,1.23,1.79,.72,-.04,.26,2.25,.96,1.22]))
KD = dict(zip(AA, [.70,0.0,.11,.11,.78,.11,.11,.46,.14,1.0,.92,.07,.71,.81,.32,.41,.42,.40,.36,.97]))
HP = {a: float(np.clip((FP[a] + 1.01) / 3.26, 0.0, 1.0)) for a in AA}
HP["P"] = 0.25
CHG = {"D": -1.0, "E": -1.0, "K": 1.0, "R": 1.0, "H": 0.1}
C_SS, H_SS, E_SS = 0, 1, 2
ANG0 = np.array([[-1.31, 2.53], [-1.10, -0.73], [-2.18, 2.35]], dtype=np.float64)  # [0=C, 1=H, 2=E]

def unit(x): return x / (np.linalg.norm(x, axis=-1, keepdims=True) + 1e-12)
def nerf(a, b, c, r, deg, tor):
  bc = unit(c - b); n = unit(np.cross(b - a, bc)); m = np.cross(n, bc); t = np.deg2rad(deg)
  return c + r * (-np.cos(t)*bc + np.sin(t)*(np.cos(tor)*m + np.sin(tor)*n))
def l_cb(n, ca, c):  # dihedral(N,C,CA,CB) ~= +120 deg (L-AA)
  a, b = unit(n - ca), unit(c - ca)
  return ca + 1.530 * (-0.573*unit(a + b) + 0.820*unit(np.cross(a, b)))
def dih(a, b, c, d):  # Praxeolitic (deg); b0 = a - b
  b0, b1, b2 = a - b, c - b, d - c; u1 = b1 / (np.linalg.norm(b1) + 1e-12)
  v, w = b0 - np.dot(b0, u1)*u1, b2 - np.dot(b2, u1)*u1
  return float(np.degrees(np.arctan2(np.dot(np.cross(u1, v), w), np.dot(v, w))))

def _box(x, w): return np.convolve(x, np.ones(w)/w, "same")
def _moment(x, deg, w):  # DC-subtracted Eisenberg moment
  n = len(x); out = np.zeros(n); ph = np.exp(1j*np.deg2rad(deg)*np.arange(n)); r = w // 2
  for i in range(n):
    lo, hi = max(0, i-r), min(n, i+r+1); seg = x[lo:hi] - np.mean(x[lo:hi])
    out[i] = abs(np.dot(seg, ph[lo:hi])) / max(1, hi - lo)
  return out

def predict_ss_domains(seq, h_bias=0.0, e_bias=0.0, split_thr=240):
  n = len(seq)
  pa = np.array([PA.get(a,1.0) for a in seq]); pb = np.array([PB.get(a,1.0) for a in seq])
  pt = np.array([PT.get(a,1.0) for a in seq]); fp = np.array([FP.get(a,0.0) for a in seq])
  kd = np.array([KD.get(a,0.5) for a in seq])
  ph = np.array([max(0.20, 1.40 - 0.85*PS.get(a,0.5)) for a in seq])
  sh = 0.55*_box(pa, 7) + 0.45*_box(ph, 7) + 0.22*_moment(fp, 100.0, 9) + h_bias
  se = _box(pb, 5) + 0.22*_moment(fp, 180.0, 6) + e_bias
  st = _box(pt, 4)
  for i in range(n):
    if i+1 < n and seq[i+1] == "P": sh[i] -= 0.25  # pre-Pro helix breaker
    if i > 0 and seq[i-1] in "NDSTG" and seq[i] not in "PG": sh[i:min(n,i+3)] += 0.05  # N-cap
    if seq[i] == "G" and i+1 < n and seq[i+1] == "G": sh[i:i+2] -= 0.30; se[i:i+2] -= 0.25
  tm = _box(kd, 19) >= 0.64  # Kyte-Doolittle TM helix
  ss = np.zeros(n, np.int8)
  for i, a in enumerate(seq):
    if a == "P": continue
    if tm[i]: ss[i] = H_SS; continue
    if st[i] >= 1.22 and st[i] > max(sh[i], se[i]) + 0.06: continue
    if sh[i] >= 1.04 and sh[i] >= se[i]: ss[i] = H_SS
    elif se[i] >= 1.04 and se[i] > sh[i]: ss[i] = E_SS
  i = 0
  while i < n:
    j = i
    while j < n and ss[j] == ss[i]: j += 1
    if (ss[i]==H_SS and j-i<5) or (ss[i]==E_SS and j-i<4): ss[i:j] = C_SS
    i = j
  if n <= split_thr: return ss, [(0, n)], tm
  k = max(2, int(round(n / 155.0)))
  lnk = _box((ss==0).astype(float) + 0.55*np.array([a in "PGSTQEDKN" for a in seq]) - 0.45*(fp > 1.0), 13)
  cuts = [0]
  for c in range(1, k):
    lo, hi = max(cuts[-1]+85, int(n*c/k)-40), min(n-85, int(n*c/k)+40)
    cuts.append(lo + int(np.argmax(lnk[lo:hi])) if hi > lo else int(n*c/k))
  cuts.append(n)
  return ss, [(cuts[c], cuts[c+1]) for c in range(k)], tm

def init_ang(ss, pro=None):
  si = np.asarray(ss, dtype=np.int64)
  assert si.ndim == 1 and si.min() >= 0 and si.max() <= 2, "ss must be int8 in {0=C,1=H,2=E}"
  ang = ANG0[si].copy()
  if pro is not None: ang[np.asarray(pro, bool), 0] = -1.10
  return ang

def make_sse_contacts(ss, seq, mode="auto", w_hb=0.45, w_hp=0.25):
  # Returns (K, 6) array: [i, atom_i, j, atom_j, d0, w] (0=N, 1=CA, 2=C, 3=O, 4=CB, 5=H)
  if mode == "none": return np.zeros((0, 6), np.float64)
  n = len(ss); fp = np.array([FP.get(a,0.0) for a in seq]); pro = [a=="P" for a in seq]
  h_runs, e_runs = [], []; i = 0
  while i < n:
    j = i
    while j < n and ss[j] == ss[i]: j += 1
    if ss[i] == H_SS: h_runs.append((i, j))
    elif ss[i] == E_SS: e_runs.append((i, j))
    i = j
  if mode == "auto":
    fh, fe = float((ss==H_SS).mean()), float((ss==E_SS).mean())
    alt = sum(1 for r1, r2 in zip(e_runs, e_runs[1:]) if any(r1[1] <= h[0] and h[1] <= r2[0] for h in h_runs))
    if fh >= 0.22 and fe >= 0.16 and len(e_runs) >= 3 and len(h_runs) >= 2 and alt >= max(2, len(e_runs)//2):
      mode = "parallel"
    else:
      mode = "bundle" if fh >= fe else "meander"
  pairs = []
  def sheet_pair(r1, r2, antipar=True, wh=w_hb):
    a1, b1 = r1; a2, b2 = r2; m = min(b1-a1, b2-a2)
    if m < 3: return
    o1, o2 = (b1-a1-m)//2, (b2-a2-m)//2
    for t in range(m):
      u = (b1-1-o1-t) if antipar else (a1+o1+t); v = a2+o2+t
      if abs(v - u) < 4: continue
      if t % 2 == 0:
        if not pro[u]: pairs.append([u, 0, v, 3, 2.95, wh])
        if not pro[v]: pairs.append([v, 0, u, 3, 2.95, wh])
      else:
        pairs.append([u, 1, v, 1, 5.1, 0.35*wh])
  def hface(a, b):
    idx = np.arange(a, b); s = fp[a:b] - fp[a:b].mean()
    ang = np.angle(np.dot(s, np.exp(1j*np.deg2rad(100.0)*idx)))
    return [k for k in range(a+1, b-1) if math.cos(math.radians(100.0)*k - ang) > 0.35]
  def helix_pair(r1, r2, antipar=True, wh=w_hp):
    f1, f2 = hface(*r1), hface(*r2)
    if antipar: f1 = f1[::-1]
    for t in range(min(len(f1), len(f2), 4)):
      if abs(f2[t] - f1[t]) >= 6: pairs.append([f1[t], 4, f2[t], 4, 6.2, wh])
  def ab_pack(er, hr, wh=0.8*w_hp):
    hf = hface(*hr)[::-1] if hr[0] > er[1] else hface(*hr)
    ef = [k for k in range(er[0], er[1]) if fp[k] > 0.2]
    for u, v in zip(ef[:3], hf[:3]):
      if abs(v - u) >= 6: pairs.append([u, 4, v, 4, 7.2, wh])
  if mode in ("meander", "antipar", "bundle"):
    for r1, r2 in zip(e_runs, e_runs[1:]):
      if r2[0] - r1[1] <= (10 if mode == "bundle" else 16): sheet_pair(r1, r2, True)
    if mode == "antipar" and len(e_runs) >= 4:
      for k in range(0, len(e_runs)-3, 2): sheet_pair(e_runs[k], e_runs[k+3], True, 0.7*w_hb)
    if mode == "meander" and len(e_runs) >= 6: sheet_pair(e_runs[0], e_runs[-1], True, 0.5*w_hb)
  elif mode == "parallel":
    for r1, r2 in zip(e_runs, e_runs[1:]):
      if r2[0] - r1[1] >= 12: sheet_pair(r1, r2, False, 0.9*w_hb)
      elif r2[0] - r1[1] <= 8: sheet_pair(r1, r2, True)
      mh = [h for h in h_runs if r1[1] <= h[0] and h[1] <= r2[0]]
      if mh: ab_pack(r1, mh[0]); ab_pack(r2, mh[0])
  if mode in ("bundle", "parallel", "meander"):
    hgap = 24 if mode == "parallel" else 16
    for r1, r2 in zip(h_runs, h_runs[1:]):
      if r2[0] - r1[1] <= hgap: helix_pair(r1, r2, mode != "parallel", w_hp if mode=="bundle" else 0.55*w_hp)
    if mode == "bundle" and len(h_runs) >= 3:
      for k in range(len(h_runs)-2): helix_pair(h_runs[k], h_runs[k+2], False, 0.6*w_hp)
  return np.array(pairs, np.float64) if pairs else np.zeros((0, 6), np.float64)
```

## 2. `@njit` 6-Atom NeRF Builder, Two-Phase SA & Linker Assembly (`core.py` / `fold.py`)

`xyz` is `(n, 6, 3)` = `[N, CA, C, O, CB, H]`. Put `_d2`, `_bump`, `_nerf`, `build_bb6`, `_hb`, and `self_test` in `core.py` (or import them in `fold.py`). ~35,000 SA steps on a 160-res domain take ~6–10 s on 1 CPU after ~7 s one-time JIT.

```python
@njit(cache=True, inline="always")
def _d2(a, b):
  dx=a[0]-b[0]; dy=a[1]-b[1]; dz=a[2]-b[2]; return dx*dx+dy*dy+dz*dz

@njit(cache=True, inline="always")
def _bump(r, mid, w):
  x = abs(r - mid) / w
  return 0.0 if x >= 1.0 else (1.0 - x*x)**2

@njit(cache=True, inline="always")
def _nerf(a, b, c, r, ca, sa, tor):
  ux=c[0]-b[0]; uy=c[1]-b[1]; uz=c[2]-b[2]; il=1.0/(math.sqrt(ux*ux+uy*uy+uz*uz)+1e-12)
  ux*=il; uy*=il; uz*=il
  bx=b[0]-a[0]; by=b[1]-a[1]; bz=b[2]-a[2]
  nx=by*uz-bz*uy; ny=bz*ux-bx*uz; nz=bx*uy-by*ux; il=1.0/(math.sqrt(nx*nx+ny*ny+nz*nz)+1e-12)
  nx*=il; ny*=il; nz*=il
  mx=ny*uz-nz*uy; my=nz*ux-nx*uz; mz=nx*uy-ny*ux
  ct=math.cos(tor); st=math.sin(tor); p=-r*ca; q=r*sa
  return c[0]+p*ux+q*(ct*mx+st*nx), c[1]+p*uy+q*(ct*my+st*ny), c[2]+p*uz+q*(ct*mz+st*nz)

@njit(cache=True)
def build_bb6(ang, pro, gly, xyz):
  n = len(ang)
  xyz[0,0]=(-0.529,1.359,0.0); xyz[0,1]=(0.0,0.0,0.0); xyz[0,2]=(1.525,0.0,0.0)
  for i in range(n):
    if i > 0:
      rcn = 1.341 if pro[i] else 1.329
      cca, sca = (-0.48938,0.87207) if pro[i] else (-0.52547,0.85081)
      cc, sc = (-0.38268,0.92388) if gly[i] else (-0.36162,0.93232)
      xyz[i,0] = _nerf(xyz[i-1,0],xyz[i-1,1],xyz[i-1,2],rcn,-0.44151,0.89726,ang[i-1,1])  # psi(i-1)
      xyz[i,1] = _nerf(xyz[i-1,1],xyz[i-1,2],xyz[i,0],1.458,cca,sca,math.pi)              # omega=pi
      xyz[i,2] = _nerf(xyz[i-1,2],xyz[i,0],xyz[i,1],1.525,cc,sc,ang[i,0])                 # phi(i)
      xyz[i,5] = _nerf(xyz[i-1,1],xyz[i-1,2],xyz[i,0],1.01,-0.48481,0.87462,0.0)          # amide H
    else: xyz[0,5] = xyz[0,0]
    xyz[i,3] = _nerf(xyz[i,0],xyz[i,1],xyz[i,2],1.231,-0.51204,0.85896,ang[i,1]+math.pi)  # O
    xyz[i,4] = _nerf(xyz[i,2],xyz[i,0],xyz[i,1],1.530,-0.35347,0.93544,-2.131)            # L-CB (+122.8 deg)

@njit(cache=True, inline="always")
def _hb(don, acc):
  oh2 = _d2(don[5], acc[3])
  if oh2 > 8.4 or oh2 < 1.75: return 0.0
  no2 = _d2(don[0], acc[3])
  if no2 > 13.0 or no2 < 6.1: return 0.0
  ch2 = _d2(don[5], acc[2])
  if no2-oh2 < 2.9 or ch2-oh2 < 1.0: return 0.0
  return _bump(math.sqrt(oh2),1.97,0.95)*min(1.0,(no2-oh2-2.9)/1.06)*min(1.0,(ch2-oh2-1.0)/1.85)

def self_test():
  pr = np.zeros(16, bool); gl = np.zeros(16, bool); xyz = np.empty((16, 6, 3))
  build_bb6(init_ang(np.full(16, H_SS, np.int8)), pr, gl, xyz)
  assert abs(dih(xyz[1,0],xyz[1,1],xyz[1,2],xyz[2,0]) - math.degrees(-0.73)) < 1.0, "psi bug in build_bb6"
  assert abs(dih(xyz[1,2],xyz[2,0],xyz[2,1],xyz[2,2]) - math.degrees(-1.10)) < 1.0, "phi bug in build_bb6"
  assert abs(abs(dih(xyz[1,1],xyz[1,2],xyz[2,0],xyz[2,1])) - 180.0) < 1.0, "omega bug"
  assert 118.0 < dih(xyz[2,0],xyz[2,2],xyz[2,1],xyz[2,4]) < 127.0, "L-CB chirality bug"
  assert dih(xyz[0,1],xyz[1,1],xyz[2,1],xyz[3,1]) > 30.0, "handedness bug"
  assert np.linalg.norm(xyz[1,3] - xyz[5,0]) < 3.2, "helix O..N H-bond bug"
  ae = init_ang(np.full(4, E_SS, np.int8)); ac = init_ang(np.full(4, C_SS, np.int8))
  assert abs(ae[0,0] + 2.18) < 1e-3 and abs(ac[0,0] + 1.31) < 1e-3, "init_ang ss map bug"
  print("SELF_TEST_OK")
```

```python
import math
import numpy as np
from numba import njit
from core import _d2, _bump, _nerf, build_bb6, _hb

@njit(cache=True)
def score_dom(ang, ss, hp, chg, pro, gly, contacts, wc, trg, xyz, cnt):
  # Returns (e_total, e_phys); e_phys is independent of ss and contacts for fair hypothesis ranking.
  build_bb6(ang, pro, gly, xyz)
  n = len(ang); ep = 0.0; eb = 0.0; cx = cy = cz = 0.0
  for i in range(n):
    cnt[i] = 0.0; cx += xyz[i,1,0]; cy += xyz[i,1,1]; cz += xyz[i,1,2]
    a, b = ang[i,0], ang[i,1]
    ep += min(1.2*(2.0-math.cos(a+1.10)-math.cos(b+0.73)),
              1.3*(2.0-math.cos(a+2.18)-math.cos(b-2.35))+0.1,
              1.3*(2.0-math.cos(a+1.31)-math.cos(b-2.53))+0.15,
              1.5*(2.0-math.cos(a-1.15)-math.cos(b-0.66))+(0.05 if gly[i] else 2.2))
    if pro[i]: ep += 10.0*(1.0-math.cos(a+1.10))
    if ss[i] == 1: eb += 12.0*((1.0-math.cos(a+1.10))+(1.0-math.cos(b+0.73)))
    elif ss[i] == 2: eb += 6.0*((1.0-math.cos(a+2.18))+(1.0-math.cos(b-2.35)))
  cx /= n; cy /= n; cz /= n; rg2 = 0.0
  for i in range(n):
    dx=xyz[i,1,0]-cx; dy=xyz[i,1,1]-cy; dz=xyz[i,1,2]-cz; rg2 += dx*dx+dy*dy+dz*dz
  rg = math.sqrt(rg2 / n)
  if rg > trg: ep += 8.0*(rg - trg)**2
  elif rg < 0.78*trg: ep += 5.0*(0.78*trg - rg)**2
  if n >= 64:  # local 48-res compactness prevents hollow shells and lifts medium-range contacts
    w = 48; wt = 1.15 * 2.2 * (w ** 0.38)
    for s in range(0, n - w + 1, 20):
      wx = wy = wz = 0.0
      for k in range(s, s+w): wx+=xyz[k,1,0]; wy+=xyz[k,1,1]; wz+=xyz[k,1,2]
      wx/=w; wy/=w; wz/=w; wr2=0.0
      for k in range(s, s+w):
        dx=xyz[k,1,0]-wx; dy=xyz[k,1,1]-wy; dz=xyz[k,1,2]-wz; wr2+=dx*dx+dy*dy+dz*dz
      wr = math.sqrt(wr2/w)
      if wr > wt: ep += 3.5*(wr - wt)**2
  for i in range(n):
    xi = xyz[i]; hpi = hp[i]; cgi = chg[i]
    for j in range(i+2, n):
      xj = xyz[j]; ca2 = _d2(xi[1], xj[1])
      if ca2 > 90.25: continue
      d = math.sqrt(ca2)
      if j >= i+3:
        if d < 3.90: ep += 12.0*(3.90 - d)**2
        w = _bump(d, 5.8, 3.7); cnt[i] += w; cnt[j] += w
        if j >= i+5:
          bi = 1 if gly[i] else 4; bj = 1 if gly[j] else 4
          dcb2 = _d2(xi[bi], xj[bj])
          if dcb2 < 75.7:
            dcb = math.sqrt(dcb2)
            if dcb < 3.55: ep += 5.5*(3.55 - dcb)**2
            ep -= (1.15*(hpi*hp[j] - 0.12) - 0.40*cgi*chg[j])*_bump(dcb, 5.65, 3.05)
      if ca2 < 49.0:
        for p in range(4):
          for q in range(4):
            r0 = 2.65 if (p==3 or q==3) else 2.85
            ds = _d2(xi[p], xj[q])
            if ds < r0*r0: ep += 6.0*(r0 - math.sqrt(ds))**2
        if j >= i+3:
          h = (0.0 if pro[i] else _hb(xi, xj)) + (0.0 if pro[j] else _hb(xj, xi))
          if h > 0.0: ep -= (2.2 if j>=i+5 else (1.5 if j==i+4 else 0.7))*h
  for i in range(n):
    c = cnt[i]
    if hp[i] > 0.58 and c < 4.5: ep += 0.35*hp[i]*(4.5 - c)**2
    elif hp[i] < 0.25 and c > 4.5: ep += 0.28*(0.30 - hp[i])*(c - 4.5)**2
    if c > 8.8: ep += 0.35*(c - 8.8)**2
  ec = 0.0
  if wc > 0.0:
    for k in range(len(contacts)):
      i, ai, j, aj = int(contacts[k,0]), int(contacts[k,1]), int(contacts[k,2]), int(contacts[k,3])
      if ai == 4 and gly[i]: ai = 1
      if aj == 4 and gly[j]: aj = 1
      ec += contacts[k,5]*(math.sqrt(_d2(xyz[i,ai], xyz[j,aj])) - contacts[k,4])**2
  return ep + eb + wc*ec, ep

@njit(cache=True)
def fold_domain(ang0, ss, hp, chg, pro, gly, contacts, trg, seed, steps):
  # First 85%: restrained topology assembly; final 15%: restraint-free physical polish.
  np.random.seed(seed); n = len(ang0); ang = ang0.copy()
  loops = np.where(ss == 0)[0]
  turns = np.array([[-1.05,-0.52,-1.57,0.00],[1.05,0.52,1.57,0.00],[-1.05,2.09,1.40,0.00],[1.05,-2.09,-1.40,0.00]])
  bases = np.array([[-1.10,-0.73],[-2.18,2.35],[-1.31,2.53],[1.15,0.66],[-1.47,0.07]])
  xyz = np.empty((n,6,3)); cnt = np.empty(n)
  e, ep = score_dom(ang, ss, hp, chg, pro, gly, contacts, 1.0, trg, xyz, cnt)
  eb, epb = e, ep; best = ang.copy(); released = False
  for it in range(steps):
    frac = it / max(1, steps - 1); wc = 1.0 if frac < 0.85 else 0.0
    if wc == 0.0 and not released:
      released = True; ang[:,:] = best
      e, ep = score_dom(ang, ss, hp, chg, pro, gly, contacts, 0.0, trg, xyz, cnt)
      eb, epb = e, ep
    cool = 1.0 - 0.55*frac
    i = loops[np.random.randint(len(loops))] if (len(loops)>0 and np.random.random()<0.84) else np.random.randint(n)
    o0, o1 = ang[i,0], ang[i,1]; j = -1; j0 = j1 = 0.0; r = np.random.random()
    if ss[i] == 0 and i+1 < n and ss[i+1] == 0 and not pro[i+1] and r < 0.22:
      j = i+1; j0, j1 = ang[j,0], ang[j,1]; t = np.random.randint(4)
      if (t==1 or t==2) and not gly[j] and np.random.random()<0.75: t = 0
      if (t==1 or t==3) and not gly[i] and np.random.random()<0.75: t = 0
      ang[i,0]=turns[t,0]+0.20*np.random.randn(); ang[i,1]=turns[t,1]+0.20*np.random.randn()
      ang[j,0]=turns[t,2]+0.20*np.random.randn(); ang[j,1]=turns[t,3]+0.20*np.random.randn()
    elif ss[i] == 0 and r < 0.44:
      b = np.random.randint(5)
      if pro[i] and (b==1 or b==3): b = 2
      if b==3 and not gly[i] and np.random.random()<0.88: b = 0
      ang[i,0]=bases[b,0]+0.22*np.random.randn(); ang[i,1]=bases[b,1]+0.22*np.random.randn()
    elif i+1 < n and not pro[i+1] and r < 0.78:
      j = i+1; j0, j1 = ang[j,0], ang[j,1]
      sc = 0.08 if ss[i]==1 else (0.14 if ss[i]==2 else 0.55*cool)
      if ss[j] != 0: sc *= 0.4
      dl = np.random.randn()*sc; ang[i,1] += dl; ang[j,0] -= dl
    else:
      sc = 0.06 if ss[i]==1 else (0.11 if ss[i]==2 else 0.50*cool)
      ang[i,0] += sc*np.random.randn(); ang[i,1] += sc*np.random.randn()
    if pro[i]: ang[i,0] = -1.10+0.08*np.random.randn()
    if j >= 0 and pro[j]: ang[j,0] = -1.10+0.08*np.random.randn()
    e2, ep2 = score_dom(ang, ss, hp, chg, pro, gly, contacts, wc, trg, xyz, cnt)
    if frac < 0.65: temp = 10.0*(0.20/10.0)**(frac/0.65)
    elif frac < 0.85: temp = 2.5*(0.15/2.5)**((frac-0.65)/0.20)
    else: temp = 0.8*(0.08/0.8)**((frac-0.85)/0.15)
    if e2 < e or math.exp((e - e2) / temp) > np.random.random():
      e, ep = e2, ep2
      if e2 < eb: eb, epb = e2, ep2; best[:,:] = ang
    else:
      ang[i,0]=o0; ang[i,1]=o1
      if j >= 0: ang[j,0]=j0; ang[j,1]=j1
  return best, eb, epb

@njit(cache=True)
def assemble_linkers(ang0, dom_id, move_idx, hp, pro, gly, max_rg, seed, steps):
  np.random.seed(seed); n = len(ang0); ang = ang0.copy(); xyz = np.empty((n,6,3))
  st = 1 if n <= 800 else 2
  def ev():
    build_bb6(ang, pro, gly, xyz); e = 0.0; cx = cy = cz = 0.0
    for i in range(n): cx+=xyz[i,1,0]; cy+=xyz[i,1,1]; cz+=xyz[i,1,2]
    cx/=n; cy/=n; cz/=n; rg2=0.0
    for i in range(n):
      dx=xyz[i,1,0]-cx; dy=xyz[i,1,1]-cy; dz=xyz[i,1,2]-cz; rg2+=dx*dx+dy*dy+dz*dz
    rg = math.sqrt(rg2 / n)
    if rg > max_rg: e += 5.0*(rg - max_rg)**2
    for i in range(0, n, st):
      for j in range(i+3, n, st):
        same = dom_id[i] == dom_id[j]
        if same and j - i > 6: continue
        d2 = _d2(xyz[i,1], xyz[j,1]); rc = 3.9 if same else 5.2
        if d2 < rc*rc: e += 40.0*(rc - math.sqrt(d2))**2
        elif (not same) and d2 < 90.25: e -= 0.04 + 0.14*hp[i]*hp[j]
    return e
  e = ev(); eb = e; best = ang.copy()
  for it in range(steps):
    i = move_idx[np.random.randint(len(move_idx))]; o0, o1 = ang[i,0], ang[i,1]
    ang[i,0] = (-1.10+0.08*np.random.randn()) if pro[i] else (o0+0.65*np.random.randn())
    ang[i,1] = o1 + 0.65*np.random.randn()
    e2 = ev(); temp = 12.0*(0.2/12.0)**(it/max(1,steps-1))
    if e2 < e or math.exp((e-e2)/temp) > np.random.random():
      e = e2
      if e2 < eb: eb = e2; best[:,:] = ang
    else: ang[i,0]=o0; ang[i,1]=o1
  return best, eb
```

## 3. Hypotheses, Ranking & Assembly

- Set per-domain target `trg = 0.92 * 2.2 * (m ** 0.38)` (`m = b - a`). Always initialize `ang0 = init_ang(ss[a:b], pro[a:b])`.
- Per domain, run **4 hypotheses x 4 seeds** (`steps = 30000–45000` each; slice `sub_seq = seq[a:b]`, `sub_ss = ss[a:b]`, `sub_c = make_sse_contacts(sub_ss, sub_seq, mode)`):
  1. `auto`: default `predict_ss_domains(seq)`, `mode="auto"`.
  2. `bundle`: `h_bias=+0.10`, `mode="bundle"`.
  3. `sheet`: `e_bias=+0.10`, `mode="antipar"`.
  4. `free` (or `parallel`): default `ss`, `mode="parallel"` if `H >= 0.20 and E >= 0.15` else `mode="none"`.
- Rank candidates by **restraint-free `e_phys`** (3rd return value of `fold_domain`) among those satisfying `rg_r <= 1.25`, `w80 <= 1.45`, `lr12 >= 0.55`, `min_ca >= 3.55 A`, and `H_R >= 0.65 * pred_H` (when `pred_H >= 0.15`). For **200 <= L <= 340**, also try 1-domain (`split_thr=350`) alongside 2-domain and keep the lower `e_phys` (with `w80 <= 1.45`).
- For **TM-rich domains** (`tm.mean() > 0.12`), test `h_bias=+0.15` and neutralize core burial penalty for `tm` residues (`hp[tm] = 0.50` inside `score_dom`).
- For **`L > 240`**, concatenate folded domain `ang[a:b]` and run `assemble_linkers` on `move_idx` covering `[b-6, b+6)` at each cut (`max_rg = (1.22 if n_dom <= 3 else 1.42) * 2.2 * L**0.38`, `steps = 2500–3500`, 3–4 seeds). Keep internal domain torsions frozen; if `L > 800`, verify stride-1 `CA-CA >= 3.6 A` via `cKDTree`.

---

# Module 3: OpenMM 8.6.1 All-Atom Contract (`openmm-allatom-contract`)

Use OpenMM only for **final local all-atom relaxation**, never global folding.

## 1. Sidechains, `OXT`, and Serialization (`side.py`)

- Place `CB` via `l_cb` and remaining heavy atoms via `nerf` (`ILE` uses `CD1`, not `CD`; `TYR` includes `OH`; `PRO` ring closed `CD-N ~= 1.47 A`). Verify all expected heavy atoms exist per residue before OpenMM.
- **Pre-pack rotamers:** 2–4 coordinate-descent sweeps over `chi in {-65, +65, 178}` deg (`+-90` aromatic `chi2`), minimizing clashes against fixed backbone and placed neighbors (`10 A`, `cKDTree`).
- **Always add C-terminal `OXT` on residue `L`:** `nerf(N, CA, C, 1.250, 117.5, psi)` (opposite `O` at `psi + pi`).
- **Write via OpenMM** (never hand-format PDB columns): `app.Topology()`, `addChain('A')`, canonical 3-letter names (`id=str(i+1)`), `app.Element.getBySymbol(name[0])`, `top.createStandardBonds()`, `app.PDBFile.writeFile(top, coords*u.angstrom, out, keepIds=True)`.

## 2. Copy-Ready Two-Stage OpenMM 8.6.1 Cleanup (`refine.py`)

Never use `Reference`, `NoCutoff`, periodic boxes with `CutoffNonPeriodic`, or `k >= 1e5` kJ/(mol*nm^2). For `omega`, **always** use the 4 atoms `(CA_i, C_i, N_{i+1}, CA_{i+1})` — never `(N, CA, C, N_{i+1})` (which is `psi`!). Avoid `implicit/obc2.xml` for `L > 250`.

```python
import os, sys
_omm = os.environ.get("EVALUATE_PYTHONPATH_PHYSICS", "/opt/dfb/evaluators/openmm")
if os.path.isdir(_omm) and _omm not in sys.path: sys.path.insert(0, _omm)
import numpy as np
import openmm as mm
import openmm.app as app
import openmm.unit as u

def _clean_top(top, disulfides=()):
  nt = app.Topology(); ch = nt.addChain("A"); rm = {}
  for r in top.residues():
    nr = nt.addResidue(r.name, ch, id=r.id)
    rm[int(r.id)] = {a.name: nt.addAtom(a.name, a.element, nr) for a in r.atoms()}
  nt.createStandardBonds()
  for i, j in disulfides: nt.addBond(rm[i]["SG"], rm[j]["SG"])
  return nt

def _add_pos_res(sys_, top, pos_nm, ss, scale=1.0, k_cb=0.0):
  f = mm.CustomExternalForce("0.5*k*((x-x0)^2+(y-y0)^2+(z-z0)^2)")
  for p in ("k", "x0", "y0", "z0"): f.addPerParticleParameter(p)
  for a in top.atoms():
    s = int(ss[int(a.residue.id) - 1])
    if a.name == "CA": k = (1000.0 if s else 250.0) * scale
    elif a.name in ("N", "C", "O"): k = (200.0 if s else 80.0) * scale
    elif a.name == "CB" and k_cb > 0.0: k = k_cb * scale
    else: continue
    x, y, z = pos_nm[a.index]
    f.addParticle(a.index, (k, float(x), float(y), float(z)))
  sys_.addForce(f)

def _add_bb_torsions(sys_, top, k_omega=250.0, k_chiral=250.0):
  # Trans omega (CA_i-C_i-N_{i+1}-CA_{i+1} = +-pi) and L-CA chirality (N-C-CA-CB = +2.13 rad)
  fo = mm.CustomTorsionForce("0.5*k*(1.0+cos(theta))"); fo.addPerTorsionParameter("k")
  fc = mm.CustomTorsionForce("0.5*k*(1.0-cos(theta-2.13))"); fc.addPerTorsionParameter("k")
  res = [{a.name: a.index for a in r.atoms()} for r in top.residues()]
  for r in res:
    if "N" in r and "C" in r and "CA" in r and "CB" in r:
      fc.addTorsion(r["N"], r["C"], r["CA"], r["CB"], (k_chiral,))
  for r0, r1 in zip(res, res[1:]):
    if "CA" in r0 and "C" in r0 and "N" in r1 and "CA" in r1:
      fo.addTorsion(r0["CA"], r0["C"], r1["N"], r1["CA"], (k_omega,))
  sys_.addForce(fo); sys_.addForce(fc)

def refine_pdb(in_pdb, out_pdb, ss, steps0=250, steps1=300, scale=1.0, k_omega=250.0, disulfides=()):
  cpu = mm.Platform.getPlatformByName("CPU"); cpu.setPropertyDefaultValue("Threads", "1")
  pdb = app.PDBFile(in_pdb); ff = app.ForceField("amber14-all.xml")
  mod = app.Modeller(_clean_top(pdb.topology, disulfides), pdb.positions)
  mod.addHydrogens(ff, pH=7.0, platform=cpu)
  pos0 = mod.positions.value_in_unit(u.nanometer)
  # Stage 0: soft-core clash relief (prevents NaN)
  s0 = ff.createSystem(mod.topology, nonbondedMethod=app.CutoffNonPeriodic, nonbondedCutoff=1.2*u.nanometer, constraints=None)
  nf_i = next(i for i, f in enumerate(s0.getForces()) if isinstance(f, mm.NonbondedForce))
  nf = s0.getForce(nf_i)
  soft = mm.CustomNonbondedForce("0.5*2200*step(s-r)*(r-s)^2; s=b1+b2")
  soft.setNonbondedMethod(mm.CustomNonbondedForce.CutoffNonPeriodic); soft.setCutoffDistance(0.40*u.nanometer)
  soft.addPerParticleParameter("b")
  rad = {"C": 0.170, "N": 0.152, "O": 0.148, "S": 0.177, "H": 0.093}
  for a in mod.topology.atoms(): soft.addParticle((rad.get(a.element.symbol, 0.170),))
  for ei in range(nf.getNumExceptions()):
    a, b, *_ = nf.getExceptionParameters(ei); soft.addExclusion(a, b)
  s0.removeForce(nf_i); s0.addForce(soft); _add_pos_res(s0, mod.topology, pos0, ss, scale, k_cb=300.0); _add_bb_torsions(s0, mod.topology, k_omega, 1500.0)
  c0 = mm.Context(s0, mm.VerletIntegrator(0.001), cpu, {"Threads": "1"}); c0.setPositions(mod.positions)
  mm.LocalEnergyMinimizer.minimize(c0, 10.0*u.kilojoule_per_mole/u.nanometer, steps0)
  p1 = c0.getState(getPositions=True).getPositions(); del c0
  # Stage 1: Amber14 reaction-field polish + true trans-omega restraint
  s1 = ff.createSystem(mod.topology, nonbondedMethod=app.CutoffNonPeriodic, nonbondedCutoff=1.2*u.nanometer, constraints=None)
  next(f for f in s1.getForces() if isinstance(f, mm.NonbondedForce)).setReactionFieldDielectric(78.5)
  _add_pos_res(s1, mod.topology, pos0, ss, scale, k_cb=150.0); _add_bb_torsions(s1, mod.topology, k_omega, 1500.0)
  c1 = mm.Context(s1, mm.VerletIntegrator(0.001), cpu, {"Threads": "1"}); c1.setPositions(p1)
  mm.LocalEnergyMinimizer.minimize(c1, 10.0*u.kilojoule_per_mole/u.nanometer, steps1)
  pf = c1.getState(getPositions=True, getEnergy=True).getPositions(); del c1
  mod.positions = pf
  mod.delete([a for a in mod.topology.atoms() if a.element.symbol == "H"])
  with open(out_pdb, "w") as out: app.PDBFile.writeFile(mod.topology, mod.positions, out, keepIds=True)
```

For `L > 550`, checkpoint Stage 0 `p1` (`.npy`, nm) across separate calls if approaching 90 s. If `check_pdb` reports `ov > 8`, `om > 0`, `ang > 0`, or `D > 0`, re-run `refine_pdb` with `scale=0.4, k_omega=400.0, steps1=450` (skip Stage 0 on the retry if `ov <= 25`; if `D > 0` persists, inspect pre-refine `CA-CA >= 3.6 A` and re-run `assemble_linkers` with another seed). Keep `HID/HIE/HIP -> HIS`, `CYX -> CYS`, `ASH -> ASP`, `GLH -> GLU` canonicalization when reading/writing.

## 3. Strict `validate.py` (Geometry **AND** Fold-Quality Gates)

```python
import math, os
import numpy as np
from scipy.spatial import cKDTree
from core import dih

def check_pdb(path, seq, pred_H=0.0):
  res = {}; atoms = []
  for ln in open(path):
    if ln.startswith("ATOM  "):
      an = ln[12:16].strip(); rn = int(ln[22:26])
      xyz = np.array([float(ln[30:38]), float(ln[38:46]), float(ln[46:54])])
      assert np.all(np.isfinite(xyz)), "non-finite coord"
      res.setdefault(rn, {})[an] = xyz; atoms.append((rn, an, xyz))
  rns = sorted(res); n = len(seq); assert rns == list(range(1, n+1)), f"res ids {len(rns)} vs {n}"
  brk = om = ang = wrong_ca = pphi = hr = hl = eb = 0
  for i in range(n):
    r = res[i+1]; a = seq[i]
    v1, v2 = r["N"] - r["CA"], r["C"] - r["CA"]
    th = math.degrees(math.acos(np.clip(np.dot(v1, v2)/(np.linalg.norm(v1)*np.linalg.norm(v2)), -1, 1)))
    if not (99.0 <= th <= 123.0): ang += 1
    if a != "G" and dih(r["N"], r["C"], r["CA"], r["CB"]) < 0.0: wrong_ca += 1
    if i > 0:
      rp = res[i]
      if not (1.20 <= np.linalg.norm(rp["C"] - r["N"]) <= 1.46): brk += 1
      if not (3.6 <= np.linalg.norm(rp["CA"] - r["CA"]) <= 4.0): brk += 1
      w = abs(dih(rp["CA"], rp["C"], r["N"], r["CA"]))
      if w < 150.0 and not (a == "P" and w < 30.0): om += 1
    if 0 < i < n-1:
      phi = dih(res[i]["C"], r["N"], r["CA"], r["C"]); psi = dih(r["N"], r["CA"], r["C"], res[i+2]["N"])
      if a != "G" and phi > 0.0: pphi += 1
      ih = -110 <= phi <= -30 and -80 <= psi <= 10; hr += ih
      hl += (a != "G" and 25 <= phi <= 100 and -10 <= psi <= 85)
      eb += ((-180 <= phi <= -50 and (psi >= 80 or psi <= -140)) and not ih)
  coords = np.array([x[2] for x in atoms]); tree = cKDTree(coords); ov_p = 0
  for i, j in tree.query_pairs(2.6):
    ri, ai, _ = atoms[i]; rj, aj, _ = atoms[j]
    if ri == rj: continue
    if abs(ri - rj) == 1 and ai in ("C","O","CA") and aj in ("N","CA","CD"): continue
    if abs(ri - rj) == 1 and aj in ("C","O","CA") and ai in ("N","CA","CD"): continue
    if ai == "SG" and aj == "SG": continue
    d = float(np.linalg.norm(coords[i] - coords[j]))
    if d < 2.2 or not (ai[0] in "NO" and aj[0] in "NO"): ov_p += 1
  ov = 1000.0 * ov_p / len(atoms)
  ca = np.array([res[i+1]["CA"] for i in range(n)])
  O = np.array([res[i+1]["O"] for i in range(n)]); N = np.array([res[i+1]["N"] for i in range(n)])
  dON = np.linalg.norm(O[:,None,:] - N[None,:,:], axis=-1)
  hbH = sum(1 for i in range(n-4) if dON[i, i+4] <= 3.5) / n
  hbB = float(np.sum((dON <= 3.5) & (np.abs(np.arange(n)[:,None] - np.arange(n)[None,:]) >= 5))) / n
  rg0 = 2.2 * (n ** 0.38); rg_r = float(np.sqrt(np.mean(np.sum((ca - ca.mean(0))**2, 1)))) / rg0
  w = min(80, n); w0 = 2.2 * (w ** 0.38)
  w80 = float(np.median([np.sqrt(np.mean(np.sum((ca[i:i+w]-ca[i:i+w].mean(0))**2,1)))/w0 for i in range(0, max(1,n-w+1), 20)]))
  dc = np.linalg.norm(ca[:,None,:] - ca[None,:,:], axis=-1)
  i12, j12 = np.triu_indices(n, 12); lr12 = float(np.sum(dc[i12, j12] <= 8.0)) / n
  i24, j24 = np.triu_indices(n, 24); lrc24 = float(np.sum(dc[i24, j24] <= 8.0)) / n
  ng = max(1, sum(1 for a in seq[1:-1] if a != "G"))
  H_R, H_L, E_F, pphi_f = hr/(n-2), hl/ng, eb/(n-2), pphi/ng
  sz = os.path.getsize(path)
  g_ok = (brk==0 and wrong_ca==0 and om==0 and ang==0 and ov<=10.0 and pphi_f<=0.12 and H_L<=0.08 and sz<=2_000_000)
  w_lim = 1.55 if n <= 400 else 1.65
  f_ok = (0.80 <= rg_r <= 2.8 and w80 <= w_lim and lr12 >= 0.55 and (pred_H < 0.15 or H_R >= 0.65*pred_H))
  out = dict(PASS=g_ok and f_ok, g_ok=g_ok, f_ok=f_ok, brk=brk, D=wrong_ca, om=om, ang=ang,
             ov=round(ov,2), pphi=round(pphi_f,3), H_R=round(H_R,2), H_L=round(H_L,3), E=round(E_F,2),
             hbH=round(hbH,2), hbB=round(hbB,2), rg_r=round(rg_r,2), w80=round(w80,2),
             lr12=round(lr12,2), lrc24=round(lrc24,2), mrc=round(lr12-lrc24,2), bytes=sz)
  print("PASS" if out["PASS"] else "FAIL", out)
  return out
```
