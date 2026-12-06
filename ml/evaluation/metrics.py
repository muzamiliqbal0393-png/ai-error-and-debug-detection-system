from sklearn.metrics import classification_report, confusion_matrix, precision_recall_fscore_support

LABELS = ["syntax", "runtime", "logic", "security", "no_error"]


def classification_metrics(targets, predictions, labels=LABELS):
    macro = precision_recall_fscore_support(targets, predictions, labels=labels, average="macro", zero_division=0)
    weighted = precision_recall_fscore_support(targets, predictions, labels=labels, average="weighted", zero_division=0)
    return {
        "records": len(targets), "labels": labels,
        "precision_macro": macro[0], "recall_macro": macro[1], "f1_macro": macro[2],
        "precision_weighted": weighted[0], "recall_weighted": weighted[1], "f1_weighted": weighted[2],
        "confusion_matrix": confusion_matrix(targets, predictions, labels=labels).tolist(),
        "classification_report": classification_report(targets, predictions, labels=labels, output_dict=True, zero_division=0),
    }
