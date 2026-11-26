"""兼容别名：复看结论模型的可能命名。"""
from .review_models import ReviewConclusion

Conclusion = ReviewConclusion
CameraReview = ReviewConclusion
ReviewRecord = ReviewConclusion
WatchConclusion = ReviewConclusion

__all__ = ["ReviewConclusion", "Conclusion", "CameraReview",
           "ReviewRecord", "WatchConclusion"]
