"""Prueba el sitio en tu PC con un solo comando:  python probar.py

La primera vez instala lo necesario, crea novelas de ejemplo y te pide un usuario
administrador. Después solo arranca. Para salir: Ctrl+C.
"""
import os
import subprocess
import sys
from pathlib import Path

if sys.version_info < (3, 10):
    sys.exit("Necesitas Python 3.10 o posterior: https://www.python.org/downloads/")

raiz = Path(__file__).resolve().parent
os.chdir(raiz)
py = raiz / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
entorno = {**os.environ, "DEBUG": "1"}
nueva = not (raiz / "db.sqlite3").exists()


def correr(*args):
    subprocess.run([str(py), *args], check=True, env=entorno)


try:
    if not py.exists():
        print("Preparando (solo la primera vez, tarda un poco)...", flush=True)
        subprocess.run([sys.executable, "-m", "venv", ".venv"], check=True)
    correr("-m", "pip", "install", "-q", "--disable-pip-version-check", "-r", "requirements.txt")
    correr("manage.py", "migrate", "-v0")
    if nueva:
        correr("manage.py", "datos_demo")
        print("\nCrea tu usuario administrador:", flush=True)
        correr("manage.py", "createsuperuser")
    print("\nListo. Abre http://localhost:8000\n", flush=True)
    correr("manage.py", "runserver", "--noreload")
except KeyboardInterrupt:
    pass
except subprocess.CalledProcessError as e:
    sys.exit(f"\nNo se pudo completar este paso: {' '.join(map(str, e.cmd))}")
