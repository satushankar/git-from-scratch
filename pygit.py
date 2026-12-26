"""pygit: a small Git in pure Python, built to learn how Git works.

Part 1 follows Ben Hoyt's pygit tutorial (init, add, commit, status, diff,
cat-file, ls-files, hash-object, push).
Part 2 goes beyond it: subfolders, log and checkout ("time travel").

The repository it makes is a real Git repository: the normal `git` tool
can read it (git log, git status, git fsck), and pygit can read what git made.

Run every command from the repository's top folder.
"""

import argparse
import base64
import collections
import datetime
import difflib
import enum
import hashlib
import operator
import os
import stat
import struct
import sys
import time
import urllib.request
import zlib

BRANCH = 'main'

# Index entry fields, in the order they are stored in .git/index.
IndexEntry = collections.namedtuple('IndexEntry', [
    'ctime_s', 'ctime_n', 'mtime_s', 'mtime_n', 'dev', 'ino', 'mode',
    'uid', 'gid', 'size', 'sha1', 'flags', 'path',
])


class ObjectType(enum.Enum):
    """Object type numbers used inside a pack file."""
    commit = 1
    tree = 2
    blob = 3


def die(message):
    sys.exit('error: ' + message)


def read_file(path):
    with open(path, 'rb') as f:
        return f.read()


def write_file(path, data):
    with open(path, 'wb') as f:
        f.write(data)


# =============================================================================
# PART 1: the tutorial (adapted from pygit by Ben Hoyt, MIT license)
# =============================================================================

def init(repo='.'):
    """Make the .git folder: a place for objects, branch refs and HEAD."""
    if os.path.exists(os.path.join(repo, '.git')):
        die(f'{repo} is already a repository')
    os.makedirs(repo, exist_ok=True)
    os.mkdir(os.path.join(repo, '.git'))
    for name in ['objects', 'refs', os.path.join('refs', 'heads')]:
        os.mkdir(os.path.join(repo, '.git', name))
    write_file(os.path.join(repo, '.git', 'HEAD'), f'ref: refs/heads/{BRANCH}\n'.encode())
    print(f'initialized empty repository: {repo}')


def hash_object(data, obj_type, write=True):
    """Name = SHA-1 of "type size\\0data". Store it zlib-compressed. Return hex name."""
    header = f'{obj_type} {len(data)}'.encode()
    full_data = header + b'\x00' + data
    sha1 = hashlib.sha1(full_data).hexdigest()
    if write:
        path = os.path.join('.git', 'objects', sha1[:2], sha1[2:])
        if not os.path.exists(path):
            os.makedirs(os.path.dirname(path), exist_ok=True)
            write_file(path, zlib.compress(full_data))
    return sha1


def find_object(sha1_prefix):
    """Turn a short name (4+ hex chars) into the path of one object file."""
    if len(sha1_prefix) < 4:
        die('object name must be 4 or more characters')
    obj_dir = os.path.join('.git', 'objects', sha1_prefix[:2])
    rest = sha1_prefix[2:]
    names = [n for n in os.listdir(obj_dir) if n.startswith(rest)] if os.path.isdir(obj_dir) else []
    if not names:
        die(f'object {sha1_prefix!r} not found')
    if len(names) > 1:
        die(f'{len(names)} objects start with {sha1_prefix!r}')
    return os.path.join(obj_dir, names[0])


def read_object(sha1_prefix):
    """Read one object. Return (type, data)."""
    full_data = zlib.decompress(read_file(find_object(sha1_prefix)))
    nul_index = full_data.index(b'\x00')
    obj_type, size_str = full_data[:nul_index].decode().split()
    data = full_data[nul_index + 1:]
    assert int(size_str) == len(data), 'object size does not match'
    return obj_type, data


def read_tree(sha1=None, data=None):
    """Parse a tree object into a list of (mode, name, sha1_hex)."""
    if sha1 is not None:
        obj_type, data = read_object(sha1)
        assert obj_type == 'tree', f'{sha1} is a {obj_type}, not a tree'
    entries = []
    i = 0
    while i < len(data):
        end = data.index(b'\x00', i)
        mode_str, name = data[i:end].decode().split(' ', 1)
        sha1_hex = data[end + 1:end + 21].hex()
        entries.append((int(mode_str, 8), name, sha1_hex))
        i = end + 21
    return entries


def cat_file(mode, sha1_prefix):
    """Show an object: its type, size, raw data, or a pretty view."""
    obj_type, data = read_object(sha1_prefix)
    if mode in ['commit', 'tree', 'blob']:
        if obj_type != mode:
            die(f'expected {mode}, got {obj_type}')
        sys.stdout.buffer.write(data)
    elif mode == 'size':
        print(len(data))
    elif mode == 'type':
        print(obj_type)
    elif mode == 'pretty':
        if obj_type in ['commit', 'blob']:
            sys.stdout.buffer.write(data)
        else:
            for mode_num, name, sha1 in read_tree(data=data):
                kind = 'tree' if stat.S_ISDIR(mode_num) else 'blob'
                print(f'{mode_num:06o} {kind} {sha1}\t{name}')
    else:
        die(f'unknown mode {mode!r}')


def read_index():
    """Read .git/index: the list of files staged for the next commit."""
    try:
        data = read_file(os.path.join('.git', 'index'))
    except FileNotFoundError:
        return []
    if hashlib.sha1(data[:-20]).digest() != data[-20:]:
        die('index file is damaged (bad checksum)')
    signature, version, num_entries = struct.unpack('!4sLL', data[:12])
    if signature != b'DIRC' or version != 2:
        die('only index version 2 is supported')
    entries = []
    i = 12
    for _ in range(num_entries):  # stop here: extensions (if any) come after the entries
        fields = struct.unpack('!LLLLLLLLLL20sH', data[i:i + 62])
        path_end = data.index(b'\x00', i + 62)
        path = data[i + 62:path_end].decode()
        entries.append(IndexEntry(*fields, path))
        i += ((62 + len(path.encode()) + 8) // 8) * 8  # each entry is padded to 8 bytes
    return entries


def write_index(entries):
    """Write .git/index: header, sorted entries, SHA-1 checksum at the end."""
    packed = []
    for e in sorted(entries, key=operator.attrgetter('path')):
        path = e.path.encode()
        head = struct.pack('!LLLLLLLLLL20sH', *e[:12])
        length = ((62 + len(path) + 8) // 8) * 8
        packed.append(head + path + b'\x00' * (length - 62 - len(path)))
    header = struct.pack('!4sLL', b'DIRC', 2, len(entries))
    all_data = header + b''.join(packed)
    write_file(os.path.join('.git', 'index'), all_data + hashlib.sha1(all_data).digest())


def index_entry(path, sha1_hex):
    """Build an index entry from the file's stat info (time, size, mode)."""
    st = os.stat(path)
    mode = 0o100755 if st.st_mode & 0o111 else 0o100644  # git keeps only these two file modes
    m32 = 0xFFFFFFFF  # every number field is 32 bits
    return IndexEntry(
        int(st.st_ctime) & m32, st.st_ctime_ns % 1_000_000_000,
        int(st.st_mtime) & m32, st.st_mtime_ns % 1_000_000_000,
        st.st_dev & m32, st.st_ino & m32, mode, st.st_uid & m32, st.st_gid & m32,
        st.st_size & m32, bytes.fromhex(sha1_hex), min(len(path.encode()), 0xFFF), path)


def ls_files(details=False):
    for e in read_index():
        if details:
            stage = (e.flags >> 12) & 3
            print(f'{e.mode:6o} {e.sha1.hex()} {stage}\t{e.path}')
        else:
            print(e.path)


def working_files():
    """All file paths in the working folder (skips .git), with '/' separators."""
    paths = set()
    for root, dirs, files in os.walk('.'):
        dirs[:] = [d for d in dirs if d != '.git']
        for name in files:
            path = os.path.relpath(os.path.join(root, name)).replace(os.sep, '/')
            paths.add(path)
    return paths


def get_status():
    """Compare working folder with index. Return (changed, new, deleted) sets."""
    entries = {e.path: e for e in read_index()}
    files = working_files()
    changed = {p for p in files & entries.keys()
               if hash_object(read_file(p), 'blob', write=False) != entries[p].sha1.hex()}
    new = files - entries.keys()
    deleted = entries.keys() - files
    return changed, new, deleted


def status():
    changed, new, deleted = get_status()
    for title, paths in [('changed files', changed), ('new files', new), ('deleted files', deleted)]:
        if paths:
            print(f'{title}:')
            for p in sorted(paths):
                print('   ', p)
    if not (changed or new or deleted):
        print('nothing to commit, working tree clean')


def diff():
    """Show line changes between the index and the working folder."""
    changed, _, _ = get_status()
    entries = {e.path: e for e in read_index()}
    for i, path in enumerate(sorted(changed)):
        _, old = read_object(entries[path].sha1.hex())
        old_lines = old.decode(errors='replace').splitlines()
        new_lines = read_file(path).decode(errors='replace').splitlines()
        for line in difflib.unified_diff(old_lines, new_lines, f'a/{path}', f'b/{path}', lineterm=''):
            print(line)
        if i < len(changed) - 1:
            print('-' * 70)


def add(paths):
    """Stage files: store each as a blob and record it in the index.
    A folder adds every file inside it. A deleted file is removed from the index."""
    entries = {e.path: e for e in read_index()}
    targets = set()
    for p in paths:
        p = os.path.relpath(p).replace(os.sep, '/')
        if os.path.isdir(p):
            targets |= {f for f in working_files() if p == '.' or f.startswith(p + '/')}
            targets |= {f for f in entries if (p == '.' or f.startswith(p + '/')) and not os.path.exists(f)}
        else:
            targets.add(p)
    for path in targets:
        if os.path.exists(path):
            entries[path] = index_entry(path, hash_object(read_file(path), 'blob'))
        elif path in entries:
            del entries[path]
        else:
            die(f'{path!r} does not exist')
    write_index(list(entries.values()))


def get_author():
    name, email = os.environ.get('GIT_AUTHOR_NAME'), os.environ.get('GIT_AUTHOR_EMAIL')
    if not (name and email):
        die('set GIT_AUTHOR_NAME and GIT_AUTHOR_EMAIL, or use --author "Name <email>"')
    return f'{name} <{email}>'


def commit(message, author=None):
    """Save the index as a snapshot: tree object + commit object, then move the branch."""
    tree = write_tree()
    parent = get_head_commit()
    author = author or get_author()
    timestamp = int(time.time())
    offset = time.localtime().tm_gmtoff
    tz = '{}{:02}{:02}'.format('+' if offset >= 0 else '-', abs(offset) // 3600, (abs(offset) // 60) % 60)
    lines = [f'tree {tree}']
    if parent:
        lines.append(f'parent {parent}')
    lines += [f'author {author} {timestamp} {tz}', f'committer {author} {timestamp} {tz}', '', message, '']
    sha1 = hash_object('\n'.join(lines).encode(), 'commit')
    set_head_commit(sha1)
    print(f'committed to {head_name()}: {sha1[:7]}')
    return sha1


# --- push: talk to GitHub with the "smart HTTP" protocol -----------------------

def extract_lines(data):
    """Split pkt-line data. Each line starts with its length as 4 hex digits;
    '0000' is a flush line (returned as b'')."""
    lines = []
    i = 0
    while i < len(data):
        length = int(data[i:i + 4], 16)
        lines.append(data[i + 4:i + length] if length else b'')
        i += length if length else 4
    return lines


def build_lines_data(lines):
    """Opposite of extract_lines: add length prefixes and a final flush line."""
    out = [b'%04x' % (len(line) + 5) + line + b'\n' for line in lines]
    return b''.join(out) + b'0000'


def http_request(url, username, password, data=None):
    token = base64.b64encode(f'{username}:{password}'.encode()).decode()
    request = urllib.request.Request(url, data=data, headers={'Authorization': 'Basic ' + token})
    if data is not None:
        request.add_header('Content-Type', 'application/x-git-receive-pack-request')
    with urllib.request.urlopen(request) as f:
        return f.read()


def get_remote_branch_hash(git_url, username, password):
    """Ask the server which commit its branch points to (None for an empty repo)."""
    lines = extract_lines(http_request(git_url + '/info/refs?service=git-receive-pack', username, password))
    if lines[0] != b'# service=git-receive-pack\n':
        die('server does not speak smart HTTP')
    for line in lines[2:]:
        if not line:
            continue
        sha1, ref = line.split(b'\x00')[0].split()
        if ref == f'refs/heads/{BRANCH}'.encode():
            return sha1.decode()
    return None


def find_tree_objects(tree_sha1):
    """Names of this tree and everything inside it."""
    objects = {tree_sha1}
    for mode, _, sha1 in read_tree(tree_sha1):
        objects |= find_tree_objects(sha1) if stat.S_ISDIR(mode) else {sha1}
    return objects


def find_commit_objects(commit_sha1):
    """Names of this commit, its trees and blobs, and all its parents."""
    objects = {commit_sha1}
    info = parse_commit(read_object(commit_sha1)[1])
    objects |= find_tree_objects(info['tree'])
    for parent in info['parents']:
        objects |= find_commit_objects(parent)
    return objects


def find_missing_objects(local_sha1, remote_sha1):
    """Objects we have that the server does not."""
    local = find_commit_objects(local_sha1)
    if remote_sha1 is None:
        return local
    return local - find_commit_objects(remote_sha1)


def encode_pack_object(sha1):
    """One pack entry: type + size in a variable-length header, then zlib data."""
    obj_type, data = read_object(sha1)
    size = len(data)
    byte = (ObjectType[obj_type].value << 4) | (size & 0x0F)
    size >>= 4
    header = []
    while size:
        header.append(byte | 0x80)  # top bit = "more size bytes follow"
        byte = size & 0x7F
        size >>= 7
    header.append(byte)
    return bytes(header) + zlib.compress(data)


def create_pack(objects):
    """Pack file: 'PACK', version 2, object count, objects, SHA-1 of it all."""
    contents = struct.pack('!4sLL', b'PACK', 2, len(objects))
    contents += b''.join(encode_pack_object(o) for o in sorted(objects))
    return contents + hashlib.sha1(contents).digest()


def push(git_url, username, password):
    """Send missing objects in one pack and ask the server to move its branch."""
    remote_sha1 = get_remote_branch_hash(git_url, username, password)
    local_sha1 = get_head_commit()
    if local_sha1 is None:
        die('nothing to push: no commits yet')
    missing = find_missing_objects(local_sha1, remote_sha1)
    print(f'updating {BRANCH}: {remote_sha1} -> {local_sha1} ({len(missing)} objects)')
    command = f'{remote_sha1 or "0" * 40} {local_sha1} refs/heads/{BRANCH}\x00 report-status'
    data = build_lines_data([command.encode()]) + create_pack(missing)
    lines = extract_lines(http_request(git_url + '/git-receive-pack', username, password, data))
    if lines[:2] != [b'unpack ok\n', f'ok refs/heads/{BRANCH}\n'.encode()]:
        die(f'push failed: {lines}')
    print('push done')


# =============================================================================
# PART 2: beyond the tutorial: subfolders, log, checkout ("time travel")
# =============================================================================

# --- HEAD: a branch ref ("ref: refs/heads/main") or a commit name (detached) ----

def read_head():
    return read_file(os.path.join('.git', 'HEAD')).decode().strip()


def head_name():
    head = read_head()
    return head[len('ref: refs/heads/'):] if head.startswith('ref: ') else f'detached HEAD {head[:7]}'


def get_head_commit():
    """The commit HEAD points to, or None before the first commit."""
    head = read_head()
    if not head.startswith('ref: '):
        return head
    ref_path = os.path.join('.git', head[5:])
    return read_file(ref_path).decode().strip() if os.path.exists(ref_path) else None


def set_head_commit(sha1):
    """Move the current branch (or a detached HEAD) to a new commit."""
    head = read_head()
    path = os.path.join('.git', head[5:]) if head.startswith('ref: ') else os.path.join('.git', 'HEAD')
    os.makedirs(os.path.dirname(path), exist_ok=True)
    write_file(path, (sha1 + '\n').encode())


# --- subfolders: one tree object per folder ------------------------------------

def write_tree():
    """Build nested tree objects from the index. Return the top tree's name.
    (The tutorial version handles only files in the top folder.)"""
    root = {}
    for e in read_index():
        *folders, name = e.path.split('/')
        node = root
        for folder in folders:
            node = node.setdefault(folder, {})
        node[name] = e
    return _write_tree_node(root)


def _write_tree_node(node):
    rows = []
    for name, item in node.items():
        if isinstance(item, dict):  # a folder: write its own tree first
            sha1 = bytes.fromhex(_write_tree_node(item))
            rows.append((name + '/', f'40000 {name}'.encode(), sha1))
        else:
            rows.append((name, f'{item.mode:o} {name}'.encode(), item.sha1))
    rows.sort()  # git sorts entries by name, with '/' after folder names
    return hash_object(b''.join(head + b'\x00' + sha1 for _, head, sha1 in rows), 'tree')


def flatten_tree(tree_sha1, prefix=''):
    """{path: (mode, blob sha1)} for every file in a tree, subfolders included."""
    files = {}
    for mode, name, sha1 in read_tree(tree_sha1):
        if stat.S_ISDIR(mode):
            files.update(flatten_tree(sha1, prefix + name + '/'))
        else:
            files[prefix + name] = (mode, sha1)
    return files


# --- log: walk the parent links back in time ------------------------------------

def parse_commit(data):
    """Split a commit into its header fields and message."""
    header, _, message = data.decode().partition('\n\n')
    info = {'parents': [], 'message': message}
    for line in header.split('\n'):
        if line.startswith(' '):  # continuation line (for example a signature): skip
            continue
        key, _, value = line.partition(' ')
        if key == 'parent':
            info['parents'].append(value)
        else:
            info[key] = value
    return info


def format_date(author_line):
    """'Name <email> 1735200000 +0530' -> ('Name <email>', 'Fri Dec 26 ...')."""
    who, timestamp, tz = author_line.rsplit(' ', 2)
    sign = -1 if tz[0] == '-' else 1
    zone = datetime.timezone(sign * datetime.timedelta(hours=int(tz[1:3]), minutes=int(tz[3:5])))
    when = datetime.datetime.fromtimestamp(int(timestamp), zone)
    return who, when.strftime('%a %b %d %H:%M:%S %Y ') + tz


def log(max_count=None):
    sha1 = get_head_commit()
    shown = 0
    while sha1 and (max_count is None or shown < max_count):
        obj_type, data = read_object(sha1)
        assert obj_type == 'commit'
        info = parse_commit(data)
        who, when = format_date(info['author'])
        print(f'commit {sha1}')
        print(f'Author: {who}')
        print(f'Date:   {when}\n')
        for line in info['message'].rstrip('\n').split('\n'):
            print('    ' + line)
        print()
        shown += 1
        sha1 = info['parents'][0] if info['parents'] else None


# --- checkout: put the files of any commit back on disk -------------------------

def checkout(target):
    """Restore the files of a branch or commit, update the index, move HEAD."""
    branch_path = os.path.join('.git', 'refs', 'heads', target)
    if os.path.exists(branch_path):
        commit_sha1 = read_file(branch_path).decode().strip()
        new_head = f'ref: refs/heads/{target}'
    else:
        path = find_object(target)  # .git/objects/ab/cdef... -> abcdef...
        commit_sha1 = os.path.basename(os.path.dirname(path)) + os.path.basename(path)
        new_head = commit_sha1
    obj_type, data = read_object(commit_sha1)
    if obj_type != 'commit':
        die(f'{target} is a {obj_type}, not a commit')

    # Safety: never throw away work that is not committed.
    changed, new, deleted = get_status()
    if changed or deleted:
        die('you have changes that are not committed; commit them first')
    target_files = flatten_tree(parse_commit(data)['tree'])
    if new & target_files.keys():
        die(f'untracked files would be overwritten: {sorted(new & target_files.keys())}')

    # Remove tracked files that the target commit does not have.
    for e in read_index():
        if e.path not in target_files:
            os.remove(e.path)
            folder = os.path.dirname(e.path)
            while folder and not os.listdir(folder):
                os.rmdir(folder)
                folder = os.path.dirname(folder)

    # Write every file of the target commit and rebuild the index.
    entries = []
    for path, (mode, sha1) in sorted(target_files.items()):
        if os.path.dirname(path):
            os.makedirs(os.path.dirname(path), exist_ok=True)
        write_file(path, read_object(sha1)[1])
        os.chmod(path, 0o755 if mode == 0o100755 else 0o644)
        entries.append(index_entry(path, sha1))
    write_index(entries)
    write_file(os.path.join('.git', 'HEAD'), (new_head + '\n').encode())
    print(f'now at {head_name()} ({commit_sha1[:7]}), {len(entries)} files')


# =============================================================================
# Command line
# =============================================================================

def main(argv=None):
    parser = argparse.ArgumentParser(description='pygit: a small Git in Python')
    sub = parser.add_subparsers(dest='command', required=True)

    p = sub.add_parser('init', help='make a new repository')
    p.add_argument('repo', nargs='?', default='.')
    p = sub.add_parser('add', help='stage files or folders')
    p.add_argument('paths', nargs='+')
    p = sub.add_parser('commit', help='save a snapshot of the index')
    p.add_argument('-m', '--message', required=True)
    p.add_argument('--author', help='"Name <email>" (default: GIT_AUTHOR_NAME/EMAIL)')
    sub.add_parser('status', help='show changed, new and deleted files')
    sub.add_parser('diff', help='show line changes not yet staged')
    p = sub.add_parser('cat-file', help='show an object')
    p.add_argument('mode', choices=['commit', 'tree', 'blob', 'size', 'type', 'pretty'])
    p.add_argument('hash_prefix')
    p = sub.add_parser('ls-files', help='list files in the index')
    p.add_argument('-s', '--stage', action='store_true', help='show mode and hash too')
    p = sub.add_parser('hash-object', help='print (and with -w store) the hash of a file')
    p.add_argument('path')
    p.add_argument('-t', '--type', default='blob', choices=['blob', 'tree', 'commit'])
    p.add_argument('-w', '--write', action='store_true')
    p = sub.add_parser('push', help='push the branch to a remote (smart HTTP)')
    p.add_argument('git_url')
    p.add_argument('--username', default=os.environ.get('GIT_USERNAME'))
    p.add_argument('--password', default=os.environ.get('GIT_PASSWORD'), help='or set GIT_PASSWORD (a token)')
    p = sub.add_parser('log', help='show commit history (extra)')
    p.add_argument('-n', '--max-count', type=int)
    p = sub.add_parser('checkout', help='restore a branch or commit (extra)')
    p.add_argument('target')

    args = parser.parse_args(argv)
    if args.command != 'init' and not os.path.isdir('.git'):
        die('not a repository (run pygit from the top folder of one)')

    if args.command == 'init':
        init(args.repo)
    elif args.command == 'add':
        add(args.paths)
    elif args.command == 'commit':
        commit(args.message, author=args.author)
    elif args.command == 'status':
        status()
    elif args.command == 'diff':
        diff()
    elif args.command == 'cat-file':
        cat_file(args.mode, args.hash_prefix)
    elif args.command == 'ls-files':
        ls_files(details=args.stage)
    elif args.command == 'hash-object':
        print(hash_object(read_file(args.path), args.type, write=args.write))
    elif args.command == 'push':
        if not (args.username and args.password):
            die('give --username and --password (or GIT_USERNAME / GIT_PASSWORD)')
        push(args.git_url, args.username, args.password)
    elif args.command == 'log':
        log(args.max_count)
    elif args.command == 'checkout':
        checkout(args.target)


if __name__ == '__main__':
    main()
