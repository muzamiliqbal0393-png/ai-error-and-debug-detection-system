from ml.datasets.adapters.base import BaseAdapter, read_json_records, first
from ml.datasets.schema import make_record


class BigVulAdapter(BaseAdapter):
    name = "big-vul"

    def records(self):
        paths = list(self.files(("*.csv", "*.jsonl", "*.json")))
        if not paths:
            raise FileNotFoundError("No Big-Vul CSV/JSON release file found under the selected root.")
        for path in sorted(paths):
            for index, item in enumerate(read_json_records(path)):
                before = first(item, "func_before", "function_before", "vulnerable_func", "func", "code")
                after = first(item, "func_after", "function_after", "fixed_func", "patched_func")
                if before is None:
                    continue
                cwe = first(item, "CWE ID", "cwe_id", "cwe", default="")
                target = first(item, "vul", "label", "target", default=1)
                label = "security" if str(target).lower() not in {"0", "false", "none"} else "no_error"
                yield make_record(dataset="big-vul", source_id=f"{path.name}:{first(item, 'index', default=index)}",
                    language="C/C++", buggy_code=before, fixed_code=after, error_type=label,
                    explanation=f"Big-Vul vulnerability record {cwe}".strip(), label_source="dataset_label",
                    metadata={"cve": first(item, "CVE ID", "cve", default=""), "cwe": cwe,
                              "project": first(item, "project", default="")})
