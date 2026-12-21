@echo off
chcp 65001 >nul
setlocal EnableExtensions
cd /d "%~dp0"
rem ==========================================================================
rem  Сборка закрытой (скомпилированной) версии Pulse Bonus в build\PulseBonus.dist
rem  Нужны: Python 3.12, PySide6, requests, Nuitka >= 4.4.4 и MSVC Build Tools.
rem  Опциональная подпись Authenticode: задайте переменные окружения
rem    SIGN_CERT - путь к .pfx-сертификату
rem    SIGN_PASS - пароль от сертификата (в файле не хранится!)
rem  Пример:
rem    set SIGN_CERT=C:\keys\pulse.pfx
rem    set SIGN_PASS=... (введите в своей консоли, не сохраняйте в файлах)
rem  Если переменные не заданы или signtool.exe не найден, шаг подписи
rem  пропускается, а сборка всё равно считается успешной.
rem ==========================================================================
set "DIST=build\PulseBonus.dist"
set "EXE=%DIST%\PulseBonus.exe"
set "SUMS=%DIST%\SHA256SUMS.txt"
set "SIGN_STATE=skipped"

echo [1/4] Сборка через Nuitka...
python -m nuitka ^
  --standalone ^
  --enable-plugin=pyside6 ^
  --windows-console-mode=disable ^
  --lto=yes ^
  --assume-yes-for-downloads ^
  --output-dir=build ^
  --output-filename=PulseBonus.exe ^
  --windows-icon-from-ico=assets\icon.ico ^
  --include-data-dir=assets=assets ^
  --company-name="Pulse Bonus" ^
  --product-name="Pulse Bonus" ^
  --file-description="Pulse Bonus - ежедневный бонус pulsevisuals.pro" ^
  --file-version=1.0.0.0 ^
  --product-version=1.0.0.0 ^
  PulseBonus.pyw
if errorlevel 1 (
  echo Сборка не удалась.
  exit /b 1
)
if not exist "%EXE%" (
  echo Ошибка: после сборки не найден "%EXE%".
  exit /b 1
)

echo [2/4] Опциональная подпись Authenticode...
if not defined SIGN_CERT goto :skip_sign
if not defined SIGN_PASS goto :skip_sign
set "SIGNTOOL="
for /f "delims=" %%I in ('where signtool.exe 2^>nul') do if not defined SIGNTOOL set "SIGNTOOL=%%I"
if not defined SIGNTOOL call :find_signtool
if not defined SIGNTOOL (
  echo signtool.exe не найден - подпись пропущена, exe остаётся неподписанным.
  goto :after_sign
)
if not exist "%SIGN_CERT%" (
  echo Файл из SIGN_CERT не найден - подпись не выполнена, exe остаётся неподписанным.
  set "SIGN_STATE=failed"
  goto :after_sign
)
echo Подпись сертификатом из SIGN_CERT...
"%SIGNTOOL%" sign /fd SHA256 /f "%SIGN_CERT%" /p "%SIGN_PASS%" /tr http://timestamp.digicert.com /td SHA256 "%EXE%"
if errorlevel 1 (
  echo Предупреждение: подпись не удалась. Проверьте SIGN_CERT, SIGN_PASS и доступ к серверу меток времени.
  set "SIGN_STATE=failed"
  goto :after_sign
)
echo Подпись выполнена.
set "SIGN_STATE=signed"
goto :after_sign

:skip_sign
echo SIGN_CERT или SIGN_PASS не заданы - подпись пропущена.

:after_sign
echo [3/4] Вычисление SHA-256...
set "PULSE_EXE=%EXE%"
set "PULSE_SUMS=%SUMS%"
powershell -NoProfile -ExecutionPolicy Bypass -Command "$ErrorActionPreference='Stop'; $h=(Get-FileHash -Algorithm SHA256 -LiteralPath $env:PULSE_EXE).Hash.ToLower(); $line=$h+'  PulseBonus.exe'; Set-Content -LiteralPath $env:PULSE_SUMS -Value $line -Encoding ASCII; Write-Host ('SHA256: '+$line)"
if errorlevel 1 (
  echo Не удалось вычислить SHA-256.
  exit /b 1
)

echo [4/4] Итог
echo Готово: %EXE%
echo Контрольная сумма: %SUMS%
if "%SIGN_STATE%"=="signed" echo Подпись Authenticode: выполнена.
if "%SIGN_STATE%"=="skipped" echo ВНИМАНИЕ: exe не подписан - подпись пропущена, задайте SIGN_CERT и SIGN_PASS.
if "%SIGN_STATE%"=="failed" echo ВНИМАНИЕ: exe не подписан - подпись не удалась.
exit /b 0

rem --- Поиск signtool.exe в Windows Kits, если его нет в PATH ---
:find_signtool
if exist "%ProgramFiles(x86)%\Windows Kits\10\bin" (
  for /d %%D in ("%ProgramFiles(x86)%\Windows Kits\10\bin\*") do (
    if exist "%%~fD\x64\signtool.exe" set "SIGNTOOL=%%~fD\x64\signtool.exe"
  )
)
exit /b 0
