from ml.datasets.schema import make_record
from ml.datasets.adapters.base import BaseAdapter


class QuixBugsAdapter(BaseAdapter):
    name = "quixbugs"

    def records(self):
        pairs = [
            ("Python", self.root / "python_programs", self.root / "correct_python_programs"),
            ("Java", self.root / "java_programs", self.root / "correct_java_programs"),
        ]
        found = False
        for language, buggy_dir, fixed_dir in pairs:
            if not buggy_dir.exists():
                continue
            for buggy in sorted(buggy_dir.iterdir()):
                fixed = fixed_dir / buggy.name
                if buggy.is_file() and fixed.exists() and buggy.suffix in {".py", ".java"}:
                    found = True
                    yield make_record(dataset=self.name, source_id=f"{language}/{buggy.stem}", language=language,
                        buggy_code=buggy.read_text(errors="replace"), fixed_code=fixed.read_text(errors="replace"),
                        error_type="logic", explanation="QuixBugs buggy/correct program pair.",
                        label_source="dataset_structure", metadata={"buggy_path": str(buggy), "fixed_path": str(fixed)})
        if not found:
            raise FileNotFoundError("QuixBugs python_programs/correct_python_programs or java_programs/correct_java_programs pairs were not found under the selected root.")
