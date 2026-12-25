import unittest

from drama_finish import chunks


class SubtitleTests(unittest.TestCase):
    def test_keep_words_and_punctuation_together(self):
        text = '你等一下。帮忙看一下作业，我有点事要出去。有人来交叫他们放下就好。'
        lines = list(chunks([(156, 162.8, text, None)], 19))
        self.assertEqual(''.join(s for _, _, s in lines), text)
        self.assertTrue(all(len(s) <= 19 and s[0] not in '，。' for _, _, s in lines))
        self.assertEqual(lines[-1][2], '有人来交叫他们放下就好。')
        self.assertEqual(lines[0][0], 156)
        self.assertAlmostEqual(lines[-1][1], 162.8)
        for a, b in zip(lines, lines[1:]):
            self.assertEqual(a[1], b[0])

    def test_avoid_one_character_final_caption(self):
        lines = list(chunks([(0, 5, '甲'*19+'。', None)], 19))
        self.assertEqual([len(s) for _, _, s in lines], [10, 10])
