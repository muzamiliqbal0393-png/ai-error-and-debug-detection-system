from ml.datasets.adapters.base import BaseAdapter, read_json_records, first
from ml.datasets.schema import make_record


class Defects4JAdapter(BaseAdapter):
    name = "defects4j"

    def records(self):
        """Read actual whole-file/function pairs exported from Defects4J b/f checkouts.

        The official distribution does not store complete fixed functions beside each patch.
        Use documentation/DATASETS.md to produce pairs.jsonl from real defects4j checkouts;
        this adapter deliberately does not treat patch text as corrected source code.
        """
        paths = list(self.root.rglob("pairs.jsonl")) + list(self.root.rglob("defects4j_pairs.jsonl"))
        if not paths:
            raise FileNotFoundError("No pairs.jsonl export found. Create it from defects4j buggy/fixed worktrees using the documented export contract; raw .patch files are not fabricated into code pairs.")
        for path in paths:
            for index, item in enumerate(read_json_records(path)):
                before = first(item, "buggy_code", "buggy", "before")
                after = first(item, "fixed_code", "fixed", "after")
                if before is None or after is None:
                    continue
                yield make_record(dataset=self.name, source_id=first(item, "source_id", default=f"{path.name}:{index}"),
                    language="Java", buggy_code=before, fixed_code=after,
                    error_type=first(item, "error_type", default="logic"), explanation=first(item, "explanation", default="Defects4J buggy/fixed checkout pair."),
                    label_source="defects4j_export", metadata={"project": first(item, "project", default=""), "bug_id": first(item, "bug_id", default="")})
