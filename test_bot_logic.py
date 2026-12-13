import os
import unittest
import sqlite3
import shutil

# Set dummy environment variable before importing main
os.environ["BOT_TOKEN"] = "dummy_token"
os.environ["ADMIN_IDS"] = "123456,789012"

import main

class TestQuranBotLogic(unittest.TestCase):
    
    @classmethod
    def setUpClass(cls):
        # Backup existing database if it exists
        cls.db_backup = "bot_data.db.bak"
        if os.path.exists(main.DB_PATH):
            shutil.copy(main.DB_PATH, cls.db_backup)
            os.remove(main.DB_PATH)
        
        # Initialize test DB
        main.init_db()

    @classmethod
    def tearDownClass(cls):
        # Restore backup database if it existed
        if os.path.exists(main.DB_PATH):
            os.remove(main.DB_PATH)
        if os.path.exists(cls.db_backup):
            shutil.copy(cls.db_backup, main.DB_PATH)
            os.remove(cls.db_backup)

    def setUp(self):
        # Clear table before each test
        conn = sqlite3.connect(main.DB_PATH)
        cursor = conn.cursor()
        cursor.execute("DELETE FROM users")
        conn.commit()
        conn.close()

    def test_database_helpers(self):
        # Register a user
        main.register_user(12345, "Test User", "test_uname")
        
        # Verify registered
        users = main.get_all_users()
        self.assertEqual(users, [12345])
        
        # Get default preference
        pref = main.get_pref(12345)
        self.assertEqual(pref, "both")
        
        # Set preference to arabic
        main.set_pref(12345, "arabic")
        pref = main.get_pref(12345)
        self.assertEqual(pref, "arabic")

        # Get default qari
        qari = main.get_qari(12345)
        self.assertEqual(qari, "Alafasy_128kbps")

        # Set qari to Sudais
        main.set_qari(12345, "Abdurrahmaan_As-Sudais_192kbps")
        qari = main.get_qari(12345)
        self.assertEqual(qari, "Abdurrahmaan_As-Sudais_192kbps")

        # Update user info (UPSERT check)
        main.register_user(12345, "Test User Updated", "test_uname_new")
        conn = sqlite3.connect(main.DB_PATH)
        cursor = conn.cursor()
        cursor.execute("SELECT first_name, username FROM users WHERE user_id = ?", (12345,))
        row = cursor.fetchone()
        conn.close()
        self.assertEqual(row, ("Test User Updated", "test_uname_new"))

    def test_parse_query(self):
        # Single verse
        surah, verses = main.parse_query("2:255")
        self.assertEqual(surah, 2)
        self.assertEqual(verses, [255])

        # Dash range
        surah, verses = main.parse_query("2:22-26")
        self.assertEqual(surah, 2)
        self.assertEqual(verses, [22, 23, 24, 25, 26])

        # Comma list
        surah, verses = main.parse_query("23:24,25,26")
        self.assertEqual(surah, 23)
        self.assertEqual(verses, [24, 25, 26])

        # Non-contiguous list
        surah, verses = main.parse_query("23:26,35,43")
        self.assertEqual(surah, 23)
        self.assertEqual(verses, [26, 35, 43])

        # Mixed format
        surah, verses = main.parse_query("2:22-24,26,28-29")
        self.assertEqual(surah, 2)
        self.assertEqual(verses, [22, 23, 24, 26, 28, 29])

        # Swap start/end if start > end
        surah, verses = main.parse_query("2:26-24")
        self.assertEqual(surah, 2)
        self.assertEqual(verses, [24, 25, 26])

        # Limit enforcement (limit = 30)
        surah, verses = main.parse_query("2:1-40")
        self.assertEqual(surah, 2)
        self.assertEqual(len(verses), 30)
        self.assertEqual(verses[-1], 30)

        # Flexible query formats (new tests)
        # Space-separated single verse
        s1, v1 = main.parse_query("2 23")
        self.assertEqual(s1, 2)
        self.assertEqual(v1, [23])

        # Space-separated range
        s2, v2 = main.parse_query("2 22-26")
        self.assertEqual(s2, 2)
        self.assertEqual(v2, [22, 23, 24, 25, 26])

        # Hyphen-separated single verse
        s3, v3 = main.parse_query("2-23")
        self.assertEqual(s3, 2)
        self.assertEqual(v3, [23])

        # Hyphen-separated range
        s4, v4 = main.parse_query("2-22-26")
        self.assertEqual(s4, 2)
        self.assertEqual(v4, [22, 23, 24, 25, 26])

        # Underscore-separated query
        s5, v5 = main.parse_query("2_23")
        self.assertEqual(s5, 2)
        self.assertEqual(v5, [23])

        # Query with spaces around separator and range hyphens
        s6, v6 = main.parse_query("2  -  22  -  26")
        self.assertEqual(s6, 2)
        self.assertEqual(v6, [22, 23, 24, 25, 26])

        s7, v7 = main.parse_query("2  22  -  26")
        self.assertEqual(s7, 2)
        self.assertEqual(v7, [22, 23, 24, 25, 26])

        # Invalid formats
        self.assertTupleEqual(main.parse_query("invalid_query"), (None, None))
        self.assertTupleEqual(main.parse_query("2"), (None, None))
        self.assertTupleEqual(main.parse_query("2:"), (None, None))
        self.assertTupleEqual(main.parse_query(":255"), (None, None))
        self.assertTupleEqual(main.parse_query("115:1"), (None, None)) # Surah > 114
        self.assertTupleEqual(main.parse_query("0:1"), (None, None)) # Surah < 1
        self.assertTupleEqual(main.parse_query("2:abc"), (None, None))

    def test_format_verses(self):
        # Format single verse (both)
        messages = main.format_verses(1, [1], "both")
        self.assertEqual(len(messages), 1)
        text, verses = messages[0]
        self.assertIn("ഫാത്തിഹ", text)
        self.assertIn("പരമകാരുണികനും", text) # Arabic/Malayalam text in Al-Fatihah 1:1
        self.assertEqual(verses, [1])

        # Format invalid verse
        messages = main.format_verses(1, [99], "both") # Fatihah has only 7 verses
        text, verses = messages[0]
        self.assertIn("Verse not found", text)
        self.assertEqual(verses, [99])

        # Format Malayalam only
        messages_ml = main.format_verses(1, [1], "malayalam")
        self.assertEqual(len(messages_ml), 1)
        text, verses = messages_ml[0]
        self.assertIn("പരമകാരുണികനും", text)
        
        # Format Arabic only
        messages_ar = main.format_verses(1, [1], "arabic")
        self.assertEqual(len(messages_ar), 1)
        text, verses = messages_ar[0]
        self.assertIn(main.ARABIC[1][1], text)

    def test_get_qiraat_page(self):
        # Check first page of Surah 1
        text, keyboard = main.get_qiraat_page(1, 1, "both")
        self.assertIn("Qira'at Mode", text)
        self.assertIn("ഫാത്തിഹ", text)
        self.assertIn("ആയത്തുകൾ: 1 - 5", text)
        
        # Verify keyboard buttons: Row 0 is Audio buttons, Row 1 is Navigation
        audio_buttons = keyboard.inline_keyboard[0]
        self.assertEqual(len(audio_buttons), 5)
        self.assertEqual(audio_buttons[0].text, "🔊 1")
        self.assertEqual(audio_buttons[0].callback_data, "qiraat_play_1_1")
        
        nav_buttons = keyboard.inline_keyboard[1]
        self.assertEqual(len(nav_buttons), 1)
        self.assertEqual(nav_buttons[0].text, "അടുത്തത് (Next) ➡️")
        self.assertEqual(nav_buttons[0].callback_data, "qiraat_page_1_6")

        # Check middle page of Surah 2 (total 286 verses, page starting at 6)
        text, keyboard = main.get_qiraat_page(2, 6, "both")
        audio_buttons = keyboard.inline_keyboard[0]
        self.assertEqual(len(audio_buttons), 5)
        self.assertEqual(audio_buttons[0].text, "🔊 6")
        
        nav_buttons = keyboard.inline_keyboard[1]
        # Should have Prev and Next
        self.assertEqual(len(nav_buttons), 2)
        self.assertEqual(nav_buttons[0].text, "⬅️ മുൻപത്തെ (Prev)")
        self.assertEqual(nav_buttons[0].callback_data, "qiraat_page_2_1")
        self.assertEqual(nav_buttons[1].text, "അടുത്തത് (Next) ➡️")
        self.assertEqual(nav_buttons[1].callback_data, "qiraat_page_2_11")

        # Check last page of Surah 1 (7 verses, starting at 6)
        text, keyboard = main.get_qiraat_page(1, 6, "both")
        audio_buttons = keyboard.inline_keyboard[0]
        self.assertEqual(len(audio_buttons), 2) # Only verses 6 and 7
        self.assertEqual(audio_buttons[0].text, "🔊 6")
        self.assertEqual(audio_buttons[1].text, "🔊 7")
        
        nav_buttons = keyboard.inline_keyboard[1]
        # Should only have Prev
        self.assertEqual(len(nav_buttons), 1)
        self.assertEqual(nav_buttons[0].text, "⬅️ മുൻപത്തെ (Prev)")
        self.assertEqual(nav_buttons[0].callback_data, "qiraat_page_1_1")


    def test_tafsir_pref_default_and_toggle(self):
        user_id = 555
        self.assertTrue(main.get_tafsir_pref(user_id))  # ON by default, even for unknown users
        main.register_user(user_id, "T", "t")
        self.assertTrue(main.get_tafsir_pref(user_id))
        main.set_tafsir_pref(user_id, False)
        self.assertFalse(main.get_tafsir_pref(user_id))
        main.set_tafsir_pref(user_id, True)
        self.assertTrue(main.get_tafsir_pref(user_id))


    def test_tafsir_store_needs_the_right_key(self):
        import tafsir
        from unittest import mock
        from cryptography.fernet import Fernet
        with mock.patch.dict(os.environ, {"AMANI_KEY": "", "AMANI_DIR": ""}):
            self.assertEqual(tafsir._Store().names, set())
        with mock.patch.dict(os.environ, {"AMANI_KEY": Fernet.generate_key().decode(), "AMANI_DIR": ""}):
            self.assertEqual(tafsir._Store().names, set())  # wrong key: disabled, no crash

import tafsir


@unittest.skipUnless(tafsir.is_available(), "set AMANI_KEY (or AMANI_DIR) to test the Amani tafsir data")
class TestAmaniTafsir(unittest.TestCase):

    def test_tafsir_data_covers_every_verse(self):
        import tafsir
        for s in range(1, 115):
            data = tafsir.load_surah(s)
            self.assertIsNotNone(data, f"missing data for surah {s}")
            for v in main.MALAYALAM[s]:
                self.assertIsNotNone(tafsir.get_section(s, v), f"no interpretation for {s}:{v}")

    def test_tafsir_buttons_single_verse(self):
        rows = main.tafsir_buttons(2, [255], True)
        self.assertEqual(len(rows), 1)
        self.assertEqual([b.callback_data for b in rows[0]], ["tfw_2_255", "tfi_2_255"])
        rows = main.tafsir_buttons(2, [255], False)
        self.assertEqual([b.callback_data for b in rows[0]], ["tfw_2_255"])

    def test_tafsir_buttons_range(self):
        rows = main.tafsir_buttons(1, list(range(1, 8)), True)
        data = [b.callback_data for row in rows for b in row]
        self.assertIn("tfw_1_1", data)
        self.assertIn("tfw_1_7", data)
        self.assertTrue(any(d.startswith("tfi_1_") for d in data))
        for row in rows:
            self.assertLessEqual(len(row), 5)

    def test_tafsir_pages_fit_telegram_limit(self):
        import tafsir
        for s, v in [(1, 1), (2, 255), (2, 282), (18, 60), (114, 6)]:
            pages = tafsir.interpretation_pages(s, v, main.SURAH_NAMES[s])
            self.assertTrue(pages, f"no interpretation pages for {s}:{v}")
            for p in pages:
                self.assertLessEqual(len(p), 4096)
            words = tafsir.word_meaning_pages(s, v, main.SURAH_NAMES[s])
            self.assertTrue(words, f"no word meanings for {s}:{v}")
            for p in words:
                self.assertLessEqual(len(p), 4096)

    def test_tafsir_text_is_unicode(self):
        import tafsir
        text = "\n".join(tafsir.interpretation_pages(2, 255))
        self.assertIn("ആയത്തുൽ കുർസിയ്യ്", text)
        # no leftover ASCII-font (ML-TT) letters in the Malayalam text
        import re
        self.assertIsNone(re.search(r"[A-Za-z]{4,}", text.replace("Moulavi", "")))

    def test_tafsir_nav_markup(self):
        self.assertIsNone(main.tafsir_nav_markup("tfi", 2, 255, 0, 1))
        markup = main.tafsir_nav_markup("tfi", 2, 255, 1, 3)
        data = [b.callback_data for b in markup.inline_keyboard[0]]
        self.assertEqual(data, ["tfi_2_255_0", "noop", "tfi_2_255_2"])
        self.assertEqual(markup.inline_keyboard[0][1].text, "പേജ് 2 (ആകെ 3 പേജ്)")

    def test_tafsir_page_line_at_top(self):
        import tafsir
        pages = tafsir.interpretation_pages(2, 255, main.SURAH_NAMES[2])
        self.assertGreater(len(pages), 1)
        for i, p in enumerate(pages):
            first, second = p.split("\n")[:2]
            self.assertIn("ആയത്ത്", first)
            self.assertEqual(second, f"പേജ് {i + 1} (ആകെ {len(pages)} പേജ്)")


if __name__ == "__main__":
    unittest.main()
