from sqlalchemy.dialects import mssql
from sqlalchemy.schema import CreateTable

from app.database import Base


def test_all_tables_compile_for_sql_server():
    dialect = mssql.dialect()
    statements = [str(CreateTable(table).compile(dialect=dialect)) for table in Base.metadata.sorted_tables]
    assert len(statements) >= 16
    assert all("CREATE TABLE" in statement for statement in statements)

