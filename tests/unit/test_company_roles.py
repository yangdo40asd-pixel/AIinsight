"""Business-role regrouping changes neither the candidate set nor its evidence."""
from __future__ import annotations

from copy import deepcopy
import unittest

from backend.services.finance.company_roles import summarize_company_roles, wants_company_roles


class CompanyRoleTests(unittest.TestCase):
    def test_role_regrouping_is_distinct_from_more_candidates_or_financial_sorting(self) -> None:
        for question in (
            "방금 소개한 기업들을 하는 일에 따라 나눠줘.",
            "이 기업들을 역할별로 정리해줘.",
            "사업 분야별로 기업을 구분해줘.",
        ):
            with self.subTest(question=question):
                self.assertTrue(wants_company_roles(question))
        for question in (
            "관련 기업 더 보여줘.", "이거 말고 더 없어?", "매출 순으로 기업을 나눠줘.",
            "PER과 PBR을 구분해서 알려줘.", "하는 일이 뭐야?", "",
        ):
            with self.subTest(question=question):
                self.assertFalse(wants_company_roles(question))

    def test_equipment_using_memory_is_not_misclassified_as_memory_manufacturer(self) -> None:
        companies = [
            {"id": "a", "name": "칩기업", "roleTag": "종합 반도체"},
            {"id": "b", "name": "메모리기업", "roleTag": "HBM 선도"},
            {"id": "c", "name": "장비기업", "roleTag": "HBM TC본더 장비"},
            {"id": "d", "name": "부품기업", "roleTag": "반도체 검사용 소켓·핀"},
            {"id": "e", "name": "기판기업", "roleTag": "AI 가속기 초다층 기판(MLB)"},
        ]
        answer = summarize_company_roles(companies)
        self.assertIn("**반도체 제품**\n칩기업 · 메모리기업", answer)
        self.assertIn("**제조·검사 장비**\n장비기업", answer)
        self.assertIn("**반도체 검사 부품**\n부품기업", answer)
        self.assertIn("**기판·패키징**\n기판기업", answer)

    def test_roles_remain_input_bound_without_financial_or_promotional_claims(self) -> None:
        companies = [
            {"id": "a", "name": "셀기업", "roleTag": "각형 셀 제조", "businessSummary": "매출 900억원, 점유율 1위"},
            {"id": "b", "name": "소재기업", "roleTag": "양·음극재 소재", "currentPrice": "50000"},
            {"id": "a", "name": "셀기업", "roleTag": "각형 셀 제조"},
        ]
        before = deepcopy(companies)
        answer = summarize_company_roles(companies)
        self.assertEqual(companies, before)
        self.assertEqual(answer.count("셀기업"), 1)
        self.assertIn("**배터리 셀**", answer)
        self.assertIn("**배터리 소재**", answer)
        for unsupported in ("900", "50000", "1위", "매출", "삼성전자"):
            self.assertNotIn(unsupported, answer)

    def test_missing_or_generic_roles_do_not_infer_business_from_company_or_theme(self) -> None:
        answer = summarize_company_roles([
            {"id": "a", "name": "불명기업", "themeId": "semiconductor", "roleTag": "KOSPI 상장기업"},
            {"id": "b", "name": "미확인기업", "description": "반도체 고객사에 공급합니다."},
            {"id": "c", "name": "관련기업", "roleTag": "반도체 관련 상장기업"},
            {"id": "d", "name": "홍보기업", "roleTag": "글로벌 선도기업"},
        ])
        self.assertIn("**사업 역할 추가 확인 필요**\n불명기업 · 미확인기업 · 관련기업 · 홍보기업", answer)
        self.assertNotIn("**반도체 제품**", answer)

    def test_explicit_business_description_and_other_industry_roles(self) -> None:
        answer = summarize_company_roles([
            {"name": "소켓기업", "description": "반도체 검사용 소켓·핀을 생산합니다."},
            {"name": "콘텐츠기업", "roleTag": "콘텐츠 제작"},
            {"name": "변압기기업", "roleTag": "특수·배전 변압기"},
        ])
        self.assertIn("**반도체 검사 부품**\n소켓기업", answer)
        self.assertIn("**콘텐츠 제작**\n콘텐츠기업", answer)
        self.assertIn("**전력기기**\n변압기기업", answer)

    def test_virtual_and_unnamed_input_is_not_promoted_to_real_company(self) -> None:
        answer = summarize_company_roles([
            {"name": "가상기업", "isVirtual": True, "roleTag": "메모리 제조"},
            {"roleTag": "반도체 제조"},
        ])
        self.assertNotIn("가상기업", answer)
        self.assertIn("살펴볼 기업", answer)


if __name__ == "__main__":
    unittest.main()
