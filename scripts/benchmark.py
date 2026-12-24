"""Quantitative retrieval, latency, and concurrency benchmark harness (offline, stdlib only)."""
import argparse
import json
import math
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.agent import Agent
from app.config import Settings
from app.knowledge import Knowledge, _topics
from app.store import Store

RETRIEVAL_BENCH = [
    ('年假申请需要哪些信息', 'leave-1', 'leave.md'),
    ('休假要写什么理由', 'leave-1', 'leave.md'),
    ('申请年假要准备哪些事由', 'leave-1', 'leave.md'),
    ('草稿会不会扣减余额', 'leave-1', 'leave.md'),
    ('一次休假最多能请几天', 'leave-2', 'leave.md'),
    ('年假能请半天吗', 'leave-2', 'leave.md'),
    ('演示员工初始年假多少', 'leave-2', 'leave.md'),
    ('年假是否考虑法定节假日', 'leave-2', 'leave.md'),
    ('需要提前给领导说交接吗', 'leave-3', 'leave.md'),
    ('提交后主管算批准了吗', 'leave-3', 'leave.md'),
    ('差旅报销需要什么材料', 'expense-1', 'expense.md'),
    ('出差报账要提供哪些凭证', 'expense-1', 'expense.md'),
    ('报销要交车票和清单吗', 'expense-1', 'expense.md'),
    ('差旅结束后多久提交报销', 'expense-1', 'expense.md'),
    ('公司餐补每天多少钱', 'expense-2', 'expense.md'),
    ('出差饭补每天给多少', 'expense-2', 'expense.md'),
    ('伙食补贴标准是什么', 'expense-2', 'expense.md'),
    ('支持识别发票或转账吗', 'expense-2', 'expense.md'),
    ('Ｅ００１初始余额', 'leave-2', 'leave.md'),
    ('请假交接事项', 'leave-3', 'leave.md'),
]

OOD_QUERIES = [
    '火星量子航天燃料',
    '股票期权行权税务筹划',
    '办公楼停车场月租价格',
    '服务器机房温湿度运维规范',
]


def percentile(values: list[float], p: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    rank = max(0, min(len(ordered) - 1, math.ceil(p / 100 * len(ordered)) - 1))
    return round(ordered[rank], 3)


def run_benchmark() -> dict:
    knowledge = Knowledge(ROOT / 'knowledge')

    top1_hits = 0
    recall3_hits = 0
    mrr_sum = 0.0
    single_domain_total = 0
    isolated = 0
    for query, expected_chunk, expected_source in RETRIEVAL_BENCH:
        hits = knowledge.search(query, top_k=3)
        chunk_ids = [hit['chunk_id'] for hit in hits]
        if chunk_ids and chunk_ids[0] == expected_chunk:
            top1_hits += 1
        if expected_chunk in chunk_ids:
            recall3_hits += 1
            mrr_sum += 1.0 / (chunk_ids.index(expected_chunk) + 1)
        if len(_topics(query)) == 1:
            single_domain_total += 1
            if hits and {hit['source'] for hit in hits} == {expected_source}:
                isolated += 1

    ood_clean = sum(1 for query in OOD_QUERIES if knowledge.search(query) == [])
    n_ret = len(RETRIEVAL_BENCH)
    retrieval_metrics = {
        'queries': n_ret,
        'single_domain_queries': single_domain_total,
        'top1_accuracy': round(top1_hits / n_ret, 4),
        'recall_at_3': round(recall3_hits / n_ret, 4),
        'mrr': round(mrr_sum / n_ret, 4),
        'domain_isolation_rate': round(isolated / single_domain_total, 4) if single_domain_total else 1.0,
        'ood_queries': len(OOD_QUERIES),
        'ood_rejection_rate': round(ood_clean / len(OOD_QUERIES), 4),
    }

    search_latencies_ms = []
    for _ in range(5):
        for query, _, _ in RETRIEVAL_BENCH:
            t0 = time.perf_counter()
            knowledge.search(query, top_k=3)
            search_latencies_ms.append((time.perf_counter() - t0) * 1000)

    agent_prompts = [
        '年假申请需要哪些信息？',
        '我还剩多少年假余额？',
        '出差饭补每天给多少？',
        '明天请两天年假，原因：家里有事',
        '申请年假2天，2099-02-30，原因：家庭事务',
        '不要帮我申请年假2天，2099-01-02，原因：家庭事务',
    ]
    agent_latencies_ms = []
    confirm_latencies_ms = []

    with tempfile.TemporaryDirectory() as directory:
        agent_db = Path(directory) / 'agent.db'
        agent = Agent(Settings(mode='demo', root=ROOT, db_path=agent_db))
        for _ in range(5):
            for prompt in agent_prompts:
                t0 = time.perf_counter()
                agent.run(prompt)
                agent_latencies_ms.append((time.perf_counter() - t0) * 1000)

        confirm_store = Store(Path(directory) / 'confirm.db')
        with confirm_store.connection() as db:
            db.execute("UPDATE employees SET remaining_days=100 WHERE id='E001'")
        for _ in range(30):
            draft = confirm_store.create_draft('2099-01-02', 1, '基准测试')
            t0 = time.perf_counter()
            confirm_store.confirm(draft['draft_id'], draft['confirmation_token'])
            confirm_latencies_ms.append((time.perf_counter() - t0) * 1000)

        # Concurrency stress 1: 16 competing 4-day drafts against 10-day balance.
        competing_store = Store(Path(directory) / 'competing.db')
        competing_drafts = [competing_store.create_draft('2099-01-02', 4, f'并发{i}') for i in range(16)]

        def attempt_confirm(item):
            try:
                competing_store.confirm(item['draft_id'], item['confirmation_token'])
                return True
            except ValueError:
                return False

        with ThreadPoolExecutor(max_workers=16) as pool:
            competing_outcomes = list(pool.map(attempt_confirm, competing_drafts))
        competing_succeeded = sum(competing_outcomes)
        competing_remaining = competing_store.balance()['remaining_days']

        # Concurrency stress 2: 16 threads confirming the same 2-day draft simultaneously.
        idem_store = Store(Path(directory) / 'idempotent.db')
        same_draft = idem_store.create_draft('2099-01-02', 2, '幂等测试')
        with ThreadPoolExecutor(max_workers=16) as pool:
            idem_outcomes = list(pool.map(
                lambda _: idem_store.confirm(same_draft['draft_id'], same_draft['confirmation_token']),
                range(16),
            ))
        idem_remaining = idem_store.balance()['remaining_days']

    concurrency_metrics = {
        'threads': 16,
        'competing_succeeded': competing_succeeded,
        'competing_remaining_days': competing_remaining,
        'competing_safe': competing_succeeded == 2 and competing_remaining == 2,
        'idempotent_all_submitted': all(item['status'] == 'submitted' for item in idem_outcomes),
        'idempotent_remaining_days': idem_remaining,
        'idempotent_safe': idem_remaining == 8 and all(item['status'] == 'submitted' for item in idem_outcomes),
    }

    latency_metrics = {
        'knowledge_search_ms': {
            'samples': len(search_latencies_ms),
            'p50': percentile(search_latencies_ms, 50),
            'p95': percentile(search_latencies_ms, 95),
            'p99': percentile(search_latencies_ms, 99),
        },
        'agent_run_demo_ms': {
            'samples': len(agent_latencies_ms),
            'p50': percentile(agent_latencies_ms, 50),
            'p95': percentile(agent_latencies_ms, 95),
            'p99': percentile(agent_latencies_ms, 99),
        },
        'store_confirm_ms': {
            'samples': len(confirm_latencies_ms),
            'p50': percentile(confirm_latencies_ms, 50),
            'p95': percentile(confirm_latencies_ms, 95),
            'p99': percentile(confirm_latencies_ms, 99),
        },
    }

    passed = (
        retrieval_metrics['top1_accuracy'] >= 0.9
        and retrieval_metrics['recall_at_3'] == 1.0
        and retrieval_metrics['domain_isolation_rate'] == 1.0
        and retrieval_metrics['ood_rejection_rate'] == 1.0
        and concurrency_metrics['competing_safe']
        and concurrency_metrics['idempotent_safe']
    )

    return {
        'generated_at': datetime.now(timezone.utc).isoformat(),
        'passed': passed,
        'retrieval': retrieval_metrics,
        'latency': latency_metrics,
        'concurrency': concurrency_metrics,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description='Run offline retrieval, latency, and concurrency benchmarks.')
    parser.add_argument('--output', type=Path, default=ROOT / 'data' / 'benchmark.json',
                        help='JSON output path (default: data/benchmark.json)')
    args = parser.parse_args()

    report = run_benchmark()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')

    ret = report['retrieval']
    lat = report['latency']
    con = report['concurrency']
    print(f"Benchmark {'PASS' if report['passed'] else 'FAIL'} -> {args.output}")
    print(
        f"Retrieval: Top-1={ret['top1_accuracy']:.1%}, Recall@3={ret['recall_at_3']:.1%}, "
        f"MRR={ret['mrr']:.4f}, Isolation={ret['domain_isolation_rate']:.1%}, "
        f"OOD-Reject={ret['ood_rejection_rate']:.1%}"
    )
    print(
        f"Latency p50/p95/p99 (ms): "
        f"search={lat['knowledge_search_ms']['p50']}/{lat['knowledge_search_ms']['p95']}/{lat['knowledge_search_ms']['p99']}, "
        f"agent={lat['agent_run_demo_ms']['p50']}/{lat['agent_run_demo_ms']['p95']}/{lat['agent_run_demo_ms']['p99']}, "
        f"confirm={lat['store_confirm_ms']['p50']}/{lat['store_confirm_ms']['p95']}/{lat['store_confirm_ms']['p99']}"
    )
    print(
        f"Concurrency ({con['threads']} threads): "
        f"competing_safe={con['competing_safe']} (ok={con['competing_succeeded']}, rem={con['competing_remaining_days']}), "
        f"idempotent_safe={con['idempotent_safe']} (rem={con['idempotent_remaining_days']})"
    )
    return 0 if report['passed'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
