# Copyright (c) 2020 Julius ter Pelkwijk <pelkwijk@gmail.com>
# Based on code made by Upi Tamminen <desaster@gmail.com>
# See the COPYRIGHT file for more information

from __future__ import annotations

import getopt
import json
import os
import zipfile

from twisted.python import log

from cowrie.core.config import CowrieConfig
from cowrie.shell.command import HoneyPotCommand
from cowrie.shell.fs import A_CONTENTS, A_REALFILE

commands = {}

# Cache profile's protected archives (loaded once per process)
_protected_archives: list[dict] | None = None


def _load_protected_archives() -> list[dict]:
    """Load _protected_archives from the profile JSON (cached)."""
    global _protected_archives
    if _protected_archives is not None:
        return _protected_archives

    profile_file = CowrieConfig.get("hybrid_llm", "profile_file", fallback="")
    if not profile_file:
        _protected_archives = []
        return _protected_archives

    try:
        with open(profile_file, "r") as f:
            profile = json.load(f)
        _protected_archives = profile.get("_protected_archives", [])
    except (OSError, json.JSONDecodeError) as e:
        log.msg(f"unzip: Could not load profile {profile_file}: {e}")
        _protected_archives = []

    return _protected_archives


USAGE = (
    "UnZip 6.00 of 20 April 2009, by Debian. Original by Info-ZIP.\n"
    "\n"
    "Usage: unzip [-Z] [-opts[modifiers]] file[.zip] [list] [-x xlist] [-d exdir]\n"
    "  Default action is to extract files in list, except those in xlist, to exdir;\n"
    '  file[.zip] may be a wildcard.  -Z => ZipInfo mode ("unzip -Z" for usage).\n'
    "\n"
    "  -p  extract files to pipe, no messages     -l  list files (short format)\n"
    "  -f  freshen existing files, create none    -t  test compressed archive data\n"
    "  -u  update files, create if necessary      -z  display archive comment only\n"
    "  -v  list verbosely/show version info       -T  timestamp archive to latest\n"
    "  -x  exclude files that follow (in xlist)   -d  extract files into exdir\n"
    "modifiers:\n"
    "   -n  never overwrite existing files         -q  quiet mode (-qq => quieter)\n"
    "  -o  overwrite files WITHOUT prompting      -a  auto-convert any text files\n"
    "  -j  junk paths (do not make directories)   -aa treat ALL files as text\n"
    "  -U  use escapes for all non-ASCII Unicode  -UU ignore any Unicode fields\n"
    "  -C  match filenames case-insensitively     -L  make (some) names lowercase\n"
    "  -X  restore UID/GID info                   -V  retain VMS version numbers\n"
    '  -K  keep setuid/setgid/tacky permissions   -M  pipe through "more" pager\n'
    'See "unzip -hh" or unzip.txt for more help.  Examples:\n'
    "  unzip data1 -x joe   => extract all files except joe from zipfile data1.zip\n"
    "  unzip -p foo | more  => send contents of foo.zip via pipe into program more\n"
    "  unzip -fo foo ReadMe => quietly replace existing ReadMe if archive file newer\n"
)


class Command_unzip(HoneyPotCommand):
    def mkfullpath(self, path: str) -> None:
        components, d = path.split("/"), []
        while len(components):
            d.append(components.pop(0))
            directory = "/" + "/".join(d)
            if not self.fs.exists(directory):
                self.fs.mkdir(
                    directory,
                    self.protocol.user.uid,
                    self.protocol.user.gid,
                    4096,
                    33188,
                )

    def call(self) -> None:
        if not self.args:
            self.write(USAGE)
            return

        # Parse -P password, -d exdir, and other flags
        password = None
        exdir = None
        filename = None
        quiet = False
        junk_paths = False

        args = list(self.args)
        positional = []
        i = 0
        while i < len(args):
            arg = args[i]
            if arg == "-P" and i + 1 < len(args):
                password = args[i + 1]
                i += 2
                continue
            elif arg == "-d" and i + 1 < len(args):
                exdir = args[i + 1]
                i += 2
                continue
            elif arg.startswith("-") and not arg.startswith("-P") and not arg.startswith("-d"):
                # Handle combined short flags like -oq, -j, etc.
                for ch in arg[1:]:
                    if ch == "q":
                        quiet = True
                    elif ch == "j":
                        junk_paths = True
                i += 1
                continue
            else:
                positional.append(arg)
                i += 1

        if not positional:
            self.write(USAGE)
            return

        filename = positional[0]
        path = self.fs.resolve_path(filename, self.protocol.cwd)
        if not path:
            self.write(
                f"unzip:  cannot find or open {filename}, {filename}.zip or {filename}.ZIP.\n"
            )
            return
        if not self.protocol.fs.exists(path):
            if not self.protocol.fs.exists(path + ".zip"):
                self.write(
                    f"unzip:  cannot find or open {filename}, {filename}.zip or {filename}.ZIP.\n"
                )
                return
            else:
                path = path + ".zip"

        # Check if this is a profile-defined protected archive
        archives = _load_protected_archives()
        entry = None
        for a in archives:
            if a.get("archive_path") == path:
                entry = a
                break

        if entry is not None:
            self._extract_protected_archive(entry, filename, password, exdir, quiet)
            return

        # Fall back to real zipfile extraction (original Cowrie behavior)
        self._extract_real_zip(path, filename, exdir)

    def _extract_protected_archive(
        self, entry: dict, filename: str, password: str | None,
        exdir: str | None, quiet: bool
    ) -> None:
        """Handle extraction of a profile-defined password-protected archive."""
        zip_password = entry.get("zip_password", "")

        # Check password
        if zip_password and password != zip_password:
            if password is None:
                self.write(f"   skipping: {entry['inner_file']}"
                           "  incorrect password\n")
                self.write(f"[{filename}] {entry['inner_file']} password: ")
            else:
                self.write(f"   skipping: {entry['inner_file']}"
                           "  incorrect password\n")
            return

        inner_file = entry.get("inner_file", "credentials.txt")
        content = entry.get("content", "")

        # Determine output directory
        if exdir:
            out_dir = self.fs.resolve_path(exdir, self.protocol.cwd)
            if not self.fs.exists(out_dir):
                self.mkfullpath(out_dir.lstrip("/"))
        else:
            out_dir = self.protocol.cwd

        out_path = out_dir + "/" + inner_file

        if not quiet:
            self.write(f"Archive:  {filename}\n")
            self.write(f"  inflating: {inner_file}\n")

        # Create the file in VFS
        self.mkfullpath(os.path.dirname(out_path).lstrip("/"))
        self.fs.mkfile(
            out_path,
            self.protocol.user.uid,
            self.protocol.user.gid,
            len(content),
            33188,
        )

        # Store content directly in VFS so cat/head/etc. can read it
        # without depending on honeyfs write permissions (which fail
        # when the bind-mount is owned by a different UID).
        f_entry = self.fs.getfile(out_path)
        if f_entry:
            f_entry[A_CONTENTS] = content.encode("utf-8")

        # Also try to write to honeyfs as a fallback
        self._write_honeyfs(out_path, content)

    def _write_honeyfs(self, vfs_path: str, content: str) -> None:
        """Write extracted content to honeyfs so cat/head/etc. can read it."""
        profile_file = CowrieConfig.get("hybrid_llm", "profile_file", fallback="")
        if not profile_file:
            return

        # profile_file is like /cowrie/cowrie-git/etc/profile.json
        # honeyfs is at /cowrie/cowrie-git/honeyfs/
        honeyfs_base = os.path.join(os.path.dirname(os.path.dirname(profile_file)), "honeyfs")
        real_path = os.path.join(honeyfs_base, vfs_path.lstrip("/"))
        try:
            os.makedirs(os.path.dirname(real_path), exist_ok=True)
            with open(real_path, "w") as f:
                f.write(content)
            # Update VFS entry to point to real file so cat can read it
            f_entry = self.fs.getfile(vfs_path)
            if f_entry:
                self.fs.update_realfile(f_entry, real_path)
        except OSError as e:
            log.msg(f"unzip: Could not write honeyfs file {real_path}: {e}")

    def _extract_real_zip(self, path: str, filename: str, exdir: str | None) -> None:
        """Original Cowrie unzip behavior for real zip files on disk."""
        f = self.fs.getfile(path)
        if not f[A_REALFILE]:
            self.write(
                "  End-of-central-directory signature not found.  Either this file is not\n"
                "  a zipfile, or it constitutes one disk of a multi-part archive.  In the\n"
                "  latter case the central directory and zipfile comment will be found on\n"
                "  the last disk(s) of this archive.\n"
            )
            self.write(
                f"unzip:  cannot find or open {filename}, {filename}.zip or {filename}.ZIP.\n"
            )
            return

        try:
            t = zipfile.ZipFile(f[A_REALFILE]).infolist()
        except Exception:
            self.write(
                "  End-of-central-directory signature not found.  Either this file is not\n"
                "  a zipfile, or it constitutes one disk of a multi-part archive.  In the\n"
                "  latter case the central directory and zipfile comment will be found on\n"
                "  the last disk(s) of this archive.\n"
            )
            self.write(
                f"unzip:  cannot find or open {filename}, {filename}.zip or {filename}.ZIP.\n"
            )
            return
        self.write(f"Archive:  {filename}\n")
        for f in t:
            dest = self.fs.resolve_path(f.filename.strip("/"), self.protocol.cwd)
            self.write(f"  inflating: {f.filename}\n")
            if not len(dest):
                continue
            if f.is_dir():
                self.fs.mkdir(
                    dest, self.protocol.user.uid, self.protocol.user.gid, 4096, 33188
                )
            elif not f.is_dir():
                self.mkfullpath(os.path.dirname(dest))
                self.fs.mkfile(
                    dest,
                    self.protocol.user.uid,
                    self.protocol.user.gid,
                    f.file_size,
                    33188,
                )
            else:
                log.msg(f"  skipping: {f.filename}\n")


commands["/bin/unzip"] = Command_unzip
commands["unzip"] = Command_unzip
