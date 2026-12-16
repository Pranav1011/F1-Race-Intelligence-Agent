"""
Content Ingestion Module

Handles ingestion of text content into the RAG system:
- FIA regulations (sporting and technical)
- Race reports and articles
- Historical data from Ergast API
"""

from ingestion.content.ergast import ErgastIngester
from ingestion.content.regulations import RegulationsIngester

__all__ = ["RegulationsIngester", "ErgastIngester"]
