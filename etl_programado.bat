@echo off
:: ============================================================
:: etl_programado.bat  —  raiz del proyecto (junto a manage.py)
:: Ejecuta el ciclo completo Saint -> PostgreSQL con log.
:: Llamado por Windows Task Scheduler 3 veces al dia.
:: Requiere VPN activa antes de que corra.
:: Log: logs\etl_YYYY-MM-DD.log
:: ============================================================

setlocal
set "BASE=%~dp0"
set "PYTHON=%BASE%.venv\Scripts\python.exe"
set "SCRIPT=%BASE%scripts\actualizar_saint.py"
set "LOGDIR=%BASE%logs"
set "PYTHONIOENCODING=utf-8"

:: Crear carpeta de logs si no existe
if not exist "%LOGDIR%" mkdir "%LOGDIR%"

:: Nombre de log con fecha
for /f "tokens=1-3 delims=/" %%a in ("%date%") do (
    set "LOGFILE=%LOGDIR%\etl_%%c-%%a-%%b.log"
)

echo. >> "%LOGFILE%"
echo ======================================== >> "%LOGFILE%"
echo  INICIO ETL: %date% %time% >> "%LOGFILE%"
echo ======================================== >> "%LOGFILE%"

:: Ejecutar ETL completo (incluye limpieza de cache Redis)
"%PYTHON%" "%SCRIPT%" >> "%LOGFILE%" 2>&1

if errorlevel 1 (
    echo  RESULTADO: ERRORES - revisar log >> "%LOGFILE%"
) else (
    echo  RESULTADO: OK >> "%LOGFILE%"
)

echo  FIN: %date% %time% >> "%LOGFILE%"
echo ======================================== >> "%LOGFILE%"

endlocal
