@echo off
chcp 65001 > nul
echo ========================================================
echo  AIinsight - GitHub 자동 푸시 스크립트 (develop 브랜치 전용)
echo ========================================================
echo.

git checkout -B develop
git add -A
git commit -m "fix(qa): resolve controlled counterexamples (CT-01~09), period-bound transitions, news filter, and mobile canvas UX" 2>nul

git remote -v
echo.
echo [1/1] 내 작업 브랜치(develop)로만 푸시 중... (main 직접 푸시 제외)
git push -u origin develop

echo.
echo ========================================================
echo  develop 브랜치 푸시가 완료되었습니다!
echo ========================================================
pause
