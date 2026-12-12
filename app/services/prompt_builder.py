"""Assembles the system prompt from config (role, reasoning steps, rules, edge cases, few-shots)
and the live database schema. No prompt text lives in code: it all comes from the runtime config."""

from app.domain.entities import DatabaseSchema, FewShotExample, PromptConfig, Table

_DIRECT_FORMAT = "Write only the final query inside <sql>...</sql>, ending with a semicolon. Write nothing else."


class PromptBuilder:
    def build_system_prompt(self, config: PromptConfig, schema: DatabaseSchema) -> str:
        cot = config.reasoning_mode == "cot"
        sections = [
            config.role,
            self._section("Database schema", self.render_schema(schema)),
        ]
        if cot:
            sections.append(self._section(
                "How to think (consider several candidate queries, then pick the best one)",
                _numbered(config.reasoning_steps),
            ))
        sections += [
            self._section("Rules", _numbered(config.rules)),
            self._section("Edge cases", _bullets(config.edge_cases)),
            self._section("Output format", config.output_format if cot else _DIRECT_FORMAT),
            self._section("Examples", "\n\n".join(self._render_example(s, cot) for s in config.few_shots)),
        ]
        return "\n\n".join(s for s in sections if s)

    def render_schema(self, schema: DatabaseSchema) -> str:
        return "\n\n".join(self._render_table(table) for table in schema.tables)

    @staticmethod
    def _section(title: str, body: str) -> str:
        return f"## {title}\n{body}" if body else ""

    @staticmethod
    def _render_example(shot: FewShotExample, cot: bool) -> str:
        thinking = f"<thinking>\n{shot.reasoning}\n</thinking>\n" if cot else ""
        return f"Question: {shot.question}\n{thinking}<sql>\n{shot.sql}\n</sql>"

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


def _numbered(items: tuple[str, ...]) -> str:
    return "\n".join(f"{i}. {item}" for i, item in enumerate(items, start=1))


def _bullets(items: tuple[str, ...]) -> str:
    return "\n".join(f"- {item}" for item in items)


def _examples(examples: tuple[str, ...]) -> str:
    return f"e.g. {', '.join(examples[:5])}" if examples else ""
