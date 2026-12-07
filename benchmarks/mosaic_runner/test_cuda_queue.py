"""Check logical outcomes and resource budgets using a virtual host clock."""

from collections import Counter
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import replace
import threading
import unittest
from unittest.mock import patch

from cuda_background import DeviceError
from cuda_queue import Cost, Dispatch, Limits, Reservations, Ticket, WorkCancelled
from manifest import Request


LIMITS = Limits(cpu_slots=4, cpu_reserved=1, host_bytes=400, cpu_reserved_bytes=80,
                vram_bytes=100, staging_bytes=100, staging_groups=2, waiting_requests=8,
                wait_seconds=0.2, retries=1, recovery_seconds=0.02)
SMALL = Cost(40, 20, 20)
LARGE = Cost(200, 100, 100)


class VirtualClock:
    def __init__(self):
        self.value = 0

    def __call__(self):
        return self.value

    def sleep(self, delay):
        self.value += delay


class ImmediatePool:
    def __init__(self, workers):
        self.workers = workers

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return None

    def submit(self, operation, *args):
        future = Future()
        try:
            future.set_result(operation(*args))
        except Exception as exc:
            future.set_exception(exc)
        return future


class MockWork:
    def __init__(self):
        self.failures = {}
        self.counts = Counter()
        self.publications = Counter()
        self.healthy = lambda: True
        self.cancelled_ids = set()
        self.host = 0
        self.vram = 100

    def host_bytes(self):
        return self.host

    def free_vram(self):
        if not self.healthy():
            raise DeviceError('GPU unavailable')
        return self.vram

    def close_gpu(self):
        pass

    def cancelled(self, row):
        return row.id in self.cancelled_ids

    def attempt(self, row, phase):
        token = (row.id, row.index, phase)
        self.counts[token] += 1
        if token in self.failures and self.counts[token] <= len(self.failures[token]):
            raise self.failures[token][self.counts[token] - 1]

    def prepare(self, row, log):
        self.attempt(row, 'prepare')

    def cuda(self, row, log):
        self.attempt(row, 'cuda')
        return row.group

    def cpu(self, row, log):
        self.attempt(row, 'cpu')
        return row.group

    def publish(self, row, log):
        self.attempt(row, 'publish')
        self.publications[row.id] += 1

    def discard(self, row):
        return None


def ticket(name, *, gpu=True, at=0, costs=(SMALL,)):
    products = tuple('field' for _ in range(2 * len(costs)))
    return Ticket(Request(name, at, products), gpu, costs)


class QueueTests(unittest.TestCase):
    def setUp(self):
        self.clock = VirtualClock()
        self.work = MockWork()

    def dispatch(self, rows, *, policy='khamq', limits=LIMITS):
        dispatcher = Dispatch(limits, policy, self.work, clock=self.clock, sleep=self.clock.sleep)
        with patch('cuda_queue.ThreadPoolExecutor', ImmediatePool):
            results, events = dispatcher.run(rows)
        self.assertEqual(dispatcher.reservations.snapshot(), dict(host=0, staging=0, vram=0, groups=0))
        self.assertEqual(set(results), {row.id for row in rows})
        self.assertEqual(len([event for event in events if event['event'] == 'offered']), len(rows))
        for event in events:
            if event['event'] == 'reserve':
                self.assertLessEqual(event['host'], limits.host_bytes - limits.cpu_reserved_bytes)
                self.assertLessEqual(event['staging'], limits.staging_bytes)
                self.assertLessEqual(event['vram'], limits.vram_bytes)
                self.assertLessEqual(event['groups'], limits.staging_groups)
        return results, events

    def test_q01_q02_mixed_bursts_keep_class_and_complete_all_groups(self):
        for policy in ('cpu-first', 'khamq'):
            with self.subTest(policy=policy):
                self.setUp()
                rows = [ticket('large', costs=(LARGE, SMALL)), ticket('cpu', gpu=False),
                        ticket('interloper'), ticket('gpu-late', at=0.07),
                        ticket('cpu-late', gpu=False, at=0.07)]
                results, events = self.dispatch(rows, policy=policy)
                self.assertTrue(all(r['status'] == 'published' for r in results.values()))
                self.assertEqual(results['cpu']['route'], 'cpu')
                self.assertEqual(results['large']['products'], ['field'] * 4)
                self.assertTrue(results['large']['gpu_eligible'])
                self.assertEqual(self.work.publications, Counter({row.id: 1 for row in rows}))
                self.assertTrue(all(r['finished_seconds'] - r['offered_seconds'] < 8
                                    for r in results.values() if not r['gpu_eligible']))
                self.assertEqual(sum(e['event'] == 'reserve' for e in events), 4)

    def test_q02_khamq_stages_a_fit_without_losing_the_large_request(self):
        order = {}
        for policy in ('cpu-first', 'khamq'):
            self.setUp()
            rows = [ticket('first', costs=(Cost(90, 70, 40),)),
                    ticket('large', costs=(Cost(60, 40, 30),)),
                    ticket('fits', costs=(Cost(25, 20, 15),))]
            results, events = self.dispatch(rows, policy=policy, limits=replace(LIMITS, staging_groups=3))
            order[policy] = [e['id'] for e in events if e['event'] == 'reserve']
            self.assertTrue(all(r['status'] == 'published' for r in results.values()))
        self.assertEqual(order['cpu-first'], ['first', 'large', 'fits'])
        self.assertEqual(order['khamq'], ['first', 'fits', 'large'])

    def test_q03_empty_cpu_only_and_gpu_only(self):
        self.assertEqual(self.dispatch([]), ({}, []))
        self.work.healthy = lambda: self.fail('CPU-only work probed CUDA')
        self.assertEqual(self.dispatch([ticket('cpu', gpu=False)])[0]['cpu']['status'], 'published')
        self.work.healthy = lambda: True
        self.assertEqual(self.dispatch([ticket('one')])[0]['one']['status'], 'published')

    def test_q04_exact_size_and_one_byte_over(self):
        rows = [ticket('fits', costs=(LARGE,)), ticket('over', costs=(replace(LARGE, staging=101),)),
                ticket('later')]
        results, _ = self.dispatch(rows)
        self.assertEqual(results['over']['reason'], 'group exceeds budget')
        self.assertEqual(results['fits']['status'], 'published')
        self.assertEqual(results['later']['status'], 'published')

    def test_r01_r02_independent_accounts_and_simultaneous_pressure(self):
        reservations = Reservations(LIMITS)
        reservations.hold('r0', Cost(80, 35, 25))
        reservations.hold('r1', Cost(80, 35, 25))
        self.assertEqual(reservations.over(Cost(161, 31, 51)), ('host', 'staging', 'groups', 'vram'))
        reservations.release('r0')
        self.assertEqual(reservations.over(Cost(1, 1, 1), observed_host=320), ('host',))
        self.assertEqual(reservations.over(Cost(1, 1, 1), free_vram=25), ('vram',))
        reservations.release('r1')
        self.assertTrue(reservations.below_resume())
        self.assertEqual(reservations.over(LARGE), ())

    def test_r03_resume_checks_both_70_percent_floors(self):
        limits = replace(LIMITS, staging_bytes=99, staging_groups=3)
        reservations = Reservations(limits)
        reservations.hold('one', Cost(100, 70, 1))
        self.assertFalse(reservations.below_resume())
        reservations.release('one')
        for key in range(3):
            reservations.hold(key, Cost(10, 1, 1))
        self.assertFalse(reservations.below_resume())
        reservations.release(0)
        self.assertTrue(reservations.below_resume())
        self.work.cancelled_ids = {'pending'}
        self.work.failures[('active', 0, 'cuda')] = [WorkCancelled('after upload')]
        results, _ = self.dispatch([ticket('pending'), ticket('active'), ticket('next')])
        self.assertEqual([results[k]['status'] for k in ('pending', 'active', 'next')],
                         ['cancelled', 'cancelled', 'published'])

    def test_r04_overload_wait_is_bounded_and_later_request_flows(self):
        self.work.healthy = lambda: self.clock() >= 0.25
        rows = [ticket(f'storm-{i}') for i in range(10)]
        rows += [ticket('cpu', at=0.03, gpu=False), ticket('later', at=0.28)]
        results, _ = self.dispatch(rows, limits=replace(LIMITS, waiting_requests=2))
        self.assertEqual(Counter(r['status'] for r in results.values()),
                         Counter(rejected=8, timed_out=2, published=2))

    def test_r04_slow_gpu_and_slow_disk_do_not_block_cpu_dispatch(self):
        in_cuda, in_publish = threading.Event(), threading.Event()
        early_cpu, late_cpu = threading.Event(), threading.Event()
        work = self.work
        actual_cuda, actual_publish = work.cuda, work.publish

        def delayed_cuda(row, log):
            in_cuda.set()
            if not early_cpu.wait(5):
                raise RuntimeError('CPU lane stalled during CUDA')
            return actual_cuda(row, log)

        def delayed_publish(row, log):
            if row.id == 'slow':
                in_publish.set()
                if not late_cpu.wait(5):
                    raise RuntimeError('CPU lane stalled during publication')
            elif row.id == 'early':
                early_cpu.set()
            elif row.id == 'late':
                late_cpu.set()
            actual_publish(row, log)

        work.cuda = delayed_cuda
        work.publish = delayed_publish
        launch = Dispatch(replace(LIMITS, wait_seconds=6), 'khamq', work)
        tickets = [ticket('slow'), ticket('early', gpu=False, at=0.1),
                   ticket('late', gpu=False, at=0.2)]
        with ThreadPoolExecutor(1) as executor:
            future = executor.submit(launch.run, tickets)
            self.assertTrue(in_cuda.wait(5))
            self.assertTrue(in_publish.wait(5))
            results, events = future.result(timeout=8)
        self.assertTrue(all(row['status'] == 'published' for row in results.values()))
        executed = {(event['id'], event['event']): event['at'] for event in events}
        self.assertLess(executed['early', 'start_cpu'], executed['slow', 'start_publish'])
        self.assertLess(executed['late', 'start_cpu'], executed['slow', 'published'])

    def test_f01_f02_gpu_outage_retry_and_cpu_progress(self):
        for failure in ('upload', 'kernel', 'allocation', 'worker'):
            with self.subTest(failure=failure):
                self.setUp()
                self.work.healthy = lambda: self.clock() >= 0.03
                self.work.failures[('gpu', 0, 'cuda')] = [DeviceError(failure)]
                rows = [ticket('gpu'), ticket('cpu', gpu=False), ticket('later-gpu', at=0.08)]
                results, events = self.dispatch(rows)
                self.assertEqual(results['cpu']['status'], 'published')
                self.assertLess(results['cpu']['finished_seconds'], 0.03)
                self.assertEqual(results['gpu']['status'], 'published')
                self.assertEqual(self.work.counts[('gpu', 0, 'cuda')], 2)
                closed = False
                for event in events:
                    if event['event'] == 'cuda_closed':
                        closed = True
                    elif event['event'] == 'cuda_recovered':
                        closed = False
                    elif event['event'] in ('start_prepare', 'start_cuda'):
                        self.assertFalse(closed)

    def test_f02_repeated_failure_returns_terminal_status(self):
        self.work.failures[('bad', 0, 'cuda')] = [DeviceError('oom'), DeviceError('oom')]
        results, _ = self.dispatch([ticket('bad'), ticket('cpu', gpu=False)])
        self.assertEqual(results['bad']['status'], 'failed')
        self.assertEqual(self.work.counts[('bad', 0, 'cuda')], 2)
        self.assertEqual(results['cpu']['status'], 'published')

    def test_f03_disk_failure_never_claims_publication(self):
        self.work.failures[('bad', 1, 'publish')] = [OSError('disk full')]
        results, _ = self.dispatch([ticket('bad'), ticket('clean'), ticket('cpu', gpu=False)])
        self.assertEqual(results['bad']['status'], 'failed')
        self.assertEqual(results['bad']['products'], [])
        self.assertEqual(self.work.publications, Counter(clean=1, cpu=1))

    def test_o01_repeated_bursts_drain_every_reservation(self):
        rows = [ticket(f'r{i}', gpu=i % 3 != 0, at=(i // 6) * 0.10) for i in range(120)]
        results, events = self.dispatch(rows)
        self.assertTrue(all(r['status'] == 'published' for r in results.values()))
        live = {}
        for event in events:
            key = event['id'], event['group']
            if event['event'] == 'reserve':
                self.assertNotIn(key, live)
                live[key] = event['charge']
            elif event['event'] == 'release':
                self.assertEqual(live.pop(key), event['charge'])
            else:
                continue
            self.assertEqual(len(live), event['groups'])
            for metric in ('host', 'staging', 'vram'):
                self.assertEqual(sum(charge[metric] for charge in live.values()), event[metric])
        self.assertEqual(live, {})


if __name__ == '__main__':
    unittest.main()
