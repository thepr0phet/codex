import unittest

from codex.services.matcher import suggest_preset


class PresetMatcherTestCase(unittest.TestCase):
    def setUp(self):
        self.presets = [
            {"id": "dishes", "name": "Dishes"},
            {"id": "reading", "name": "Read a book"},
        ]

    def test_exact_and_token_matches_return_the_best_preset(self):
        exact = suggest_preset("DISHES!", self.presets)
        token = suggest_preset("Wash the dishes", self.presets)

        self.assertEqual(exact["id"], "dishes")
        self.assertEqual(exact["match_score"], 1.0)
        self.assertEqual(token["id"], "dishes")

    def test_unrelated_or_empty_names_have_no_suggestion(self):
        self.assertIsNone(suggest_preset("Call the dentist", self.presets))
        self.assertIsNone(suggest_preset(" !!! ", self.presets))
        self.assertIsNone(suggest_preset("Dishes", []))


if __name__ == "__main__":
    unittest.main()
