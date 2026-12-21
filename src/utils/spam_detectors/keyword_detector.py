"""Keyword-based spam detector."""

import json
import os
import re
import tempfile
import threading
from typing import List, Optional, Tuple

from telebot.types import Message

from src.config import logger
from src.utils.spam_detector_base import SpamDetectorBase


class KeywordSpamDetector(SpamDetectorBase):
    """Spam detector using keyword matching with optimized regex."""

    def __init__(self, keywords_file: str = "./data/spam_keywords.json", *, create_missing: bool = True):
        self.keywords_file = keywords_file
        self.lock = threading.Lock()
        self._keyword_pattern = None
        self._keywords_cache = None
        self._normalized = None
        self._cache_timestamp = None
        if create_missing:
            self._ensure_file_exists()
        else:
            self._load_keywords()

    def _ensure_file_exists(self):
        """Ensure the keywords file exists."""
        os.makedirs(os.path.dirname(self.keywords_file) or '.', exist_ok=True)
        if not os.path.exists(self.keywords_file):
            self._save_keywords({"keywords": []})

    def _load_keywords(self) -> dict:
        """Load keywords from JSON file."""
        with open(self.keywords_file, 'r', encoding='utf-8') as f:
            data = json.load(f)
        if (not isinstance(data, dict) or not isinstance(data.get("keywords"), list)
                or not all(isinstance(word, str) for word in data["keywords"])):
            raise ValueError("Invalid keyword file")
        return data

    def _save_keywords(self, data: dict):
        """Publish a complete file on the same filesystem, including on Windows."""
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', delete=False,
                                             dir=os.path.dirname(self.keywords_file) or '.', suffix='.tmp') as f:
                temporary = f.name
                json.dump(data, f, ensure_ascii=False, indent=2)
            os.replace(temporary, self.keywords_file)
            temporary = None
            self._invalidate_cache()
        finally:
            if temporary is not None:
                os.unlink(temporary)

    def _invalidate_cache(self):
        """Reload on the next check even when the filesystem timestamp is unchanged."""
        self._cache_timestamp = None

    def _build_pattern(self, keywords: List[str]) -> Optional[re.Pattern]:
        """
        Build an optimized regex pattern for all keywords.
        Uses fuzzy matching (substring match) and case-insensitive matching.
        """
        if not keywords:
            return None

        # Escape special regex characters in keywords
        escaped_keywords = [re.escape(kw) for kw in keywords if kw.strip()]
        if not escaped_keywords:
            return None

        # Join with OR operator for fuzzy/substring matching
        # No word boundaries - will match anywhere in the text
        pattern_str = '|'.join(escaped_keywords)

        try:
            return re.compile(pattern_str, re.IGNORECASE)
        except re.error as e:
            logger.error(f"Failed to compile keyword pattern: {e}")
            return None

    def detect(self, message: Message) -> Tuple[bool, Optional[dict]]:
        """
        Check if message contains any spam keyword.
        
        Args:
            message: Telegram message to check
            
        Returns:
            Tuple of (is_spam, info_dict)
            - is_spam: True if spam detected
            - info_dict: {"method": "keyword", "matched": "keyword"}
        """
        matched_keyword = self._check_message_text(message.text or getattr(message, 'caption', None) or '')

        if matched_keyword:
            return True, {
                "method": "keyword",
                "matched": matched_keyword,
                "detector": self.get_name()
            }

        return False, None

    def _check_message_text(self, text: str) -> Optional[str]:
        """
        Check if text contains any spam keyword using optimized regex matching.
        Returns the matched keyword if found, None otherwise.
        """
        if not text:
            return None

        # Keep the last usable snapshot if an external file edit is incomplete.
        with self.lock:
            try:
                current_mtime = os.stat(self.keywords_file).st_mtime_ns
                if current_mtime != self._cache_timestamp:
                    keywords = self._load_keywords()["keywords"]
                    self._keyword_pattern = self._build_pattern(keywords)
                    self._keywords_cache = keywords
                    self._normalized = None
                    self._cache_timestamp = current_mtime
            except (OSError, ValueError) as exc:
                logger.error("Failed to load spam keywords: %s", exc)
            pattern, keywords = self._keyword_pattern, self._keywords_cache

        if pattern is None:
            return None

        # Use regex to find match (single pass, very fast)
        match = pattern.search(text)
        if match:
            # Find which keyword was matched by comparing with cached keywords
            matched_text = match.group(0)
            for keyword in keywords:
                if keyword.lower() == matched_text.lower():
                    return keyword
            # If exact match not found, return the matched text
            return matched_text

        return None

    def match_normalized(self, text, normalize):
        """Use the snapshot loaded during the preceding literal keyword check."""
        with self.lock:
            if self._normalized is None:
                mapping = {normalize(word): word for word in self._keywords_cache or []}
                mapping.pop('', None)
                self._normalized = self._build_pattern(list(mapping)), mapping
            pattern, mapping = self._normalized
        match = pattern and pattern.search(normalize(text))
        return mapping.get(match.group(0)) if match else None

    def get_name(self) -> str:
        """Get the detector name."""
        return "Keyword Detector"

    # Management methods for keywords
    def update_keywords(self, keywords: List[str], *, delete: bool = False) -> Tuple[List[str], bool]:
        """Apply one batch under the same lock as Telegram menu changes."""
        with self.lock:
            data = self._load_keywords()
            original = data["keywords"]
            if delete:
                # Legacy files may contain significant spaces around a word.
                requested = set(keywords)
                updated = [word for word in original if word not in requested]
            else:
                requested = dict.fromkeys(word.strip() for word in keywords if word.strip())
                existing = set(original)
                updated = original + [word for word in requested if word not in existing]
            if updated == original:
                return original, False
            data["keywords"] = updated
            self._save_keywords(data)
            return updated, True

    def add_keyword(self, keyword: str) -> bool:
        """Add a spam keyword."""
        return self.update_keywords([keyword])[1]

    def remove_keyword(self, keyword: str) -> bool:
        """Remove a spam keyword."""
        return self.update_keywords([keyword], delete=True)[1]

    def get_all_keywords(self) -> List[str]:
        """Get all spam keywords."""
        with self.lock:
            return self._load_keywords()["keywords"]

    def get_keyword_count(self) -> int:
        """Get total number of keywords."""
        return len(self.get_all_keywords())
