@echo off
rem Cuantificador SQ: abre la herramienta en el navegador. Cerrar esta ventana la apaga.
chcp 65001 >nul
title Cuantificador SQ
cd /d "%~dp0"
"%~dp0python\python.exe" -I -m cuantificador
if errorlevel 1 pause
