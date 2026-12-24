@echo off
cd /d "%~dp0"
python -B -c "from searcher import ROOT,config; (ROOT/('simulation' if config()['dry_run'] else 'local')/'STOP_PANNEAUX').touch()"
