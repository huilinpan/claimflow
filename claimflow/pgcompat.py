"""psycopg3 适配层：让 storage.py 的 SQLite 风格 SQL 可以复用。

只做三件事：
- 把 `?` 占位符翻译成 psycopg 的 `%s`；
- 把 SQLite 的 `INTEGER PRIMARY KEY AUTOINCREMENT` 翻译成 `BIGSERIAL`；
- 提供同时支持 `row["col"]` 和 `row[0]` 的行对象。
"""

import psycopg
from psycopg.rows import dict_row


class PgRow(dict):
    """兼容 sqlite3.Row 的取值方式：既支持列名，也支持整数下标。"""

    def __getitem__(self, key):
        if isinstance(key, int):
            return list(self.values())[key]
        return super().__getitem__(key)


def _translate(sql):
    return sql.replace("?", "%s").replace(
        "INTEGER PRIMARY KEY AUTOINCREMENT", "BIGSERIAL PRIMARY KEY"
    )


def _split_script(script):
    return [statement.strip() for statement in script.split(";") if statement.strip()]


class PgCursor:
    def __init__(self, cursor):
        self._cursor = cursor

    def execute(self, sql, params=()):
        self._cursor.execute(_translate(sql), params)
        return self

    def executemany(self, sql, params_seq):
        self._cursor.executemany(_translate(sql), params_seq)
        return self

    def executescript(self, script):
        for statement in _split_script(script):
            self._cursor.execute(_translate(statement))
        return self

    def fetchone(self):
        row = self._cursor.fetchone()
        return PgRow(row) if row is not None else None

    def fetchall(self):
        return [PgRow(row) for row in self._cursor.fetchall()]

    def __iter__(self):
        for row in self._cursor:
            yield PgRow(row)

    @property
    def rowcount(self):
        return self._cursor.rowcount

    def close(self):
        self._cursor.close()


class PgConnection:
    is_postgres = True

    def __init__(self, url):
        self._conn = psycopg.connect(url, row_factory=dict_row)

    def cursor(self):
        return PgCursor(self._conn.cursor())

    def execute(self, sql, params=()):
        return PgCursor(self._conn.cursor()).execute(sql, params)

    def executemany(self, sql, params_seq):
        return PgCursor(self._conn.cursor()).executemany(sql, params_seq)

    def executescript(self, script):
        for statement in _split_script(script):
            self.execute(statement)

    def commit(self):
        self._conn.commit()

    def rollback(self):
        self._conn.rollback()

    def close(self):
        self._conn.close()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        if exc_type:
            self._conn.rollback()
        self._conn.close()


def connect(url):
    return PgConnection(url)
