import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

import buildanywhere as ba


class CliTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.project = self.root / 'src'
        self.project.mkdir()
        self.report = self.root / 'report.json'
        self.script = Path(ba.__file__).resolve()

    def tearDown(self):
        self.temp.cleanup()

    def invoke(self, command, *args, env=None):
        return subprocess.run([sys.executable, str(self.script), '--trust-project', '--project', str(self.project),
                               '--json', str(self.report), *args, '--', *command], capture_output=True,
                              text=True, timeout=30, env=env)

    def get_report(self):
        return json.loads(self.report.read_text(encoding='utf-8'))

    def test_all_scenarios_isolated_and_source_unchanged(self):
        (self.project / 'hello.txt').write_text('hi', encoding='utf-8')
        (self.project / 'node_modules').mkdir()
        (self.project / 'node_modules/ignored').write_text('ignore')
        env = dict(os.environ, BA_SECRET='secret')
        code = ('import os,pathlib; p=pathlib.Path.cwd(); assert (p/"hello.txt").read_text()=="hi"; '
                'assert not (p/"node_modules").exists(); assert "BA_SECRET" not in os.environ; '
                'assert pathlib.Path(os.environ["HOME"]).is_dir(); print(p.name); '
                '(p/"hello.txt").write_text("modified")')
        result = self.invoke([sys.executable, '-c', code], env=env)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        report = self.get_report()
        self.assertTrue(report['all_passed'])
        self.assertEqual(len(report['results']), 4)
        self.assertEqual((self.project / 'hello.txt').read_text(), 'hi')
        for r in report['results']:
            self.assertEqual(r['status'], 'pass')
            self.assertEqual(r['copied_bytes'], 2)

    def test_fails_only_on_space(self):
        code = 'import sys,pathlib; sys.exit(12 if " " in pathlib.Path.cwd().name else 0)'
        result = self.invoke([sys.executable, '-c', code], '--scenario', 'plain', '--scenario', 'spaces')
        self.assertEqual(result.returncode, 1)
        results = self.get_report()['results']
        self.assertEqual([r['status'] for r in results], ['pass', 'fail'])
        self.assertEqual(results[1]['exit_code'], 12)

    def test_failure_logs(self):
        result = self.invoke([sys.executable, '-c', 'print("expected failure"); raise SystemExit(4)'], '--scenario', 'plain')
        self.assertEqual(result.returncode, 1)
        self.assertIn('expected failure', self.get_report()['results'][0]['output_tail'])

    def test_missing_executable(self):
        result = self.invoke(['buildanywhere-not-a-real-program-xyz'], '--scenario', 'plain')
        self.assertEqual(result.returncode, 1)
        self.assertEqual(self.get_report()['results'][0]['status'], 'error')

    def test_timeout(self):
        result = self.invoke([sys.executable, '-c', 'import time; time.sleep(20)'], '--timeout', '0.2', '--scenario', 'plain')
        self.assertEqual(result.returncode, 1)
        self.assertEqual(self.get_report()['results'][0]['status'], 'timeout')

    def test_explicit_preserve_env(self):
        result = self.invoke([sys.executable, '-c', 'import os; assert os.environ["BA_PRESERVE"]=="yes"'],
                             '--scenario', 'plain', '--preserve', 'BA_PRESERVE', env=dict(os.environ, BA_PRESERVE='yes'))
        self.assertEqual(result.returncode, 0)

    def test_copy_limit(self):
        (self.project / 'big').write_bytes(b'x' * (1024*1024+1))
        result = self.invoke([sys.executable, '-c', 'raise SystemExit(0)'], '--scenario', 'plain', '--max-copy-mib', '1')
        self.assertEqual(result.returncode, 1)
        self.assertEqual(self.get_report()['results'][0]['status'], 'copy_error')

    def test_symlink_refused(self):
        external = self.root / 'external.txt'
        external.write_text('safe')
        try:
            (self.project / 'external').symlink_to(external)
        except OSError:
            self.skipTest('Host cannot create symlinks')
        result = self.invoke([sys.executable, '-c', 'raise SystemExit(0)'], '--scenario', 'plain')
        self.assertEqual(result.returncode, 1)
        self.assertEqual(self.get_report()['results'][0]['status'], 'copy_error')
        self.assertEqual(external.read_text(), 'safe')

    def test_no_trust_no_execution(self):
        marker = self.root / 'marker'
        code = f'from pathlib import Path; Path({str(marker)!r}).touch()'
        result = subprocess.run([sys.executable, str(self.script), '--project', str(self.project), '--',
                                 sys.executable, '-c', code], capture_output=True, timeout=10)
        self.assertEqual(result.returncode, 2)
        self.assertFalse(marker.exists())

    def test_large_logs_bounded_report(self):
        result = self.invoke([sys.executable, '-c', 'print("a"*60000)'], '--scenario', 'plain')
        self.assertEqual(result.returncode, 0)
        r = self.get_report()['results'][0]
        self.assertTrue(r['output_truncated'])
        self.assertLessEqual(len(r['output_tail']), ba.MAX_OUTPUT)

    def test_existing_report_not_overwritten(self):
        self.report.write_text('keep')
        result = self.invoke([sys.executable, '-c', 'pass'], '--scenario', 'plain')
        self.assertEqual(result.returncode, 2)
        self.assertEqual(self.report.read_text(), 'keep')


class OfflineTests(unittest.TestCase):
    @mock.patch('buildanywhere.shutil.which', return_value=None)
    def test_unavailable_refuses(self, _):
        with self.assertRaises(RuntimeError):
            ba.offline_prefix()

    @mock.patch('buildanywhere.sys.platform', 'linux')
    @mock.patch('buildanywhere.shutil.which', return_value='/usr/bin/unshare')
    @mock.patch('buildanywhere.subprocess.run')
    @mock.patch('buildanywhere.os.readlink', return_value='net:[1]')
    def test_failed_probe_refuses(self, readlink, run, which):
        run.return_value.returncode = 1
        with self.assertRaisesRegex(RuntimeError, 'unshare refused'):
            ba.offline_prefix()

    @mock.patch('buildanywhere.sys.platform', 'linux')
    @mock.patch('buildanywhere.shutil.which', return_value='/usr/bin/unshare')
    @mock.patch('buildanywhere.subprocess.run')
    @mock.patch('buildanywhere.os.readlink', return_value='net:[1]')
    def test_successful_probe_prefix(self, readlink, run, which):
        run.return_value.returncode = 0
        run.return_value.stdout = b'net:[2]\n'
        self.assertEqual(ba.offline_prefix(), ['/usr/bin/unshare','--user','--map-root-user','--net','--'])
        run.return_value.stdout = b'net:[1]\n'
        with self.assertRaisesRegex(RuntimeError, 'could not be verified'):
            ba.offline_prefix()


if __name__ == '__main__':
    unittest.main()
