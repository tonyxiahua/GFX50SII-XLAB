import importlib.util
import pathlib
import shutil
import subprocess
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
HW_DIR = ROOT / 'xlab/hw_video'


def _load_hw_build():
    spec = importlib.util.spec_from_file_location('hw24_build', str(HW_DIR / 'build.py'))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class HardwareVideoSourceTest(unittest.TestCase):
    def test_sources_and_docs_exist_without_local_paths(self):
        files = [
            HW_DIR / 'build.py',
            HW_DIR / 'hooks.S',
            HW_DIR / 'session.c',
            HW_DIR / 'menu.S',
            HW_DIR / 'README.md',
            ROOT / 'docs/R23-HW-VIDEO.md',
            ROOT / 'PROJECT_HANDOFF.md',
            ROOT / 'README.md',
        ]
        for path in files:
            self.assertTrue(path.is_file(), f'Missing {path}')
            text = path.read_text(encoding='utf-8')
            self.assertNotIn('/Users/', text, f'Local host path leaked in {path}')

    def test_menu_layout_and_hooks_integrity(self):
        mod = _load_hw_build()
        # 5 orthogonal rows on Video Settings Page 3/3
        self.assertEqual(len(mod.HW24_ROWS), 5)
        expected_counts = [2, 5, 3, 3, 3]
        self.assertEqual([len(choices) for _, choices in mod.HW24_ROWS], expected_counts)
        for title, choices in mod.HW24_ROWS:
            self.assertEqual(len(title), 3)
            for short, expanded in choices:
                if isinstance(short, tuple):
                    self.assertEqual(len(short), 3)
                self.assertEqual(len(expanded), 3)
        # All hook addresses are 4-byte aligned and unique
        addrs = [a for a, _, _ in mod.HOOKS]
        self.assertEqual(len(addrs), len(set(addrs)))
        for a in addrs:
            self.assertEqual(a & 3, 0, f'Unaligned hook {a:#x}')
        # Key V1.2F-HW24 hooks present
        names = {n for _, _, n in mod.HOOKS}
        for required in (
            'hw_codec', 'hw_rc_mode', 'hw_tbl_intra', 'hw_v61_intra', 'hw_mn_intra',
            'hw_isp_flog', 'hw_vmax50', 'hw_vob_epilogue',
            'hw24_prepare', 'hw24_height', 'hw24_finish',
            'hw_dotlcd_fps0', 'hw_dotlcd_mode',
        ):
            self.assertIn(required, names)

    def test_arm_sources_compile_cleanly_when_clang_available(self):
        clang = shutil.which('clang') or (
            '/opt/homebrew/opt/llvm/bin/clang'
            if pathlib.Path('/opt/homebrew/opt/llvm/bin/clang').exists()
            else None
        )
        if not clang:
            self.skipTest('ARM LLVM clang not installed')
        with tempfile.TemporaryDirectory() as td:
            tdp = pathlib.Path(td)
            subprocess.check_call([
                clang, '--target=armv7-none-eabi', '-mcpu=cortex-a7', '-marm',
                '-c', str(HW_DIR / 'hooks.S'), '-o', str(tdp / 'hooks.o'),
            ])
            subprocess.check_call([
                clang, '--target=armv7-none-eabi', '-mcpu=cortex-a7', '-marm',
                '-c', str(HW_DIR / 'menu.S'), '-o', str(tdp / 'menu.o'),
            ])
            subprocess.check_call([
                clang, '--target=armv7-none-eabi', '-mcpu=cortex-a7', '-marm',
                '-std=c11', '-ffreestanding', '-fno-builtin', '-fno-stack-protector',
                '-mfpu=none', '-mfloat-abi=soft', '-Os', '-Wall', '-Werror',
                '-c', str(HW_DIR / 'session.c'), '-o', str(tdp / 'session.o'),
            ])


if __name__ == '__main__':
    unittest.main()
