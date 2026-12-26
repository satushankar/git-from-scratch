"""Tests for pygit. Each test runs in a fresh temp folder.
Many tests also ask the real `git` tool to check our work."""

import contextlib
import io
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
import pygit  # noqa: E402

HAS_GIT = shutil.which('git') is not None


def run(*args):
    """Run a pygit command, return what it printed."""
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        pygit.main(list(args))
    return out.getvalue()


def git(*args):
    """Run real git, return its output (fails the test on error)."""
    return subprocess.run(['git', *args], check=True, capture_output=True, text=True).stdout


def write(path, text):
    if os.path.dirname(path):
        os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w') as f:
        f.write(text)


def read(path):
    with open(path) as f:
        return f.read()


class PygitTest(unittest.TestCase):
    def setUp(self):
        self.old_cwd = os.getcwd()
        self.tmp = tempfile.mkdtemp()
        os.chdir(self.tmp)
        os.environ['GIT_AUTHOR_NAME'] = 'Test User'
        os.environ['GIT_AUTHOR_EMAIL'] = 'test@example.com'
        run('init')

    def tearDown(self):
        os.chdir(self.old_cwd)
        shutil.rmtree(self.tmp)

    def commit_files(self, files, message):
        for path, text in files.items():
            write(path, text)
        run('add', '.')
        run('commit', '-m', message)
        return pygit.get_head_commit()

    # --- part 1: tutorial -------------------------------------------------

    def test_object_roundtrip(self):
        sha1 = pygit.hash_object(b'hello\n', 'blob')
        self.assertEqual(pygit.read_object(sha1[:6]), ('blob', b'hello\n'))

    @unittest.skipUnless(HAS_GIT, 'git not installed')
    def test_hash_matches_real_git(self):
        write('a.txt', 'same bytes, same name\n')
        self.assertEqual(run('hash-object', 'a.txt').strip(), git('hash-object', 'a.txt').strip())

    def test_index_roundtrip(self):
        write('a.txt', 'a\n')
        write('b.txt', 'b\n')
        run('add', 'a.txt', 'b.txt')
        self.assertEqual(run('ls-files'), 'a.txt\nb.txt\n')

    def test_status_new_changed_deleted(self):
        self.commit_files({'keep.txt': '1\n', 'gone.txt': 'x\n'}, 'first')
        write('keep.txt', '2\n')
        write('new.txt', 'n\n')
        os.remove('gone.txt')
        self.assertEqual(pygit.get_status(), ({'keep.txt'}, {'new.txt'}, {'gone.txt'}))
        run('add', '.')
        self.assertEqual(pygit.get_status(), (set(), set(), set()))

    def test_diff(self):
        self.commit_files({'a.txt': 'one\ntwo\n'}, 'first')
        write('a.txt', 'one\nTWO\n')
        out = run('diff')
        self.assertIn('-two', out)
        self.assertIn('+TWO', out)

    def test_cat_file_pretty_tree(self):
        sha1 = self.commit_files({'a.txt': 'a\n'}, 'first')
        tree = pygit.parse_commit(pygit.read_object(sha1)[1])['tree']
        self.assertIn('blob', run('cat-file', 'pretty', tree))
        self.assertEqual(run('cat-file', 'type', sha1).strip(), 'commit')

    def test_pkt_lines_roundtrip(self):
        lines = [b'hello', b'world']
        self.assertEqual(pygit.extract_lines(pygit.build_lines_data(lines)), [b'hello\n', b'world\n', b''])

    @unittest.skipUnless(HAS_GIT, 'git not installed')
    def test_pack_file_is_valid(self):
        """The pack that push would send: real git must accept it."""
        head = self.commit_files({'a.txt': 'a\n', 'src/b.py': 'print(1)\n'}, 'first')
        objects = pygit.find_missing_objects(head, None)
        pack_path = os.path.join(self.tmp, 'test.pack')
        with open(pack_path, 'wb') as f:
            f.write(pygit.create_pack(objects))
        git('index-pack', pack_path)
        out = git('verify-pack', '-v', pack_path)
        for sha1 in objects:
            self.assertIn(sha1, out)

    # --- part 2: beyond the tutorial --------------------------------------

    def test_subfolders(self):
        self.commit_files({'top.txt': 't\n', 'a/b/c.txt': 'deep\n', 'a/x.txt': 'x\n'}, 'nested')
        tree = pygit.parse_commit(pygit.read_object(pygit.get_head_commit())[1])['tree']
        self.assertEqual(set(pygit.flatten_tree(tree)), {'top.txt', 'a/b/c.txt', 'a/x.txt'})

    @unittest.skipUnless(HAS_GIT, 'git not installed')
    def test_tree_sort_matches_real_git(self):
        """Git sorts a folder as if its name ends with '/': 'foo.txt' comes before 'foo/'."""
        self.commit_files({'foo.txt': 'a\n', 'foo/x.txt': 'b\n'}, 'sort rule')
        self.assertEqual(pygit.write_tree(), git('write-tree').strip())
        git('fsck', '--full', '--strict')

    def test_log(self):
        first = self.commit_files({'a.txt': '1\n'}, 'first commit')
        second = self.commit_files({'a.txt': '2\n'}, 'second commit')
        out = run('log')
        self.assertLess(out.index(second), out.index(first))  # newest first
        self.assertIn('    second commit', out)
        self.assertEqual(run('log', '-n', '1').count('commit '), 1)

    def test_checkout_time_travel(self):
        first = self.commit_files({'a.txt': 'v1\n', 'dir/b.txt': 'b\n'}, 'v1')
        self.commit_files({'a.txt': 'v2\n', 'dir/sub/c.txt': 'c\n'}, 'v2')
        run('checkout', first[:7])
        self.assertEqual(read('a.txt'), 'v1\n')
        self.assertFalse(os.path.exists('dir/sub'))  # file and empty folder removed
        self.assertTrue(pygit.read_head() == first)  # detached HEAD
        self.assertEqual(pygit.get_status(), (set(), set(), set()))
        run('checkout', 'main')
        self.assertEqual(read('a.txt'), 'v2\n')
        self.assertEqual(read('dir/sub/c.txt'), 'c\n')
        self.assertEqual(pygit.read_head(), 'ref: refs/heads/main')

    def test_checkout_refuses_uncommitted_work(self):
        first = self.commit_files({'a.txt': 'v1\n'}, 'v1')
        self.commit_files({'a.txt': 'v2\n'}, 'v2')
        write('a.txt', 'work in progress\n')
        with self.assertRaises(SystemExit):
            run('checkout', first)
        self.assertEqual(read('a.txt'), 'work in progress\n')  # nothing lost

    # --- real git reads our repo, and we read real git's repo ----------------

    @unittest.skipUnless(HAS_GIT, 'git not installed')
    def test_real_git_reads_our_repo(self):
        self.commit_files({'a.txt': '1\n', 'src/app.py': 'x = 1\n'}, 'first')
        self.commit_files({'a.txt': '2\n'}, 'second')
        git('fsck', '--full', '--strict')
        self.assertEqual(len(git('log', '--oneline').splitlines()), 2)
        self.assertEqual(git('ls-tree', '-r', '--name-only', 'HEAD').split(), ['a.txt', 'src/app.py'])
        self.assertEqual(git('status', '--porcelain'), '')  # our index is valid for git

    @unittest.skipUnless(HAS_GIT, 'git not installed')
    def test_we_read_real_git_repo(self):
        shutil.rmtree('.git')
        git('init', '-q', '-b', 'main')
        write('n/notes.txt', 'made by real git\n')
        git('add', '.')
        git('-c', 'user.name=Real', '-c', 'user.email=r@example.com', 'commit', '-q', '-m', 'from real git')
        self.assertIn('from real git', run('log'))
        self.assertEqual(pygit.get_status(), (set(), set(), set()))  # we read git's index too
        head = git('rev-parse', 'HEAD').strip()
        tree = pygit.parse_commit(pygit.read_object(head)[1])['tree']
        self.assertEqual(set(pygit.flatten_tree(tree)), {'n/notes.txt'})


if __name__ == '__main__':
    unittest.main()
