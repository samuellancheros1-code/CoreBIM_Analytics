@echo off
:: CoreBIM Analytics - Modulo Estructural (todo local: nada sale de este PC)
:: 1) servicio Python en 127.0.0.1:8765   2) app web en http://localhost:3000
cd /d "%~dp0"

where py >nul 2>nul || (echo Falta Python: instale Python 3.11+ desde python.org & pause & exit /b 1)
where npm >nul 2>nul || (echo Falta Node.js: instale Node 20+ desde nodejs.org & pause & exit /b 1)

py -c "import Pynite, fastapi, ifcopenshell" 2>nul || (
  echo Instalando dependencias de Python (solo la primera vez^)...
  py -m pip install -r tools\estructural\requirements.txt || (pause & exit /b 1)
)
if not exist node_modules (
  echo Instalando dependencias de la app (solo la primera vez^)...
  call npm ci || (pause & exit /b 1)
)

start "CoreBIM Estructural - servicio Python" cmd /k py tools\estructural\servidor.py
start "CoreBIM Analytics - app web" cmd /k npx vite --port=3000 --host=127.0.0.1
timeout /t 4 >nul
start "" http://localhost:3000
