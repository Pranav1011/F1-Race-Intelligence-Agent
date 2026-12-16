"""
F1 RIA Query Preprocessing Module

Provides fuzzy matching, query expansion, intent classification,
and query history/suggestions for preprocessing user queries.
"""

from preprocessing.fuzzy_matcher import FuzzyMatcher, MatchResult
from preprocessing.intent_classifier import ClassifiedIntent, IntentClassifier
from preprocessing.query_expander import ExpandedQuery, QueryExpander
from preprocessing.query_history import (
    QueryHistoryEntry,
    QueryHistoryManager,
    QuerySuggestion,
    get_history_manager,
)
from preprocessing.query_preprocessor import PreprocessedQuery, QueryPreprocessor

__all__ = [
    "QueryPreprocessor",
    "PreprocessedQuery",
    "FuzzyMatcher",
    "MatchResult",
    "QueryExpander",
    "ExpandedQuery",
    "IntentClassifier",
    "ClassifiedIntent",
    "QueryHistoryManager",
    "QueryHistoryEntry",
    "QuerySuggestion",
    "get_history_manager",
]
