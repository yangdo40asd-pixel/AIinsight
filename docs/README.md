# 문서 목차

서비스를 알아볼 때는 [프로젝트 README](../README.md)에서 시작합니다. 코드나 설계를 변경할 때는 [작업 지침](../AGENTS.md)의 착수 전 필독 경로를 따릅니다.

| 목적 | 문서·폴더 | 읽는 범위 |
|---|---|---|
| 서비스 개요 | [서비스 소개](portfolio/overview.md) | 목적·기술·구현 범위와 한계 |
| 현재 구조 | [설계 목차](design/README.md) | 기술·사용자 처리 흐름·API·DB |
| 금융 에이전트 운영 규칙 | [에이전트 운영 규칙](design/agent/README.md) | 의도부터 답변·검증·저장·리포트까지 역할별 기준 |
| 실행과 사용 | [설치·실행](operations/setup.md), [사용 안내](operations/user-guide.md) | 설정·세션·첨부·자료·종료 |
| 검사 방법 | [품질 안내](quality/README.md), [테스트 안내](../tests/README.md) | 모의 검사와 실제 답변·화면 검증 구분 |
| 현재 계획과 재개점 | [계획 목차](plans/README.md) | 작업 우선순위, 계획별 체크리스트와 재개 기록 |
| 실제 실행 증거 | [검수 목차](reviews/README.md) | 날짜별 성공·실패·모의·실제·미검수 항목 |
| Git과 개발 규칙 | [Git 작업](development/git-workflow.md) | 수동 검토·develop 반영 경계 |
| 이전 변경과 설계 | [변경 이력](history/changes/README.md), [구 기술 설계](history/react-node/README.md) | 당시 상태와 삭제 근거 |

`history/specs`와 `history/harness`는 작성 시점의 설계 원문입니다. `history/reproduction`은 당시 검수용 실행 원본입니다. 현재 적용하는 지침은 [작업 지침](../AGENTS.md)과 그 지침이 연결하는 설계·계획에서 확인합니다.

실제 대화·DB·비밀값·중간 로그·백업은 Git 제외 로컬 보관 영역에 둡니다.
