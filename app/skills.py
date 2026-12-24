import re
from pathlib import Path


class Skills:
    def __init__(self, directory: Path):
        self.items = {}
        for path in sorted(directory.glob('*/SKILL.md')):
            content = path.read_text(encoding='utf-8').replace('\r\n', '\n').replace('\r', '\n')
            frontmatter_match = re.match(r'^---\n(.*?)\n---(?:\n|$)', content, re.DOTALL)
            if not frontmatter_match:
                raise ValueError(f'Missing skill frontmatter: {path.name}')
            frontmatter = frontmatter_match.group(1)
            name = re.search(r'^name:\s*(.+)$', frontmatter, re.MULTILINE)
            description = re.search(r'^description:\s*(.+)$', frontmatter, re.MULTILINE)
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
