from ml.datasets.schema import clean_code, content_hash, make_record, normalize_label
from ml.preprocessing.preprocess import enrich, split_records


def sample(identifier, code="return sum(nums) / len(nums)", fixed="if not nums: return 0"):
    return make_record(dataset="unit_fixture", source_id=identifier, language="Python", buggy_code=code,
                       fixed_code=fixed, error_type="runtime", explanation="Hand-authored unit fixture, not an external dataset record")


def test_cleaning_labels_and_hash_are_deterministic():
    assert clean_code("a = 1\r\nb = 2  \r\n") == "a = 1\nb = 2"
    assert normalize_label("CWE-89") == "security"
    assert normalize_label("0") == "no_error"
    assert normalize_label("NullPointerException") == "runtime"
    assert content_hash("python", "a  =  1") == content_hash("python", "a = 1")


def test_enrichment_adds_tokens_ast_and_content_group():
    record = enrich(sample("one"))
    assert "return" in record["tokens"]
    assert record["ast_status"] == "generated"
    assert record["content_hash"] and record["group_hash"]
    assert record["label_source"] == "dataset"


def test_grouped_split_prevents_same_code_leakage():
    records = [enrich(sample(f"{i}-{variant}", code=f"def f_{i}():\n    return {i}", fixed=f"def f_{i}():\n    return {i + 1}")) for i in range(8) for variant in range(2)]
    splits = split_records(records, seed=7)
    train_groups = {r["group_hash"] for r in splits["train"]}
    assert train_groups.isdisjoint({r["group_hash"] for r in splits["validation"]})
    assert train_groups.isdisjoint({r["group_hash"] for r in splits["test"]})
    assert sum(map(len, splits.values())) == len(records)
