"""Tests for fail-closed seccomp filter compilation."""
import os
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest import mock
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import seccomp_policy as S  # noqa: E402


class TestSeccompPolicy(unittest.TestCase):
    def make_library(self):
        names = {name: 100 + index for index, name in enumerate(S.REQUIRED_DENIED_SYSCALLS)}
        names["clone3"] = 900
        lib = SimpleNamespace(
            seccomp_init=mock.Mock(return_value=1234),
            seccomp_release=mock.Mock(),
            seccomp_syscall_resolve_name=mock.Mock(
                side_effect=lambda name: names.get(name.decode("ascii"), -1)
            ),
            seccomp_rule_add=mock.Mock(return_value=0),
            seccomp_export_bpf=mock.Mock(
                side_effect=lambda context, fd: (os.write(fd, b"compiled-bpf") and 0)
            ),
        )
        return lib

    def test_compiles_required_denials_and_clone3_fallback(self):
        lib = self.make_library()
        with mock.patch.object(S.ctypes.util, "find_library", return_value="libseccomp.so.2"), mock.patch.object(
            S.ctypes, "CDLL", return_value=lib
        ):
            fd = S.create_seccomp_filter_fd()
        try:
            self.assertTrue(os.get_inheritable(fd))
            self.assertEqual(os.read(fd, 64), b"compiled-bpf")
            lib.seccomp_init.assert_called_once_with(0x7FFF0000)
            self.assertEqual(lib.seccomp_rule_add.call_count, len(S.REQUIRED_DENIED_SYSCALLS) + 1)
            first_rule = lib.seccomp_rule_add.call_args_list[0]
            self.assertEqual(first_rule.args[1], 0x00050000 | S.errno.EPERM)
            self.assertEqual(first_rule.args[2], 100)
            clone3_rule = lib.seccomp_rule_add.call_args_list[-1]
            self.assertEqual(clone3_rule.args[2], 900)
            self.assertEqual(clone3_rule.args[1] & 0xFFFF, S.errno.ENOSYS)
            lib.seccomp_release.assert_called_once_with(1234)
        finally:
            os.close(fd)

    def test_missing_library_fails_closed(self):
        with mock.patch.object(S.ctypes.util, "find_library", return_value=None):
            with self.assertRaisesRegex(S.SeccompPolicyError, "unavailable"):
                S.create_seccomp_filter_fd()

    def test_missing_required_syscall_fails_closed(self):
        lib = self.make_library()
        lib.seccomp_syscall_resolve_name.side_effect = lambda name: (
            -1 if name == b"mount" else 101
        )
        with mock.patch.object(S.ctypes.util, "find_library", return_value="libseccomp.so.2"), mock.patch.object(
            S.ctypes, "CDLL", return_value=lib
        ):
            with self.assertRaisesRegex(S.SeccompPolicyError, "mount"):
                S.create_seccomp_filter_fd()
        lib.seccomp_release.assert_called_once_with(1234)

    def test_export_failure_fails_closed_and_closes_memfd(self):
        lib = self.make_library()
        lib.seccomp_export_bpf.side_effect = None
        lib.seccomp_export_bpf.return_value = -1
        with mock.patch.object(S.ctypes.util, "find_library", return_value="libseccomp.so.2"), mock.patch.object(
            S.ctypes, "CDLL", return_value=lib
        ):
            with self.assertRaisesRegex(S.SeccompPolicyError, "export"):
                S.create_seccomp_filter_fd()
        lib.seccomp_release.assert_called_once_with(1234)


if __name__ == "__main__":
    unittest.main()
