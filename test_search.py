"""Search tests. They use only the public translation (quran.json), so no AMANI_KEY is needed."""
import json
import os
import re
import unittest

import search
import tafsir


def load_translation():
    with open("quran.json", encoding="utf-8") as f:
        data = json.load(f)
    return {s["number"]: {v["number"]: v["text"] for v in s["verses"]} for s in data["surahs"]}


class TestSearch(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.translation = load_translation()
        cls._has_tafsir = tafsir.has_tafsir
        tafsir.has_tafsir = lambda n: False
        search.init(cls.translation)

    @classmethod
    def tearDownClass(cls):
        tafsir.has_tafsir = cls._has_tafsir

    def test_word_endings_are_ignored(self):
        self.assertEqual(search.stem("യുദ്ധത്തിലെ"), "യുദ്ധ")
        self.assertEqual(search.stem("അർശിന്റെ"), "അർശ")
        self.assertEqual(search.stem("ബന്ദികൾ"), "ബന്ദി")

    def test_verb_endings_also_match_the_root(self):
        self.assertTrue(search.group_pattern("വിഴുങ്ങിയ").search("അദ്ദേഹത്തെ മത്സ്യം വിഴുങ്ങി"))
        self.assertTrue(search.group_pattern("സംസാരിച്ചു").search("സംസാരിക്കുന്നു"))

    def test_full_matches_come_before_partial_ones(self):
        results = search.search("മത്സ്യം വിഴുങ്ങിയ പ്രവാചകൻ")["results"]
        flags = [bool(hit.get("some")) for hit in results]
        self.assertEqual(flags, sorted(flags))

    def test_topic_refs_exist(self):
        topics = search.load_topics()
        self.assertGreater(len(topics), 150)
        for topic in topics:
            for surah, start, end in topic["refs"]:
                self.assertIn(start, self.translation[surah], topic["title"])
                self.assertIn(end, self.translation[surah], topic["title"])
                self.assertLessEqual(start, end, topic["title"])

    def test_topic_comes_first(self):
        for query, ref in (("നോമ്പ്", (2, 183)), ("ബദർ യുദ്ധത്തിലെ ബന്ദികൾ", (8, 67)),
                           ("തേനീച്ച", (16, 68)), ("അർശിന്റെ തണൽ ലഭിക്കുന്നവർ", (12, 33))):
            first = search.search(query)["results"][0]
            self.assertEqual(first["surah"], ref[0], query)
            self.assertIn(first["from"], range(ref[1], ref[1] + 5), query)

    def test_words_outside_the_topic_index(self):
        found = search.search("കപ്പൽ")
        self.assertEqual(found["topics"], [])
        self.assertTrue(found["results"])
        self.assertIn("<b>", search.snippet(found["results"][0]))

    def test_nothing_found(self):
        for query in ("", "   ", "xyz", "???"):
            self.assertEqual(search.search(query)["results"], [], query)

    def test_snippet_is_safe_html(self):
        self.assertEqual(search.highlight("a<b നോമ്പ്", ["നോമ്പ"]), "a&lt;b <b>നോമ്പ്</b>")
        for hit in search.search("നമസ്കാരം")["results"]:
            text = search.snippet(hit)
            self.assertEqual(len(re.findall("<b>", text)), len(re.findall("</b>", text)))


if __name__ == "__main__":
    unittest.main()
