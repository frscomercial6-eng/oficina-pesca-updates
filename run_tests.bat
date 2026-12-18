@echo off
chcp 65001 >nul
python -m pytest tests/test_financeiro_recibos.py -v 2>nul > test_output.txt
type test_output.txt | more
pause