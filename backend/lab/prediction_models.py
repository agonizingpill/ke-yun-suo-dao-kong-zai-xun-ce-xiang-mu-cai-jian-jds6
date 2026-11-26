"""兼容别名：预测记录模型的可能命名。"""
from .review_models import FactOrder, RunPrediction

Prediction = RunPrediction
PredictionVersion = RunPrediction
CameraPrediction = RunPrediction
RunVersionPrediction = RunPrediction

__all__ = ["RunPrediction", "Prediction", "PredictionVersion",
           "CameraPrediction", "FactOrder"]
