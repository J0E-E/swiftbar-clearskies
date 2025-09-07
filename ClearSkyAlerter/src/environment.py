import datetime
import os
import subprocess
import sys

from ClearSkyAlerter.constants import VENV_DIR, INSTALL_LOG_PATH, INSTALL_STATE_PATH
from ClearSkyAlerter.src.read_write import write_json
from ClearSkyAlerter.src.utils import env_bool, _run_and_log


def _venv_python():
    # Return venv python if exists
    for n in ("python3", "python"):
        p = os.path.join(VENV_DIR, "bin", n)
        if os.path.exists(p):
            return p
    return None

def _python_candidates():
    # Try current interpreter first, then common Homebrew/system paths.
    candidates = [sys.executable]
    for p in ["/opt/homebrew/bin/python3", "/usr/local/bin/python3", "/usr/bin/python3"]:
        if p not in candidates and os.path.exists(p):
            candidates.append(p)
    return candidates

def _astro_imports_ok(py=None):
    # Check if packages import in the given python
    code = (
        "ok=True\n"
        "try:\n"
        " import numpy, astropy, astroplan, astroquery\n"
        "except Exception:\n"
        " ok=False\n"
        "print('OK' if ok else 'NO')\n"
    )
    py = py or sys.executable
    try:
        r = subprocess.run([py, "-c", code], text=True, capture_output=True)
        return r.returncode == 0 and "OK" in (r.stdout or "")
    except Exception:
        return False

def _write_install_state(**kw):
    try:
        write_json(INSTALL_STATE_PATH, {"ts": datetime.datetime.now().isoformat(), **kw})
    except Exception:
        pass

def delete_environment():
    from ClearSkyAlerter.src.forecasts import is_proc_alive
    try:
        import shutil
        vp = _venv_python()
        if vp and is_proc_alive(os.getpid()):
            pass
        if os.path.exists(VENV_DIR):
            shutil.rmtree(VENV_DIR, ignore_errors=True)
        for p in (INSTALL_LOG_PATH, INSTALL_STATE_PATH):
            try:
                os.remove(p)
            except Exception:
                pass
        print("Engine reset. Re-run Install/Repair.")
    except Exception as error:
        print(f"Reset failed: {error}")
    return True

def setup_environment(config):
    os.makedirs(os.path.dirname(INSTALL_LOG_PATH) or ".", exist_ok=True)
    with open(INSTALL_LOG_PATH, "w", encoding="utf-8") as log:
        print("=== ClearSkyAlerter Astronomy Engine Install ===")
        print(f"Log: {INSTALL_LOG_PATH}")
        _write_install_state(stage="start", status="running", msg="Starting…")
        try:
            managed = env_bool("CLEAR_SKY_MANAGED_VENV", config.get("CLEAR_SKY_MANAGED_VENV", "1"))
            if not managed:
                msg = "Managed venv disabled (CLEAR_SKY_MANAGED_VENV=0)"
                print(f"❌ {msg}")
                _write_install_state(stage="disabled", status="error", msg=msg)
                return True

            # [1/5] Pick a base Python that can create venv
            print("[1/5] Locating a Python with 'venv' …")
            base_py = None
            for cand in _python_candidates():
                try:
                    subprocess.check_call([cand, "-c", "import venv"], stdout=subprocess.DEVNULL,
                                          stderr=subprocess.DEVNULL)
                    base_py = cand
                    break
                except Exception:
                    continue
            if not base_py:
                msg = "No Python with 'venv' module found"
                print(f"❌ {msg}")
                _write_install_state(stage="probe", status="error", msg=msg)
                return True
            print(f"   using: {base_py}")

            # [2/5] Create (or re-use) venv
            vpy = _venv_python()
            if not vpy or not os.path.exists(vpy):
                print(f"[2/5] Creating virtual environment at: {VENV_DIR}")
                _write_install_state(stage="venv", status="running", msg=f"Creating venv at {VENV_DIR}")
                rc = _run_and_log([base_py, "-m", "venv", VENV_DIR], log)
                if rc != 0:
                    msg = "venv creation failed (see log)"
                    print(f"❌ {msg}")
                    _write_install_state(stage="venv", status="error", msg=msg)
                    return True
                vpy = _venv_python()
            else:
                print(f"[2/5] Virtual environment already exists: {VENV_DIR}")

            # [3/5] Upgrade pip tooling
            print("[3/5] Upgrading pip/setuptools/wheel …")
            _write_install_state(stage="pip", status="running", msg="Upgrading pip/setuptools/wheel")
            rc = _run_and_log([vpy, "-m", "pip", "install", "-U", "pip", "setuptools", "wheel"], log)
            if rc != 0:
                msg = "pip upgrade failed (see log)"
                print(f"❌ {msg}")
                _write_install_state(stage="pip", status="error", msg=msg)
                return True

            # [4/5] Install packages
            print("[4/5] Installing: numpy astropy astroplan astroquery …")
            _write_install_state(stage="pkgs", status="running", msg="Installing packages...")
            rc = _run_and_log([vpy, "-m", "pip", "install", "-U", "numpy", "astropy", "astroplan", "astroquery"],
                              log)
            if rc != 0:
                msg = "package install failed (see log)"
                print(f"❌ {msg}")
                _write_install_state(stage="pkgs", status="error", msg=msg)
                return True

            # [5/5] Verify imports
            print("[5/5] Verifying imports …")
            if not _astro_imports_ok(vpy):
                msg = "Post-install import check failed (see log)"
                print(f"❌ {msg}")
                _write_install_state(stage="verify", status="error", msg=msg)
                return True

            _write_install_state(stage="done", status="ok", msg="Ready", python=vpy)
            print("✅ Astronomy engine ready!")
            print("Tip: you can now run '--refresh-catalog' or use the menu item.")
            return True

        except Exception as e:
            msg = str(e)
            print(f"❌ Install failed: {msg}")
            print(f"See log: {INSTALL_LOG_PATH}")
            _write_install_state(stage="error", status="error", msg=msg)
            return True