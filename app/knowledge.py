"""Small lexical RAG: Chinese bigrams + precomputed BM25 inverted index, no embedding service required."""
import math
import re
import unicodedata
from collections import Counter, defaultdict
from pathlib import Path


TOPIC_TERMS = {
    'leave': ('年假', '请假', '假期', '休假'),
    'expense': ('报销', '差旅', '餐补', '饭补', '餐费', '伙食', '发票', '凭证', '车票', '出差', '报账'),
}

QUERY_SYNONYMS = {
    '饭补': ('餐补',),
    '餐费': ('餐补',),
    '伙食费': ('餐补',),
    '伙食补贴': ('餐补',),
    '餐标': ('餐补',),
    '凭证': ('发票',),
    '票据': ('发票',),
    '单据': ('发票',),
    '车票': ('发票',),
    '资料': ('材料',),
    '清单': ('材料',),
    '理由': ('原因',),
    '事由': ('原因',),
    '休假': ('年假',),
    '倒休': ('年假',),
    '领导': ('主管',),
    '经理': ('主管',),
    '审批单': ('审批',),
    '报账': ('报销',),
}

SYNONYM_WEIGHT = 0.8
TITLE_BOOST = 0.25


def _topics(text: str) -> set[str]:
    return {topic for topic, terms in TOPIC_TERMS.items() if any(term in text for term in terms)}


def tokenize(text: str) -> list[str]:
    normalized = unicodedata.normalize('NFKC', text)
    tokens = re.findall(r'[a-z0-9]+', normalized.lower())
    for phrase in re.findall(r'[\u4e00-\u9fff]+', normalized):
        tokens.extend(phrase[i:i + 2] for i in range(len(phrase) - 1))
    return tokens


def _expand_query_weights(query: str) -> dict[str, float]:
    normalized = unicodedata.normalize('NFKC', query)
    weights: dict[str, float] = {token: 1.0 for token in tokenize(normalized)}
    for alias, targets in QUERY_SYNONYMS.items():
        if alias in normalized:
            for target in targets:
                for token in tokenize(target):
                    weights.setdefault(token, SYNONYM_WEIGHT)
    # A question word alone is not evidence of a policy topic.
    if '多少' in normalized and '餐补' in weights:
        weights.setdefault('标准', SYNONYM_WEIGHT)
    return weights


class Knowledge:
    def __init__(self, directory: Path):
        self.chunks: list[dict] = []
        self.documents: list[dict] = []
        for path in sorted(directory.glob('*.md')):
            raw = path.read_text(encoding='utf-8').replace('\r\n', '\n').replace('\r', '\n')
            if not raw.strip():
                continue
            lines = raw.splitlines()
            title = lines[0].lstrip('# ').strip() or path.stem
            paragraphs = raw.split('\n\n')
            current_section = ''
            doc_chunks = []
            for index, paragraph in enumerate(paragraphs[1:], 1):
                text = paragraph.strip()
                if not text:
                    continue
                if text.startswith('## '):
                    header_lines = text.splitlines()
                    current_section = header_lines[0].lstrip('# ').strip()
                    if len(header_lines) == 1:
                        continue
                    text = '\n'.join(header_lines[1:]).strip()
                    if not text:
                        continue
                chunk = {
                    'chunk_id': f'{path.stem}-{index}',
                    'source': path.name,
                    'title': title,
                    'text': text,
                }
                if current_section:
                    chunk['section'] = current_section
                self.chunks.append(chunk)
                doc_chunks.append(chunk)
            if doc_chunks:
                self.documents.append({
                    'source': path.name,
                    'title': title,
                    'chunk_count': len(doc_chunks),
                    'chunks': [
                        {'chunk_id': item['chunk_id'], 'preview': item['text'][:80]}
                        for item in doc_chunks
                    ],
                })

        self.counts = [Counter(tokenize(chunk['text'])) for chunk in self.chunks]
        self.lengths = [sum(count.values()) for count in self.counts]
        self.average_length = sum(self.lengths) / max(len(self.lengths), 1)
        self.title_tokens = [set(tokenize(chunk['title'])) for chunk in self.chunks]
        self.doc_topics = [_topics(chunk['title']) for chunk in self.chunks]

        inverted: dict[str, list[tuple[int, int]]] = defaultdict(list)
        for doc_index, count in enumerate(self.counts):
            for term, freq in count.items():
                inverted[term].append((doc_index, freq))
        self.inverted_index = dict(inverted)
        n = len(self.chunks)
        self.doc_freq = {term: len(postings) for term, postings in self.inverted_index.items()}
        self.idf = {
            term: math.log(1 + (n - df + 0.5) / (df + 0.5))
            for term, df in self.doc_freq.items()
        }

    def list_documents(self) -> list[dict]:
        """Return safe document catalog metadata without raw full-file contents."""
        return [
            {
                'source': doc['source'],
                'title': doc['title'],
                'chunk_count': doc['chunk_count'],
                'chunks': [dict(chunk) for chunk in doc['chunks']],
            }
            for doc in self.documents
        ]

    def search(self, query: str, top_k: int = 3) -> list[dict]:
        if not isinstance(query, str) or not query.strip() or top_k <= 0 or not self.chunks:
            return []
        normalized_query = unicodedata.normalize('NFKC', query)
        direct_tokens = set(tokenize(normalized_query))
        term_weights = _expand_query_weights(normalized_query)
        if not term_weights:
            return []

        query_topics = _topics(normalized_query)
        filter_topic = len(query_topics) == 1
        avg_len = max(self.average_length, 1)

        scores: dict[int, float] = defaultdict(float)
        for term, weight in term_weights.items():
            postings = self.inverted_index.get(term)
            if not postings:
                continue
            idf = self.idf[term]
            for doc_index, frequency in postings:
                # Known titles delimit policy scope; passage bodies still determine BM25 relevance.
                # Mixed queries and unclassified titles retain generic lexical retrieval.
                document_topics = self.doc_topics[doc_index]
                if filter_topic and document_topics and query_topics.isdisjoint(document_topics):
                    continue
                denominator = frequency + 1.5 * (0.25 + 0.75 * self.lengths[doc_index] / avg_len)
                scores[doc_index] += weight * idf * frequency * 2.5 / denominator

        scored = []
        for doc_index, score in scores.items():
            if score <= 0:
                continue
            title_overlap = len(direct_tokens & self.title_tokens[doc_index])
            total_score = score + TITLE_BOOST * title_overlap
            scored.append({**self.chunks[doc_index], 'score': round(total_score, 4)})
        scored.sort(key=lambda item: (-item['score'], item['chunk_id']))
        return scored[:top_k]
