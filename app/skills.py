import re
from pathlib import Path


class Skills:
    def __init__(self, directory: Path):
        self.items = {}
        for path in sorted(directory.glob('*/SKILL.md')):
            content = path.read_text(encoding='utf-8')
            name = re.search(r'^name:\s*(.+)$', content, re.MULTILINE)
            description = re.search(r'^description:\s*(.+)$', content, re.MULTILINE)
            if not name or not description or not re.fullmatch(r'[a-z0-9-]+', name.group(1).strip()):
                raise ValueError(f'Invalid skill metadata: {path.name}')
            key = name.group(1).strip()
            if key in self.items:
                raise ValueError('Duplicate skill name')
            self.items[key] = {'name': key, 'description': description.group(1).strip(), 'content': content}

    def catalog(self) -> list[dict]:
        return [{'name': item['name'], 'description': item['description']} for item in self.items.values()]

    def read(self, name: str) -> str:
        if name not in self.items:
            raise ValueError('Unknown skill')
        return self.items[name]['content']
