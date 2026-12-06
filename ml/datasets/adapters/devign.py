from ml.datasets.adapters.base import BaseAdapter, read_json_records, first
from ml.datasets.schema import make_record


class DevignAdapter(BaseAdapter):
    name = "devign"

    def records(self):
        paths = list(self.files(("*.json", "*.jsonl")))
        if not paths:
            raise FileNotFoundError("No Devign JSON/JSONL release files found under the selected root.")
        for path in sorted(paths):
            for index, item in enumerate(read_json_records(path)):
                code = first(item, "function", "func", "code", "functionSource")
                if code is None:
                    continue
                target = first(item, "target", "label", "y", default=0)
                yield make_record(dataset=self.name, source_id=f"{path.name}:{index}", language="C",
                    buggy_code=code, error_type="security" if str(target) == "1" else "no_error",
                    explanation="Devign function-level vulnerability label; no fixed function is assumed.",
                    label_source="dataset_target", metadata={"project": first(item, "project", default=""), "target": target})
