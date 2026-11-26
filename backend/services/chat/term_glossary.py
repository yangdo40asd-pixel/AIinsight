"""
Verified Industry & Financial Term Glossary Service (`backend/services/term_glossary.py`).
- Implements Plan 08 Step 1 (D05, P08-01 ~ P08-06, P08-16 ~ P08-18):
  - Separates term definitions and industry/concept comparisons from stock exploration and company comparisons.
  - Manages verified definitions, deep-dive explanations, aliases, and explicit follow-up exploration proposals (`pendingAction`).
  - Preserves existing financial metric explanations (PER, PBR, ROE, EPS, BPS, 부채비율, 영업이익률) while preventing false PER fallback on general terms.
"""
from __future__ import annotations
import re
from typing import Any, Dict, List, Optional, Tuple


TERM_GLOSSARY: Dict[str, Dict[str, Any]] = {
    "semiconductor": {
        "key": "semiconductor",
        "title": "반도체",
        "beginnerFacts": [
            "반도체는 조건에 따라 전기가 흐르는 정도를 조절할 수 있는 물질입니다. 이 성질을 이용해 작은 전자 칩을 만듭니다.",
            "메모리 반도체는 정보를 기억하고 저장하는 일을 맡습니다.",
            "시스템 반도체는 정보를 계산하거나 처리하는 일을 맡습니다.",
            "반도체 기업은 칩 설계·생산과 제조 장비·재료 공급 등 맡는 일이 다릅니다.",
        ],
        "exampleFacts": [
            "스마트폰으로 사진을 찍을 때 사진을 처리하거나 저장하는 칩에도 반도체가 쓰입니다.",
        ],
        "aliases": ["반도체", "ai 반도체", "ai반도체", "시스템반도체", "시스템 반도체", "비메모리", "칩"],
        "relatedThemeId": "semiconductor",
        "proposalText": "반도체 관련 상장기업도 살펴볼까요?",
        "effectiveExploreMessage": "반도체 관련 대표 기업 알려줘",
        "definition": (
            "반도체는 조건에 따라 전기가 흐르는 정도를 조절할 수 있는 물질입니다. "
            "이 성질을 이용해 데이터를 저장하거나 계산하는 칩을 만듭니다.\n"
            "• 주요 구분: 데이터를 기억·저장하는 메모리 반도체(D램·낸드플래시·HBM)와 연산·제어를 처리하는 시스템 반도체(CPU·GPU·NPU)로 나뉩니다.\n"
            "• 산업 구조: 칩을 설계하는 팹리스, 위탁 생산하는 파운드리, 조립·검사(후공정 패키징) 및 소재·장비 기업이 분업화된 생태계를 이룹니다.\n\n"
            "반도체 관련 상장기업도 살펴볼까요?"
        ),
        "detail": (
            "반도체 산업은 미세 공정 기술과 AI 데이터센터 투자 흐름에 따라 역할별 수혜 구조가 달라집니다.\n"
            "• 메모리 영역: AI 학습·추론 서버에 탑재되는 고대역폭 메모리(HBM)와 고용량 서버 D램·엔터프라이즈 SSD가 수익성의 핵심입니다.\n"
            "• 파운드리 및 소부장 영역: 선단 공정 위탁생산 수율과 여러 칩을 고밀도로 연결하는 첨단 패키징·테스트 장비 기술력이 경쟁력을 좌우합니다.\n\n"
            "반도체 관련 상장기업도 살펴볼까요?"
        ),
        "suggestions": [
            {"id": "sug-1", "text": "반도체 관련 대표 기업 알려줘", "intent": "explore"},
            {"id": "sug-2", "text": "HBM이 뭐야?", "intent": "concept"},
            {"id": "sug-3", "text": "메모리와 파운드리 차이가 뭐야?", "intent": "concept"},
        ],
    },
    "hbm": {
        "key": "hbm",
        "title": "HBM(고대역폭 메모리)",
        "beginnerFacts": [
            "HBM(고대역폭 메모리)은 여러 메모리 칩을 쌓아 정보를 빠르게 주고받도록 만든 메모리 반도체의 한 종류입니다.",
            "계산을 맡은 장치에 필요한 정보를 빠르게 공급하는 데 쓰이며, 파일을 오래 보관하는 저장장치와는 역할이 다릅니다.",
        ],
        "exampleFacts": [
            "많은 차가 함께 지나는 넓은 도로처럼, 정보가 동시에 오가는 통로를 넓힌 방식으로 이해할 수 있습니다.",
        ],
        "aliases": ["hbm", "고대역폭메모리", "고대역폭 메모리", "hbm3", "hbm3e", "hbm4"],
        "relatedThemeId": "semiconductor",
        "proposalText": "반도체 관련 상장기업도 살펴볼까요?",
        "effectiveExploreMessage": "반도체 관련 대표 기업 알려줘",
        "definition": (
            "HBM(고대역폭 메모리, High Bandwidth Memory)은 여러 개의 D램 칩을 수직으로 쌓아 올려 데이터 전송 통로(대역폭)를 대폭 넓힌 고성능 메모리 반도체입니다.\n"
            "• 핵심 원리: 칩에 미세한 구멍을 뚫어 위아래를 전극으로 연결하는 TSV(실리콘 관통 전극) 기술을 사용해 일반 D램보다 훨씬 많은 데이터를 동시에 빠르게 주고받습니다.\n"
            "• 주요 활용처: 대규모 연산이 필요한 AI 가속기(GPU 등)와 데이터센터 서버 옆에 탑재되어 데이터 병목 현상을 줄이는 핵심 부품으로 쓰입니다.\n\n"
            "반도체 관련 상장기업도 살펴볼까요?"
        ),
        "detail": (
            "HBM은 세대별(HBM3 → HBM3E → HBM4)로 적층 단수(8단·12단·16단)와 대역폭이 높아지며, 발열 제어와 칩 간 정밀 접합(TC본딩 등 후공정 장비) 기술이 수율을 좌우합니다.\n"
            "• 일반 D램과의 차이: 표준 규격으로 대량 생산하는 범용 D램과 달리, HBM은 고객사 AI 칩 설계에 맞춘 수주형·맞춤형 성격이 강합니다.\n\n"
            "반도체 관련 상장기업도 살펴볼까요?"
        ),
        "suggestions": [
            {"id": "sug-1", "text": "반도체 관련 대표 기업 알려줘", "intent": "explore"},
            {"id": "sug-2", "text": "파운드리가 뭐야?", "intent": "concept"},
            {"id": "sug-3", "text": "메모리와 파운드리 차이가 뭐야?", "intent": "concept"},
        ],
    },
    "foundry": {
        "key": "foundry",
        "title": "파운드리",
        "aliases": ["파운드리", "foundry", "반도체 위탁생산", "위탁생산"],
        "relatedThemeId": "semiconductor",
        "proposalText": "반도체 관련 상장기업도 살펴볼까요?",
        "effectiveExploreMessage": "반도체 관련 대표 기업 알려줘",
        "definition": (
            "파운드리(Foundry)는 반도체 설계 전문 기업(팹리스)으로부터 설계도를 받아 칩을 대신 위탁 생산해 주는 반도체 제조 사업입니다.\n"
            "• 핵심 역할: 수십조 원이 드는 첨단 반도체 공장(Fab)을 직접 짓기 어려운 설계 기업들을 대신해 웨이퍼 가공과 미세 공정을 수행합니다.\n"
            "• 경쟁력 요소: 나노(nm) 단위의 미세 공정 구현 능력, 안정적인 수율(정상 칩 비율), 첨단 패키징 기술이 핵심 경쟁력입니다.\n\n"
            "반도체 관련 상장기업도 살펴볼까요?"
        ),
        "detail": (
            "파운드리 산업은 설계(팹리스)와 제조(파운드리)의 분업 구조 속에서 성장했으며, 고성능 AI 칩 수요 확대로 선단 공정과 첨단 패키징 일괄 생산 역량이 더욱 중요해지고 있습니다.\n\n"
            "반도체 관련 상장기업도 살펴볼까요?"
        ),
        "suggestions": [
            {"id": "sug-1", "text": "반도체 관련 대표 기업 알려줘", "intent": "explore"},
            {"id": "sug-2", "text": "메모리와 파운드리 차이가 뭐야?", "intent": "concept"},
            {"id": "sug-3", "text": "HBM이 뭐야?", "intent": "concept"},
        ],
    },
    "memory": {
        "key": "memory",
        "title": "메모리 반도체",
        "beginnerFacts": [
            "메모리 반도체는 전자제품에서 정보를 기억하고 저장하는 부품입니다.",
            "작업용 메모리는 앱을 사용하는 동안 필요한 정보를 잠시 보관하며, 전원이 꺼지면 그 정보가 사라집니다.",
            "저장용 메모리는 사진이나 파일을 보관하며, 전원이 꺼져도 정보를 유지합니다.",
        ],
        "exampleFacts": [
            "앱을 실행하는 동안 필요한 정보를 잠시 두는 공간과, 앱을 꺼도 사진이 남아 있는 저장 공간을 구분할 수 있습니다.",
        ],
        "aliases": ["메모리 반도체", "메모리반도체", "메모리", "d램", "dram", "낸드", "낸드플래시", "nand"],
        "relatedThemeId": "semiconductor",
        "proposalText": "반도체 관련 상장기업도 살펴볼까요?",
        "effectiveExploreMessage": "반도체 관련 대표 기업 알려줘",
        "definition": (
            "메모리 반도체는 컴퓨터·스마트폰·서버에서 데이터를 일시적 또는 영구적으로 저장하는 역할을 하는 반도체입니다.\n"
            "• 주요 종류: 전원이 꺼지면 데이터가 사라지지만 처리 속도가 빠른 D램(DRAM)과, 전원이 꺼져도 데이터가 보존되는 낸드플래시(NAND)가 대표적입니다.\n"
            "• 최근 특징: AI 서버 확대로 고대역폭 메모리(HBM)와 고용량 서버용 D램·기업용 SSD 등 고부가 메모리의 비중이 커지고 있습니다.\n\n"
            "반도체 관련 상장기업도 살펴볼까요?"
        ),
        "detail": (
            "메모리 반도체는 연산 장치(CPU·GPU)가 즉시 처리할 데이터를 올려두는 D램과 대규모 데이터를 보관하는 낸드플래시로 역할이 나뉩니다.\n\n"
            "반도체 관련 상장기업도 살펴볼까요?"
        ),
        "suggestions": [
            {"id": "sug-1", "text": "반도체 관련 대표 기업 알려줘", "intent": "explore"},
            {"id": "sug-2", "text": "HBM이 뭐야?", "intent": "concept"},
            {"id": "sug-3", "text": "메모리와 파운드리 차이가 뭐야?", "intent": "concept"},
        ],
    },
    "secondary-battery": {
        "key": "secondary-battery",
        "title": "2차전지",
        "beginnerFacts": [
            "2차전지(이차전지)는 충전해서 여러 번 다시 쓸 수 있는 배터리입니다.",
            "충전할 때 에너지를 저장하고 사용할 때 전기를 공급하며, 한 번 쓰고 버리는 일회용 전지와 구분됩니다.",
        ],
        "exampleFacts": [
            "스마트폰이나 전기차를 충전한 뒤 사용하는 것이 일상적인 예입니다.",
        ],
        "aliases": ["2차전지", "이차전지", "배터리", "리튬이온배터리", "리튬이온 배터리"],
        "relatedThemeId": "secondary-battery",
        "proposalText": "2차전지 관련 상장기업도 살펴볼까요?",
        "effectiveExploreMessage": "2차전지 관련 대표 기업 알려줘",
        "definition": (
            "2차전지(이차전지)는 한 번 쓰고 버리는 1차전지와 달리 외부 전원을 통해 충전과 방전을 반복하며 여러 번 사용할 수 있는 배터리입니다.\n"
            "• 4대 핵심 소재: 배터리 용량과 전압을 결정하는 양극재, 리튬 이온을 저장하는 음극재, 이온의 이동 통로인 전해액, 양극과 음극의 직접 접촉을 막는 분리막으로 구성됩니다.\n"
            "• 주요 활용처: 전기차(EV), 에너지저장장치(ESS), 전동공구 및 모바일 기기 등의 핵심 동력원으로 쓰입니다.\n\n"
            "2차전지 관련 상장기업도 살펴볼까요?"
        ),
        "detail": (
            "2차전지 산업은 원료·전구체 → 4대 소재(양극재·음극재·전해액·분리막) → 배터리 셀(원통형·각형·파우치형) 제조 → 팩·모듈 및 리사이클링으로 밸류체인이 구성됩니다.\n"
            "• 기술 구분: 주행거리가 긴 삼원계(NCM·NCA) 배터리와 가격 경쟁력·안전성이 강점인 리튬인산철(LFP) 배터리, 차세대 전고체 배터리 등으로 구분됩니다.\n\n"
            "2차전지 관련 상장기업도 살펴볼까요?"
        ),
        "suggestions": [
            {"id": "sug-1", "text": "2차전지 관련 대표 기업 알려줘", "intent": "explore"},
            {"id": "sug-2", "text": "ESS가 뭐야?", "intent": "concept"},
            {"id": "sug-3", "text": "양극재가 뭐야?", "intent": "concept"},
        ],
    },
    "ess": {
        "key": "ess",
        "title": "ESS(에너지저장장치)",
        "aliases": ["ess", "에너지저장장치", "에너지 저장 장치", "전력저장장치"],
        "relatedThemeId": "secondary-battery",
        "proposalText": "2차전지 관련 상장기업도 살펴볼까요?",
        "effectiveExploreMessage": "2차전지 관련 대표 기업 알려줘",
        "definition": (
            "ESS(에너지저장장치, Energy Storage System)는 발전소나 태양광·풍력 등 재생에너지로 생산한 전기를 대용량 배터리에 저장했다가 전력이 필요한 시점에 공급하는 시스템입니다.\n"
            "• 핵심 역할: 날씨와 시간대에 따라 발전량이 달라지는 신재생에너지의 변동성을 보완하고, AI 데이터센터와 전력망의 피크 부하를 안정화합니다.\n"
            "• 주요 구성: 배터리 셀·랙, 전력변환장치(PCS), 배터리관리시스템(BMS), 에너지관리시스템(EMS)이 결합되어 작동합니다.\n\n"
            "2차전지 관련 상장기업도 살펴볼까요?"
        ),
        "detail": (
            "ESS는 전력망 주파수 조정 및 피크 저감용, 재생에너지 발전소 연계용, 데이터센터·산업시설 비상전원용으로 수요가 확대되고 있습니다.\n\n"
            "2차전지 관련 상장기업도 살펴볼까요?"
        ),
        "suggestions": [
            {"id": "sug-1", "text": "2차전지 관련 대표 기업 알려줘", "intent": "explore"},
            {"id": "sug-2", "text": "2차전지가 뭐야?", "intent": "concept"},
            {"id": "sug-3", "text": "전력 인프라가 뭐야?", "intent": "concept"},
        ],
    },
    "cathode": {
        "key": "cathode",
        "title": "양극재",
        "aliases": ["양극재", "음극재", "양극활물질", "음극활물질"],
        "relatedThemeId": "secondary-battery",
        "proposalText": "2차전지 관련 상장기업도 살펴볼까요?",
        "effectiveExploreMessage": "2차전지 관련 대표 기업 알려줘",
        "definition": (
            "양극재는 리튬이온 배터리의 용량과 출력(전압)을 결정하는 핵심 소재로, 배터리 셀 원가에서 가장 큰 비중을 차지합니다.\n"
            "• 핵심 원리: 리튬에 니켈·코발트·망간·알루미늄 등을 배합해 제조하며, 니켈 함량이 높을수록 에너지 밀도(전기차 주행거리)가 향상됩니다.\n"
            "• 음극재와의 역할 구분: 충전할 때 양극재에서 나온 리튬 이온이 음극재(흑연·실리콘 등)로 이동해 저장되고, 방전할 때 다시 양극으로 돌아가며 전류를 발생시킵니다.\n\n"
            "2차전지 관련 상장기업도 살펴볼까요?"
        ),
        "detail": (
            "양극재는 전구체(니켈·코발트·망간 화합물)에 리튬을 결합해 소성(열처리) 공정으로 생산하며, 리튬·니켈 등 광물 시세와 전기차·ESS향 출하량이 실적의 주요 변수입니다.\n\n"
            "2차전지 관련 상장기업도 살펴볼까요?"
        ),
        "suggestions": [
            {"id": "sug-1", "text": "2차전지 관련 대표 기업 알려줘", "intent": "explore"},
            {"id": "sug-2", "text": "전고체 배터리가 뭐야?", "intent": "concept"},
            {"id": "sug-3", "text": "2차전지가 뭐야?", "intent": "concept"},
        ],
    },
    "solid-state-battery": {
        "key": "solid-state-battery",
        "title": "전고체 배터리",
        "aliases": ["전고체", "전고체 배터리", "전고체배터리", "전고체 전지"],
        "relatedThemeId": "secondary-battery",
        "proposalText": "2차전지 관련 상장기업도 살펴볼까요?",
        "effectiveExploreMessage": "2차전지 관련 대표 기업 알려줘",
        "definition": (
            "전고체 배터리는 기존 리튬이온 배터리의 액체 전해질을 고체 전해질로 대체해 화재 위험을 줄이고 에너지 밀도를 높인 차세대 배터리입니다.\n"
            "• 핵심 장점: 가연성 액체 전해질을 쓰지 않아 누액이나 열폭주 위험이 낮고, 배터리 부피를 줄여 더 긴 주행거리를 구현할 수 있습니다.\n"
            "• 상용화 과제: 고체 전해질(황화물계·산화물계 등) 소재 원가 절감과 입자 간 계면 저항 해소, 대량 양산 공정 확보가 핵심 과제입니다.\n\n"
            "2차전지 관련 상장기업도 살펴볼까요?"
        ),
        "detail": (
            "전고체 배터리는 고체 전해질이 이온 전달 통로와 분리막 역할을 동시에 수행하며, 현재 글로벌 배터리 셀·소재 기업들이 파일럿 라인 검증을 진행하고 있습니다.\n\n"
            "2차전지 관련 상장기업도 살펴볼까요?"
        ),
        "suggestions": [
            {"id": "sug-1", "text": "2차전지 관련 대표 기업 알려줘", "intent": "explore"},
            {"id": "sug-2", "text": "양극재가 뭐야?", "intent": "concept"},
            {"id": "sug-3", "text": "2차전지가 뭐야?", "intent": "concept"},
        ],
    },
    "robotics": {
        "key": "robotics",
        "title": "로봇·스마트팩토리",
        "aliases": ["로봇", "로보틱스", "협동로봇", "산업용 로봇", "산업용로봇", "스마트팩토리", "감속기", "액추에이터"],
        "relatedThemeId": "robotics",
        "proposalText": "로봇 관련 상장기업도 살펴볼까요?",
        "effectiveExploreMessage": "로봇 관련 대표 기업 알려줘",
        "definition": (
            "로봇(Robotics)은 센서로 주변 환경을 인식하고 제어기와 구동 장치(액추에이터·감속기)를 통해 작업이나 이동을 수행하는 자동화 기계 시스템입니다.\n"
            "• 주요 분류: 제조 라인의 조립·용접을 맡는 산업용 로봇, 사람과 같은 공간에서 안전하게 협업하는 협동로봇, 물류창고 자율주행 로봇(AMR), 인간 형태의 휴머노이드로 나뉩니다.\n"
            "• 핵심 부품: 로봇 원가와 정밀도를 좌우하는 정밀 감속기, 서보모터, 구동기(액추에이터) 및 제어 소프트웨어가 핵심 밸류체인을 구성합니다.\n\n"
            "로봇 관련 상장기업도 살펴볼까요?"
        ),
        "detail": (
            "로봇 산업은 제조 현장의 자동화(스마트팩토리) 수요와 AI 시각·제어 기술 결합을 통해 단순 반복 공정에서 물류·서비스·휴머노이드 영역으로 확장되고 있습니다.\n\n"
            "로봇 관련 상장기업도 살펴볼까요?"
        ),
        "suggestions": [
            {"id": "sug-1", "text": "로봇 관련 대표 기업 알려줘", "intent": "explore"},
            {"id": "sug-2", "text": "휴머노이드가 뭐야?", "intent": "concept"},
            {"id": "sug-3", "text": "반도체가 뭐야?", "intent": "concept"},
        ],
    },
    "humanoid": {
        "key": "humanoid",
        "title": "휴머노이드 로봇",
        "aliases": ["휴머노이드", "휴머노이드 로봇", "인간형 로봇", "이족보행 로봇"],
        "relatedThemeId": "robotics",
        "proposalText": "로봇 관련 상장기업도 살펴볼까요?",
        "effectiveExploreMessage": "로봇 관련 대표 기업 알려줘",
        "definition": (
            "휴머노이드(Humanoid)는 사람의 신체 구조(머리·몸통·양팔·두 다리)를 본떠 사람처럼 걷고 사물을 조작할 수 있도록 설계된 인간형 로봇입니다.\n"
            "• 핵심 특징: 기존 공장이나 물류 설비를 크게 바꾸지 않고도 사람이 일하던 작업 공간에 투입할 수 있는 범용성이 강점입니다.\n"
            "• 핵심 기술: 시각·언어·행동을 결합한 AI 제어 모델과 관절 역할을 하는 고정밀 액추에이터·감속기·힘/토크 센서 기술이 필수적입니다.\n\n"
            "로봇 관련 상장기업도 살펴볼까요?"
        ),
        "detail": (
            "휴머노이드 로봇은 손가락과 팔다리의 다자유도 관절을 정밀하게 움직여야 하므로 로봇 한 대당 다수의 소형 정밀 감속기와 구동기(액추에이터)가 탑재됩니다.\n\n"
            "로봇 관련 상장기업도 살펴볼까요?"
        ),
        "suggestions": [
            {"id": "sug-1", "text": "로봇 관련 대표 기업 알려줘", "intent": "explore"},
            {"id": "sug-2", "text": "로봇이 뭐야?", "intent": "concept"},
            {"id": "sug-3", "text": "반도체가 뭐야?", "intent": "concept"},
        ],
    },
    "power-infra": {
        "key": "power-infra",
        "title": "전력 인프라",
        "aliases": ["전력 인프라", "전력인프라", "전력설비", "전력 설비", "전력망", "송배전", "그리드", "차단기"],
        "relatedThemeId": "power-infra",
        "proposalText": "전력 인프라 관련 상장기업도 살펴볼까요?",
        "effectiveExploreMessage": "전력설비 관련 대표 기업 알려줘",
        "definition": (
            "전력 인프라(전력설비)는 발전소에서 생산한 전기를 가정·공장·데이터센터 등 수요처까지 안전하게 보내기 위한 송전·변전·배전 설비와 전력망 체계를 뜻합니다.\n"
            "• 주요 설비: 전압을 높이거나 낮추는 초고압·배전 변압기, 이상 전류를 차단하는 차단기(GIS), 전력을 전달하는 초고압·해저 케이블 등으로 구성됩니다.\n"
            "• 수요 배경: 노후 전력망 교체 주기와 신재생에너지 발전소 연결, 대규모 전력을 소모하는 AI 데이터센터 증설이 맞물려 설비 수요가 증가하고 있습니다.\n\n"
            "전력 인프라 관련 상장기업도 살펴볼까요?"
        ),
        "detail": (
            "전력 인프라는 발전소에서 변전소로 전기를 보내는 송전망과 최종 수용가로 나누어 공급하는 배전망으로 구성되며, 수주잔고와 납기(리드타임)가 실적 가시성을 결정합니다.\n\n"
            "전력 인프라 관련 상장기업도 살펴볼까요?"
        ),
        "suggestions": [
            {"id": "sug-1", "text": "전력설비 관련 대표 기업 알려줘", "intent": "explore"},
            {"id": "sug-2", "text": "변압기가 뭐야?", "intent": "concept"},
            {"id": "sug-3", "text": "ESS가 뭐야?", "intent": "concept"},
        ],
    },
    "transformer": {
        "key": "transformer",
        "title": "변압기",
        "aliases": ["변압기", "초고압변압기", "초고압 변압기", "배전변압기"],
        "relatedThemeId": "power-infra",
        "proposalText": "전력 인프라 관련 상장기업도 살펴볼까요?",
        "effectiveExploreMessage": "전력설비 관련 대표 기업 알려줘",
        "definition": (
            "변압기(Transformer)는 전자기 유도 현상을 이용해 교류 전력의 전압을 사용 목적에 맞게 높이거나 낮춰주는 핵심 전력기기입니다.\n"
            "• 주요 역할: 발전소에서 만든 전기를 멀리 보낼 때는 손실을 줄이기 위해 초고압으로 전압을 높이고(승압), 공장·데이터센터·가정 근처에서는 안전한 전압으로 낮춥니다(강압).\n"
            "• 산업 특징: 초고압 변압기는 고도의 절연·설계 기술과 숙련 인력이 필요해 진입장벽이 높고 제작·납품 기간이 긴 수주 제품입니다.\n\n"
            "전력 인프라 관련 상장기업도 살펴볼까요?"
        ),
        "detail": (
            "변압기는 장거리 송전망에 쓰이는 초고압 변압기와 데이터센터·신재생 발전단지·공장 인입부에 쓰이는 배전·특수 변압기로 구분됩니다.\n\n"
            "전력 인프라 관련 상장기업도 살펴볼까요?"
        ),
        "suggestions": [
            {"id": "sug-1", "text": "전력설비 관련 대표 기업 알려줘", "intent": "explore"},
            {"id": "sug-2", "text": "전력 인프라가 뭐야?", "intent": "concept"},
            {"id": "sug-3", "text": "ESS가 뭐야?", "intent": "concept"},
        ],
    },
    "per": {
        "key": "per",
        "title": "PER(주가수익비율)",
        "standardFacts": [
            "PER(주가수익비율)은 주가를 한 주당 순이익(EPS)으로 나눈 값입니다. 순이익에 비해 주식이 어느 수준의 가격에 거래되는지 보여줍니다.",
            "보통 같은 업종의 기업이나 그 기업의 과거 수치와 비교합니다. 높게 나온 이유가 앞으로 이익이 늘 것이라는 기대인지, 최근 이익이 줄어든 영향인지 살펴봐야 합니다.",
            "낮은 PER만 보고 싸다고 판단하기는 어렵습니다. 이익이 일시적이거나 회사가 적자라면, 먼저 이익이 얼마나 꾸준한지 확인하는 편이 좋습니다.",
        ],
        "beginnerFacts": [
            "PER(주가수익비율)은 주가가 한 주당 순이익의 몇 배인지를 나타내는 지표입니다.",
            "비슷한 사업을 하는 두 회사의 주식 가격을, 각 회사가 버는 돈과 함께 놓고 비교할 때 씁니다.",
            "주가가 그대로여도 회사가 버는 돈이 줄면 PER은 올라갑니다. 이익이 앞으로도 유지될지 함께 확인해야 합니다.",
            "PER이 낮다는 이유만으로 주식이 싸다고 판단하기는 어렵습니다.",
        ],
        "exampleFacts": [
            "회사를 사는 가격을 그 회사가 벌어들이는 이익과 나란히 놓고 보는 관점입니다.",
        ],
        "aliases": ["per", "주가수익비율"],
        "relatedThemeId": None,
        "definition": (
            "PER(주가수익비율)은 현재 주가를 1주당 순이익(EPS)으로 나눈 수익가치 평가 지표입니다.\n"
            "• 산출 공식: PER(배) = 현재 주가 ÷ 주당순이익(EPS) = 시가총액 ÷ 당기순이익\n"
            "• 해석 기준: 기업이 연간 벌어들이는 순이익 대비 시가총액이 몇 배에 거래되는지 보여주며, 성장 기대감이 높은 업종일수록 상대적으로 높은 PER에 거래됩니다.\n"
            "• 해석 시 유의점: PER이 낮다고 무조건 저평가이거나 높다고 무조건 고평가인 것은 아닙니다. 경기 저점이나 일시적 비용 반영으로 분모인 순이익(EPS)이 급감한 해에는 PER이 수백~수천 배로 왜곡될 수 있으므로, 반드시 동종 업종 평균 및 영업이익·PBR 추이를 함께 비교해야 합니다."
        ),
        "detail": (
            "PER은 확정 실적 기준 PER과 향후 12개월 예상 순이익을 반영한 추정 PER(선행 PER)로 나누어 살펴봅니다. 주당순이익이 0 이하이면 PER은 일반적인 양의 주가 배수로 비교하기 어렵습니다. 이때는 본업의 손익 흐름과 흑자 전환 여부를 먼저 점검합니다."
        ),
        "suggestions": [
            {"id": "sug-1", "text": "PER과 PBR 차이가 뭐야?", "intent": "concept"},
            {"id": "sug-2", "text": "ROE가 뭐야?", "intent": "concept"},
            {"id": "sug-3", "text": "PER이 낮으면 무조건 싼 주식이야?", "intent": "concept"},
        ],
    },
    "pbr": {
        "key": "pbr",
        "title": "PBR(주가순자산비율)",
        "standardFacts": [
            "PBR(주가순자산비율)은 주가를 한 주당 장부상 순자산으로 나눈 값입니다. 회사의 자산에서 부채를 빼고 남은 몫에 비해 주식이 얼마에 거래되는지를 봅니다.",
            "PBR이 1배보다 낮으면 주가가 장부상 순자산보다 낮습니다. 자산의 실제 가치와 그 자산으로 회사가 얼마나 이익을 내는지까지 확인해야 가격 차이의 의미를 판단할 수 있습니다.",
        ],
        "beginnerFacts": [
            "PBR(주가순자산비율)은 주가를 한 주당 장부상 순자산과 비교한 배수입니다.",
            "순자산은 회사가 가진 자산에서 갚아야 할 빚을 뺀 금액으로 이해할 수 있습니다.",
            "회사가 가진 장부상 재산과 주식 가격을 비교하는 관점이며, 장부 금액이 실제 처분 가격을 보장하지는 않습니다.",
        ],
        "exampleFacts": [
            "이익에 비해 주식 가격이 어떤지를 보는 PER과 달리, PBR은 장부상 재산과 주식 가격을 나란히 놓고 봅니다.",
        ],
        "aliases": ["pbr", "주가순자산비율"],
        "relatedThemeId": None,
        "definition": (
            "PBR(주가순자산비율)은 현재 주가를 1주당 순자산(BPS, 장부가치)으로 나눈 가치평가 지표입니다.\n"
            "• 산출 공식: PBR(배) = 현재 주가 ÷ 주당순자산(BPS) = 시가총액 ÷ 자본총계\n"
            "• 해석 기준: PBR이 1배 미만이면 주가가 장부상 순자산보다 낮게 거래되는 상태이며, 자본효율성(ROE)이 높은 성장 기업은 1배 이상의 프리미엄을 적용받습니다.\n"
            "• 주의할 점: 업종별 자본 집약도에 따라 적정 PBR 수준이 다르므로 동종 업계 평균 및 ROE 추이와 함께 비교해야 합니다."
        ),
        "detail": (
            "PBR은 기업의 재무적 하방 지지력을 가늠할 때 자주 쓰이며, 자기자본이익률(ROE = PBR ÷ PER)과 연결해 자본 효율성 대비 주가 수준을 판단합니다."
        ),
        "suggestions": [
            {"id": "sug-1", "text": "PER과 PBR 차이가 뭐야?", "intent": "concept"},
            {"id": "sug-2", "text": "BPS가 뭐야?", "intent": "concept"},
            {"id": "sug-3", "text": "ROE가 뭐야?", "intent": "concept"},
        ],
    },
    "roe": {
        "key": "roe",
        "title": "ROE(자기자본이익률)",
        "standardFacts": [
            "ROE(자기자본이익률)는 회사가 주주의 자본을 써서 얼마만큼 순이익을 냈는지 보여줍니다. 한 기간의 순이익을 그 기간의 평균 자기자본으로 나눕니다.",
            "비슷한 사업을 하는 기업들의 자본 효율을 비교할 때 씁니다. 큰 차입으로 자기자본 비중이 낮거나 일시적인 이익이 생겨도 ROE가 높게 보일 수 있어 부채와 본업의 이익을 함께 확인합니다.",
        ],
        "beginnerFacts": [
            "ROE(자기자본이익률)는 회사가 주주 자본을 활용해 얼마나 순이익을 냈는지 보여주는 비율입니다.",
            "같은 자본으로 더 많은 이익을 내는지 보는 데 쓰지만, 빚이나 일회성 이익의 영향도 함께 살펴야 합니다.",
        ],
        "exampleFacts": [
            "가게에 들어간 자기 돈과 그 돈으로 번 이익을 비교하는 관점으로 이해할 수 있습니다.",
        ],
        "aliases": ["roe", "자기자본이익률"],
        "relatedThemeId": None,
        "definition": (
            "ROE(자기자본이익률)는 기업이 자기자본을 활용해 1년간 얼마만큼의 당기순이익을 벌어들였는지 나타내는 대표 수익성 지표입니다.\n"
            "• 산출 공식: ROE(%) = (당기순이익 ÷ 평균 자기자본) × 100\n"
            "• 해석 기준: ROE가 높을수록 주주 자본을 효율적으로 운용해 이익을 내고 있음을 뜻하며, PBR과 PER을 연결하는 핵심 지표입니다.\n"
            "• 주의할 점: 차입금(부채)을 과도하게 늘려도 자기자본 비중이 작아져 ROE가 높아질 수 있으므로 부채비율과 영업이익률을 함께 점검해야 합니다."
        ),
        "detail": (
            "ROE는 순이익률(수익성), 총자산회전율(활동성), 재무레버리지(차입 비중)의 세 요소로 분해해 볼 수 있어, 본업 영업이익률 개선에 따른 ROE 상승인지 확인하는 것이 중요합니다."
        ),
        "suggestions": [
            {"id": "sug-1", "text": "PER과 PBR 차이가 뭐야?", "intent": "concept"},
            {"id": "sug-2", "text": "부채비율이 뭐야?", "intent": "concept"},
            {"id": "sug-3", "text": "영업이익률이 뭐야?", "intent": "concept"},
        ],
    },
    "eps": {
        "key": "eps",
        "title": "EPS(주당순이익)",
        "aliases": ["eps", "주당순이익"],
        "relatedThemeId": None,
        "definition": (
            "EPS(주당순이익, Earnings Per Share)는 기업이 일정 기간 벌어들인 당기순이익을 유통 주식수로 나눈 값으로, 주식 1주가 창출한 순이익 규모를 나타냅니다.\n"
            "• 산출 공식: EPS(원) = 당기순이익 ÷ 발행주식수\n"
            "• 해석 기준: EPS가 꾸준히 증가하면 기업의 주당 이익 창출력이 높아지고 있음을 의미하며, 주가수익비율(PER = 주가 ÷ EPS)을 계산하는 기초 지표로 활용됩니다.\n"
            "• 주의할 점: 일회성 처분이익이나 평가손실로 당기순이익이 일시 변동할 수 있으므로 영업이익 추이를 함께 확인해야 합니다."
        ),
        "detail": (
            "EPS는 지배주주순이익을 기준으로 산출하는 경우가 많으며, 유상증자나 전환사채 전환 등으로 발행주식수가 늘어나면 순이익이 같아도 EPS가 희석될 수 있습니다."
        ),
        "suggestions": [
            {"id": "sug-1", "text": "PER이 뭐야?", "intent": "concept"},
            {"id": "sug-2", "text": "BPS가 뭐야?", "intent": "concept"},
            {"id": "sug-3", "text": "PER과 PBR 차이가 뭐야?", "intent": "concept"},
        ],
    },
    "bps": {
        "key": "bps",
        "title": "BPS(주당순자산가치)",
        "aliases": ["bps", "주당순자산", "주당순자산가치"],
        "relatedThemeId": None,
        "definition": (
            "BPS(주당순자산가치, Book-value Per Share)는 기업의 총자산에서 총부채를 차감한 순자산(자본총계)을 발행주식수로 나눈 값입니다.\n"
            "• 산출 공식: BPS(원) = 순자산(자본총계) ÷ 발행주식수\n"
            "• 해석 기준: 기업이 활동을 중단하고 자산을 주주에게 배분할 때 1주당 돌아가는 장부상 가치를 뜻하며, 주가순자산비율(PBR = 주가 ÷ BPS) 산출의 기준이 됩니다.\n"
            "• 주의할 점: 무형자산 비중이나 자산 재평가 여부에 따라 실제 청산가치와 차이가 날 수 있으므로 ROE(자기자본이익률)와 함께 살펴보아야 합니다."
        ),
        "detail": (
            "기업이 매년 흑자를 내어 이익잉여금이 쌓이면 자본총계가 늘어나면서 BPS도 점진적으로 상승합니다."
        ),
        "suggestions": [
            {"id": "sug-1", "text": "PBR이 뭐야?", "intent": "concept"},
            {"id": "sug-2", "text": "EPS가 뭐야?", "intent": "concept"},
            {"id": "sug-3", "text": "ROE가 뭐야?", "intent": "concept"},
        ],
    },
    "debt-ratio": {
        "key": "debt-ratio",
        "title": "부채비율",
        "aliases": ["부채비율"],
        "relatedThemeId": None,
        "definition": (
            "부채비율은 기업의 자기자본(자본총계) 대비 타인자본(부채총계)의 비율을 나타내는 재무안정성 지표입니다.\n"
            "• 산출 공식: 부채비율(%) = (부채총계 ÷ 자본총계) × 100\n"
            "• 해석 기준: 통상 100% 이하를 안정적인 수준으로 보지만, 대규모 설비투자가 진행되는 제조·인프라 업종은 업종 평균 및 이자보상배율(영업이익 ÷ 이자비용)을 함께 확인해야 합니다."
        ),
        "detail": (
            "수주 산업에서는 선수금(계약부채)이 부채총계에 포함되어 부채비율이 높아 보일 수 있으므로, 실제 이자가 발생하는 차입금 비중과 영업현금흐름을 함께 살피는 것이 중요합니다."
        ),
        "suggestions": [
            {"id": "sug-1", "text": "영업이익률이 뭐야?", "intent": "concept"},
            {"id": "sug-2", "text": "ROE가 뭐야?", "intent": "concept"},
            {"id": "sug-3", "text": "PER과 PBR 차이가 뭐야?", "intent": "concept"},
        ],
    },
    "operating-margin": {
        "key": "operating-margin",
        "title": "영업이익률",
        "aliases": ["영업이익률"],
        "relatedThemeId": None,
        "definition": (
            "영업이익률은 매출액 대비 본업에서 남긴 영업이익의 비중을 나타내는 핵심 수익성 지표입니다.\n"
            "• 산출 공식: 영업이익률(%) = (영업이익 ÷ 매출액) × 100\n"
            "• 해석 기준: 매출 외형이 커질 때 고정비 부담이 완화되며 영업이익률이 상승하는지(영업레버리지 효과) 확인하는 데 활용됩니다."
        ),
        "detail": (
            "영업이익률은 원가율과 판매관리비 비중의 영향을 받으며, 고부가가치 제품 비중이 늘어날 때 매출 증가율보다 영업이익 증가율이 더 크게 나타납니다."
        ),
        "suggestions": [
            {"id": "sug-1", "text": "ROE가 뭐야?", "intent": "concept"},
            {"id": "sug-2", "text": "부채비율이 뭐야?", "intent": "concept"},
            {"id": "sug-3", "text": "PER과 PBR 차이가 뭐야?", "intent": "concept"},
        ],
    },
}


CONCEPT_COMPARISONS: Dict[Tuple[str, str], Dict[str, Any]] = {
    ("hbm", "memory"): {
        "key": "compare:hbm:memory",
        "title": "HBM과 일반 메모리의 차이",
        "definition": (
            "HBM은 일반 메모리와 별개의 종류가 아니라, 데이터를 빠르게 주고받도록 만든 메모리 반도체의 한 종류입니다.\n"
            "• 일반 D램: 컴퓨터나 스마트폰에서 작업 중인 정보를 잠시 보관하는 데 널리 쓰입니다.\n"
            "• HBM: 여러 D램 칩을 쌓고 많은 전송 통로를 연결해, AI 연산 장치가 필요한 데이터를 빠르게 공급합니다.\n"
            "핵심 차이는 한 번에 얼마나 많은 데이터를 주고받을 수 있는지, 즉 대역폭입니다. 사진·파일을 오래 보관하는 낸드플래시와는 역할이 다릅니다."
        ),
        "detail": (
            "HBM도 D램이므로 전원이 꺼지면 저장된 정보가 사라집니다. AI 계산에서는 데이터를 읽어 오는 속도가 중요하기 때문에 "
            "여러 칩을 쌓아 짧고 넓은 전송 경로를 만드는 방식을 사용합니다. 대신 정밀한 연결과 발열 관리가 필요합니다."
        ),
        "suggestions": [
            {"id": "sug-1", "text": "반도체 관련 대표 기업 알려줘", "intent": "explore"},
            {"id": "sug-2", "text": "메모리와 파운드리 차이가 뭐야?", "intent": "concept"},
        ],
    },
    ("secondary-battery", "semiconductor"): {
        "key": "compare:semiconductor:secondary-battery",
        "title": "반도체와 2차전지 차이",
        "definition": (
            "반도체는 정보를 처리하거나 저장하는 전자 부품에 쓰이고, 2차전지는 충전한 전기 에너지를 저장하고 공급하는 동력원에 쓰인다는 점이 핵심 차이입니다.\n"
            "• 반도체(정보 처리·저장): 전류의 흐름을 제어해 AI 서버·스마트폰·컴퓨터에서 데이터를 연산(시스템 반도체)하거나 기억(메모리 반도체·HBM)하는 칩입니다.\n"
            "• 2차전지(에너지 저장·공급): 양극재·음극재·전해액·분리막을 통해 리튬 이온이 이동하며 충·방전을 반복하는 배터리로, 전기차(EV)와 에너지저장장치(ESS)에 탑재됩니다.\n"
            "• 산업 비교 관점: 두 산업 모두 대규모 설비투자와 소재·부품·장비 공급망이 중요하지만, 반도체는 IT·AI 연산 수요와 미세 공정 수율이, 2차전지는 전기차·전력망 보급률과 광물 원가·에너지 밀도가 핵심 변수입니다."
        ),
        "detail": (
            "반도체 밸류체인은 팹리스(설계)·파운드리(위탁생산)·메모리·후공정 장비로 구성되는 반면, 2차전지 밸류체인은 광물·전구체·4대 소재(양극재 등)·배터리 셀·팩 제조로 구성됩니다."
        ),
        "suggestions": [
            {"id": "sug-1", "text": "반도체 관련 대표 기업 알려줘", "intent": "explore"},
            {"id": "sug-2", "text": "2차전지 관련 대표 기업 알려줘", "intent": "explore"},
            {"id": "sug-3", "text": "HBM이 뭐야?", "intent": "concept"},
        ],
    },
    ("foundry", "memory"): {
        "key": "compare:foundry:memory",
        "title": "메모리와 파운드리 차이",
        "definition": (
            "메모리 반도체는 데이터를 저장하는 칩을 설계·생산해 판매하는 사업이고, 파운드리는 외부 설계 기업(팹리스)이 설계한 비메모리·시스템 칩을 주문받아 위탁 생산하는 사업입니다.\n"
            "• 메모리 반도체(저장 중심): D램·낸드플래시·HBM처럼 데이터를 기억하는 칩을 생산하며, 미세 공정과 양산 원가·대역폭 기술이 핵심입니다.\n"
            "• 파운드리(위탁 제조 중심): CPU·GPU·AI 가속기 등 고객사가 설계한 맞춤형 칩을 웨이퍼에 구현해 주는 제조 서비스로, 선단 공정 수율과 고객사 수주가 핵심입니다."
        ),
        "detail": (
            "메모리는 표준 제품 비중이 높아 IT·서버 투자 주기에 민감하게 반응하며, 파운드리는 고객사와의 장기 수주 계약과 공정 미세화 로드맵이 실적을 좌우합니다."
        ),
        "suggestions": [
            {"id": "sug-1", "text": "반도체 관련 대표 기업 알려줘", "intent": "explore"},
            {"id": "sug-2", "text": "HBM이 뭐야?", "intent": "concept"},
            {"id": "sug-3", "text": "반도체가 뭐야?", "intent": "concept"},
        ],
    },
    ("pbr", "per"): {
        "key": "compare:per:pbr",
        "title": "PER과 PBR 차이",
        "definition": (
            "PER(주가수익비율)과 PBR(주가순자산비율)은 각각 기업의 '이익'과 '순자산(장부가치)'을 기준으로 주가 수준을 본다는 차이가 있습니다.\n"
            "• PER(주가수익비율 = 주가 ÷ 주당순이익 EPS): 기업이 1년간 벌어들이는 순이익 대비 시가총액이 몇 배인지 나타냅니다. 성장 기대감이 높은 업종일수록 높게 형성되며, 일시적 순이익 급감 시 왜곡될 수 있어 영업이익 추이를 함께 봐야 합니다.\n"
            "• PBR(주가순자산비율 = 주가 ÷ 주당순자산 BPS): 기업의 장부상 순자산(자본총계) 대비 주가 수준을 뜻합니다. PBR 1배 미만은 주가가 순자산보다 낮은 상태를 의미합니다.\n"
            "• 함께 보는 법: 자본효율성 지표인 ROE(자기자본이익률)가 높으면서 PER·PBR이 동종 업계 평균 대비 합리적인지 나란히 비교하는 것이 정석입니다."
        ),
        "detail": (
            "이익 변동성이 큰 경기민감주나 적자 기업은 PER만으로 평가하기 어려워 PBR을 함께 참고하며, 안정적인 흑자 성장주는 PER과 ROE를 중심으로 수익가치를 점검합니다."
        ),
        "suggestions": [
            {"id": "sug-1", "text": "ROE가 뭐야?", "intent": "concept"},
            {"id": "sug-2", "text": "EPS가 뭐야?", "intent": "concept"},
            {"id": "sug-3", "text": "삼성전자 현재 주가와 최근 실적 분석해줘", "intent": "analyze"},
        ],
    },
}


def match_glossary_terms(msg_lower: str) -> List[Dict[str, Any]]:
    """Returns matched glossary term entries ordered by first appearance in `msg_lower`, avoiding substring collisions."""
    occurrences: List[Tuple[int, int, Dict[str, Any]]] = []
    for entry in TERM_GLOSSARY.values():
        for alias in entry.get("aliases") or []:
            alias_l = alias.lower()
            start = 0
            while True:
                pos = msg_lower.find(alias_l, start)
                if pos == -1:
                    break
                end = pos + len(alias_l)
                start = pos + 1
                # Short ASCII aliases ('per', 'pbr', 'roe', 'eps', 'bps', 'ess', 'hbm') must not match inside longer Latin words
                if alias_l.isascii() and len(alias_l) <= 4:
                    before_ok = pos == 0 or not (msg_lower[pos - 1].isascii() and msg_lower[pos - 1].isalnum())
                    after_ok = end >= len(msg_lower) or not (msg_lower[end].isascii() and msg_lower[end].isalnum())
                    if not (before_ok and after_ok):
                        continue
                occurrences.append((pos, end, entry))

    filtered: List[Tuple[int, int, Dict[str, Any]]] = []
    for pos, end, entry in occurrences:
        is_sub = any(
            pos2 <= pos and end <= end2 and (end - pos) < (end2 - pos2) and entry2["key"] != entry["key"]
            for pos2, end2, entry2 in occurrences
        )
        if not is_sub:
            filtered.append((pos, end, entry))

    ordered: List[Dict[str, Any]] = []
    seen_keys = set()
    for pos, _end, entry in sorted(filtered, key=lambda x: (x[0], -(x[1] - x[0]))):
        if entry["key"] not in seen_keys:
            seen_keys.add(entry["key"])
            ordered.append(entry)
    return ordered


def is_concept_follow_up(msg: str, current_context: Optional[Dict[str, Any]] = None) -> bool:
    """Recognise presentation requests about the active concept, not a new subject.

    The caller still owns company/topic intent priority. In particular, a newly
    named unknown term must not acquire the previous term's verified grounding.
    """
    context = current_context or {}
    if not context.get("conceptKey") or context.get("intent") not in {"concept", "explore"}:
        return False
    message = (msg or "").strip().lower()
    if match_glossary_terms(message):
        return False
    # A complete new definition question has its own subject, even when it also
    # asks for a simpler explanation (e.g. '양자컴퓨터가 뭐야? 쉽게 설명해줘').
    if re.search(r"[가-힣a-z0-9]+(?:이|가|은|는)\s*(?:뭐야|무엇|뭔가)", message):
        return False
    return bool(re.search(
        r"더\s*자세히|자세히|상세히|구체적으로|더\s*설명|(?:더\s*)?쉽게|쉬운\s*(?:말|표현|예)|"
        r"초보|처음\s*(?:보|배우)|예시|예를\s*들|가상\s*(?:숫자|수치)|방금\s*설명|다시\s*설명",
        message,
    ))


def _concept_payload(entry: Dict[str, Any], *, deep_dive: bool = False,
                     pending: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Keep the verified reference separate from the compatibility answer text."""
    definition = str(entry.get("definition") or "")
    detail = str(entry.get("detail") or "")
    return {
        "conceptKey": entry["key"],
        "title": entry.get("title", ""),
        "isKnownGlossaryTerm": True,
        "isDeepDive": deep_dive,
        "answerText": detail if deep_dive and detail else definition,
        "groundingText": "\n\n".join(part for part in (definition, detail) if part),
        "pendingAction": pending,
        "suggestions": list(entry.get("suggestions") or []),
    }


def _shared_explore_action(terms: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """Only a shared, verified industry permits a comparison's explore proposal."""
    themes = {term.get("relatedThemeId") for term in terms}
    if len(themes) != 1 or not next(iter(themes), None):
        return None
    entry = next((term for term in terms if term.get("effectiveExploreMessage")), None)
    if entry is None:
        return None
    return {
        "type": "explore_theme",
        "themeId": entry["relatedThemeId"],
        "termKey": entry["key"],
        "effectiveMessage": entry["effectiveExploreMessage"],
    }


def resolve_concept_entry(msg: str, current_context: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """
    Resolves a concept question into:
    - `conceptKey`: matched glossary or comparison key (or None if unregistered general term)
    - `isKnownGlossaryTerm`: True if verified in `TERM_GLOSSARY` / `CONCEPT_COMPARISONS`
    - `isDeepDive`: True if the user asked '더 자세히 설명해줘' on the previous concept
    - `answerText`: deterministic verified text when `isKnownGlossaryTerm` is True
    - `pendingAction`: optional explore proposal dict if the term maps to a theme
    - `suggestions`: context-aware follow-up suggestions
    """
    msg_clean = (msg or "").strip()
    msg_lower = msg_clean.lower()
    ctx = current_context or {}

    is_deep_dive = any(
        p in msg_lower for p in ("더 자세히", "자세히", "상세히", "구체적으로", "더 설명")
    )
    matched = match_glossary_terms(msg_lower)

    # 'PBR이랑은 뭐가 달라?' compares the new term with the term just
    # explained. A standalone 'PBR이 뭐야?' deliberately remains independent.
    previous_key = str(ctx.get("conceptKey") or "")
    if (len(matched) == 1 and previous_key in TERM_GLOSSARY
            and previous_key != matched[0]["key"]
            and re.search(r"차이|비교|다른\s*점|뭐가\s*달라|어떻게\s*달라", msg_lower)
            and re.search(r"(?:이?랑|하고|와|과)(?:은|는)?|그것|그거|방금|앞서", msg_lower)):
        matched = [TERM_GLOSSARY[previous_key], matched[0]]

    # If user asks "더 자세히 설명해줘" right after a concept turn without naming a new term
    has_new_subject = bool(re.search(
        r"[가-힣a-z0-9]+(?:이|가|은|는)\s*(?:뭐야|무엇|뭔가)", msg_lower
    ))
    if ((is_deep_dive or is_concept_follow_up(msg, ctx)) and not matched
            and ctx.get("conceptKey") and not has_new_subject):
        prev_key = str(ctx["conceptKey"])
        for pair, comp_entry in CONCEPT_COMPARISONS.items():
            if comp_entry["key"] == prev_key:
                shared_terms = [TERM_GLOSSARY[key] for key in pair]
                payload = _concept_payload(
                    comp_entry, deep_dive=is_deep_dive,
                    pending=_shared_explore_action(shared_terms),
                )
                if is_deep_dive:
                    payload["answerText"] = payload["groundingText"]
                return payload
        if prev_key in TERM_GLOSSARY:
            entry = TERM_GLOSSARY[prev_key]
            pending = None
            if entry.get("relatedThemeId") and entry.get("effectiveExploreMessage"):
                pending = {
                    "type": "explore_theme",
                    "themeId": entry["relatedThemeId"],
                    "termKey": entry["key"],
                    "effectiveMessage": entry["effectiveExploreMessage"],
                }
            return _concept_payload(entry, deep_dive=is_deep_dive, pending=pending)

    # Check if 2 glossary terms are being compared ("반도체랑 2차전지 차이가 뭐야?", "PER과 PBR 차이가 뭐야?")
    if len(matched) >= 2:
        t1, t2 = matched[0], matched[1]
        pair_key = tuple(sorted([t1["key"], t2["key"]]))
        if pair_key in CONCEPT_COMPARISONS:
            comp_entry = CONCEPT_COMPARISONS[pair_key]
            return _concept_payload(
                comp_entry, deep_dive=is_deep_dive,
                pending=_shared_explore_action([t1, t2]),
            )
        # Dynamic synthesis for any two verified glossary terms
        first_sent_1 = t1["definition"].split("\n")[0].strip()
        first_sent_2 = t2["definition"].split("\n")[0].strip()
        sugs: List[Dict[str, str]] = []
        if t1.get("effectiveExploreMessage"):
            sugs.append({"id": "sug-1", "text": t1["effectiveExploreMessage"], "intent": "explore"})
        if t2.get("effectiveExploreMessage") and t2.get("effectiveExploreMessage") != t1.get("effectiveExploreMessage"):
            sugs.append({"id": f"sug-{len(sugs)+1}", "text": t2["effectiveExploreMessage"], "intent": "explore"})
        sugs.append({"id": f"sug-{len(sugs)+1}", "text": f"{t1['title']}가 뭐야?", "intent": "concept"})
        return {
            "conceptKey": f"compare:{t1['key']}:{t2['key']}",
            "title": f"{t1['title']}와 {t2['title']} 비교",
            "isKnownGlossaryTerm": True,
            "isDeepDive": False,
            "answerText": (
                f"{t1['title']}와 {t2['title']}는 역할과 기준이 서로 다른 개념입니다.\n"
                f"• {t1['title']}: {first_sent_1}\n"
                f"• {t2['title']}: {first_sent_2}"
            ),
            "groundingText": "\n\n".join(
                str(value) for term in (t1, t2)
                for value in (term.get("definition"), term.get("detail")) if value
            ),
            "pendingAction": _shared_explore_action([t1, t2]),
            "suggestions": sugs[:3],
        }

    if len(matched) == 1:
        entry = matched[0]
        pending = None
        if entry.get("relatedThemeId") and entry.get("effectiveExploreMessage"):
            pending = {
                "type": "explore_theme",
                "themeId": entry["relatedThemeId"],
                "termKey": entry["key"],
                "effectiveMessage": entry["effectiveExploreMessage"],
            }
        return _concept_payload(entry, deep_dive=is_deep_dive, pending=pending)

    # Unregistered general term (e.g. "양자컴퓨터가 뭐야?")
    extracted_term = extract_term_subject(msg_clean)
    sugs = [
        {"id": "sug-1", "text": "반도체가 뭐야?", "intent": "concept"},
        {"id": "sug-2", "text": "PER과 PBR 차이가 뭐야?", "intent": "concept"},
        {"id": "sug-3", "text": "요즘 관심 가질 만한 테마주 알려줘", "intent": "broad_theme"},
    ]
    if extracted_term:
        sugs.insert(0, {"id": "sug-0", "text": f"{extracted_term} 더 자세히 설명해줘", "intent": "concept"})
        sugs = [
            {"id": f"sug-{idx+1}", "text": s["text"], "intent": s["intent"]}
            for idx, s in enumerate(sugs[:3])
        ]
    return {
        "conceptKey": f"unregistered:{extracted_term or msg_clean[:20]}",
        "isKnownGlossaryTerm": False,
        "isDeepDive": is_deep_dive,
        "answerText": (
            "지금은 이 용어의 설명을 제공하기 어렵습니다. 잠시 후 다시 물어봐 주세요."
        ),
        "pendingAction": None,
        "suggestions": sugs,
    }


def extract_term_subject(msg: str) -> str:
    """Extracts the subject noun from a Korean term question like '양자컴퓨터가 뭐야?' -> '양자컴퓨터'."""
    cleaned = re.sub(r"[?？!！.]+$", "", (msg or "").strip())
    m = re.match(
        r"^(.+?)(?:이란|란|이라는\s*게|라는\s*게|이\s*뭐야|가\s*뭐야|은\s*뭐야|는\s*뭐야|이\s*뭔가요|가\s*뭔가요|이\s*무엇인가요|가\s*무엇인가요|의?\s*뜻이?\s*뭐야|의?\s*개념이?\s*뭐야|에\s*대해\s*설명해\s*줘|에\s*대해\s*알려\s*줘|\s*뜻\s*알려줘|\s*개념\s*알려줘|\s*설명해줘|\s*설명해\s*줘)$",
        cleaned,
    )
    if m:
        return m.group(1).strip()
    return cleaned[:16].strip()
