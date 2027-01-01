@echo off
rem setup                build or update the scraper
rem check                test the protections and read five real job sites
rem compare              read 50 employers and compare with Job Finder's jobs of today
rem practice             read every employer once without publishing anything (hours; type it again to go on after a stop)
rem key                  make the key that lets it send jobs to GitHub (once)
rem contacts CODE        connect your private dashboard, so employers' contacts go there (once; the code comes from the dashboard)
rem start                collect for real, every 3 hours, and look for new employers; also after a restart of the computer
rem stop                 stop collecting
rem status               how it is going
rem learned              what it has learned by itself (learned versions: every version of it)
rem undo                 go back to what it had learned before (undo 3: to version 3; undo 0: nothing learned)
rem read "ADDRESS"       read one page (keep the quotes)
setlocal
docker info >nul 2>&1
if errorlevel 1 (
  echo Docker is not running. Start Docker Desktop, wait until it says "Engine running", then try again.
  exit /b 1
)
if not exist "%~dp0output" mkdir "%~dp0output"
if /i "%~1"=="setup" (
  docker compose -f "%~dp0compose.yaml" down
  docker compose -f "%~dp0compose.yaml" build --pull
  exit /b
)
if /i "%~1"=="key" (
  docker compose -f "%~dp0compose.yaml" run --rm courier key
  exit /b
)
if /i "%~1"=="contacts" (
  docker compose -f "%~dp0compose.yaml" run --rm courier contacts "%~2"
  exit /b
)
if /i "%~1"=="start" (
  docker compose -f "%~dp0compose.yaml" up -d collector searcher courier
  exit /b
)
if /i "%~1"=="stop" (
  docker compose -f "%~dp0compose.yaml" stop collector searcher courier
  exit /b
)
if /i "%~1"=="status" (
  docker compose -f "%~dp0compose.yaml" run --rm scraper status
  echo.
  docker compose -f "%~dp0compose.yaml" logs --no-log-prefix --tail 3 courier
  exit /b
)
docker compose -f "%~dp0compose.yaml" run --rm scraper %*
