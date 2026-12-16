"""离线验证知识索引。所有日期和记录都是测试样例。"""

import unittest
from datetime import date

from scripts import knowledge as k


TODAY = date(2026, 12, 16)
DONE = "| R001 | 探索 | 需求 | 2026-11-01 | 2026-11-02 | 2026-11-16 | - | - | - |"
ADOPTED = "| R002 | 探索 | 需求 | 2026-11-01 | 2026-11-02 | 2026-11-16 | 2026-12-01 | 2026-12-05 | ADR-001 |"
TASK = "| T001 | 探索 | R001 | ADR-001 | DEF-001 | Codex | 评估差异 | 核对原始数据 |"


class KnowledgeTests(unittest.TestCase):
    def test_empty_index(self):
        result = k.analyze("# 知识索引\n| 编号 | 主题 |\n| --- | --- |", TODAY)
        self.assertEqual(result["completed"], 0)
        self.assertEqual(result["rate"], "—")
        self.assertEqual(result["archive"], {})
        self.assertEqual(result["active"], [])

    def test_only_explicit_research_refs_count(self):
        task = TASK.replace("R001", "-").replace("评估差异", "评估 R002")
        result = k.analyze(ADOPTED + "\n" + task, TODAY)
        self.assertEqual(result["completed"], 1)
        self.assertEqual(result["eligible"], 0)
        self.assertEqual(result["adopted"], 0)
        self.assertEqual(result["rate"], "—")

    def test_task_adr_does_not_establish_adoption(self):
        result = k.analyze(DONE + "\n" + TASK, TODAY)
        self.assertEqual(result["rate"], "0/1")

    def test_conclusion_without_adoption_is_not_overdue(self):
        research = ADOPTED.replace("ADR-001", "-")
        task = TASK.replace("R001", "R002").replace("ADR-001", "-").replace("DEF-001", "-")
        result = k.analyze(research + "\n" + task, TODAY)
        self.assertEqual(result["rate"], "0/1")
        self.assertEqual(result["archive"], {})

    def test_multiple_refs_count_once_regardless_of_order(self):
        other = TASK.replace("T001", "T002").replace("R001", "R001  R002")
        rows = [DONE, ADOPTED, ADOPTED.replace("R002", "R003"), TASK, other]
        for order in (rows, rows[::-1]):
            with self.subTest(first=order[0]):
                result = k.analyze("\n".join(order), TODAY)
                self.assertEqual(result["completed"], 3)
                self.assertEqual(result["eligible"], 2)
                self.assertEqual(result["adopted"], 1)
                self.assertEqual(result["rate"], "1/2")

    def test_archive_boundaries_follow_completion_and_experiment_dates(self):
        experiment = "| R004 | 断言 | 需求 | 2026-11-01 | 2026-11-02 | 2026-11-16 | 2026-12-02 | - | - |"
        text = "\n".join([DONE, experiment, ADOPTED])
        before = k.analyze(text, date(2026, 12, 15))
        self.assertEqual(before["archive"], {})
        self.assertIn("R001", before["active"])
        self.assertIn("R004", before["active"])
        result = k.analyze(text, TODAY)
        self.assertEqual(result["archive"], {"R001": "未进实验", "R004": "实验无结论"})
        self.assertNotIn("R001", result["active"])
        self.assertNotIn("R004", result["active"])

    def test_proactive_limit_uses_iso_week_of_proposal(self):
        def proposal(rid, day, source="主动"):
            return f"| {rid} | 视觉 | {source} | {day} | - | - | - | - | - |"

        rows = [
            proposal("R001", "2025-12-29"), proposal("R002", "2025-12-31"),
            proposal("R003", "2026-01-01", "需求"), proposal("R004", "2026-01-05"),
        ]
        self.assertEqual(k.analyze("\n".join(rows), TODAY)["completed"], 0)
        with self.assertRaises(ValueError):
            k.analyze("\n".join(rows + [proposal("R005", "2026-01-04")]), TODAY)

    def test_invalid_research_dates_and_missing_milestones(self):
        for row in (
            DONE.replace("2026-11-01", "2026-02-29"),
            DONE.replace("2026-11-02", "-"),
            DONE.replace("2026-11-02", "2026-11-17"),
            ADOPTED.replace("2026-12-01", "2026-11-15"),
            ADOPTED.replace("2026-12-05", "2026-11-30"),
            ADOPTED.replace("2026-12-05", "-"),
        ):
            with self.subTest(row=row), self.assertRaises(ValueError):
                k.analyze(row, TODAY)

    def test_missing_malformed_and_unknown_refs(self):
        for target, replacement in (
            ("R001", ""), ("ADR-001", ""), ("DEF-001", ""),
            ("R001", "R999"), ("ADR-001", "ADR001"), ("DEF-001", "DEF001"),
        ):
            task = TASK.replace(target, replacement)
            with self.subTest(task=task), self.assertRaises(ValueError):
                k.analyze(DONE + "\n" + task, TODAY)

    def test_checked_in_documents(self):
        docs = k.ROOT / 'docs'
        text = (docs / 'knowledge-index.md').read_text(encoding='utf-8')
        report = k.analyze(text, k.datetime.now(k.BJT).date())
        self.assertIn('T001', report['tasks'])
        k.validate(docs, report)

    def test_archived_text_not_forwarded(self):
        data = k.analyze(DONE + '\n' + TASK, TODAY)
        rows = list(k.context(data, 'T001'))
        self.assertIn('docs/decisions/ADR-001.md', rows)
        self.assertIn('docs/defects/DEF-001.md', rows)
        self.assertNotIn('docs/research/R001.md', rows)
        self.assertTrue(any('已归档' in row for row in rows))
        with self.assertRaises(ValueError):
            list(k.context(data, 'T999'))

    def test_formal_decision_and_research_are_checked(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        with TemporaryDirectory() as tmp:
            docs = Path(tmp)
            for folder in ('research', 'decisions', 'defects'):
                (docs / folder).mkdir()
            task = TASK.replace('R001', 'R002')
            result = k.analyze(ADOPTED + '\n' + task, TODAY)
            body = '# R002 示例\nhttps://example.org/\n'
            body += ''.join('## ' + name + '\n内容\n' for name in k.COLUMNS)
            body += '## 实验结论\n证据见实验记录\n'
            article = docs / 'research/R002.md'
            article.write_text(body, encoding='utf-8')
            decision = docs / 'decisions/ADR-001.md'
            (docs / 'defects/DEF-001.md').write_text('# DEF-001 示例\n', encoding='utf-8')
            for line in ('不采纳 R002', '采纳 R0020', '讨论采纳 R002'):
                decision.write_text(line + '\n## 异议记录\n', encoding='utf-8')
                with self.assertRaises(ValueError):
                    k.validate(docs, result)
            decision.write_text('采纳 R002\n## 异议记录\n', encoding='utf-8')
            k.validate(docs, result)
            article.write_text(body.replace('## 最小实验\n内容', '## 最小实验'), encoding='utf-8')
            with self.assertRaises(ValueError):
                k.validate(docs, result)
