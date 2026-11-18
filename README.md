# 테마주 인사이트

국내 증시 이슈부터 기업 비교와 금융 용어까지, 질문에 맞춰 시장 흐름을 설명하는 한국어 금융 챗봇입니다. 채팅에서는 핵심 답변과 근거를 읽고, 더 자세한 재무 자료나 차트는 분석 캔버스에서 확인할 수 있습니다.

![국내 증시 주요 이슈 카드. 지수 흐름, 업종, 투자자 수급, 환율과 각 출처를 보여준다.](docs/assets/domestic-market-issues.jpg)

*실제 조회 화면 예시입니다. 수치와 이슈는 조회 시점에 따라 달라집니다.*

## 이렇게 써 보세요

| 질문 예시 | 화면에서 확인할 내용 |
|---|---|
| 오늘 증권 이슈 알려줘 | 코스피·코스닥 흐름과 업종·수급·환율 등 확인된 이슈를 카드별로 설명합니다. 각 카드에서 관련 기사를 열 수 있습니다. |
| 세계 증시 브리핑 보여줘 | 미국·유럽·아시아의 주요 지수와 이슈를 보여줍니다. 국내 시황 답변 아래 버튼으로도 이어서 물을 수 있습니다. |
| 삼성전자와 SK하이닉스 실적을 비교해줘 | 같은 기간의 실적과 차이를 설명합니다. 상세 자료는 분석 캔버스와 Excel 내보내기에서 확인할 수 있습니다. |
| PER이 뭐야? | 금융 용어를 설명하고, 이어서 관련 질문을 할 수 있습니다. |

대화 기록을 열어 이전 분석을 이어갈 수 있고, 텍스트 파일은 해당 질문에 첨부할 수 있습니다. [서비스 사용 안내](docs/operations/user-guide.md)

## 빠른 실행

Windows에서는 프로젝트 폴더에서 아래 순서로 실행합니다.

```powershell
.\scripts\setup_env.bat
.\run_nicegui.bat
```

첫 줄은 처음 설치하거나 의존성을 갱신할 때 실행합니다. 앱 주소는 [http://localhost:8080](http://localhost:8080)입니다. 포트는 `NICEGUI_PORT`로 바꿀 수 있습니다.

`.env.example`을 참고해 `.env`에 설정합니다. 기본 용어와 시황 브리핑은 Groq 키 없이 사용할 수 있습니다. 시황 자료 조회에는 인터넷 연결이 필요하고, 모델이 답변을 생성하는 기능에는 `GROQ_API_KEY`가 필요합니다. [운영체제별 실행과 설정](docs/operations/setup.md)

## 구성과 데이터

| 위치 | 역할 |
|---|---|
| `main.py`, `frontend/` | Python·NiceGUI 앱 시작, 채팅과 상세 캔버스 표시 |
| `backend/` | FastAPI, 질문 의도 분류, 자료 조회, 답변 생성과 근거 검증 |
| `db/` | SQLAlchemy로 MariaDB에 대화와 결과 보관. DB 없이 실행하면 메모리에 저장 |
| `tests/`, `docs/` | 자동 검사, 사용·설계 문서, 검수 및 변경 이력 |

네이버 증권에서 지수·시세·재무·뉴스를 조회합니다. 설정에 따라 OpenDART에서 연간 확정 실적의 회계 기준을 대조하고, 생성 답변은 Groq API를 사용합니다. MariaDB 구성은 선택 사항이며, 메모리에 저장한 대화는 서버가 종료되면 사라집니다. [시스템 구조](docs/design/system-architecture.md) · [기술스택과 자료 출처](docs/design/tech-stack-and-architecture.md)

## 검증과 변경 이력

```bash
python -m unittest discover -s tests -p "*.py" -v
```

시황 질문의 카드 표시, 기사 출처, 세계 증시 후속 연결을 실제 앱에서 확인했습니다. 검증 범위와 남은 시나리오는 품질 문서에 기록합니다. [시황 변경 기록](docs/history/changes/2026-11-18_국내외_시황_브리핑_개선.md) · [품질 문서](docs/quality/README.md) · [문서 목차](docs/README.md)

작업 브랜치는 `develop`, 통합 브랜치는 `main`, DB 담당 브랜치는 `dbsrl`입니다. [협업 절차](docs/development/git-workflow.md)
