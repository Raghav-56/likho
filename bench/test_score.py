import unittest

from score import edits, normalize, repeats, roman, summarize


class TestNormalization(unittest.TestCase):
    def test_punctuation(self):
        self.assertEqual(normalize("  DON’T,\tstop—now। ₹५०.  "), 'dont stop now 50')

    def test_combining_marks_and_joiners(self):
        self.assertEqual(normalize('क़लम क्\u200dष हिंदी'), 'क़लम क्ष हिंदी')
        self.assertNotEqual(normalize('की'), normalize('क'))

    def test_roman_equivalence(self):
        self.assertEqual(roman('मैं एक किताब'), roman('main ek kitaab'))
        self.assertEqual(roman('हिंदी में click करें'), roman('Hindi mein click karen'))
        self.assertNotEqual(roman('किताब'), roman('कबाब'))

    def test_borrowed_words(self):
        self.assertEqual(roman('ऑनलाइन बैंकिंग पासवर्ड'), roman('online banking password'))
        self.assertEqual(roman('स्क्रीन पर क्लिक करें'), roman('screen पर click करें'))
        self.assertNotEqual(roman('पासवर्ड'), roman('watchword'))

    def test_repetition(self):
        self.assertTrue(repeats('start b b b b end'))
        self.assertTrue(repeats('आप आए आप आए आप आए आप आए'))
        self.assertFalse(repeats('one two one two one two'))
        self.assertFalse(repeats(''))

    def test_edit_units(self):
        self.assertEqual(edits('आम है', 'आम'), [1, 2, 2, 4])
        self.assertEqual(edits('', 'noise word'), [2, 0, 9, 0])
        self.assertEqual(edits('a b', 'ab'), [2, 2, 0, 2])

    def test_bootstrap_is_deterministic_and_micro_averaged(self):
        v = [[1, 2, 1, 4, 1, 2, 1, 4, 1, 5], [0, 8, 0, 12, 0, 8, 0, 12, 1, 5]]
        self.assertEqual(summarize(v)['wer'], [10, 0, 50])
        self.assertEqual(summarize(v), summarize(v))


if __name__ == '__main__':
    unittest.main()
