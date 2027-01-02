import unittest
from datetime import datetime, timezone

from vibe_relay.limits import LimitDetector, parse_reset

# Четверг, 31 декабря 2026, 12:00 по местному времени
NOW = datetime(2026, 12, 31, 12, 0).timestamp()


def detect(text, exit_code=1, completed=False):
    detector = LimitDetector()
    detector.feed(text)
    return detector.finish(exit_code, completed, NOW)


class DetectorTest(unittest.TestCase):
    def test_messages_of_real_clis(self):
        for text in (
            "You've hit your session limit · resets 3:45pm",
            "You've hit your weekly limit · resets Mon 12:00am",
            "You've hit your Opus limit · resets 3:45pm",
            "You've hit your monthly spend limit · raise it at https://claude.ai/settings/usage",
            "You've hit your team's shared budget · ask your admin to raise it",
            "API Error: Request rejected (429) · this may be a temporary capacity issue.",
            "Claude AI usage limit reached|1798800000",
            "ERROR: You've hit your usage limit. Upgrade to Pro (https://chatgpt.com/explore/pro) or try again at 3:36 PM.",
            "You've hit your usage limit. To get more access now, send a request to your admin or try again at Jan 2nd, 2027 3:36 PM.",
            "stream error: exceeded retry limit, last status: 429 Too Many Requests",
            "Rate limit reached for gpt-5 in organization org-x. Please try again in 12.5s.",
            "Quota exceeded. Check your plan and billing details.",
            "You're out of credits.",
            "\x1b[31mrate\x1b[0m limit exceeded",
        ):
            self.assertIsNotNone(detect(text), text)

    def test_other_failures_are_not_limits(self):
        for text in (
            "Not logged in · Please run /login",
            "Traceback: KeyError at app.py:429",
            "tokens used: 1,429",
            "tokens used\n12429",
            "error: unexpected argument '--foo'",
            "You've used 85% of your session budget",
        ):
            self.assertIsNone(detect(text), text)

    def test_completed_task_is_never_a_limit(self):
        self.assertIsNone(detect("Добавлен rate limit: 429 too many requests", 0, completed=True))

    def test_exit_zero_needs_a_clear_message(self):
        self.assertIsNone(detect("Добавил rate limit и ответ 429, осталось написать тесты", 0))
        self.assertIsNone(detect("Implemented the quota check, usage limit is configurable", 0))
        self.assertIsNotNone(detect("You've hit your session limit · resets 3:45pm", 0))
        self.assertIsNotNone(detect("Claude AI usage limit reached|1798800000", 0))

    def test_only_the_tail_counts(self):
        noise = "\n".join("строка %d" % i for i in range(30))
        self.assertIsNone(detect("grep: rate limit\n" + noise + "\nсборка упала"))

    def test_structured_rejection(self):
        detector = LimitDetector()
        detector.mark_rejected(NOW + 3600)
        detector.feed("You've hit your weekly limit")
        self.assertEqual(detector.finish(1, False, NOW).until, NOW + 3600)
        self.assertIsNone(detector.finish(0, True, NOW))

    def test_default_cooldown_and_floor(self):
        self.assertEqual(detect("Error 429").cooldown_until(NOW, 45), NOW + 45 * 60)
        self.assertEqual(detect("rate limit, try again in 2s").cooldown_until(NOW, 60), NOW + 60)


class ResetTimeTest(unittest.TestCase):
    def check(self, text, *expected):
        value = parse_reset(text, NOW)
        self.assertIsNotNone(value, text)
        self.assertEqual(datetime.fromtimestamp(value), datetime(*expected), text)

    def test_relative(self):
        self.check("try again in 45 minutes", 2026, 12, 31, 12, 45)
        self.check("try again in 1 hour 5 minutes.", 2026, 12, 31, 13, 5)
        self.check("resets in 2h15m", 2026, 12, 31, 14, 15)
        self.check("try again in 3 days and 2 hours", 2027, 1, 3, 14, 0)
        self.check("Please try again in 30.0s", 2026, 12, 31, 12, 0, 30)

    def test_clock(self):
        self.check("resets 3:45pm", 2026, 12, 31, 15, 45)
        self.check("resets 3pm", 2026, 12, 31, 15, 0)
        self.check("resets at 9am", 2027, 1, 1, 9, 0)
        self.check("resets 12:00am", 2027, 1, 1, 0, 0)
        self.check("try again at 3:36 PM.", 2026, 12, 31, 15, 36)
        self.check("resets 18:30", 2026, 12, 31, 18, 30)

    def test_dates(self):
        self.check("resets Mon 12:00am", 2027, 1, 4, 0, 0)
        self.check("resets Thu 11:00am", 2027, 1, 7, 11, 0)
        self.check("try again at Jan 2nd, 2027 3:36 PM.", 2027, 1, 2, 15, 36)
        self.check("resets Jan 3, 3pm", 2027, 1, 3, 15, 0)
        self.check("resets Jan 3 at 3pm", 2027, 1, 3, 15, 0)

    def test_utc(self):
        expected = datetime(2027, 1, 9, 0, 0, tzinfo=timezone.utc).timestamp()
        self.assertEqual(parse_reset("(daily; resets 2027-01-09 00:00 UTC)", NOW), expected)
        self.assertEqual(parse_reset("try again after it resets on January 9 at 00:00 UTC", NOW), expected)

    def test_epoch(self):
        self.assertEqual(parse_reset("limit reached|%d" % (NOW + 60), NOW), NOW + 60)
        self.assertEqual(parse_reset("limit reached|%d" % ((NOW + 60) * 1000), NOW), NOW + 60)

    def test_offset_of_an_iso_time(self):
        expected = datetime(2027, 1, 1, 15, 30, tzinfo=timezone.utc).timestamp()
        for text in ("2027-01-01T15:30:00Z", "2027-01-01T15:30:00.000Z", "2027-01-01T18:30:00+03:00", "2027-01-01 10:30 -0500"):
            self.assertEqual(parse_reset("limit resets at " + text, NOW), expected, text)

    def test_time_that_has_just_passed_is_not_tomorrow(self):
        now = datetime(2026, 12, 31, 15, 0, 20).timestamp()  # Thursday
        for text in ("resets 3pm", "resets Thu 3pm", "resets Dec 31, 3pm", "resets 2026-12-31 15:00", "limit reached|%d" % (now - 20)):
            self.assertEqual(parse_reset(text, now), now + 1, text)
        self.assertEqual(datetime.fromtimestamp(parse_reset("resets 2:30pm", now)), datetime(2027, 1, 1, 14, 30))

    def test_nonsense_is_ignored(self):
        for text in ("try again later", "resets 99:99", "resets 5", "limit reached|1000000000",
                     "resets Feb 31, 3pm", "try again in 900 days", "rate limit"):
            self.assertIsNone(parse_reset(text, NOW), text)


if __name__ == "__main__":
    unittest.main()
