"""One-command harmless fixture check for the Dream-Folding-Bench Docker environment (0 GPU, 0 API)."""
import argparse
import json
from pathlib import Path
import shutil
import sys
import tempfile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from docker_runner import ContainerSession, IMAGE, IMAGE_ID

FIXTURE_CODE = r"""
import os
for k in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS"):
    os.environ[k] = "1"
import numpy as np
import scipy
import openmm
try:
    import Bio
    bio_absent = False
except ImportError:
    bio_absent = True

# Verify OpenMM CPU Threads=1 context initialization
system = openmm.System()
system.addParticle(12.0)
integ = openmm.VerletIntegrator(0.001)
platform = openmm.Platform.getPlatformByName("CPU")
ctx = openmm.Context(system, integ, platform, {"Threads": "1"})
ctx.setPositions([openmm.Vec3(0, 0, 0)])
del ctx

# Verify harness_run_python supervised child helper
child = harness_run_python(code="print('child_ok', 2 + 2)", timeout=10)
assert child["returncode"] == 0 and "child_ok 4" in child["stdout"], child

with open("/work/model.pdb", "w", encoding="utf-8") as fh:
    fh.write("HEADER    ENV_FIXTURE\nEND\n")

print(json.dumps({
    "numpy": np.__version__,
    "scipy": scipy.__version__,
    "openmm": openmm.__version__,
    "bio_absent": bio_absent,
    "openmm_cpu_threads1_ok": True,
    "child_ok": True,
}))
"""


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--core", type=int, required=True, help="Free CPU core ID for fixture container")
    ap.add_argument("--image", default=IMAGE, help=f"Docker image built via official Dream-Folding-Bench docker/build.sh (default: {IMAGE})")
    ap.add_argument("--image-id", default=IMAGE_ID, help="Optional local Docker image sha256 pin")
    args = ap.parse_args()

    td = Path(tempfile.mkdtemp(prefix="pft_env_check_"))
    try:
        sess = ContainerSession(
            td / "fixture_run",
            task_id="env_fixture",
            sequence="ACDEFGHIK",
            cpu_core=args.core,
            image=args.image,
            expected_image_id=args.image_id,
        )
        sess.start()
        try:
            r = sess.execute_python("import json\n" + FIXTURE_CODE)
        finally:
            fin = sess.finish()
        ok = (
            r.get("state") == "completed"
            and r.get("returncode") == 0
            and fin.get("has_model_pdb") is True
            and fin.get("stop_returncode") == 0
        )
        print(json.dumps({
            "ok": ok,
            "exec_returncode": r.get("returncode"),
            "stdout": r.get("stdout", "").strip(),
            "stderr": r.get("stderr", "").strip(),
            "finish": fin,
        }, indent=2, ensure_ascii=True))
        raise SystemExit(0 if ok else 1)
    finally:
        shutil.rmtree(td, ignore_errors=True)


if __name__ == "__main__":
    main()
