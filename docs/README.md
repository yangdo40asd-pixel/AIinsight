# 문서 목차

기준일: 2026-11-18. 서비스 소개 → 현재 설계 → 실행 → 검증 순서로 읽습니다. 과거 설계와 실제 검수 증거를 현재 구현 설명과 구분합니다.

| 목적 | 문서·폴더 | 읽는 범위 |
|---|---|---|
| 서비스 개요 | [서비스 소개](portfolio/overview.md) | 목적·기술·구현 범위와 한계 |
| 현재 구조 | [설계 목차](design/README.md) | 기술·사용자 처리 흐름·API·DB |
| 실행과 사용 | [설치·실행](operations/setup.md), [사용 안내](operations/user-guide.md) | 설정·세션·첨부·자료·종료 |
| 최근 기능 변경 | [국내외 시황 브리핑 개선](history/changes/2026-11-18_국내외_시황_브리핑_개선.md) | 이슈 카드·출처·세계 증시 연결 및 검증 |
| 검사 방법 | [품질 안내](quality/README.md), [테스트 안내](../tests/README.md) | 모의 검사와 실제 답변·화면 검증 구분 |
| 현재 구조 정리 작업 | [계획10](plans/active/계획10_포트폴리오용_폴더코드문서_정리_및_단계적리팩터링.md) | 실행00~04 완료, 다음 실행05 |
| 남은 답변 품질 검수 | [계획09](plans/active/계획09_질문맞춤답변_UIUX_및_8개연속시나리오_검수.md) | S01 일부 검수, 전체 완료 아님 |
| 이번 작업 증거 | [2026-11-17 구조 정리](reviews/2026-11-17_구조정리/구현_검수_및_재개기록.md) | 변경·이동·검증·복구·다음 할 일 |
| 계획 전체 | [계획 목차](plans/README.md) | active 실행 중 / foundation 기반 / archive 이전 |
| 날짜별 실행 증거 | [검수 목차](reviews/README.md) | 성공·실패·모의·실제·미검수 사항 |
| Git과 개발 규칙 | [Git 작업](development/git-workflow.md) | 수동 검토·develop 반영 경계 |
| 이전 변경과 설계 | [변경 이력](history/changes/README.md), [구 기술 설계](history/react-node/README.md) | 당시 상태와 삭제 근거 |

`history/specs`, `history/harness`는 과거 설계 원문이며 현재 실행 지침보다 우선하지 않습니다. `design/data`, `design/ui`는 적용 범위 안내와 함께 읽는 참고 자료입니다. `history/reproduction`은 당시 검수용 실행 원본입니다.

포트폴리오 기여·문제 해결·최종 보고서 선정은 실행08에서 보강합니다. 자료가 없는 폴더를 형식만 갖추려고 만들지 않습니다. 실제 대화·DB·비밀값·중간 로그·백업은 Git 제외 로컬 보관 영역에 둡니다.
