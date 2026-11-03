@echo off
chcp 65001 > nul
echo ========================================================
echo  AIinsight - GitHub 자동 푸시 스크립트 (develop 브랜치 전용)
echo ========================================================
echo.

git remote -v
echo.
echo [1/1] 내 작업 브랜치(develop)로 푸시 중... (main 직접 푸시 제외)
git push -u origin develop

echo.
echo ========================================================
echo  develop 브랜치 푸시가 완료되었습니다!
echo ========================================================
pause

