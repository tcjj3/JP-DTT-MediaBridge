JP-DTT GPU Worker v0.1.3a Python installation fix
==================================================

The previous start script used `py -3`, which selects the newest installed
Python. On this machine that Python had no compatible NumPy wheel, so pip
attempted a NumPy source build through MinGW/Meson and failed.

This build:
- accepts only 64-bit CPython 3.12 or 3.11;
- automatically removes an incompatible/broken .venv;
- pins NumPy 1.26.4 and faster-whisper 1.2.1;
- forces binary wheels only;
- clears compiler environment variables during dependency installation;
- never falls back to MinGW source compilation.

Usage
-----
1. Extract this folder on the Windows 11 host.
2. Keep/copy your old .env into this folder if it already contains paths.
3. Double-click start-worker.bat.

If Python 3.12/3.11 is not installed, run:
  winget install -e --id Python.Python.3.12

If a prior failed .venv was copied into this folder, run repair-worker.bat.
For diagnostics, run diagnose-python.bat.
