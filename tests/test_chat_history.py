import unittest

from jarvis_hub.chat_history import history


def pair(question, reply="ok", **kwargs):
    return dict(mode="chat", state="succeeded", input=question, output=reply, **kwargs)


class HistoryTests(unittest.TestCase):
    def test_old_topic(self):
        turns = [pair("Atlas submission date", "Friday")] + [pair(f"Other topic {i}") for i in range(125)]
        result = history(turns, "When is Atlas due?", 24000)
        self.assertEqual(result[1]["content"], "Friday")
        self.assertEqual(result[-2]["content"], "Other topic 124")
        self.assertLessEqual(len(result), 30)

    def test_private_and_failed(self):
        turns = [pair("Atlas", **{key: []}) for key in ("memory_ids", "public_command", "planner_query")]
        turns += [dict(pair("Atlas"), mode="nebius"), dict(pair("Atlas"), state="cancelled")]
        self.assertEqual(history(turns, "Atlas", 24000), [])

    def test_large_reply(self):
        turns = [pair("Atlas", "old"), pair("details", "first" + "x" * 24000 + "last")]
        result = history(turns, "Atlas", 12000)
        self.assertEqual(result[1]["content"], "old")
        self.assertTrue(result[-1]["content"].endswith("last"))
        self.assertLessEqual(sum(len(m["content"]) for m in result), 12000)
        self.assertEqual(history(turns, "Atlas", 4), [])

    def test_corrections(self):
        turns = [pair("Atlas due Friday"), pair("Correction Atlas due Monday")]
        self.assertEqual([m["content"] for m in history(turns, "Atlas", 24000)[::2]],
                         [t["input"] for t in turns])
