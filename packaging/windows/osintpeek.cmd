@echo off
rem OsintPeek in a terminal. It uses its own Python and nothing of another one.
setlocal
set PYTHONHOME=
set PYTHONPATH=
set PYTHONNOUSERSITE=1
set PYTHONSAFEPATH=1
set PYTHONUTF8=1
"%~dp0..\python\python.exe" -m osintpeek %*
