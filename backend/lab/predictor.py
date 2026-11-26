"""按登记当时选定的面板，为同一趟生成裁减 / 全项两版预测。

这是演示用的同步预测：用同车型、带人工复看标签的历史班次训练两个
StandardScaler + LinearSVC。样本不足或缺读数时对应版本直接缺席，
由业务规则决定这一趟不计分，绝不阻塞读数登记和结论签收。
"""

from .rfe_ranker import SEED, InadequateSample

try:  # 保持与排名器一致的依赖栈
    import numpy as np
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler
    from sklearn.svm import LinearSVC
except Exception:  # pragma: no cover - 依赖始终写在 requirements 中
    np = None


def _fit_predict(rows, feature_ids, target):
    if np is None:
        raise InadequateSample("预测依赖未安装。")
    inputs, labels = [], []
    for run in rows:
        if run.camera_review is None:
            continue
        by_id = {mark.measure_id: mark.value for mark in run.marks}
        if not set(feature_ids).issubset(by_id):
            continue
        inputs.append([by_id[item] for item in feature_ids])
        labels.append(int(bool(run.camera_review)))
    if len(inputs) < 4 or len(set(labels)) != 2:
        raise InadequateSample("可用于单趟预测的两类历史样本不足。")
    if not set(target).issubset(set(feature_ids)):
        missing = sorted(set(feature_ids) - set(target))
        if missing:
            raise InadequateSample("本趟缺少该版本所需读数。")
    x = np.asarray(inputs)
    y = np.asarray(labels)
    model = make_pipeline(StandardScaler(),
                          LinearSVC(dual=False, class_weight="balanced", random_state=SEED)).fit(x, y)
    row = np.asarray([[target[item] for item in feature_ids]])
    return bool(int(model.predict(row)[0]))


def predict_versions(history, target_values, compact_ids, full_ids):
    """返回 {variant: bool}；无法生成的版本不出现在字典里（即“没存齐”）。"""
    versions = {}
    for variant, ids in (("compact", compact_ids), ("full", full_ids)):
        try:
            versions[variant] = _fit_predict(history, list(ids), target_values)
        except InadequateSample:
            continue
        except Exception:
            # 任何数值/拟合异常都按该版本缺席处理，不能影响登记主流程。
            continue
    return versions
