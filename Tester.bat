@echo off
cd /d "%~dp0"
python -B -X utf8 -m unittest -v test_acces test_clic test_veille test_pilote test_budget test_integration_moteur test_service
if errorlevel 1 goto echec
for %%F in (test_articles.py test_salons.py test_lecture.py) do (
    python -B -X utf8 %%F
    if errorlevel 1 goto echec
)
echo Tests OK
pause
exit /b 0
:echec
echo Echec des tests
pause
exit /b 1
