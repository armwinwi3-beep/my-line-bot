"""Read every matching row from Supabase.

Supabase returns at most 1,000 rows per request, so a plain select silently
drops the newest rows once a user has more than that. Read in pages instead.
"""

PAGE_SIZE = 1000


def all_rows(make_query, order_by="id", page_size=PAGE_SIZE):
    """make_query() must return a fresh filtered select each time it is called."""
    output, offset = [], 0
    while True:
        batch = make_query().order(order_by).range(offset, offset + page_size - 1).execute().data or []
        output.extend(batch)
        if len(batch) < page_size:
            return output
        offset += page_size
