@echo off
chcp 65001 > nul
echo ========================================================
echo  AIinsight - GitHub 자동 푸시 스크립트
echo ========================================================
echo.

git remote -v
echo.
echo [1/2] main 브랜치 푸시 중...
git push -u origin main

echo.
echo [2/2] develop 브랜치 푸시 중...
git push -u origin develop

echo.
echo ========================================================
echo  푸시가 완료되었습니다!
echo ========================================================
pause
