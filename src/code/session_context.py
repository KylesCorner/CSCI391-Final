"""In-process policy and typed historical evidence; never grants write permission."""
from dataclasses import dataclass, field
from copy import deepcopy
import re

_SESSION = re.compile(r'\b(?:for\s+(?:this|the current)\s+(?:conversation|session|chat)(?:\s+only)?|(?:this|the current)\s+(?:conversation|session|chat)\s+only|(?:do not|don\'t|never)\s+(?:save|store|persist|remember)\s+(?:this|that|my|any|the)\s+(?:preference|preferences|information|data|memory))\b', re.I)
_NO_PLAYLIST = re.compile(r'\b(?:do not|don\'t|never)\s+(?:\w+\s+){0,2}(?:modify|change|edit|create|delete|update|write to|add to|remove from)\s+(?:\w+\s+){0,3}playlists?\b|\b(?:do not|don\'t|never)\s+(?:save|store)\s+[^.!?]{0,100}\bor\s+(?:modify|change|edit|create|delete|update)\s+(?:\w+\s+){0,3}playlists?\b', re.I)
_RECALL = re.compile(r'\b(?:original constraints|earlier constraints|previous constraints|(?:first|last|earlier|previous)\b[^.!?]{0,90}\b(?:you|we)\s+(?:found|retrieved|listed|discussed|mentioned|identified)|(?:what|which)\b[^.!?]{0,100}\b(?:you|we)\s+(?:found|retrieved|listed|discussed|mentioned|identified)\b|(?:what|which)(?: [a-z]+){0,3} did (?:i|we|you) (?:say|ask|find|discuss|list|mention|retrieve|identify)|(?:remind me|recall)\b[^.!?]{0,80}\b(?:earlier|previous|original|conversation|session))', re.I)
_NEW = re.compile(r'\b(?:find|search|verify|look up|discover|recommend|add|create|remove|delete|update|refresh)\b', re.I)
PLAYLIST_WRITES = frozenset({'create_playlist','add_playlist_items','remove_playlist_items','delete_playlist','export_playlist'})


def recall_intent(prompt):
    """Narrow historical-reference recognition; compound fresh requests stay fresh."""
    if not _RECALL.search(prompt):
        return False
    # Ignore retrospective 'what did you find', not imperatives in other clauses.
    return not _NEW.search(re.sub(r'\b(?:what|which) did (?:i|we|you) (?:find|search|verify)\b', '', prompt, flags=re.I))


@dataclass
class SessionContext:
    private: bool = False
    no_playlist_writes: bool = False
    recordings: dict = field(default_factory=dict)
    nonrecording_ids: set = field(default_factory=set)
    wikipedia: set = field(default_factory=set)
    # Bounds are counts, not persistent storage. Most recent observations win.
    max_records: int = 1000

    def observe_request(self, prompt):
        self.private |= bool(_SESSION.search(prompt))
        self.no_playlist_writes |= bool(_NO_PLAYLIST.search(prompt))

    def denial(self, tool):
        if self.private and tool == 'note_preference':
            return 'Session-only instruction: persistent preference storage is prohibited. Do not retry; retain it in conversation only.'
        if self.no_playlist_writes and tool in PLAYLIST_WRITES:
            return 'Active session instruction prohibits playlist changes. Do not retry. Start a new conversation to change this policy.'
        return None

    def observe_evidence(self, evidence):
        for key, row in evidence.recordings.items():
            self.recordings.pop(key, None)
            self.recordings[key] = deepcopy(row)
        while len(self.recordings) > self.max_records:
            self.recordings.pop(next(iter(self.recordings)))
        self.nonrecording_ids.update(evidence.nonrecording_ids)
        self.wikipedia.update(evidence.wikipedia)
        for values in (self.nonrecording_ids, self.wikipedia):
            if len(values) > self.max_records:
                values.intersection_update(sorted(values)[-self.max_records:])

    def recall_evidence(self, current, history, prompt, log):
        """Historical provider rows only for explicit retrospective, tool-free turns.

        No strict-search certificates, historical-date evidence or write authorization
        are inherited. Past answers are evidence of what was said, not catalog facts.
        """
        if not recall_intent(prompt) or any(e.get('tool') != 'final_answer' for e in log):
            return False
        current.recordings = {**deepcopy(self.recordings), **current.recordings}
        current.nonrecording_ids.update(self.nonrecording_ids)
        current.wikipedia.update(self.wikipedia)
        current.conversation_recall = True
        prior = [{'role': m['role'], 'content': m['content'][:1200]}
                 for m in history if m.get('role') in {'user','assistant'} and not m.get('tool_calls')
                 and isinstance(m.get('content'),str)]
        # Preserve early constraints/results as well as recent dialogue.
        # Bound the judge payload independently of the model context projection.
        current.prior_messages = prior if len(prior) <= 8 else prior[:4] + prior[-4:]
        current.prior_messages_truncated = len(prior) > 8 or any(
            len(m.get('content','')) > 1200 for m in history
            if m.get('role') in {'user','assistant'} and isinstance(m.get('content'),str))
        current.applicable = True
        current.recording_scope = True
        return True
