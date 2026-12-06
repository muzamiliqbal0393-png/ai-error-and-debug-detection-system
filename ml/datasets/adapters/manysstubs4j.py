from ml.datasets.adapters.base import BaseAdapter, read_json_records, first
from ml.datasets.schema import make_record


class ManySStuBs4JAdapter(BaseAdapter):
    name = "manysstubs4j"

    def records(self):
        paths = list(self.files(("*.json", "*.jsonl")))
        if not paths:
            raise FileNotFoundError("No ManySStuBs4J sstubs JSON file found under the selected root.")
        for path in sorted(paths):
            for index, item in enumerate(read_json_records(path)):
                before = first(item, "sourceBeforeFix", "buggyCode", "before", "buggy")
                after = first(item, "sourceAfterFix", "fixedCode", "after", "fixed")
                if before is None:
                    continue
                bug_type = first(item, "bugType", "bug_type", default="logic")
                yield make_record(dataset=self.name, source_id=f"{path.name}:{index}", language="Java",
                    buggy_code=before, fixed_code=after, error_type="runtime" if any(x in str(bug_type).lower() for x in ("null", "index", "exception")) else "logic",
                    explanation=f"ManySStuBs4J mined fix: {bug_type}", label_source="dataset_bug_type_heuristic",
                    metadata={"bug_type": bug_type, "project": first(item, "projectName", "project", default=""),
                              "commit": first(item, "commitSHA", "commit", default="")})
