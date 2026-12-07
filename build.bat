@echo off
rem Gfriends Inputer build script (Windows)
rem Usage: build.bat
cd /d "%~dp0"

python -m pip install --quiet -r requirements.txt pyinstaller

rem Clean intermediate artifacts left by previous builds (build\, *.spec)
if exist "build" rmdir /S /Q "build"
del /Q "Gfriends Inputer.spec" >nul 2>&1

rem -F single file; --collect-all grapheme is required by alive_progress
rem --noupx: the generated spec defaults to upx=True. When upx is present,
rem PyInstaller compresses and rewrites the ELF, the archive offsets no longer
rem hold and the exe dies at runtime with "decompression resulted in return
rem code -3". Forcing it off keeps builds reproducible across machines.
rem Build into dist.tmp first, then publish, so a failed build never leaves a
rem half-written exe in dist\.
if exist "dist.tmp" rmdir /S /Q "dist.tmp"
pyinstaller -F "Gfriends Inputer.py" --collect-all grapheme --noupx --distpath dist.tmp
if errorlevel 1 goto fail

rem Local AI (Size_Fix = 3) loads the OpenCV model from .\Lib at runtime,
rem so the model files must sit next to the exe. Keep in sync with CI workflow.
if not exist "dist\Lib" mkdir "dist\Lib"
copy /Y "Lib\opencv_face_detector_uint8.pb" "dist\Lib\" >nul
if errorlevel 1 goto fail
copy /Y "Lib\opencv_face_detector.pbtxt" "dist\Lib\" >nul
if errorlevel 1 goto fail

rem Publish the finished artifact only after the build succeeded
move /Y "dist.tmp\Gfriends Inputer.exe" "dist\" >nul
if errorlevel 1 goto fail
rmdir /S /Q "dist.tmp"

echo Build finished. Output is in the dist\ directory.
pause
exit /b 0

:fail
echo Build FAILED. Check the messages above; the previous dist\ content was left untouched.
pause
exit /b 1
