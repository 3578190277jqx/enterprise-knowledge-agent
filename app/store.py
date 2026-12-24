"""SQLite owns state; the model never directly writes or submits an application."""
import hmac
import json
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from pathlib import Path


def local_today() -> date:
    return datetime.now(timezone(timedelta(hours=8))).date()


def _now_iso() -> str:
    return datetime.now(timezone(timedelta(hours=8))).isoformat(timespec='seconds')


class Store:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connection() as db:
            db.execute('PRAGMA journal_mode=WAL')
            db.execute('PRAGMA synchronous=NORMAL')
            db.executescript('''
                CREATE TABLE IF NOT EXISTS employees (id TEXT PRIMARY KEY, remaining_days INTEGER NOT NULL);
                INSERT OR IGNORE INTO employees VALUES ('E001', 10);
                CREATE TABLE IF NOT EXISTS drafts (
                    id TEXT PRIMARY KEY, employee_id TEXT NOT NULL, start_date TEXT NOT NULL,
                    days INTEGER NOT NULL, reason TEXT NOT NULL, token TEXT NOT NULL, status TEXT NOT NULL,
                    created_at TEXT, updated_at TEXT);
                CREATE TABLE IF NOT EXISTS runs (id TEXT PRIMARY KEY, payload TEXT NOT NULL);
            ''')
            columns = {row['name'] for row in db.execute('PRAGMA table_info(drafts)').fetchall()}
            if 'created_at' not in columns:
                db.execute('ALTER TABLE drafts ADD COLUMN created_at TEXT')
            if 'updated_at' not in columns:
                db.execute('ALTER TABLE drafts ADD COLUMN updated_at TEXT')
            db.execute('CREATE INDEX IF NOT EXISTS idx_drafts_status ON drafts(status)')

    @contextmanager
    def connection(self):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA busy_timeout=10000')
        try:
            with db:
                yield db
        finally:
            db.close()

    def balance(self) -> dict:
        with self.connection() as db:
            row = db.execute("SELECT id, remaining_days FROM employees WHERE id='E001'").fetchone()
        if row is None:
            raise LookupError('演示员工不存在')
        return {'employee_id': row['id'], 'remaining_days': row['remaining_days']}

    def create_draft(self, start_date: str, days: int, reason: str) -> dict:
        if type(days) is not int or not 1 <= days <= 30:
            raise ValueError('days 必须是 1 到 30 的整数')
        try:
            start = date.fromisoformat(start_date)
        except (TypeError, ValueError):
            raise ValueError('start_date 必须是 YYYY-MM-DD') from None
        if start.isoformat() != start_date or start < local_today():
            raise ValueError('开始日期必须是今天或未来的 YYYY-MM-DD')
        if not isinstance(reason, str) or not reason.strip() or len(reason) > 200:
            raise ValueError('请填写 1 到 200 字的原因')
        if days > self.balance()['remaining_days']:
            raise ValueError('年假余额不足')
        draft_id, token = uuid.uuid4().hex, uuid.uuid4().hex
        now = _now_iso()
        clean_reason = reason.strip()
        with self.connection() as db:
            db.execute(
                'INSERT INTO drafts (id, employee_id, start_date, days, reason, token, status, created_at, updated_at) '
                'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)',
                (draft_id, 'E001', start_date, days, clean_reason, token, 'pending', now, now),
            )
        return {'draft_id': draft_id, 'employee_id': 'E001', 'start_date': start_date,
                'days': days, 'reason': clean_reason, 'confirmation_token': token, 'status': 'pending'}

    def get_draft(self, draft_id: str) -> dict:
        with self.connection() as db:
            row = db.execute('SELECT id, employee_id, start_date, days, reason, status '
                             'FROM drafts WHERE id=?', (draft_id,)).fetchone()
        if row is None:
            raise LookupError('申请不存在')
        return {'draft_id': row['id'], 'employee_id': row['employee_id'],
                'start_date': row['start_date'], 'days': row['days'],
                'reason': row['reason'], 'status': row['status']}

    def list_drafts(self, limit: int = 20, status: str | None = None) -> list[dict]:
        with self.connection() as db:
            if status:
                rows = db.execute(
                    'SELECT id, employee_id, start_date, days, reason, status, created_at, updated_at '
                    'FROM drafts WHERE status=? ORDER BY rowid DESC LIMIT ?',
                    (status, limit),
                ).fetchall()
            else:
                rows = db.execute(
                    'SELECT id, employee_id, start_date, days, reason, status, created_at, updated_at '
                    'FROM drafts ORDER BY rowid DESC LIMIT ?',
                    (limit,),
                ).fetchall()
        return [
            {
                'draft_id': row['id'],
                'employee_id': row['employee_id'],
                'start_date': row['start_date'],
                'days': row['days'],
                'reason': row['reason'],
                'status': row['status'],
                'created_at': row['created_at'],
                'updated_at': row['updated_at'],
            }
            for row in rows
        ]

    def confirm(self, draft_id: str, token: str) -> dict:
        with self.connection() as db:
            # Serialize both the balance check and status update in one transaction.
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT * FROM drafts WHERE id=?', (draft_id,)).fetchone()
            if row is None:
                raise LookupError('申请不存在')
            if not isinstance(token, str) or not token.isascii() or not hmac.compare_digest(row['token'], token):
                raise ValueError('确认令牌不正确')
            if row['status'] == 'cancelled':
                raise ValueError('该草稿已取消，无法确认提交')
            if row['status'] == 'pending':
                changed = db.execute('UPDATE employees SET remaining_days=remaining_days-? '
                                     'WHERE id=? AND remaining_days>=?',
                                     (row['days'], row['employee_id'], row['days'])).rowcount
                if not changed:
                    raise ValueError('年假余额不足，申请未提交')
                db.execute("UPDATE drafts SET status='submitted', updated_at=? WHERE id=?",
                           (_now_iso(), draft_id))
            remaining = db.execute('SELECT remaining_days FROM employees WHERE id=?', (row['employee_id'],)).fetchone()[0]
        return {'draft_id': draft_id, 'status': 'submitted', 'remaining_days': remaining}

    def cancel_draft(self, draft_id: str, token: str) -> dict:
        with self.connection() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT * FROM drafts WHERE id=?', (draft_id,)).fetchone()
            if row is None:
                raise LookupError('申请不存在')
            if not isinstance(token, str) or not token.isascii() or not hmac.compare_digest(row['token'], token):
                raise ValueError('确认令牌不正确')
            if row['status'] == 'submitted':
                raise ValueError('申请已提交，无法取消')
            if row['status'] == 'pending':
                db.execute("UPDATE drafts SET status='cancelled', updated_at=? WHERE id=?",
                           (_now_iso(), draft_id))
            remaining = db.execute('SELECT remaining_days FROM employees WHERE id=?', (row['employee_id'],)).fetchone()[0]
        return {'draft_id': draft_id, 'status': 'cancelled', 'remaining_days': remaining}

    def save_run(self, result: dict):
        with self.connection() as db:
            db.execute('INSERT OR REPLACE INTO runs VALUES (?, ?)',
                       (result['run_id'], json.dumps(result, ensure_ascii=False)))

    def list_runs(self, limit: int = 10) -> list[dict]:
        with self.connection() as db:
            rows = db.execute('SELECT payload FROM runs ORDER BY rowid DESC LIMIT ?', (limit,)).fetchall()
        summaries = []
        for row in rows:
            result = json.loads(row['payload'])
            summary = {name: result.get(name) for name in ('run_id', 'mode', 'status', 'duration_ms', 'model')}
            summary['answer_preview'] = result.get('answer', '')[:160]
            if result.get('created_at'):
                summary['created_at'] = result['created_at']
            summaries.append(summary)
        return summaries

    def get_run(self, run_id: str) -> dict:
        with self.connection() as db:
            row = db.execute('SELECT payload FROM runs WHERE id=?', (run_id,)).fetchone()
        if row is None:
            raise LookupError('运行记录不存在')
        return json.loads(row[0])
