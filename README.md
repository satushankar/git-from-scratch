![git-from-scratch](_assets/banner.svg)

# git-from-scratch

A small Git in pure Python (standard library only, one file).
I built it to learn what Git really does when I type `git add` and `git commit`.

It makes **real Git repositories**. The normal `git` tool reads them without errors, and pygit reads repositories that `git` made.

## What Git is, in 3 ideas

1. **Objects.** Git saves every version as objects in `.git/objects/`:
   - a **blob** is the content of one file,
   - a **tree** is one folder: a list of names that point to blobs and other trees,
   - a **commit** is one snapshot: a top tree, the parent commit, the author and a message.
2. **Names are hashes.** An object's name is the SHA-1 hash of its content. Same content, same name. So Git never stores the same file twice, and any change makes a new name.
3. **Refs are pointers.** A branch (`.git/refs/heads/main`) is a file with one commit name in it. `HEAD` says which branch you are on.

## Map of the `.git` folder

```
.git/
├── HEAD                 "ref: refs/heads/main"  (or a commit name = detached HEAD)
├── index                binary list of staged files (path, hash, size, time)
├── objects/ab/cdef...   zlib-compressed blobs, trees, commits
└── refs/heads/main      the commit the branch points to
```

## One commit, step by step

```mermaid
flowchart LR
    A[pygit add .] -->|hash each file, store blob| B[(.git/objects)]
    A -->|path + hash + stat| C[.git/index]
    D[pygit commit -m msg] -->|read| C
    D -->|one tree per folder| B
    D -->|commit: tree + parent + author| B
    D -->|write new commit name| E[.git/refs/heads/main]
```

In one line: *`add` stores file contents as blobs and lists them in the index; `commit` turns the index into trees, saves a commit that points to the top tree and the previous commit, and moves the branch to it.*

## Commands

| Command | What it does | From |
|---|---|---|
| `init [repo]` | make `.git` with `objects/`, `refs/heads/`, `HEAD` | tutorial |
| `add <paths>` | store files as blobs, record them in the index (folders and deletions too) | tutorial (+ folders) |
| `commit -m "msg"` | write trees and a commit, move the branch | tutorial |
| `status` | changed / new / deleted files vs the index | tutorial |
| `diff` | line changes between the index and the working files | tutorial |
| `cat-file <mode> <hash>` | show an object (`type`, `size`, `pretty`, ...) | tutorial |
| `ls-files [-s]` | list files in the index | tutorial |
| `hash-object [-w] <file>` | print a file's object name | tutorial |
| `push <url>` | send missing objects to GitHub as one pack file (smart HTTP) | tutorial |
| `log [-n N]` | show history, newest first | **beyond** |
| `checkout <branch or commit>` | put the files of any commit back on disk | **beyond** |

## Beyond the tutorial: time travel

The tutorial ([pygit](https://benhoyt.com/writings/pygit/)) works only with files in the top folder, and it cannot show history or go back. I added:

- **Subfolders.** `write_tree` builds one tree object per folder (mode `40000`), from the inside out. Entries are sorted the way Git sorts them (a folder name sorts as if it ends with `/`), or `git fsck` rejects the tree.
- **`log`.** Start at `HEAD` and follow each commit's `parent` link back to the first commit.
- **`checkout`.** Read the commit, walk its trees, write every file, delete files the commit does not have (and folders that become empty), rebuild the index, move `HEAD`. A commit name gives a "detached HEAD"; a branch name goes back to the branch.
  - Safety: it refuses to run if you have changes that are not committed, or if it would overwrite an untracked file. No work is lost.
- **Small fixes:** the index reader stops after the entries, so it can read indexes that real `git` writes (they can have extensions at the end); file modes are kept as `100644` or `100755` only, like Git.

## Proof: real git agrees

A demo repository made only with pygit (2 commits, a subfolder, then checkout back and forth):

```
$ pygit log
commit bf228f24d11c6f4f68eb6cbcaf4b3e9c949d7e16
Author: Krish <krish@example.com>
Date:   Sat Dec 26 17:42:13 2026 +0530

    second version

commit 78709527f9bc54d283e0d30be61766aa0f387546
...
$ pygit checkout 7870952
now at detached HEAD 7870952 (7870952), 2 files
$ pygit checkout main
now at main (bf228f2), 3 files

$ git fsck --full --strict
(no errors)
$ git log --oneline
bf228f2 second version
7870952 first version
$ git ls-tree -r HEAD
100644 blob 96ac6d0c...	README.md
100644 blob 3d6edeb2...	src/app.py
100644 blob 7d4290a1...	src/utils/helper.py
$ git status --short
(clean: real git accepts our index)
```

The tests check both directions automatically: real git reads our repository (`fsck --strict`, `log`, `ls-tree`, `status`), and pygit reads a repository made by real git (`log`, trees, index). Our trees match real `git write-tree` byte for byte, including the rule that sorts a folder as if its name ends with `/`. They also give the pack file that `push` would send to `git index-pack` and `git verify-pack`.

## Run it

```bash
python pygit.py init demo && cd demo
export GIT_AUTHOR_NAME="Your Name" GIT_AUTHOR_EMAIL="you@example.com"
echo "hello" > a.txt
python ../pygit.py add .
python ../pygit.py commit -m "first"
python ../pygit.py log
```

Tests (standard library `unittest`; some tests use the real `git` to check results):

```bash
python -m unittest discover tests -v
```

## Limits

- One branch is enough for it: no `branch`, `merge` or `pull`. `push` sends only `main`.
- No `.gitignore`. `add .` adds everything except `.git`.
- Reads only loose objects. It cannot read pack files that `git gc` or `git clone` make.
- `push` is the tutorial's smart HTTP code. The tests check the pack it builds, not a live push.

## Structure

```
pygit.py            Part 1: tutorial · Part 2: subfolders, log, checkout · command line
tests/test_pygit.py 15 tests, each in a temp folder
_assets/banner.svg
LICENSE             MIT (includes Ben Hoyt's notice for the adapted part)
```

## Credits

- Part 1 is adapted from [pygit](https://github.com/benhoyt/pygit) by Ben Hoyt (MIT license): "Just enough of a Git client to create a repo, commit, and push itself to GitHub".
- Found through [build-your-own-x](https://github.com/codecrafters-io/build-your-own-x).
- [Git internals](https://git-scm.com/book/en/v2/Git-Internals-Plumbing-and-Porcelain) chapter of the Pro Git book.

## My projects

1. [sentiment-analysis](https://github.com/satushankar/sentiment-analysis)
2. [online-shoppers-intention](https://github.com/satushankar/online-shoppers-intention)
3. [customer-segmentation](https://github.com/satushankar/customer-segmentation)
4. [digit-recognition](https://github.com/satushankar/digit-recognition)
5. gpt-from-scratch
6. rag-from-scratch
7. **git-from-scratch** (this one)
8. [docker-from-scratch](https://github.com/satushankar/docker-from-scratch)
