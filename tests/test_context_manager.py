
import unittest

from src.core.context_manager import (
    select_context_tasks,
    build_task_summaries,
    limit_context_size
)


class TestSelectContextTasks(unittest.TestCase):
    """历史任务筛选契约：最近必带 + 关键词捞更早 + 同题折叠/重试置顶"""

    def setUp(self):
        # 模拟按时间从旧到新排列的历史任务
        self.summaries = [
            {
                "task_id": "t1",
                "question": "Toyota Corolla 的价格是多少？",
                "task_type": "query",
                "status": "completed"
            },
            {
                "task_id": "t2",
                "question": "墨西哥有哪些热门 SUV？",
                "task_type": "query",
                "status": "completed"
            },
            {
                "task_id": "t3",
                "question": "Honda Civic 的价格是多少？",
                "task_type": "query",
                "status": "completed"
            },
            {
                "task_id": "t4",
                "question": "按平台统计退款率",
                "task_type": "sql",
                "status": "completed"
            },
            {
                "task_id": "t5",
                "question": "按平台统计 GMV 和净GMV",
                "task_type": "sql",
                "status": "completed"
            },
            {
                "task_id": "t6",
                "question": "只看抖店的数据",
                "task_type": "sql",
                "status": "awaiting_approval"
            }
        ]

    @staticmethod
    def ids(result):
        return [item["task_id"] for item in result]

    @staticmethod
    def reason_of(result, task_id):
        for item in result:
            if item["task_id"] == task_id:
                return item["selection_reason"]
        return None

    def test_zero_keyword_follow_up_keeps_recent(self):
        """「那它呢」这类零关键词追问，最近三条必须都在。

        旧版靠「那/呢/它」正则兜底且只给一条，一旦表里没收录就彻底丢失上下文。
        """
        result = select_context_tasks("那它呢", self.summaries)

        self.assertEqual(self.ids(result), ["t4", "t5", "t6"])

    def test_unrelated_question_keeps_only_recent(self):
        """无关的新问题不会把更早的任务翻出来，只保留最近三条作为背景。"""
        result = select_context_tasks("帮我查询今天的汇率", self.summaries)

        self.assertEqual(self.ids(result), ["t4", "t5", "t6"])

    def test_keyword_brings_back_older_task(self):
        """关键词命中的较早任务应被捞回，且标出来源。"""
        result = select_context_tasks("Toyota Corolla 的配置有哪些？", self.summaries)

        self.assertIn("t1", self.ids(result))
        self.assertEqual(self.reason_of(result, "t1"), "keyword")
        # 最近的仍在，说明是「补位」而不是「替换」
        self.assertIn("t6", self.ids(result))

    def test_stopword_noise_not_matched(self):
        """旧版把「GMV 的区别」匹配到「刚才的问题是什么」，命中的是「是什」。"""
        summaries = [
            {"task_id": "noise", "question": "刚才的问题是什么？", "status": "completed"},
            {"task_id": "gmv", "question": "按平台统计 GMV 和净GMV", "status": "completed"},
            {"task_id": "a", "question": "按平台统计退款率", "status": "completed"},
            {"task_id": "b", "question": "只看抖店的数据", "status": "completed"},
            {"task_id": "c", "question": "分析每个用户的帖子数量", "status": "completed"},
            {"task_id": "d", "question": "查询用户发布帖子的数量", "status": "completed"},
        ]

        result = select_context_tasks("GMV 和净GMV 的区别是什么", summaries)

        self.assertIn("gmv", self.ids(result))
        self.assertNotIn("noise", self.ids(result))

    def test_duplicate_questions_collapsed(self):
        """同一问题只保留最新一条，避免重复摘要占满预算。"""
        summaries = [
            {"task_id": "dup_old", "question": "按平台统计 GMV", "status": "failed"},
            {"task_id": "dup_new", "question": "按平台统计GMV", "status": "completed"},
        ]

        result = select_context_tasks("按平台统计 GMV", summaries)

        self.assertEqual(self.ids(result), ["dup_new"])
        self.assertEqual(self.reason_of(result, "dup_new"), "retry")

    def test_same_question_retry_is_selected(self):
        """问题原样重发时，即使那条任务很旧也要入选并标 retry。"""
        result = select_context_tasks(self.summaries[0]["question"], self.summaries)

        self.assertIn("t1", self.ids(result))
        self.assertEqual(self.reason_of(result, "t1"), "retry")
        self.assertLessEqual(len(result), 5)

    def test_max_tasks_limit(self):
        """任何情况下都不超过 max_tasks。"""
        result = select_context_tasks(
            "按平台统计 GMV 和退款率",
            self.summaries,
            max_tasks=2
        )

        self.assertLessEqual(len(result), 2)

    def test_result_is_chronological(self):
        """返回按时间正序，便于模型顺着叙事理解。"""
        result = select_context_tasks("退款率", self.summaries)
        indexes = [self.summaries.index(next(s for s in self.summaries if s["task_id"] == i)) for i in self.ids(result)]

        self.assertEqual(indexes, sorted(indexes))

    def test_rejected_task_is_selected_for_retry(self):
        """重新尝试时，即使关键词无法匹配，也应保留原 rejected 任务。"""

        summaries = [
            {
                "task_id": "task_rejected",
                "question": "的",
                "resolved_question": "的",
                "task_type": "sql",
                "status": "rejected",
                "error": None,
                "result_count": None
            }
        ]

        result = select_context_tasks(
            "的",
            summaries
        )

        self.assertEqual(len(result), 1)
        self.assertEqual(
            result[0]["task_id"],
            "task_rejected"
        )
        self.assertEqual(
            result[0]["status"],
            "rejected"
        )

        # 历史摘要不能携带 SQL
        self.assertNotIn("sql", result[0])


    def test_query_result_count(self):
        """应正确读取 query_results 并统计结果数量。"""

        history = [
            {
                "task_id": "task_004",
                "question": "查询 Honda Civic",
                "task_type": "query",
                "status": "success",
                "query_results": [
                    {"model": "Honda Civic"},
                    {"model": "Honda Accord"},
                    {"model": "Honda Fit"}
                ]
            }
        ]

        result = build_task_summaries(history)

        self.assertEqual(result[0]["result_count"], 3)


class TestLimitContextSize(unittest.TestCase):

    def setUp(self):
        self.context = {
            "current_task": {
                "task_id": "task_003",
                "conversation_id": "conversation_001",
                "question": "查询 Honda Civic 的价格",
                "task_type": "query"
            },

            "messages": [
                {
                    "role": "user",
                    "content": "查询 Toyota Corolla 的价格"
                },
                {
                    "role": "assistant",
                    "content": "Toyota Corolla 的价格为..."
                }
            ],

            "task_history": [
                {
                    "task_id": "task_001",
                    "question": "查询 Toyota Corolla 的价格"
                },
                {
                    "task_id": "task_002",
                    "question": "查询墨西哥热门 SUV"
                }
            ],

            "metadata": {
                "total_messages": 2,
                "selected_messages": 2,
                "total_history": 2,
                "selected_tasks": 2
            }
        }

    def test_current_task_is_preserved(self):
        """即使当前任务超过长度限制，也必须保留当前问题。"""

        result = limit_context_size(
            self.context,
            max_chars=1
        )

        self.assertEqual(
            result["current_task"]["question"],
            "查询 Honda Civic 的价格"
        )

        self.assertEqual(result["messages"], [])
        self.assertEqual(result["task_history"], [])

        self.assertTrue(
            result["metadata"]["token_limit_exceeded"]
        )

    def test_max_history_limit(self):
        """历史任务数量不能超过 max_history。"""

        result = limit_context_size(
            self.context,
            max_history=1,
            max_chars=4000
        )

        self.assertLessEqual(
            len(result["task_history"]),
            1
        )

        self.assertEqual(
            result["metadata"]["selected_tasks"],
            len(result["task_history"])
        )

        # 历史任务按时间正序存放，裁剪时保留最新的那条
        self.assertEqual(
            result["task_history"][0]["task_id"],
            "task_002"
        )

    def test_context_truncation(self):
        """被裁剪的历史任务应正确反映在 metadata 中。"""

        result = limit_context_size(
            self.context,
            max_history=1,
            max_chars=4000
        )

        self.assertTrue(
            result["metadata"]["context_truncated"]
        )

        self.assertEqual(
            result["metadata"]["selected_tasks"],
            1
        )

    def test_messages_preserved(self):
        """长度允许时，应保留原始对话消息。"""

        result = limit_context_size(
            self.context,
            max_chars=4000
        )

        self.assertEqual(
            len(result["messages"]),
            2
        )

        self.assertEqual(
            result["messages"][0]["role"],
            "user"
        )


if __name__ == "__main__":
    unittest.main()
