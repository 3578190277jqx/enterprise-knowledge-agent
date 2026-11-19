"""Small lexical RAG: Chinese bigrams + BM25, no embedding service required."""
import math
import re
from collections import Counter
from pathlib import Path


TOPIC_TERMS = {
    'leave': ('年假', '请假', '假期'),
    'expense': ('报销', '差旅', '餐补', '发票'),
}


def _topics(text: str) -> set[str]:
    return {topic for topic, terms in TOPIC_TERMS.items() if any(term in text for term in terms)}


def tokenize(text: str) -> list[str]:
    tokens = re.findall(r'[a-z0-9]+', text.lower())
    for phrase in re.findall(r'[\u4e00-\u9fff]+', text):
        tokens.extend(phrase[i:i + 2] for i in range(len(phrase) - 1))
    return tokens


class Knowledge:
    def __init__(self, directory: Path):
        self.chunks = []
        for path in sorted(directory.glob('*.md')):
            title = path.read_text(encoding='utf-8').splitlines()[0].lstrip('# ')
            paragraphs = path.read_text(encoding='utf-8').split('\n\n')
            for index, paragraph in enumerate(paragraphs[1:], 1):
                if paragraph.strip():
                    self.chunks.append({'chunk_id': f'{path.stem}-{index}', 'source': path.name,
                                        'title': title, 'text': paragraph.strip()})
        self.counts = [Counter(tokenize(chunk['text'])) for chunk in self.chunks]
        self.lengths = [sum(count.values()) for count in self.counts]
        self.average_length = sum(self.lengths) / max(len(self.lengths), 1)

    def search(self, query: str) -> list[dict]:
        words = set(tokenize(query))
        query_topics = _topics(query)
        scored = []
        n = len(self.chunks)
        for chunk, counts, length in zip(self.chunks, self.counts, self.lengths):
            # Known titles delimit policy scope; passage bodies still determine BM25 relevance.
            # Mixed queries and unclassified titles retain generic lexical retrieval.
            document_topics = _topics(chunk['title'])
            if len(query_topics) == 1 and document_topics and query_topics.isdisjoint(document_topics):
                continue
            score = 0.0
            for word in words:
                frequency = counts[word]
                if not frequency:
                    continue
                document_frequency = sum(word in count for count in self.counts)
                idf = math.log(1 + (n - document_frequency + .5) / (document_frequency + .5))
                denominator = frequency + 1.5 * (.25 + .75 * length / max(self.average_length, 1))
                score += idf * frequency * 2.5 / denominator
            if score > 0:
                scored.append({**chunk, 'score': round(score, 4)})
        return sorted(scored, key=lambda item: item['score'], reverse=True)[:3]
