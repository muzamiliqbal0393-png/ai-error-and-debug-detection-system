from ml.datasets.adapters.base import BaseAdapter, read_json_records, first
from ml.datasets.schema import make_record


class CodeXGLUEAdapter(BaseAdapter):
    name = "codexglue"

    def records(self):
        paths = [p for p in self.root.rglob("*.jsonl") if any(word in p.name.lower() for word in ("train", "valid", "test"))]
        if not paths:
            raise FileNotFoundError("No CodeXGLUE JSONL files found. Use the official defect-detection data release.")
        for path in sorted(paths):
            for index, item in enumerate(read_json_records(path)):
                code = first(item, "func", "code", "function")
                if code is None:
                    continue
                target = first(item, "target", "label", default=0)
                label = "security" if str(target) == "1" else "no_error"
                yield make_record(dataset=self.name, source_id=f"{path.name}:{first(item, 'idx', default=index)}",
                    language="C", buggy_code=code, fixed_code=None, error_type=label,
                    explanation="CodeXGLUE defect-detection binary label; this source does not provide a repair pair.",
                    label_source="dataset_target", metadata={"split_origin": path.stem, "target": target})
