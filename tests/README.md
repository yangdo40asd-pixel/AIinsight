# 자동 검사

프로젝트 루트에서 `python -m unittest discover -s tests -p "*.py" -v`를 실행합니다. unit/integration/contracts/scenarios 폴더의 `__init__.py`를 유지해야 하위 검사가 수집됩니다. 파일명은 기존 반례의 추적을 위해 보존했습니다.

- unit: 계산·의도·근거 해석의 작은 규칙.
- integration: 모의 연동·저장 자료·저장소·첨부·내보내기.
- contracts: 답변/차트 표시 구조와 레이아웃 요구사항. 소스 문자열 검사도 보호하던 UI 요구사항이 남아 있어 보존했습니다.
- scenarios: 연속 대화·복합 요구·실패 복구의 회귀 사례.
- fixtures/financials: 2026-11-05 공개 금융 자료 재생 입력. 대화·첨부를 샘플에 복제하지 않습니다.

기존 `test_*.py` 43개를 유지하고 실행 설정 검사 1개를 추가했습니다. 이동 전 485개 테스트 ID와 이동 후 클래스·메서드 ID를 비교해 누락을 검사합니다. 자동 검사는 실제 최신 자료·자연스러운 생성 문장·브라우저 조작·실제 MariaDB 검증을 대체하지 않습니다.

[품질 문서](../docs/quality/README.md)
