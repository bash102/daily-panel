"""M7 mood recognition (SPEC 2.1): speech-to-text + Claude label,
a local keyword pre-match, spend logging/cap, and offline reprocessing.

    from zozobox.mood import CloudMoodClassifier, reprocess_pending
    clf = CloudMoodClassifier.from_store(store)   # engine mood_classifier
    reprocess_pending(store, clf)                        # or: python -m zozobox.mood reprocess
"""

from .classifier import MOOD_CONFIG_ERROR, FailedResult, CloudMoodClassifier
from .errors import ServiceUnavailable
from .keywords import has_speech, keyword_match
from .labeler import ClaudeMoodLabeler, FakeLabeler, Label, MoodLabeler
from .reprocess import (
    MOOD_REPROCESS_FAILED, ReprocessReport, reprocess_pending, unmatched_pending,
)
from .spend import (
    SPEND, SPEND_CAP_REACHED, SpendItem, SpendLedger, anthropic_cost, whisper_cost,
)
from .stt import CloudTranscriber, FakeTranscriber, Transcriber, Transcript

__all__ = [
    "CloudMoodClassifier", "FailedResult", "MOOD_CONFIG_ERROR",
    "MOOD_REPROCESS_FAILED", "ServiceUnavailable", "has_speech", "keyword_match",
    "ClaudeMoodLabeler", "FakeLabeler", "Label", "MoodLabeler",
    "ReprocessReport", "reprocess_pending", "unmatched_pending",
    "SPEND", "SPEND_CAP_REACHED", "SpendItem", "SpendLedger", "anthropic_cost",
    "whisper_cost", "CloudTranscriber", "FakeTranscriber", "Transcriber", "Transcript",
]
