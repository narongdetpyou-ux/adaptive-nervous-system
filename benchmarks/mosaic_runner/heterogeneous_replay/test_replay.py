import json
from dataclasses import replace
from pathlib import Path
import unittest

from replay import CPU_PHASES, GPU_PHASES, Job, MIB, Payload, Replay, Scenario, train


PROTOCOL = json.loads(Path(__file__).with_name('protocol.json').read_text())
MIDDLE = Scenario(4, 1024, 'middle', 256, 128)
TIGHT = Scenario(4, 1024, 'tight', 128, 64)
PAYLOAD = Payload(4, 26 * MIB, 4 * MIB, 24 * MIB, 10 * MIB, 48 * MIB, 6.0)
PROFILE = (8.0, 8.0 / PAYLOAD.normalization_bytes, {})


class ReplayTests(unittest.TestCase):
    def test_all_policies_fall_back_when_vram_does_not_fit(self):
        payload = replace(PAYLOAD, input_bytes=72 * MIB)
        for policy in PROTOCOL['policies']:
            with self.subTest(policy=policy):
                engine = Replay(PROTOCOL, TIGHT, policy, PROFILE)
                job = Job('job', 0.0, 8.0, payload)
                result = engine.run([job])
                self.assertEqual(engine.work[0].phases, CPU_PHASES)
                self.assertEqual(result['seconds'], [8.0])
                self.assertEqual(result['gpu_requests'], 0)

    def test_host_staging_held_through_upload_and_vram_through_download(self):
        engine = Replay(PROTOCOL, MIDDLE, 'ans-bounded', PROFILE)
        job = Job('job', 0.0, 8.0, PAYLOAD)
        engine.submit(job)
        work = engine.ready['prepare'].popleft()
        self.assertEqual(work.phases, GPU_PHASES)
        for phase in GPU_PHASES:
            engine.start(phase, work)
            if phase == 'upload':
                self.assertEqual(engine.staged, PAYLOAD.input_bytes)
                self.assertEqual(engine.vram, PAYLOAD.vram)
            if phase == 'download':
                self.assertEqual(engine.vram, PAYLOAD.vram)
            engine.now, _, completed = engine.events.pop()
            engine.finish(completed)
            if phase == 'upload':
                self.assertEqual(engine.staged, 0)
                self.assertEqual(engine.vram, PAYLOAD.vram)
            if phase == 'download':
                self.assertEqual(engine.vram, 0)
            if work.finished is None:
                work = engine.ready[work.phase].popleft()
        self.assertEqual((engine.host, engine.vram, engine.staged), (0, 0, 0))

    def test_capacity_and_cpu_only_progress_under_backpressure(self):
        jobs = [Job(f'g{index}', 0, 12, PAYLOAD) for index in range(2)]
        cpu_only = replace(PAYLOAD, input_bytes=100 * MIB)
        jobs += [Job(f'c{index}', 1, 0.5, cpu_only) for index in range(12)]
        for policy in PROTOCOL['policies']:
            with self.subTest(policy=policy):
                engine = Replay(PROTOCOL, TIGHT, policy, PROFILE)
                result = engine.run(jobs)
                self.assertEqual(len(result['seconds']), len(jobs))
                self.assertLessEqual(result['peaks']['host_bytes'], 128 * MIB)
                self.assertLessEqual(result['peaks']['vram_bytes'], 64 * MIB)
                self.assertTrue(all(work.finished is not None for work in engine.work))
                if policy == 'ans-bounded':
                    self.assertLessEqual(result['peaks']['staged_bytes'], 32 * MIB)
                    self.assertGreater(result['gpu_prep_wait_checks'], 0)
                    self.assertGreater(result['cpu_dispatched_while_paused'], 0)

    def test_routing_does_not_read_own_observed_service(self):
        observed = Job('held', 0, 80, PAYLOAD)
        train_set = {'training': [Job('train', 0, 8, PAYLOAD)], 'held': [observed]}
        self.assertEqual(train(train_set, 'held')[0], 8)
        first = Replay(PROTOCOL, MIDDLE, 'ans-bounded', PROFILE)
        second = Replay(PROTOCOL, MIDDLE, 'ans-bounded', PROFILE)
        first.submit(observed)
        second.submit(replace(observed, cpu_service=0.8))
        self.assertEqual(first.work[0].estimated, second.work[0].estimated)
        self.assertEqual(first.work[0].phases, second.work[0].phases)


if __name__ == '__main__':
    unittest.main()
