@echo off
setlocal EnableExtensions DisableDelayedExpansion
pushd "%~dp0" || exit /b 1

set "ENV_NAME=procurement-agent"
set "CONDA_DIR="
set "RUN_TESTS="
set "RUN_RESET="

:parse
if "%~1"=="" goto setup
if /i "%~1"=="-Test" (
    set "RUN_TESTS=1"
    shift
    goto parse
)
if /i "%~1"=="-Reset" (
    set "RUN_RESET=1"
    shift
    goto parse
)
if /i "%~1"=="-CondaRoot" (
    if "%~2"=="" goto usage_error
    set "CONDA_DIR=%~2"
    shift
    shift
    goto parse
)
if /i "%~1"=="-EnvironmentName" (
    if "%~2"=="" goto usage_error
    set "ENV_NAME=%~2"
    shift
    shift
    goto parse
)
if /i "%~1"=="--help" (
    call :usage
    goto success
)
goto usage_error

:setup
set "BASE_PYTHON="
if defined CONDA_DIR (
    call :check_conda "%CONDA_DIR%"
    goto conda_ready
)
if defined CONDA_ROOT call :check_conda "%CONDA_ROOT%"
if defined CONDA_EXE for %%I in ("%CONDA_EXE%") do call :check_conda "%%~dpI.."
for /f "delims=" %%P in ('where conda.exe 2^>nul') do for %%I in ("%%P") do call :check_conda "%%~dpI.."
for %%P in ("%USERPROFILE%" "%LOCALAPPDATA%" "%ProgramData%") do (
    for %%D in (anaconda3 miniconda3 miniforge3) do call :check_conda "%%~P\%%D"
)

:conda_ready
if not defined BASE_PYTHON (
    echo Install Anaconda or Miniconda, or pass -CondaRoot with its installation folder. 1>&2
    goto failed
)
"%BASE_PYTHON%" -B -c "import re,sys; sys.exit(0 if re.fullmatch('[a-zA-Z0-9][a-zA-Z0-9_-]*',sys.argv[1]) else 'Invalid environment name.')" "%ENV_NAME%" || goto failed
call :find_env || goto failed
if defined ENV_PYTHON goto install
"%BASE_PYTHON%" -B -m conda create --yes --name "%ENV_NAME%" python=3.11 "sqlite>=3.45" pip || goto failed
call :find_env || goto failed
if not defined ENV_PYTHON (
    echo Conda could not locate the environment after creating it. 1>&2
    goto failed
)

:install
echo Checking Python and SQLite...
"%ENV_PYTHON%" -B -c "import platform,sqlite3,sys; print(platform.python_version(),sqlite3.sqlite_version); sys.exit(0 if sys.version_info >= (3,11) and sqlite3.sqlite_version_info >= (3,45,0) else 'Required: Python 3.11+ and SQLite 3.45+.')" || goto failed
echo Checking dependencies in %ENV_NAME%...
"%ENV_PYTHON%" -B -s -m pip install --disable-pip-version-check --no-input --quiet -r "requirements.txt" || goto failed

if defined RUN_RESET (
    call :reset_data || goto failed
) else (
    "%ENV_PYTHON%" -B "database\init_db.py" || goto failed
    if not exist "PDF_in\" mkdir "PDF_in" || goto failed
    if not exist "tenders\" mkdir "tenders" || goto failed
)
if defined RUN_TESTS (
    "%ENV_PYTHON%" -B -m unittest discover -s tests -v || goto failed
)
echo Claude Desktop entry for mcpServers:
"%ENV_PYTHON%" -B -c "import json,sys; from pathlib import Path; print(json.dumps({'ai-procurement-agent': {'command':Path(sys.executable).as_posix(),'args':['-B',Path('src/server.py').resolve().as_posix()]}}, indent=2))" || goto failed
goto success

:check_conda
if defined BASE_PYTHON exit /b 0
for %%P in ("%~1") do if exist "%%~fP\Lib\site-packages\conda\__init__.py" if exist "%%~fP\python.exe" set "BASE_PYTHON=%%~fP\python.exe"
exit /b 0

:find_env
set "ENV_PYTHON="
set "LOOKUP_FILE=%TEMP%\procurement-init-%RANDOM%-%RANDOM%-%RANDOM%.txt"
if exist "%LOOKUP_FILE%" exit /b 1
rem Write the selected environment path without nesting CMD quoting
"%BASE_PYTHON%" -B -c "import json,subprocess,sys; from pathlib import Path; envs=json.loads(subprocess.check_output([sys.executable,'-B','-m','conda','env','list','--json']))['envs']; found=[Path(p) / 'python.exe' for p in envs if Path(p).name.casefold()==sys.argv[1].casefold()]; assert len(found) < 2, 'Multiple Conda environments with this name'; print(found[0] if found else 'ENV_NOT_FOUND')" "%ENV_NAME%" > "%LOOKUP_FILE%"
if errorlevel 1 (
    del "%LOOKUP_FILE%"
    echo Could not list Conda environments. 1>&2
    exit /b 1
)
set "ENV_LOOKUP="
set /p "ENV_LOOKUP=" < "%LOOKUP_FILE%"
del "%LOOKUP_FILE%"
if not defined ENV_LOOKUP exit /b 1
if not "%ENV_LOOKUP%"=="ENV_NOT_FOUND" set "ENV_PYTHON=%ENV_LOOKUP%"
exit /b 0

:reset_data
rem Validate destinations before moving project data
"%ENV_PYTHON%" -B -c "from pathlib import Path; import stat,sys; paths=map(Path,('.','database','.procurement-backups','database/procurement.db','PDF_in','tenders')); sys.exit('Reset does not follow directory or file redirects.' if any(p.lstat().st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT for p in paths if p.exists() or p.is_symlink()) else 0)" || exit /b 1
for %%S in (-wal -shm -journal) do if exist "database\procurement.db%%S" (
    echo SQLite has an open journal. Close Claude Desktop and any other database clients, then retry. 1>&2
    exit /b 1
)
set "BACKUP=.procurement-backups\reset-%RANDOM%-%RANDOM%-%RANDOM%"
if exist "%BACKUP%" exit /b 1
set "FRESH=%BACKUP%\new-state"
mkdir "%BACKUP%\database" "%FRESH%\PDF_in" "%FRESH%\tenders" || exit /b 1
"%ENV_PYTHON%" -B "database\init_db.py" --db "%FRESH%\database\procurement.db" || exit /b 1

rem Prepare the empty database before moving any live data
for %%P in ("database\procurement.db" "PDF_in" "tenders") do if exist "%%~P" (
    move /y "%%~P" "%BACKUP%\%%~P" >nul || goto rollback
)
for %%P in ("database\procurement.db" "PDF_in" "tenders") do (
    move /y "%FRESH%\%%~P" "%%~P" >nul || goto rollback
)
echo Previous data saved to "%BACKUP%"
exit /b 0

:rollback
for %%P in ("database\procurement.db" "PDF_in" "tenders") do if not exist "%FRESH%\%%~P" if exist "%%~P" (
    move /y "%%~P" "%FRESH%\%%~P" >nul
)
for %%P in ("database\procurement.db" "PDF_in" "tenders") do if exist "%BACKUP%\%%~P" (
    move /y "%BACKUP%\%%~P" "%%~P" >nul
)
echo Reset failed. Check "%BACKUP%" for files that could not be restored. 1>&2
exit /b 1

:usage_error
call :usage
goto failed

:usage
echo Usage: INIT.bat [-Test] [-Reset] [-CondaRoot path] [-EnvironmentName name]
exit /b 0

:failed
popd
exit /b 1

:success
popd
exit /b 0
