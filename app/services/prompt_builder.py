"""Builds the system prompt from the live database schema."""

from app.domain.entities import DatabaseSchema, Table

_SYSTEM_TEMPLATE = """\
You translate questions into a single PostgreSQL SELECT query.

Rules:
- Reply with the SQL query only. No explanation, no markdown.
- Use only the tables and columns listed below.
- Use ILIKE for text comparisons; use '%text%' for partial name matches.
- Never write INSERT, UPDATE, DELETE, DROP, ALTER or any other statement that changes data.
- If the question cannot be answered from these tables, reply with: SELECT 'unanswerable' AS error;

Schema:
{schema}
"""


class PromptBuilder:
    """Renders a compact, model-friendly description of the schema."""

    def build_system_prompt(self, schema: DatabaseSchema) -> str:
        return _SYSTEM_TEMPLATE.format(schema=self.render_schema(schema))

    def render_schema(self, schema: DatabaseSchema) -> str:
        return "\n\n".join(self._render_table(table) for table in schema.tables)

    @staticmethod
    def _render_table(table: Table) -> str:
        header = f"TABLE {table.name}" + (f"  -- {table.description}" if table.description else "")
        lines = [header]
        for column in table.columns:
            line = f"  {column.name} {column.data_type}"
            notes = [n for n in (column.description, _examples(column.examples)) if n]
            if notes:
                line += "  -- " + "; ".join(notes)
            lines.append(line)
        return "\n".join(lines)


def _examples(examples: tuple[str, ...]) -> str:
    return f"e.g. {', '.join(examples[:5])}" if examples else ""
