"""Plain-language reference facts stay distinct from full glossary responses."""
import unittest

from backend.services.chat.term_glossary import TERM_GLOSSARY


class BeginnerGlossaryFactsTests(unittest.TestCase):
    def test_requested_concepts_have_short_reference_atoms(self):
        keys = ("semiconductor", "hbm", "memory", "secondary-battery", "per", "pbr", "roe")
        for key in keys:
            with self.subTest(key=key):
                entry = TERM_GLOSSARY[key]
                facts = entry["beginnerFacts"]
                self.assertIsInstance(facts, list)
                self.assertGreaterEqual(len(facts), 2)
                self.assertLessEqual(len(facts), 5)
                self.assertTrue(all(isinstance(fact, str) and 0 < len(fact) <= 150 for fact in facts))
                self.assertTrue(all("\n" not in fact for fact in facts))
                self.assertNotEqual("\n".join(facts), entry["definition"])

    def test_semiconductor_keeps_material_definition_and_two_distinct_roles(self):
        facts = TERM_GLOSSARY["semiconductor"]["beginnerFacts"]
        self.assertIn("물질", facts[0])
        self.assertTrue(any("사진" in fact for fact in TERM_GLOSSARY["semiconductor"]["exampleFacts"]))
        self.assertTrue(all("사진" not in fact for fact in facts))
        self.assertEqual(sum("메모리 반도체" in fact for fact in facts), 1)
        self.assertEqual(sum("시스템 반도체" in fact for fact in facts), 1)
        self.assertNotRegex(" ".join(facts), r"CPU|GPU|NPU|TSV|SSD|파운드리|팹리스")

    def test_memory_and_hbm_do_not_equate_working_memory_with_permanent_storage(self):
        memory = " ".join(TERM_GLOSSARY["memory"]["beginnerFacts"])
        self.assertIn("잠시", memory)
        self.assertIn("전원이 꺼지면", memory)
        self.assertIn("전원이 꺼져도", memory)
        hbm = " ".join(TERM_GLOSSARY["hbm"]["beginnerFacts"])
        self.assertIn("메모리 반도체의 한 종류", hbm)
        self.assertIn("오래 보관하는 저장장치와는 역할이 다릅니다", hbm)

    def test_financial_facts_have_distinct_denominators_without_market_numbers(self):
        per = " ".join(TERM_GLOSSARY["per"]["beginnerFacts"])
        pbr = " ".join(TERM_GLOSSARY["pbr"]["beginnerFacts"])
        roe = " ".join(TERM_GLOSSARY["roe"]["beginnerFacts"])
        self.assertIn("주가가 한 주당 순이익", per)
        self.assertIn("주가를 한 주당 장부상 순자산", pbr)
        self.assertIn("주주 자본", roe)
        self.assertIn("낮다는 이유만으로", per)
        for content in (per, pbr, roe):
            self.assertNotRegex(content, r"\d|현재가|삼성전자|SK하이닉스|매수|매도")

    def test_existing_full_glossary_still_keeps_technical_reference(self):
        definition = TERM_GLOSSARY["semiconductor"]["definition"]
        self.assertTrue(definition.startswith("반도체는 조건에 따라 전기가 흐르는 정도를 조절할 수 있는 물질입니다."))
        self.assertIn("팹리스", definition)
        self.assertIn("파운드리", definition)
        self.assertIn("평균 자기자본", TERM_GLOSSARY["roe"]["definition"])

    def test_examples_are_separate_optional_knowledge(self):
        for key in ("semiconductor", "hbm", "memory", "secondary-battery", "per", "pbr", "roe"):
            with self.subTest(key=key):
                entry = TERM_GLOSSARY[key]
                self.assertTrue(entry["exampleFacts"])
                self.assertFalse(set(entry["beginnerFacts"]) & set(entry["exampleFacts"]))


if __name__ == "__main__":
    unittest.main()
