import unittest

from lurker.wake import is_stop, parse_wake


class WakeTest(unittest.TestCase):
    def test_addressed(self):
        for text, want in {
            "A Lurker.": "", "Lurker.": "", "Hey Lurker!": "",
            "Hey Lurker, ce face worker-ul?": "ce face worker-ul?",
            "H-E-Y Lurker, unde?": "unde?",
            "Hei, lărcăr! Unde facem ștergerea?": "Unde facem ștergerea?",
            "Nu știu, hey lurker, e adevărat?": "e adevărat?",
            "Hello Lurker, how is signal-swing processing the notifications?": "how is signal-swing processing the notifications?",
            "Salut, Lurker! Ce faci?": "Ce faci?",
            "Bună, lurker, merge?": "merge?",
            "Okay Lurker, explain it.": "explain it.",
        }.items():
            self.assertEqual(parse_wake(text), want, text)

    def test_not_addressed(self):
        for text in ["Ayo, what's up?", "Hai să lucrăm", "hey, lucrurile merg", "Cred că lurker merge bine",
                     "Hello, how is it going?", "Salut, lucrăm azi?", ""]:
            self.assertIsNone(parse_wake(text), text)

    def test_stop(self):
        for text in ["stop", "Stop.", "stop it", "gata", "Taci!"]:
            self.assertTrue(is_stop(text), text)
        for text in ["stop loss, how does it work?", "how does the bot stop?", "stop_trading.sh what does it do"]:
            self.assertFalse(is_stop(text), text)
