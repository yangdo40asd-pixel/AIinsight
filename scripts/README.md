# 개발·검수 도구

| 도구 | 역할 | 실행 조건 |
|---|---|---|
| setup_env.bat | Windows 가상환경·패키지 최초 준비 | 명시적으로 실행, 기존 .env 덮어쓰지 않음 |
| verification/check_document_links.py | README·AGENTS·docs·tests의 로컬 MD 링크 검사 | 외부 접속·키 없음 |
| verification/check_dependencies.py | 서비스 패키지, 코드 계층의 의존 방향과 이전 가져오기 경로 검사 | 외부 접속·키 없음 |
| verify_saved_generation.py | 저장 근거를 사용한 Groq 단일 요청 진단 | 명시적 `--live` 필요, 실제 호출 비용 발생. 앱의 Gemini 우선 경로는 별도로 검증 |

과거 검수에만 쓰인 원본은 [history/reproduction](../docs/history/reproduction/README.md)에 보존합니다. 서버 시작은 루트 main.py, 일반 Windows 실행은 run_nicegui.bat입니다. 검사 기록·임시 출력·실제 자료는 _local에 보관합니다.
