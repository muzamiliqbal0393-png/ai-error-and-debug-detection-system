import json
from ml.datasets.adapters.base import BaseAdapter
from ml.datasets.schema import make_record, normalize_label


class BugsInPyAdapter(BaseAdapter):
    name = "bugsinpy"

    def records(self):
        pairs = []
        # Released checkouts/normalized exports commonly use these explicit names.
        for buggy in self.root.rglob("buggy.py"):
            fixed = buggy.with_name("fixed.py")
            if fixed.exists():
                pairs.append((buggy, fixed))
        for buggy in self.root.rglob("bug_buggy.py"):
            fixed = buggy.with_name("bug_fixed.py")
            if fixed.exists():
                pairs.append((buggy, fixed))
        normalized = list(self.root.rglob("pairs.jsonl"))
        if not pairs and not normalized:
            raise FileNotFoundError("No BugsInPy buggy.py/fixed.py or bug_buggy.py/bug_fixed.py pairs found. Use the project checkout instructions or supply pairs.jsonl.")
        for buggy, fixed in sorted(set(pairs)):
            info = {}
            info_path = buggy.parent / "bug.info"
            if info_path.exists():
                try:
                    info = json.loads(info_path.read_text(errors="replace"))
                except json.JSONDecodeError:
                    info = {}
            exception = str(info.get("exception", info.get("error_type", "logic")))
            yield make_record(dataset=self.name, source_id=str(buggy.parent.relative_to(self.root)), language="Python",
                buggy_code=buggy.read_text(errors="replace"), fixed_code=fixed.read_text(errors="replace"),
                error_type=normalize_label(exception), explanation=info.get("description", f"BugsInPy reported exception: {exception}"),
                label_source="bug_info" if info else "dataset_pair_default", metadata={"bug_info": info})
        from ml.datasets.adapters.base import read_json_records, first
        for path in normalized:
            for index, item in enumerate(read_json_records(path)):
                yield make_record(dataset=self.name, source_id=f"{path.name}:{index}", language="Python",
                    buggy_code=first(item, "buggy_code", "buggy"), fixed_code=first(item, "fixed_code", "fixed"),
                    error_type=first(item, "error_type", default="logic"), explanation=first(item, "explanation", default=""),
                    label_source="normalized_export")
