import unittest
from types import SimpleNamespace

from db_pages import all_rows


class FakeQuery:
    def __init__(self, rows, limit):
        self.rows, self.limit, self.start, self.end = rows, limit, 0, None

    def order(self, column):
        self.rows = sorted(self.rows, key=lambda r: r[column]); return self

    def range(self, start, end):
        self.start, self.end = start, end; return self

    def execute(self):
        # Like Supabase: never more than `limit` rows, whatever the range asks for.
        return SimpleNamespace(data=self.rows[self.start:self.end + 1][:self.limit])


class AllRowsTest(unittest.TestCase):
    def test_reads_past_the_server_row_limit(self):
        rows = [{"id": i} for i in range(1, 1004)]
        result = all_rows(lambda: FakeQuery(rows, 1000))
        self.assertEqual(len(result), 1003)
        self.assertEqual(result[-1]["id"], 1003)

    def test_small_and_empty_tables(self):
        self.assertEqual(len(all_rows(lambda: FakeQuery([{"id": 1}], 1000))), 1)
        self.assertEqual(all_rows(lambda: FakeQuery([], 1000)), [])

    def test_exact_page_boundary(self):
        rows = [{"id": i} for i in range(1, 2001)]
        self.assertEqual(len(all_rows(lambda: FakeQuery(rows, 1000))), 2000)


if __name__ == "__main__":
    unittest.main()
